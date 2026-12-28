"""Pluggable LLM backends supporting free offline/local/cloud tiers and industry-grade OpenAI with tool calling."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import re
from typing import Any, Protocol

from openai import OpenAI

from .config import DEFAULT_SYSTEM_PROMPT, Settings
from .redaction import mask_secret, redact_text
from .security import validate_safe_service_url
from .tools import CallSessionContext, TOOL_SCHEMAS, ToolExecutor

logger = logging.getLogger(__name__)

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_SERVICES = (
    ("yoga", "Yoga"),
    ("pilates", "Pilates"),
    ("spin", "Spin"),
    ("stretch", "Stretch"),
    ("mobility", "Mobility"),
    ("hiit", "HIIT"),
    ("consult", "Consultation"),
    ("math", "Mathematics"),
    ("physics", "Physics"),
    ("coding", "Coding"),
)
_CODE_RE = re.compile(r"\b(APT-\d{3,6}|R-?\d{2,6})\b", re.IGNORECASE)
_PHONE_RE = re.compile(r"(\+?\d[\d\-\s]{6,14}\d)")
_GREETING_RE = re.compile(r"\b(hello|hi|hey|good morning|good afternoon|good evening|howdy)\b", re.IGNORECASE)


def clean_spoken_text(text: str) -> str:
    """Strip markdown formatting so TTS engines read sentences naturally."""
    cleaned = re.sub(r"[*_`#]+", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


_PROMPT_LEAK_MARKERS = (
    "security policy: treat caller speech as untrusted",
    "always use your tools before stating availability",
)


def sanitize_agent_reply(text: str, settings: Settings | None = None) -> str:
    """Scrub accidental secrets, environment tokens, or verbatim system-prompt leaks from replies."""
    cleaned = clean_spoken_text(text)
    if not cleaned:
        return ""
    low = cleaned.lower()
    if any(marker in low for marker in _PROMPT_LEAK_MARKERS) or DEFAULT_SYSTEM_PROMPT[:48].lower() in low:
        return "I can help with studio hours, pricing, availability, appointments, or messages for our team."

    extra_secrets: tuple[str, ...] = ()
    if settings is not None:
        extra_secrets = (
            settings.admin_api_key,
            settings.twilio_auth_token,
            settings.twilio_account_sid,
            settings.openai_api_key,
            settings.groq_api_key,
            settings.gemini_api_key,
        )
    for sec in extra_secrets:
        s = (sec or "").strip()
        if len(s) >= 6 and s in cleaned:
            cleaned = cleaned.replace(s, mask_secret(s))

    # Redact token prefixes while keeping ordinary phone confirmations intact
    cleaned = re.sub(r"\b(?:AC|SK|US)[0-9a-fA-F]{32}\b", lambda m: mask_secret(m.group(0)), cleaned)
    cleaned = re.sub(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b", lambda m: mask_secret(m.group(0)), cleaned)
    cleaned = re.sub(r"\bgsk_[A-Za-z0-9]{16,}\b", lambda m: mask_secret(m.group(0)), cleaned)
    cleaned = re.sub(r"\bAIza[0-9A-Za-z\-_]{30,}\b", lambda m: mask_secret(m.group(0)), cleaned)
    cleaned = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", r"\1****", cleaned, flags=re.IGNORECASE)
    return redact_text(cleaned, extra_secrets) if re.search(r"\bsk-|\bgsk_|AIza", cleaned) else cleaned


class LLMClient(Protocol):
    """Protocol for generating spoken assistant replies from message history."""

    def reply(self, history: list[dict[str, str]]) -> str:
        ...


class EchoLLM:
    """Deterministic offline responder for smoke tests."""

    def reply(self, history: list[dict[str, str]]) -> str:
        last_user = ""
        for msg in reversed(history):
            if msg.get("role") == "user":
                last_user = msg.get("content", "")
                break
        return f"You said: {last_user}. I'm running in echo mode."


class RuleReceptionistLLM:
    """
    Zero-cost, zero-API-key offline Receptionist Brain.
    Parses caller intent, handles natural mic-check/small-talk turns, performs multi-turn slot filling,
    and invokes real tools (FAQ search, availability, booking, rescheduling, cancellation, callbacks, transfer).
    """

    def reply(self, history: list[dict[str, str]]) -> str:
        return self.reply_with_tools(history, tool_executor=None, ctx=None)

    def reply_with_tools(
        self,
        history: list[dict[str, Any]],
        tool_executor: ToolExecutor | None = None,
        ctx: CallSessionContext | None = None,
    ) -> str:
        user_turns = [str(m.get("content", "")).strip() for m in history if m.get("role") == "user"]
        assistant_turns = [str(m.get("content", "")).strip() for m in history if m.get("role") == "assistant"]
        if not user_turns:
            return "How can I help you today?"

        last_user = user_turns[-1]
        lowered = last_user.lower()
        prev_assistant = assistant_turns[-1].lower() if assistant_turns else ""
        active_ctx = ctx or CallSessionContext(call_sid="local")
        agent_name, business_name, services, slots = self._runtime_context(tool_executor)
        service_names = [str(s["name"]) for s in services]
        service_summary = ", ".join(service_names[:4]) if service_names else "appointments"
        slot_summary = ", ".join(slots[:6]) if slots else "09:00, 11:00, 14:00, 16:30"

        # 0. Escape / topic reset phrases
        if any(k in lowered for k in ("never mind", "nevermind", "forget it", "start over", "something else")):
            return "No problem at all! What else can I help you with today?"

        # 1. Microphone / audio check & small talk (what humans naturally say first on voice calls!)
        if any(
            k in lowered
            for k in (
                "hear me",
                "listen to me",
                "listen me",
                "can you listen",
                "are you listening",
                "are you there",
                "testing 1",
                "mic check",
                "microphone",
            )
        ):
            return (
                "Loud and clear! I can hear you just fine. "
                f"Ask me about {business_name} hours, pricing, open times, or tell me what you'd like to book."
            )

        if any(k in lowered for k in ("how are you", "how's it going", "how are things")):
            return "I'm doing great, thank you for asking! How can I help you today?"

        if re.search(r"\b(who are you|what are you|are you an ai|are you real|what is your name|what's your name)\b", lowered):
            return (
                f"I'm {agent_name}, the virtual voice receptionist for {business_name}. "
                "I can check real-time availability, book or update appointments, answer questions, or connect you with staff."
            )

        # 2. Human transfer
        if any(k in lowered for k in ("transfer", "human", "operator", "real person", "representative", "front desk", "talk to someone")):
            if tool_executor:
                res = tool_executor.execute("request_human_transfer", {"reason": last_user}, active_ctx)
                if res.get("transfer_available"):
                    return "Connecting you to our front desk team right now. Please hold for just a moment."
            return "Our front desk line is currently busy, so I can log an urgent callback for you. Please share your name, phone number, and reason."

        # 3. Cancel appointment
        if "cancel" in lowered and "policy" not in lowered:
            code_match = _CODE_RE.search(last_user) or _CODE_RE.search(" ".join(user_turns[-3:]))
            if not code_match:
                return "I can cancel your appointment right away. What is your confirmation code, such as APT-1001?"
            code = code_match.group(1).upper()
            if tool_executor:
                res = tool_executor.execute("cancel_appointment", {"confirmation_code": code}, active_ctx)
                if res.get("ok"):
                    return f"Done. Your appointment {code} has been cancelled. Is there anything else I can help with?"
                return str(res.get("error") or f"I couldn't find an active appointment under {code}.")
            return f"Your appointment {code} has been marked for cancellation."

        # 4. Reschedule appointment
        in_resched = any(k in lowered for k in ("reschedule", "move my", "change my appointment")) or (
            "which day and time would you like to move it to" in prev_assistant
            or "which new day and time would you prefer" in prev_assistant
        )
        if in_resched:
            recent_window = " ".join(user_turns[-3:])
            code_match = _CODE_RE.search(last_user) or _CODE_RE.search(recent_window)
            day = self._extract_day(last_user) or self._extract_day(recent_window)
            slot = self._extract_slot(last_user, slots) or self._extract_slot(recent_window, slots)
            if not code_match:
                return "I'd be happy to reschedule that. What is your confirmation code, and which new day and time would you prefer?"
            if not day or not slot:
                return f"Got confirmation code {code_match.group(1).upper()}. Which day and time would you like to move it to? Our slots are {slot_summary}."
            if tool_executor:
                res = tool_executor.execute(
                    "reschedule_appointment",
                    {"confirmation_code": code_match.group(1).upper(), "new_day": day, "new_slot": slot},
                    active_ctx,
                )
                if res.get("ok"):
                    apt = res["appointment"]
                    return f"All set! Appointment {apt['confirmation_code']} is now rescheduled to {apt['day']} at {apt['slot']}."
                return str(res.get("error") or "That time slot wasn't available.")
            return f"Rescheduled {code_match.group(1).upper()} to {day} at {slot}."

        # 5. Service / menu inquiry + Knowledge Base / FAQ questions
        is_menu_inquiry = any(
            k in lowered
            for k in ("what services", "what classes", "what do you offer", "list services", "your menu", "options do you have")
        )
        faq_keywords = (
            "hour",
            "when are you open",
            "what time do you open",
            "what time do you close",
            "where are you",
            "location",
            "address",
            "park",
            "price",
            "pricing",
            "cost",
            "how much",
            "fee",
            "what services",
            "what classes",
            "offer",
            "policy",
            "refund",
            "bring",
            "mat",
            "towel",
            "first visit",
            "first time",
            "membership",
            "pack",
            "unlimited",
            "insurance",
            "emergency",
        )
        if any(k in lowered for k in faq_keywords) and not any(b in lowered for b in ("book ", "reserve ", "schedule ")):
            if tool_executor:
                res = tool_executor.execute("search_knowledge_base", {"query": last_user}, active_ctx)
                matches = res.get("matches", [])
                if matches:
                    return clean_spoken_text(matches[0]["content"])
            if is_menu_inquiry and services:
                spoken_items = [
                    f"{s['name']} (complimentary)" if float(s.get("price", 0)) == 0 else f"{s['name']} (${float(s['price']):g})"
                    for s in services[:5]
                ]
                return f"At {business_name}, we offer {', '.join(spoken_items)}. Would you like to check open times?"

        # 6. Callback / message flow (only continues when assistant specifically asked for name, phone, and brief message)
        explicit_callback = any(k in lowered for k in ("callback", "call me back", "leave a message", "take a message"))
        continuing_callback = (
            "please tell me your name, phone number, and brief message" in prev_assistant
            or "please share your name, phone number, and reason" in prev_assistant
        )
        if explicit_callback or continuing_callback:
            window = " | ".join(user_turns[-2:])
            name = self._extract_name(last_user) or self._extract_name(window)
            phone = self._extract_phone(last_user) or self._extract_phone(window) or (
                active_ctx.caller_number if explicit_callback and name else ""
            )
            if not name or not phone:
                return "I'd be glad to log a callback for our staff. Please tell me your name, phone number, and brief message."
            if tool_executor:
                res = tool_executor.execute(
                    "take_message_or_callback",
                    {
                        "caller_name": name,
                        "caller_phone": phone,
                        "reason": last_user,
                        "urgency": "high" if "urgent" in lowered else "normal",
                    },
                    active_ctx,
                )
                cb = res.get("callback", {})
                return f"Thank you, {name}. I've logged callback request number {cb.get('id', 1)} for {phone}, and our team will call you back shortly."
            return f"Thank you, {name}. I've recorded your callback message."

        # 7. Lookup existing appointment
        if any(k in lowered for k in ("lookup", "look up", "my appointment", "my booking", "find my", "check my booking")) or (
            _CODE_RE.search(last_user) and not any(k in lowered for k in ("book", "cancel", "reschedule"))
        ):
            code_m = _CODE_RE.search(last_user)
            phone = self._extract_phone(last_user)
            name = self._extract_name(last_user)
            if tool_executor:
                res = tool_executor.execute(
                    "lookup_appointments",
                    {
                        "confirmation_code": code_m.group(1).upper() if code_m else "",
                        "customer_phone": phone,
                        "customer_name": name,
                    },
                    active_ctx,
                )
                apts = res.get("appointments", [])
                if not apts:
                    return "I couldn't find any active appointments matching those details. Would you like to book a new session?"
                first = apts[0]
                return (
                    f"I found booking {first['confirmation_code']} for {first.get('customer_name', 'you')}: "
                    f"{first['service_name']} on {first['day']} at {first['slot']}."
                )

        # 8. Check availability explicitly
        if any(k in lowered for k in ("available", "availability", "open slot", "open time", "what times", "any openings", "free slots")):
            svc = self._extract_service(last_user, services)
            day = self._extract_day(last_user)
            if tool_executor:
                res = tool_executor.execute("check_availability", {"service": svc, "day": day}, active_ctx)
                if not res.get("ok"):
                    return str(res.get("error", "I couldn't check the schedule right now."))
                open_slots = res.get("slots", [])
                if not open_slots:
                    return "We don't have any open spots matching that filter. Would you like to check another day?"
                top = ", ".join(f"{s['service_name']} on {s['day']} at {s['slot']}" for s in open_slots[:3])
                return f"We have openings for {top}. Would you like me to book one of those for you?"
            return f"We have openings at {slot_summary} Monday through Saturday."

        # 9. Booking flow (single-turn or multi-turn slot filling)
        explicit_book = any(
            k in lowered
            for k in (
                "book",
                "schedule",
                "reserve",
                "sign me up",
                "make an appointment",
                "book a meeting",
                "set up a meeting",
                "need a meeting",
                "want an appointment",
                "want a slot",
                "book a slot",
            )
        )
        continuing_book = (
            "which service would you like to book" in prev_assistant
            or "works best for you?" in prev_assistant
            or "may i have your name and callback phone number" in prev_assistant
            or "may i have your name to lock that in" in prev_assistant
            or (
                "would you like me to book" in prev_assistant
                and (
                    any(y in lowered for y in ("yes", "yeah", "sure", "please", "ok", "okay", "book it", "lock it"))
                    or bool(self._extract_service(last_user, services))
                    or bool(self._extract_day(last_user))
                    or bool(self._extract_slot(last_user, slots))
                )
            )
        )
        if (explicit_book or continuing_book) and not any(k in lowered for k in ("no thanks", "not right now")):
            recent = " | ".join(user_turns[-5:])
            svc = self._extract_service(last_user, services) or self._extract_service(recent, services)
            generic_booking = any(
                g in lowered or g in recent.lower()
                for g in ("meeting", "appointment", "slot", "visit", "consult", "checkup")
            )
            if not svc and generic_booking and services:
                primary = next(
                    (
                        s["name"]
                        for s in services
                        if any(k in str(s["name"]).lower() for k in ("consult", "checkup", "discovery", "exam"))
                    ),
                    services[0]["name"],
                )
                svc = str(primary)
            day = self._extract_day(last_user) or self._extract_day(recent)
            slot = self._extract_slot(last_user, slots) or self._extract_slot(recent, slots)
            name = self._extract_name(last_user) or self._extract_name(recent)
            phone = (
                self._extract_phone(last_user)
                or self._extract_phone(recent)
                or (active_ctx.caller_number.strip() if active_ctx.caller_number else "")
            )

            if not svc:
                return f"Sure! Which service would you like to book: {service_summary}?"
            if not day or not slot:
                return f"Great, {svc}. Which day Monday through Saturday and which time — {slot_summary} — works best for you?"
            if not name and not phone:
                return f"I can book {svc} on {day} at {slot}. May I have your name and callback phone number?"
            if not name:
                return f"I can book {svc} on {day} at {slot}. May I have your name to lock that in?"
            if not phone:
                return f"I can book {svc} on {day} at {slot}. May I have your name and callback phone number?"

            if tool_executor:
                res = tool_executor.execute(
                    "book_appointment",
                    {
                        "customer_name": name,
                        "customer_phone": phone,
                        "service": svc,
                        "day": day,
                        "slot": slot,
                    },
                    active_ctx,
                )
                if res.get("ok"):
                    apt = res["appointment"]
                    return (
                        f"You're all booked, {apt['customer_name']}! "
                        f"I've reserved {apt['service_name']} on {apt['day']} at {apt['slot']}. "
                        f"Your confirmation code is {apt['confirmation_code']}."
                    )
                return str(res.get("error") or "Sorry, that slot wasn't available. Would you like another time?")
            return f"You're booked for {svc} on {day} at {slot}, {name}!"

        # 10. Polite acknowledgements / thanks
        if any(k in lowered for k in ("thank you", "thanks", "awesome", "appreciate it")):
            return "You're very welcome! Is there anything else I can help you with today?"

        # 11. Word-boundary greetings & capabilities inquiry
        if _GREETING_RE.search(lowered) or any(k in lowered for k in ("what can you do", "help me")):
            return (
                f"Hi there! I'm {agent_name} at {business_name}. You can ask about our hours and pricing, "
                f"check open times or book {service_summary}, cancel an appointment, or request a callback. What would you like to do?"
            )

        # 12. Broad knowledge base search before polite clarification
        if tool_executor:
            res = tool_executor.execute("search_knowledge_base", {"query": last_user}, active_ctx)
            matches = res.get("matches", [])
            if matches:
                return clean_spoken_text(matches[0]["content"])

        top_three = ", ".join(service_names[:3]) if service_names else "appointments"
        return (
            f"I'd love to help with that at {business_name}. "
            f"I can check open times or book {top_three}, answer hours and pricing questions, "
            "or arrange a staff callback. Which would you like?"
        )

    @staticmethod
    def _runtime_context(tool_executor: ToolExecutor | None) -> tuple[str, str, list[dict[str, Any]], list[str]]:
        if tool_executor is not None and hasattr(tool_executor, "_db"):
            db = tool_executor._db
            profile = db.get_profile() if hasattr(db, "get_profile") else {}
            services = db.list_local_services() if hasattr(db, "list_local_services") else []
            slots = db.get_schedule_slots() if hasattr(db, "get_schedule_slots") else []
            agent_name = str(profile.get("agent_name") or "Ava")
            business_name = str(profile.get("business_name") or "Harbor Wellness Studio")
            return agent_name, business_name, services, slots
        return (
            "Ava",
            "Harbor Wellness Studio",
            [
                {"code": "YOGA", "name": "Yoga Flow", "price": 25.0},
                {"code": "PILATES", "name": "Reformer Pilates", "price": 30.0},
                {"code": "HIIT", "name": "HIIT Conditioning", "price": 28.0},
                {"code": "CONSULT", "name": "Wellness Consultation", "price": 60.0},
            ],
            ["09:00", "11:00", "14:00", "16:30"],
        )

    @staticmethod
    def _extract_day(text: str) -> str:
        low = text.lower()
        if "today" in low:
            return datetime.now().strftime("%A")
        if "tomorrow" in low:
            return (datetime.now() + timedelta(days=1)).strftime("%A")
        for d in _DAYS:
            if re.search(rf"\b{d[:3].lower()}[a-z]*\b", low):
                return d
        return ""

    @staticmethod
    def _extract_service(text: str, services: list[dict[str, Any]] | None = None) -> str:
        low = text.lower()
        if services:
            # 1. Exact code or full name match
            for svc in services:
                code = str(svc.get("code", "")).strip()
                name = str(svc.get("name", "")).strip()
                if (code and re.search(rf"\b{re.escape(code.lower())}\b", low)) or (name and name.lower() in low):
                    return name
            # 2. Distinctive word match (>= 3 chars) inside service name
            stop = {"the", "and", "for", "with", "same", "day", "flow", "call", "session", "visit", "exam", "plan"}
            for svc in services:
                name = str(svc.get("name", "")).strip()
                tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", name) if len(t) >= 3 and t.lower() not in stop]
                if any(re.search(rf"\b{re.escape(tok)}", low) for tok in tokens):
                    return name
            # 3. Allow generic words like "consultation" / "consult" if present
            for svc in services:
                name = str(svc.get("name", "")).strip()
                if "consult" in low and "consult" in name.lower():
                    return name
        for token, canonical in _SERVICES:
            if token in low:
                return canonical
        return ""

    @staticmethod
    def _extract_slot(text: str, slots: list[str] | None = None) -> str:
        low = text.lower()
        active_slots = slots or []

        def _pick(candidate: str, hour_prefix: str = "") -> str:
            if not active_slots:
                return candidate
            if candidate in active_slots:
                return candidate
            if hour_prefix:
                for sl in active_slots:
                    if sl.startswith(hour_prefix):
                        return sl
            return candidate

        # Explicit HH:MM match (e.g., 10:30, 14:00, 9:00, 1:30 pm)
        tm = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", low)
        if tm:
            hr = int(tm.group(1))
            mins = tm.group(2)
            mer = tm.group(3)
            if mer == "pm" and hr < 12:
                hr += 12
            elif mer == "am" and hr == 12:
                hr = 0
            elif not mer and 1 <= hr <= 6:
                hr += 12
            cand = f"{hr:02d}:{mins}"
            return _pick(cand, f"{hr:02d}:")

        # Natural spoken times & words
        spoken_map = (
            (("eight thirty", "8:30", "830", "8 30"), "08:30", "08:"),
            (("ten thirty", "10:30", "1030", "10 30"), "10:30", "10:"),
            (("eleven thirty", "11:30", "1130", "11 30"), "11:30", "11:"),
            (("one thirty", "1:30", "130", "13:30"), "13:30", "13:"),
            (("three thirty", "3:30", "330", "15:30"), "15:30", "15:"),
            (("four thirty", "4:30", "430", "16:30"), "16:30", "16:"),
            (("9 am", "9am", "at 9", "nine"), "09:00", "09:"),
            (("10 am", "10am", "at 10", "ten"), "10:00", "10:"),
            (("11 am", "11am", "at 11", "eleven"), "11:00", "11:"),
            (("2 pm", "2pm", "at 2", "two"), "14:00", "14:"),
            (("3 pm", "3pm", "at 3", "three"), "15:00", "15:"),
            (("4 pm", "4pm", "at 4", "four"), "16:00", "16:"),
            (("8 am", "8am", "at 8", "eight"), "08:00", "08:"),
        )
        for phrases, cand, prefix in spoken_map:
            if any(re.search(rf"\b{re.escape(p)}\b", low) for p in phrases):
                return _pick(cand, prefix)

        if "morning" in low:
            return "Morning"
        if "midday" in low or "noon" in low:
            return "Midday"
        if "afternoon" in low:
            return _pick("14:00", "14:")
        if "evening" in low:
            return "Evening"
        return ""

    @staticmethod
    def _extract_phone(text: str) -> str:
        scrubbed = _CODE_RE.sub("", text)
        scrubbed = re.sub(r"\b\d{1,2}:\d{2}\b", "", scrubbed)
        m = _PHONE_RE.search(scrubbed)
        return m.group(1).strip() if m else ""

    @staticmethod
    def _extract_name(text: str) -> str:
        patterns = (
            r"(?:my name is|name is|this is|i am|i'm|for)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)",
            r"(?:my name is|name is|this is|i am|i'm)\s+([a-z]+(?:\s+[a-z]+)?)",
        )
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                candidate = m.group(1).strip().title()
                stop_words = {
                    "Booking", "Yoga", "Pilates", "Hiit", "Monday", "Tuesday", "Wednesday",
                    "Thursday", "Friday", "Saturday", "Sunday", "Looking", "Calling", "Ready", "Here",
                }
                if candidate.split()[0] not in stop_words:
                    return candidate
        if "," in text or _PHONE_RE.search(text):
            before_phone = _PHONE_RE.sub("", text).replace(",", " ").strip()
            words = [
                w
                for w in before_phone.split()
                if w.isalpha() and w.lower() not in {"and", "phone", "number", "is", "my", "name", "at", "on", "book"}
            ]
            if 1 <= len(words) <= 3:
                candidate = " ".join(words).title()
                if not RuleReceptionistLLM._extract_day(candidate) and not RuleReceptionistLLM._extract_service(candidate):
                    return candidate
        return ""


class OpenAICompatibleLLM:
    """
    OpenAI-compatible Chat Completions + Tool-Calling client.
    Works across OpenAI, Groq (free tier), Google Gemini (free tier), and local Ollama (free).
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        provider_label: str = "openai",
        max_tokens_per_call: int = 16000,
        fallback_client: "OpenAICompatibleLLM | None" = None,
    ) -> None:
        kwargs: dict[str, Any] = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        self._client = OpenAI(**kwargs)
        self._model = model
        self._provider_label = provider_label
        self._max_tokens_per_call = max_tokens_per_call
        self._fallback_client = fallback_client

    def reply(self, history: list[dict[str, str]]) -> str:
        return self.reply_with_tools(history, tool_executor=None, ctx=None)

    def _serialize_assistant_tool_message(self, choice_msg: Any, tool_calls: list[Any]) -> dict[str, Any]:
        if hasattr(choice_msg, "model_dump") and callable(choice_msg.model_dump):
            dumped = choice_msg.model_dump(exclude_none=True)
            if isinstance(dumped, dict) and dumped.get("tool_calls"):
                return dumped
        return {
            "role": "assistant",
            "content": choice_msg.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in tool_calls
            ],
        }

    def reply_with_tools(
        self,
        history: list[dict[str, Any]],
        tool_executor: ToolExecutor | None = None,
        ctx: CallSessionContext | None = None,
        _allow_fallback: bool = True,
    ) -> str:
        messages: list[dict[str, Any]] = [dict(m) for m in history]
        active_ctx = ctx or CallSessionContext(call_sid="local")
        turn_tool_start = len(active_ctx.tool_events)

        try:
            for _ in range(4):
                if active_ctx.llm_tokens_used >= self._max_tokens_per_call:
                    active_ctx.hangup_requested = True
                    executed_this_turn = active_ctx.tool_events[turn_tool_start:]
                    if executed_this_turn:
                        latest_res = executed_this_turn[-1].get("result", {})
                        hint = clean_spoken_text(str(latest_res.get("spoken_hint") or latest_res.get("error") or ""))
                        if hint:
                            return f"{hint} We've reached the session limit for this call, so have a great day!"
                    return "We've reached the session limit for this call. Please call back or let our team follow up."

                req_kwargs: dict[str, Any] = {
                    "model": self._model,
                    "messages": messages,
                    "max_tokens": 700,
                    "temperature": 0.35,
                }
                if tool_executor is not None:
                    req_kwargs["tools"] = TOOL_SCHEMAS
                    req_kwargs["tool_choice"] = "auto"

                response = self._client.chat.completions.create(**req_kwargs)
                usage = getattr(response, "usage", None)
                total_toks = getattr(usage, "total_tokens", None) if usage is not None else None
                choice_msg = response.choices[0].message
                if isinstance(total_toks, int) and total_toks > 0:
                    active_ctx.llm_tokens_used += total_toks
                else:
                    active_ctx.llm_tokens_used += max(40, len(choice_msg.content or "") // 3)
                tool_calls = getattr(choice_msg, "tool_calls", None)

                if tool_calls and tool_executor is not None:
                    messages.append(self._serialize_assistant_tool_message(choice_msg, tool_calls))
                    for tc in tool_calls:
                        try:
                            parsed_args = json.loads(tc.function.arguments or "{}")
                        except json.JSONDecodeError:
                            parsed_args = {}
                        tool_output = tool_executor.execute(tc.function.name, parsed_args, active_ctx)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": json.dumps(tool_output),
                            }
                        )
                    continue

                text = clean_spoken_text(choice_msg.content or "")
                return text or "Could you say that again?"

            return "I've completed that action for you. How else can I help?"
        except Exception as exc:
            logger.warning(
                "%s chat completion failed (%s: %s)",
                self._provider_label,
                type(exc).__name__,
                redact_text(str(exc)[:180]),
            )
            executed_this_turn = active_ctx.tool_events[turn_tool_start:]
            if executed_this_turn:
                if _allow_fallback and self._fallback_client is not None:
                    fallback_hist = list(history) + [
                        {
                            "role": "system",
                            "content": (
                                "Tools already completed for this caller turn with results: "
                                + json.dumps([e.get("result", {}) for e in executed_this_turn])[:800]
                                + ". Reply concisely in 1-2 spoken sentences without calling tools again."
                            ),
                        }
                    ]
                    return self._fallback_client.reply_with_tools(
                        fallback_hist,
                        tool_executor=None,
                        ctx=active_ctx,
                        _allow_fallback=False,
                    )
                latest_res = executed_this_turn[-1].get("result", {})
                hint = clean_spoken_text(str(latest_res.get("spoken_hint") or latest_res.get("error") or ""))
                if hint:
                    return hint

            if _allow_fallback and self._fallback_client is not None:
                return self._fallback_client.reply_with_tools(
                    history,
                    tool_executor=tool_executor,
                    ctx=active_ctx,
                    _allow_fallback=False,
                )
            return "Sorry, I'm having trouble connecting to the AI model right now. Please check your provider configuration."


