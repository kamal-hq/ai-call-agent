"""Twilio voice webhooks, Media Streams WebSocket, Browser Call WebSocket, and health endpoint."""

from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from twilio.twiml.voice_response import Connect, Gather, Stream, VoiceResponse

from .realtime import handle_twilio_media_stream
from .security import (
    AdminAuthRateLimiter,
    extract_admin_token,
    get_client_ip,
    verify_admin_token,
    verify_twilio_signature,
    verify_twilio_websocket_signature,
)

voice_router = APIRouter()


def _twiml(response: VoiceResponse) -> Response:
    return Response(content=str(response), media_type="text/xml")


def _gather_prompt(prompt_text: str, voice: str, language: str) -> VoiceResponse:
    response = VoiceResponse()
    gather = Gather(
        input="speech dtmf",
        action="/voice/respond",
        method="POST",
        speech_timeout="auto",
        barge_in=True,
        language=language,
    )
    gather.say(prompt_text, voice=voice)
    response.append(gather)
    response.say("I didn't hear anything. Goodbye.", voice=voice)
    response.hangup()
    return response


def _resolve_ws_stream_url(request: Request, public_base_url: str, *, require_https: bool = False) -> str:
    if public_base_url:
        base = public_base_url.rstrip("/")
    else:
        host = request.headers.get("host", "localhost:5000")
        scheme = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
        base = f"{scheme}://{host}"

    if require_https:
        if base.startswith("http://"):
            ws_base = "wss://" + base[len("http://") :]
        elif base.startswith("https://"):
            ws_base = "wss://" + base[len("https://") :]
        else:
            ws_base = f"wss://{base}"
    elif base.startswith("https://"):
        ws_base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        ws_base = "ws://" + base[len("http://") :]
    else:
        ws_base = f"wss://{base}"
    return f"{ws_base}/ws/twilio-media"


@voice_router.post("/voice/incoming")
@voice_router.post("/voice")
async def voice_incoming(request: Request) -> Response:
    """Greet caller via TwiML <Gather> or upgrade to <Connect><Stream> realtime WebSocket."""
    settings = request.app.state.settings
    agent = request.app.state.agent

    raw_form = await request.form()
    form_map = {k: str(v) for k, v in raw_form.items()}
    verify_twilio_signature(request, form_map, settings)

    profile = agent.db.get_profile()
    voice = profile.get("voice") or settings.voice
    language = profile.get("language") or settings.language
    mode = (request.query_params.get("mode") or profile.get("voice_mode") or settings.voice_mode).strip().lower()

    call_sid = form_map.get("CallSid", "local") or "local"
    caller_from = form_map.get("From", "")
    caller_to = form_map.get("To", "")

    if mode == "stream":
        ws_url = _resolve_ws_stream_url(
            request,
            settings.public_base_url,
            require_https=settings.require_https_webhooks,
        )
        response = VoiceResponse()
        connect = Connect()
        stream = Stream(url=ws_url)
        if caller_from:
            stream.parameter(name="caller", value=caller_from)
        connect.append(stream)
        response.append(connect)
        return _twiml(response)

    greeting = agent.start_session(
        call_sid=call_sid,
        channel="twilio_gather",
        caller_number=caller_from,
        to_number=caller_to,
    )
    return _twiml(_gather_prompt(greeting, voice, language))


@voice_router.post("/voice/respond")
async def voice_respond(request: Request) -> Response:
    """Process caller speech/DTMF turn, run receptionist tools, and emit next TwiML action."""
    settings = request.app.state.settings
    agent = request.app.state.agent

    raw_form = await request.form()
    form_map = {k: str(v) for k, v in raw_form.items()}
    verify_twilio_signature(request, form_map, settings)

    profile = agent.db.get_profile()
    voice = profile.get("voice") or settings.voice
    language = profile.get("language") or settings.language

    call_sid = form_map.get("CallSid", "local") or "local"
    caller_from = form_map.get("From", "")
    user_text = (form_map.get("SpeechResult") or form_map.get("Digits") or "").strip()

    if not user_text:
        return _twiml(
            _gather_prompt(
                "Sorry, I didn't catch that. Could you repeat it?",
                voice,
                language,
            )
        )

    turn = agent.handle_turn(
        call_sid=call_sid,
        user_text=user_text,
        channel="twilio_gather",
        caller_number=caller_from,
    )

    if turn.transfer_requested and turn.transfer_target:
        response = VoiceResponse()
        response.say(turn.reply_text, voice=voice)
        response.dial(turn.transfer_target)
        return _twiml(response)

    if turn.should_hangup:
        response = VoiceResponse()
        response.say(turn.reply_text, voice=voice)
        response.hangup()
        return _twiml(response)

    return _twiml(_gather_prompt(turn.reply_text, voice, language))


