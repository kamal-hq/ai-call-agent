"""REST Control Plane API (/api/v1/*) for the Web Call Console and external integrations."""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .llm import build_llm
from .outbound import OutboundRateLimitError, place_call
from .security import is_admin_authenticated, require_admin_auth, validate_safe_service_url
from .tts import TTSUnavailableError, synthesize_speech_mp3

api_router = APIRouter(prefix="/api/v1", tags=["control-plane"])

_ALLOWED_LLM_PROVIDERS = {"rule", "echo", "ollama", "groq", "gemini", "openai"}
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")
_SLOT_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _auth_guard(request: Request) -> None:
    require_admin_auth(request)


class ProfileUpdatePayload(BaseModel):
    agent_name: str | None = None
    business_name: str | None = None
    business_hours: str | None = None
    greeting: str | None = None
    system_prompt: str | None = None
    voice: str | None = None
    language: str | None = None
    voice_mode: str | None = None
    transfer_number: str | None = None
    booking_mode: str | None = None
    booking_engine_url: str | None = None
    schedule_slots: str | None = None


class TTSPayload(BaseModel):
    text: str
    voice: str | None = None
    language: str | None = None


class ServiceUpsertPayload(BaseModel):
    code: str = ""
    name: str
    price: float
    duration_min: int = 45
    capacity: int = 4


class KnowledgeCreatePayload(BaseModel):
    title: str
    content: str
    category: str = "general"
    keywords: str = ""


class KnowledgeUpdatePayload(BaseModel):
    title: str | None = None
    content: str | None = None
    category: str | None = None
    keywords: str | None = None


class AppointmentCreatePayload(BaseModel):
    customer_name: str
    customer_phone: str
    service: str
    day: str
    slot: str
    customer_email: str = ""
    notes: str = ""


class AppointmentReschedulePayload(BaseModel):
    new_day: str
    new_slot: str


class CallbackUpdatePayload(BaseModel):
    status: str = Field(..., description="PENDING, IN_PROGRESS, or RESOLVED")


class OutboundCallPayload(BaseModel):
    to_number: str
    simulate: bool = False


class ChatTurnPayload(BaseModel):
    message: str
    call_sid: str = ""
    caller_number: str = ""


class ProviderActivatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str | None = None


@api_router.get("/health")
async def api_health(request: Request) -> dict[str, Any]:
    """Minimal liveness probe; returns full operational metadata only when authorized or in local dev."""
    s = request.app.state.settings
    if s.is_production() or (s.admin_api_key.strip() and not is_admin_authenticated(request, s)):
        return {"status": "ok"}

    db = request.app.state.db
    store = request.app.state.store
    profile = db.get_profile()
    return {
        "status": "ok",
        "llm_provider": s.llm_provider,
        "realtime_provider": s.realtime_provider,
        "voice_mode": profile.get("voice_mode", s.voice_mode),
        "booking_mode": profile.get("booking_mode", s.booking_mode),
        "active_sessions": store.active_count(),
        "twilio_configured": bool(
            s.twilio_account_sid and s.twilio_auth_token and s.twilio_phone_number
        ),
    }


@api_router.get("/stats", dependencies=[Depends(_auth_guard)])
async def api_stats(request: Request) -> dict[str, Any]:
    return request.app.state.db.get_stats()


