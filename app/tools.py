"""Receptionist function-calling tool schemas and tool execution engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Any

from .booking_adapter import BookingAdapter
from .config import Settings
from .database import AgentDatabase
from .redaction import mask_phone

logger = logging.getLogger(__name__)

_POLICY_DISALLOWED_MSG = "Tool is not permitted by policy."
_TOOL_CAP_MSG = "Per-call tool limit reached."


@dataclass
class CallSessionContext:
    """Mutable per-turn / per-call action directives populated during tool execution."""

    call_sid: str
    channel: str = "twilio_gather"
    caller_number: str = ""
    transfer_requested: bool = False
    transfer_target: str = ""
    transfer_reason: str = ""
    hangup_requested: bool = False
    sms_sent: int = 0
    llm_tokens_used: int = 0
    tool_events: list[dict[str, Any]] = field(default_factory=list)


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": "Search business FAQs, hours, location, parking, services, pricing, memberships, and cancellation policies.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Keywords or question about the business, e.g. 'hours parking' or 'pricing yoga'.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Check open appointment days and time slots for a service.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {
                        "type": "string",
                        "description": "Optional service name or code (e.g. 'Yoga', 'Pilates', 'HIIT', 'Consultation').",
                    },
                    "day": {
                        "type": "string",
                        "description": "Optional day of week (Monday through Saturday).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "Book an appointment once you know the caller's name, phone number, service, day, and time slot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_name": {"type": "string", "description": "Caller's full or first name."},
                    "customer_phone": {"type": "string", "description": "Caller's callback phone number. Omit if already provided via Caller ID."},
                    "service": {"type": "string", "description": "Service name or code (optional; defaults to primary consultation/checkup service for generic meeting requests)."},
                    "day": {"type": "string", "description": "Day of week (e.g. 'Monday', 'Tuesday', 'tomorrow')."},
                    "slot": {"type": "string", "description": "Time slot (e.g. '09:00', '10:00', '14:00', or '10:00 AM')."},
                    "notes": {"type": "string", "description": "Optional special request or note."},
                },
                "required": ["customer_name", "day", "slot"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_appointments",
            "description": "Look up existing active appointments by confirmation code, customer name, or phone number.",
            "parameters": {
                "type": "object",
                "properties": {
                    "confirmation_code": {"type": "string", "description": "Confirmation ID such as APT-1001 or R016."},
                    "customer_name": {"type": "string", "description": "Customer name."},
                    "customer_phone": {"type": "string", "description": "Customer phone number."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reschedule_appointment",
            "description": "Move an existing appointment to a new day and time slot using its confirmation code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "confirmation_code": {"type": "string", "description": "Existing confirmation code (e.g. APT-1001)."},
                    "new_day": {"type": "string", "description": "New day of week (Monday through Saturday)."},
                    "new_slot": {"type": "string", "description": "New time slot (e.g. '11:00' or '14:00')."},
                },
                "required": ["confirmation_code", "new_day", "new_slot"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel an existing appointment by its confirmation code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "confirmation_code": {"type": "string", "description": "Confirmation code to cancel (e.g. APT-1001)."}
                },
                "required": ["confirmation_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "take_message_or_callback",
            "description": "Record a structured message or callback request for staff when a caller wants someone to call them back.",
            "parameters": {
                "type": "object",
                "properties": {
                    "caller_name": {"type": "string", "description": "Caller's name."},
                    "caller_phone": {"type": "string", "description": "Caller's phone number."},
                    "reason": {"type": "string", "description": "Message details or reason for the callback."},
                    "urgency": {
                        "type": "string",
                        "enum": ["low", "normal", "high", "urgent"],
                        "description": "Urgency level.",
                    },
                },
                "required": ["caller_name", "caller_phone", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_human_transfer",
            "description": "Transfer the live phone call immediately to a human staff member when requested or for urgent matters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Brief reason for transferring the caller."}
                },
                "required": ["reason"],
            },
        },
    },
]


class ToolExecutor:
    """Executes receptionist tools, records audit logs in SQLite, and triggers optional SMS/transfer actions."""

    def __init__(self, db: AgentDatabase, booking: BookingAdapter, settings: Settings) -> None:
        self._db = db
        self._booking = booking
        self._settings = settings

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None,
        ctx: CallSessionContext,
    ) -> dict[str, Any]:
        args = arguments or {}
        if tool_name not in self._settings.allowed_tools:
            result: dict[str, Any] = {"ok": False, "error": _POLICY_DISALLOWED_MSG}
        elif len(ctx.tool_events) >= self._settings.max_tool_calls_per_call:
            result = {"ok": False, "error": _TOOL_CAP_MSG}
        else:
            result = self._dispatch(tool_name, args, ctx)

        event = {
            "tool_name": tool_name,
            "arguments": args,
            "result": result,
        }
        ctx.tool_events.append(event)

        summary_text = str(result.get("spoken_hint") or result.get("error") or tool_name)
        self._db.append_call_message(
            call_sid=ctx.call_sid,
            role="tool",
            content=summary_text,
            tool_name=tool_name,
            tool_args=args,
            channel=ctx.channel,
        )
        return result

    def _dispatch(self, tool_name: str, args: dict[str, Any], ctx: CallSessionContext) -> dict[str, Any]:
        if tool_name == "search_knowledge_base":
            query = str(args.get("query", ""))
            matches = self._db.search_knowledge(query, limit=3)
            self._db.update_call_outcome(ctx.call_sid, outcome="faq_answered")
            if not matches:
                return {
                    "ok": True,
                    "matches": [],
                    "spoken_hint": "No specific FAQ matched. Offer to take a callback message or transfer to staff.",
                }
            combined = " ".join(m["content"] for m in matches[:2])
            return {
                "ok": True,
                "matches": [{"title": m["title"], "content": m["content"]} for m in matches],
                "spoken_hint": combined,
            }

        if tool_name == "check_availability":
            service = str(args.get("service", ""))
            day = str(args.get("day", ""))
            res = self._booking.check_availability(service=service, day=day)
            if not res.get("ok"):
                return res
            slots = res.get("slots", [])
            if not slots:
                res["spoken_hint"] = "There are no open slots matching that request."
            else:
                res["slots"] = slots[:8]
                preview = ", ".join(f"{s['service_name']} on {s['day']} at {s['slot']}" for s in slots[:3])
                res["spoken_hint"] = f"Open options include {preview}."
            return res

        if tool_name == "book_appointment":
            phone = str(args.get("customer_phone") or ctx.caller_number or "+15550100").strip()
            service = str(args.get("service") or "").strip()
            res = self._booking.book_appointment(
                customer_name=str(args.get("customer_name", "Guest")),
                customer_phone=phone,
                service=service,
                day=str(args.get("day", "")),
                slot=str(args.get("slot", "")),
                notes=str(args.get("notes", "")),
            )
            if res.get("ok"):
                apt = res["appointment"]
                code = apt["confirmation_code"]
                self._db.update_call_outcome(
                    ctx.call_sid,
                    outcome="booked_appointment",
                    summary=f"Booked {apt['service_name']} for {apt['customer_name']} on {apt['day']} at {apt['slot']} ({code}).",
                )
                self._maybe_send_sms(
                    ctx,
                    phone,
                    f"Confirmed: {apt['service_name']} on {apt['day']} at {apt['slot']}. Code: {code}.",
                )
                res["spoken_hint"] = (
                    f"Booked {apt['service_name']} for {apt['customer_name']} on {apt['day']} at {apt['slot']}. "
                    f"Confirmation code is {code}."
                )
            return res

        if tool_name == "lookup_appointments":
            c_phone = str(args.get("customer_phone") or "").strip()
            c_name = str(args.get("customer_name") or "").strip()
            c_code = str(args.get("confirmation_code") or "").strip()
            if not (c_phone or c_name or c_code):
                return {
                    "ok": False,
                    "appointments": [],
                    "error": "A confirmation code, customer name, or phone number is required.",
                    "spoken_hint": "Please share your confirmation code, name, or phone number so I can check your appointment.",
                }
            res = self._booking.lookup_appointments(
                customer_phone=c_phone,
                customer_name=c_name,
                confirmation_code=c_code,
            )
            apts = res.get("appointments", [])
            if not apts:
                res["spoken_hint"] = "No active appointments matched those details."
            else:
                desc = "; ".join(
                    f"{a['confirmation_code']}: {a['service_name']} on {a['day']} at {a['slot']} for {a.get('customer_name', 'guest')}"
                    for a in apts[:3]
                )
                res["spoken_hint"] = f"Found {len(apts)} active appointment(s): {desc}."
            return res

        if tool_name == "reschedule_appointment":
            code = str(args.get("confirmation_code", ""))
            new_day = str(args.get("new_day", ""))
            new_slot = str(args.get("new_slot", ""))
            res = self._booking.reschedule_appointment(code, new_day, new_slot)
            if res.get("ok"):
                apt = res["appointment"]
                self._db.update_call_outcome(
                    ctx.call_sid,
                    outcome="rescheduled_appointment",
                    summary=f"Rescheduled {apt['confirmation_code']} to {apt['day']} at {apt['slot']}.",
                )
                res["spoken_hint"] = (
                    f"Appointment {apt['confirmation_code']} has been moved to {apt['day']} at {apt['slot']}."
                )
            return res

        if tool_name == "cancel_appointment":
            code = str(args.get("confirmation_code", ""))
            res = self._booking.cancel_appointment(code)
            if res.get("ok"):
                self._db.update_call_outcome(
                    ctx.call_sid,
                    outcome="cancelled_appointment",
                    summary=f"Cancelled appointment {code}.",
                )
                res["spoken_hint"] = f"Appointment {code} has been cancelled."
            return res

        if tool_name == "take_message_or_callback":
            phone = str(args.get("caller_phone") or ctx.caller_number or "unknown").strip()
            cb = self._db.create_callback(
                call_sid=ctx.call_sid,
                caller_name=str(args.get("caller_name", "Caller")),
                caller_phone=phone,
                reason=str(args.get("reason", "Callback requested")),
                urgency=str(args.get("urgency", "normal")),
            )
            self._db.update_call_outcome(
                ctx.call_sid,
                outcome="callback_requested",
                summary=f"Callback ticket #{cb['id']} created for {cb['caller_name']} ({cb['caller_phone']}).",
            )
            return {
                "ok": True,
                "callback": cb,
                "spoken_hint": f"Logged callback ticket #{cb['id']} for {cb['caller_name']} at {cb['caller_phone']}.",
            }

        if tool_name == "request_human_transfer":
            profile = self._db.get_profile()
            target = (profile.get("transfer_number") or self._settings.transfer_number or "").strip()
            reason = str(args.get("reason", "Caller asked for staff")).strip()
            ctx.transfer_requested = True
            ctx.transfer_target = target
            ctx.transfer_reason = reason
            self._db.update_call_outcome(
                ctx.call_sid,
                outcome="transferred_to_human",
                summary=f"Requested live transfer ({reason}).",
            )
            if target:
                return {
                    "ok": True,
                    "transfer_available": True,
                    "transfer_target": target,
                    "spoken_hint": "Tell the caller you are connecting them to the front desk right now.",
                }
            return {
                "ok": True,
                "transfer_available": False,
                "spoken_hint": "No live transfer phone number is configured right now; offer to log an urgent callback instead.",
            }

        return {"ok": False, "error": f"Unknown tool '{tool_name}'."}

    def _maybe_send_sms(self, ctx: CallSessionContext, to_phone: str, body: str) -> None:
        if not self._settings.enable_sms_confirmations:
            return
        if ctx.sms_sent >= 1:
            return
        clean_to = to_phone.strip()
        if not (
            self._settings.twilio_account_sid
            and self._settings.twilio_auth_token
            and self._settings.twilio_phone_number
            and clean_to.startswith("+")
        ):
            return
        caller = (ctx.caller_number or "").strip()
        allowlisted = clean_to in self._settings.outbound_allowlist
        matches_caller = bool(caller) and clean_to == caller and ctx.channel.startswith("twilio_")
        if not (allowlisted or matches_caller):
            logger.warning("Blocked SMS confirmation to unverified destination %s", mask_phone(clean_to))
            return
        try:
            from twilio.rest import Client

            client = Client(self._settings.twilio_account_sid, self._settings.twilio_auth_token)
            client.messages.create(
                to=clean_to,
                from_=self._settings.twilio_phone_number,
                body=body,
            )
            ctx.sms_sent += 1
        except Exception as exc:
            logger.warning("Optional Twilio SMS confirmation failed (%s)", type(exc).__name__)