@voice_router.post("/voice/status")
async def voice_status(request: Request) -> Response:
    """Finalize call history and SQLite call summary when Twilio posts a terminal status."""
    settings = request.app.state.settings
    agent = request.app.state.agent

    raw_form = await request.form()
    form_map = {k: str(v) for k, v in raw_form.items()}
    verify_twilio_signature(request, form_map, settings)

    call_sid = form_map.get("CallSid", "")
    call_status = form_map.get("CallStatus", "").lower()

    if call_sid and call_status in {"completed", "failed", "busy", "no-answer", "canceled"}:
        agent.finish_session(call_sid, status=call_status)
    return Response(status_code=204)


@voice_router.websocket("/ws/twilio-media")
async def ws_twilio_media(websocket: WebSocket) -> None:
    """Twilio Media Streams WebSocket endpoint with signature & HTTPS verification."""
    agent = websocket.app.state.agent
    settings = websocket.app.state.settings
    if not verify_twilio_websocket_signature(websocket, settings):
        await websocket.close(code=1008)
        return
    await handle_twilio_media_stream(websocket, agent, settings)


@voice_router.websocket("/ws/browser-call")
async def ws_browser_call(websocket: WebSocket) -> None:
    """Browser Mic/Speaker Call Simulator WebSocket with operator authentication when enabled."""
    agent = websocket.app.state.agent
    settings = websocket.app.state.settings
    limiter: AdminAuthRateLimiter | None = getattr(websocket.app.state, "auth_rate_limiter", None)
    client_ip = get_client_ip(websocket)

    must_auth = settings.is_production() or bool(settings.admin_api_key.strip())
    if must_auth:
        expected = settings.admin_api_key.strip()
        if not expected or (limiter and limiter.is_blocked(client_ip)):
            await websocket.close(code=1008)
            return
        header_token = extract_admin_token(websocket.headers)
        if header_token:
            if not verify_admin_token(header_token, expected):
                if limiter:
                    limiter.record_failure(client_ip)
                await websocket.close(code=1008)
                return
            if limiter:
                limiter.reset(client_ip)
            await websocket.accept()
        else:
            await websocket.accept()
            try:
                raw_auth = await asyncio.wait_for(websocket.receive_text(), timeout=5.0)
                auth_msg = json.loads(raw_auth)
            except Exception:
                await websocket.close(code=1008)
                return

            token = str(auth_msg.get("token", "")).strip() if auth_msg.get("type") == "auth" else ""
            if not verify_admin_token(token, expected):
                if limiter:
                    limiter.record_failure(client_ip)
                await websocket.send_json({"type": "error", "detail": "Operator authentication required."})
                await websocket.close(code=1008)
                return
            if limiter:
                limiter.reset(client_ip)
    else:
        await websocket.accept()

    caller_number = websocket.query_params.get("caller_number", "+15550100")
    call_sid = f"SIM-{uuid.uuid4().hex[:8].upper()}"
    profile = agent.db.get_profile()
    greeting = agent.start_session(
        call_sid=call_sid,
        channel="browser",
        direction="inbound",
        caller_number=caller_number,
        to_number="browser-simulator",
    )

    await websocket.send_json(
        {
            "type": "call_started",
            "call_sid": call_sid,
            "agent_name": profile.get("agent_name") or settings.agent_name,
            "business_name": profile.get("business_name") or settings.business_name,
            "language": profile.get("language") or settings.language,
            "llm_provider": settings.llm_provider,
            "booking_mode": profile.get("booking_mode") or settings.booking_mode,
            "greeting": greeting,
        }
    )

    try:
        while True:
            payload = await websocket.receive_json()
            msg_type = payload.get("type", "")

            if msg_type == "user_speech":
                text = str(payload.get("text", "")).strip()
                if not text:
                    continue
                turn = agent.handle_turn(
                    call_sid=call_sid,
                    user_text=text,
                    channel="browser",
                    caller_number=caller_number,
                )
                await websocket.send_json(
                    {
                        "type": "assistant_reply",
                        "call_sid": call_sid,
                        "text": turn.reply_text,
                        "tool_events": turn.tool_events or [],
                        "should_hangup": turn.should_hangup,
                        "transfer_requested": turn.transfer_requested,
                        "transfer_target": turn.transfer_target,
                    }
                )
                if turn.should_hangup:
                    await websocket.send_json({"type": "call_ended", "call_sid": call_sid})
                    break

            elif msg_type == "hangup":
                agent.finish_session(call_sid, status="completed")
                await websocket.send_json({"type": "call_ended", "call_sid": call_sid})
                break
    except WebSocketDisconnect:
        agent.finish_session(call_sid, status="completed")


@voice_router.get("/health")
async def health(request: Request) -> dict[str, str]:
    """Return service health (minimal when not in development)."""
    settings = request.app.state.settings
    if settings.is_production():
        return {"status": "ok"}
    profile = request.app.state.db.get_profile()
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "realtime_provider": settings.realtime_provider,
        "voice_mode": profile.get("voice_mode", settings.voice_mode),
        "booking_mode": profile.get("booking_mode", settings.booking_mode),
    }