@api_router.get("/providers", dependencies=[Depends(_auth_guard)])
async def api_providers(request: Request) -> dict[str, Any]:
    """List free and paid LLM/Realtime/Telephony backends and configuration status (no secret values)."""
    s = request.app.state.settings
    return {
        "active_llm_provider": s.llm_provider,
        "active_realtime_provider": s.realtime_provider,
        "llm_providers": [
            {
                "id": "rule",
                "tier": "free_offline",
                "name": "Built-in Receptionist Brain",
                "model": "rule-slot-filler-v1",
                "configured": True,
                "description": "Zero-cost offline intent & slot-filling receptionist with full tool execution.",
            },
            {
                "id": "ollama",
                "tier": "free_local",
                "name": "Ollama (Local Open-Source LLM)",
                "model": s.ollama_model,
                "configured": bool(s.ollama_base_url),
                "description": "Runs locally via OLLAMA_BASE_URL from server environment.",
            },
            {
                "id": "groq",
                "tier": "free_cloud",
                "name": "Groq LPU Cloud",
                "model": s.groq_model,
                "configured": bool(s.groq_api_key),
                "description": "Free tier ultra-low-latency (~250ms) cloud inference with tool calling.",
            },
            {
                "id": "gemini",
                "tier": "free_cloud",
                "name": "Google Gemini",
                "model": s.gemini_model,
                "configured": bool(s.gemini_api_key),
                "description": "Free tier Google AI Studio Gemini Flash with OpenAI-compatible tool calling.",
            },
            {
                "id": "openai",
                "tier": "paid_production",
                "name": "OpenAI Chat Completions",
                "model": s.openai_model,
                "configured": bool(s.openai_api_key),
                "description": "Industry-grade GPT-4o-mini / GPT-4o voice receptionist.",
            },
            {
                "id": "echo",
                "tier": "free_offline",
                "name": "Echo Test Mode",
                "model": "deterministic-echo",
                "configured": True,
                "description": "Repeats caller input for webhook smoke testing.",
            },
        ],
        "realtime_providers": [
            {
                "id": "mock",
                "tier": "free_offline",
                "name": "Mock Media Stream Bridge",
                "configured": True,
            },
            {
                "id": "openai_realtime",
                "tier": "paid_production",
                "name": "OpenAI Realtime Speech-to-Speech",
                "model": s.openai_realtime_model,
                "voice": s.openai_realtime_voice,
                "configured": bool(s.openai_api_key),
            },
        ],
        "telephony": {
            "twilio_configured": bool(s.twilio_account_sid and s.twilio_auth_token and s.twilio_phone_number),
            "public_base_url_set": bool(s.public_base_url),
            "validate_twilio_signature": s.validate_twilio_signature,
            "sms_confirmations": s.enable_sms_confirmations,
        },
    }