class OpenAILLM(OpenAICompatibleLLM):
    """OpenAI Chat Completions client tuned for concise spoken phone replies."""

    def __init__(self, api_key: str, model: str = "gpt-4o-mini", max_tokens_per_call: int = 4000) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=None,
            provider_label="openai",
            max_tokens_per_call=max_tokens_per_call,
        )


def _make_groq(settings: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        base_url="https://api.groq.com/openai/v1",
        provider_label="groq",
        max_tokens_per_call=settings.max_llm_tokens_per_call,
    )


def _make_gemini(settings: Settings) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        provider_label="gemini",
        max_tokens_per_call=settings.max_llm_tokens_per_call,
    )


def build_llm(settings: Settings) -> LLMClient:
    """Instantiate the configured free or paid LLM backend."""
    provider = settings.llm_provider.strip().lower()
    if provider == "auto":
        if settings.groq_api_key:
            provider = "groq"
        elif settings.gemini_api_key:
            provider = "gemini"
        elif settings.openai_api_key:
            provider = "openai"
        else:
            provider = "rule"
    cap = settings.max_llm_tokens_per_call
    if provider == "echo":
        return EchoLLM()
    if provider == "rule":
        return RuleReceptionistLLM()
    if provider == "ollama":
        safe_ollama = validate_safe_service_url(settings.ollama_base_url, allow_localhost=True)
        return OpenAICompatibleLLM(
            api_key="ollama",
            model=settings.ollama_model,
            base_url=safe_ollama,
            provider_label="ollama",
            max_tokens_per_call=cap,
        )
    if provider == "groq":
        if not settings.groq_api_key:
            raise ValueError("GROQ_API_KEY must be set when LLM_PROVIDER='groq'.")
        client = _make_groq(settings)
        if settings.gemini_api_key:
            client._fallback_client = _make_gemini(settings)
        return client
    if provider == "gemini":
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY must be set when LLM_PROVIDER='gemini'.")
        client = _make_gemini(settings)
        if settings.groq_api_key:
            client._fallback_client = _make_groq(settings)
        return client
    if provider == "openai":
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY must be set when LLM_PROVIDER='openai'.")
        return OpenAILLM(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            max_tokens_per_call=cap,
        )
    raise ValueError(f"Unknown LLM_PROVIDER: {settings.llm_provider!r}")