@api_router.post("/providers/activate", dependencies=[Depends(_auth_guard)])
async def api_activate_provider(payload: ProviderActivatePayload, request: Request) -> dict[str, Any]:
    """Hot-swap active LLM provider using server env keys only; never writes .env or accepts API keys/URLs."""
    current = request.app.state.settings
    provider = payload.provider.strip().lower()
    if provider not in _ALLOWED_LLM_PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unknown LLM provider: {provider!r}.")

    updates: dict[str, Any] = {"llm_provider": provider}
    clean_model = (payload.model or "").strip()
    if clean_model:
        if "://" in clean_model or not _MODEL_NAME_RE.fullmatch(clean_model):
            raise HTTPException(status_code=400, detail="Invalid model identifier format.")
        if provider == "groq":
            updates["groq_model"] = clean_model
        elif provider == "gemini":
            updates["gemini_model"] = clean_model
        elif provider == "openai":
            updates["openai_model"] = clean_model
        elif provider == "ollama":
            updates["ollama_model"] = clean_model

    if provider == "ollama":
        try:
            validate_safe_service_url(current.ollama_base_url, allow_localhost=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    next_settings = replace(current, **updates)
    try:
        next_llm = build_llm(next_settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    request.app.state.settings = next_settings
    request.app.state.llm = next_llm
    request.app.state.agent.llm = next_llm
    request.app.state.db.update_profile({"active_llm_provider": provider})

    return await api_providers(request)


@api_router.get("/profile", dependencies=[Depends(_auth_guard)])
async def api_get_profile(request: Request) -> dict[str, Any]:
    return request.app.state.db.get_profile()


@api_router.put("/profile", dependencies=[Depends(_auth_guard)])
async def api_update_profile(payload: ProfileUpdatePayload, request: Request) -> dict[str, Any]:
    patch = payload.model_dump(exclude_none=True)
    if "voice_mode" in patch and patch["voice_mode"] not in {"gather", "stream"}:
        raise HTTPException(status_code=400, detail="voice_mode must be 'gather' or 'stream'.")
    if "booking_mode" in patch and patch["booking_mode"] not in {"local", "booking_engine"}:
        raise HTTPException(status_code=400, detail="booking_mode must be 'local' or 'booking_engine'.")
    if "booking_engine_url" in patch and patch["booking_engine_url"].strip():
        try:
            patch["booking_engine_url"] = validate_safe_service_url(
                patch["booking_engine_url"], allow_localhost=True
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "schedule_slots" in patch:
        raw_slots = [s.strip() for s in str(patch["schedule_slots"]).split(",") if s.strip()]
        if not (1 <= len(raw_slots) <= 12) or any(not _SLOT_RE.fullmatch(s) for s in raw_slots):
            raise HTTPException(
                status_code=400,
                detail="schedule_slots must be 1 to 12 comma-separated HH:MM 24-hour times.",
            )
        patch["schedule_slots"] = ",".join(dict.fromkeys(raw_slots))
    return request.app.state.db.update_profile(patch)


@api_router.post("/tts", dependencies=[Depends(_auth_guard)])
async def api_tts(payload: TTSPayload, request: Request) -> Response:
    """Synthesize spoken MP3 audio using free neural edge-tts voices."""
    profile = request.app.state.db.get_profile()
    settings = request.app.state.settings
    voice = (payload.voice or profile.get("voice") or settings.voice).strip()
    language = (payload.language or profile.get("language") or settings.language).strip()
    try:
        audio_bytes = await synthesize_speech_mp3(payload.text, voice=voice, language=language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TTSUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@api_router.get("/services", dependencies=[Depends(_auth_guard)])
async def api_list_services(request: Request) -> dict[str, Any]:
    db = request.app.state.db
    return {
        "services": db.list_local_services(),
        "slots": db.get_schedule_slots(),
    }


@api_router.post("/services", status_code=201, dependencies=[Depends(_auth_guard)])
async def api_upsert_service(payload: ServiceUpsertPayload, request: Request) -> dict[str, Any]:
    try:
        service = request.app.state.db.upsert_local_service(
            code=payload.code,
            name=payload.name,
            price=payload.price,
            duration_min=payload.duration_min,
            capacity=payload.capacity,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "service": service}


@api_router.delete("/services/{service_code}", dependencies=[Depends(_auth_guard)])
async def api_delete_service(service_code: str, request: Request) -> dict[str, bool]:
    try:
        deleted = request.app.state.db.delete_local_service(service_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Service not found.")
    return {"deleted": True}


@api_router.post("/templates/{template_id}", dependencies=[Depends(_auth_guard)])
async def api_apply_template(template_id: str, request: Request) -> dict[str, Any]:
    try:
        result = request.app.state.db.apply_business_template(template_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result}


@api_router.get("/knowledge", dependencies=[Depends(_auth_guard)])
async def api_list_knowledge(request: Request, q: str = "") -> list[dict[str, Any]]:
    db = request.app.state.db
    if q.strip():
        return db.search_knowledge(q.strip(), limit=10)
    return db.list_knowledge()


@api_router.post("/knowledge", status_code=201, dependencies=[Depends(_auth_guard)])
async def api_create_knowledge(payload: KnowledgeCreatePayload, request: Request) -> dict[str, Any]:
    if not payload.title.strip() or not payload.content.strip():
        raise HTTPException(status_code=400, detail="title and content are required.")
    return request.app.state.db.create_knowledge(
        title=payload.title,
        content=payload.content,
        category=payload.category,
        keywords=payload.keywords,
    )


@api_router.put("/knowledge/{item_id}", dependencies=[Depends(_auth_guard)])
async def api_update_knowledge(
    item_id: int,
    payload: KnowledgeUpdatePayload,
    request: Request,
) -> dict[str, Any]:
    updated = request.app.state.db.update_knowledge(item_id, payload.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Knowledge item not found.")
    return updated


@api_router.delete("/knowledge/{item_id}", dependencies=[Depends(_auth_guard)])
async def api_delete_knowledge(item_id: int, request: Request) -> dict[str, bool]:
    deleted = request.app.state.db.delete_knowledge(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Knowledge item not found.")
    return {"deleted": True}


@api_router.get("/calls", dependencies=[Depends(_auth_guard)])
async def api_list_calls(request: Request, limit: int = 50) -> list[dict[str, Any]]:
    return request.app.state.db.list_calls(limit=max(1, min(limit, 200)))


@api_router.get("/calls/{call_sid}", dependencies=[Depends(_auth_guard)])
async def api_get_call(call_sid: str, request: Request) -> dict[str, Any]:
    call = request.app.state.db.get_call(call_sid)
    if not call:
        raise HTTPException(status_code=404, detail="Call not found.")
    return call


@api_router.delete("/calls/{call_sid}", dependencies=[Depends(_auth_guard)])
async def api_delete_call(call_sid: str, request: Request) -> dict[str, bool]:
    deleted = request.app.state.db.delete_call(call_sid)
    if not deleted:
        raise HTTPException(status_code=404, detail="Call not found.")
    return {"deleted": True}


@api_router.post("/calls/outbound")
async def api_outbound_call(payload: OutboundCallPayload, request: Request) -> dict[str, Any]:
    require_admin_auth(request, force_require=not payload.simulate)
    settings = request.app.state.settings
    db = request.app.state.db
    try:
        sid = place_call(settings, payload.to_number, db=db, simulate=payload.simulate)
        return {"ok": True, "call_sid": sid, "simulated": payload.simulate}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OutboundRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/appointments", dependencies=[Depends(_auth_guard)])
async def api_list_appointments(request: Request, status: str = "") -> dict[str, Any]:
    booking = request.app.state.booking
    db = request.app.state.db
    profile = db.get_profile()
    return {
        "booking_mode": profile.get("booking_mode", "local"),
        "services": db.list_local_services(),
        "slots": db.get_schedule_slots(),
        "appointments": booking.list_appointments(status=status),
    }


@api_router.get("/appointments/availability", dependencies=[Depends(_auth_guard)])
async def api_check_availability(request: Request, service: str = "", day: str = "") -> dict[str, Any]:
    return request.app.state.booking.check_availability(service=service, day=day)


@api_router.post("/appointments", status_code=201, dependencies=[Depends(_auth_guard)])
async def api_create_appointment(payload: AppointmentCreatePayload, request: Request) -> dict[str, Any]:
    res = request.app.state.booking.book_appointment(
        customer_name=payload.customer_name,
        customer_phone=payload.customer_phone,
        service=payload.service,
        day=payload.day,
        slot=payload.slot,
        customer_email=payload.customer_email,
        notes=payload.notes,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Booking failed."))
    return res


@api_router.patch("/appointments/{confirmation_code}/reschedule", dependencies=[Depends(_auth_guard)])
async def api_reschedule_appointment(
    confirmation_code: str,
    payload: AppointmentReschedulePayload,
    request: Request,
) -> dict[str, Any]:
    res = request.app.state.booking.reschedule_appointment(
        confirmation_code=confirmation_code,
        new_day=payload.new_day,
        new_slot=payload.new_slot,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Reschedule failed."))
    return res


@api_router.post("/appointments/{confirmation_code}/cancel", dependencies=[Depends(_auth_guard)])
async def api_cancel_appointment(confirmation_code: str, request: Request) -> dict[str, Any]:
    res = request.app.state.booking.cancel_appointment(confirmation_code=confirmation_code)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Cancel failed."))
    return res


@api_router.get("/callbacks", dependencies=[Depends(_auth_guard)])
async def api_list_callbacks(request: Request, status: str = "") -> list[dict[str, Any]]:
    return request.app.state.db.list_callbacks(status=status)


@api_router.patch("/callbacks/{callback_id}", dependencies=[Depends(_auth_guard)])
async def api_update_callback(
    callback_id: int,
    payload: CallbackUpdatePayload,
    request: Request,
) -> dict[str, Any]:
    updated = request.app.state.db.update_callback_status(callback_id, payload.status)
    if not updated:
        raise HTTPException(status_code=404, detail="Callback request not found.")
    return updated


@api_router.post("/chat", dependencies=[Depends(_auth_guard)])
async def api_chat_turn(payload: ChatTurnPayload, request: Request) -> dict[str, Any]:
    """Direct HTTP turn endpoint for quick conversational testing or chat widgets."""
    if not payload.message.strip():
        raise HTTPException(status_code=400, detail="message is required.")
    agent = request.app.state.agent
    sid = payload.call_sid.strip() or f"CHAT-{uuid.uuid4().hex[:8].upper()}"
    turn = agent.handle_turn(
        call_sid=sid,
        user_text=payload.message,
        channel="web_chat",
        caller_number=payload.caller_number,
    )
    return {
        "call_sid": sid,
        "reply": turn.reply_text,
        "tool_events": turn.tool_events or [],
        "should_hangup": turn.should_hangup,
        "transfer_requested": turn.transfer_requested,
        "transfer_target": turn.transfer_target,
    }


@api_router.post("/privacy/purge-expired", dependencies=[Depends(_auth_guard)])
async def api_purge_expired(request: Request, days: int | None = None) -> dict[str, Any]:
    """Delete call transcripts and callback requests older than RETENTION_DAYS (or specified days)."""
    settings = request.app.state.settings
    retention = days if days is not None else settings.retention_days
    counts = request.app.state.db.purge_expired_data(retention)
    return {"ok": True, "retention_days": max(1, int(retention)), **counts}


@api_router.delete("/privacy/caller-data", dependencies=[Depends(_auth_guard)])
async def api_delete_caller_data(
    request: Request,
    phone: str = "",
    call_sid: str = "",
) -> dict[str, Any]:
    """Erase stored calls, transcripts, callbacks, and appointments for a caller phone or CallSid."""
    try:
        counts = request.app.state.db.delete_caller_data(phone=phone, call_sid=call_sid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **counts}
