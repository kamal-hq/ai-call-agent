"""Twilio Media Streams WebSocket bridge supporting offline mock mode and OpenAI Realtime API."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
import websockets

from .agent import ReceptionistAgent
from .config import Settings
from .tools import CallSessionContext, TOOL_SCHEMAS

logger = logging.getLogger(__name__)


def _realtime_tool_definitions(settings: Settings) -> list[dict[str, Any]]:
    """Convert allowlisted Chat Completions tool schemas to OpenAI Realtime session.update format."""
    defs: list[dict[str, Any]] = []
    allowed = set(settings.allowed_tools)
    for item in TOOL_SCHEMAS:
        fn = item.get("function", {})
        if fn.get("name") not in allowed:
            continue
        defs.append(
            {
                "type": "function",
                "name": fn.get("name"),
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            }
        )
    return defs


async def handle_twilio_media_stream(
    twilio_ws: WebSocket,
    agent: ReceptionistAgent,
    settings: Settings,
) -> None:
    """Route incoming Twilio <Connect><Stream> WebSocket to mock or OpenAI Realtime bridge."""
    await twilio_ws.accept()
    provider = settings.realtime_provider.strip().lower()
    if provider == "openai_realtime":
        if not settings.openai_api_key:
            logger.error("OPENAI_API_KEY is required when REALTIME_PROVIDER=openai_realtime; falling back to mock.")
            await _run_mock_media_bridge(twilio_ws, agent)
            return
        await _run_openai_realtime_bridge(twilio_ws, agent, settings)
    else:
        await _run_mock_media_bridge(twilio_ws, agent)


async def _run_mock_media_bridge(twilio_ws: WebSocket, agent: ReceptionistAgent) -> None:
    """
    Zero-cost offline Media Streams protocol handler.
    Processes Twilio 'connected', 'start', 'media', 'dtmf', 'barge_in', 'simulated_speech', and 'stop' events.
    """
    stream_sid = ""
    call_sid = "stream-local"
    caller_number = ""
    media_frames = 0

    try:
        while True:
            raw = await twilio_ws.receive_text()
            packet = json.loads(raw)
            event = packet.get("event", "")

            if event == "connected":
                await twilio_ws.send_json({"event": "ack", "protocol": packet.get("protocol", "Call")})

            elif event == "start":
                start_info = packet.get("start", {})
                stream_sid = start_info.get("streamSid") or packet.get("streamSid") or "MZ-LOCAL"
                call_sid = start_info.get("callSid") or "CA-STREAM-LOCAL"
                custom = start_info.get("customParameters") or {}
                caller_number = str(custom.get("caller") or "")
                greeting = agent.start_session(
                    call_sid=call_sid,
                    channel="twilio_stream",
                    caller_number=caller_number,
                )
                await twilio_ws.send_json(
                    {
                        "event": "mark",
                        "streamSid": stream_sid,
                        "mark": {"name": "greeting_ready"},
                        "transcript": greeting,
                    }
                )

            elif event == "media":
                media_frames += 1

            elif event == "barge_in":
                await twilio_ws.send_json({"event": "clear", "streamSid": stream_sid})

            elif event in {"simulated_speech", "dtmf"}:
                text = (
                    packet.get("text")
                    or packet.get("dtmf", {}).get("digit")
                    or ""
                ).strip()
                if text:
                    turn = agent.handle_turn(
                        call_sid=call_sid,
                        user_text=text,
                        channel="twilio_stream",
                        caller_number=caller_number,
                    )
                    await twilio_ws.send_json(
                        {
                            "event": "mark",
                            "streamSid": stream_sid,
                            "mark": {"name": "assistant_reply"},
                            "transcript": turn.reply_text,
                            "tool_events": turn.tool_events or [],
                            "should_hangup": turn.should_hangup,
                        }
                    )
                    if turn.should_hangup:
                        break

            elif event == "stop":
                agent.finish_session(call_sid, status="completed")
                await twilio_ws.send_json(
                    {
                        "event": "stopped",
                        "streamSid": stream_sid,
                        "media_frames_received": media_frames,
                    }
                )
                break
    except WebSocketDisconnect:
        agent.finish_session(call_sid, status="completed")


async def _run_openai_realtime_bridge(
    twilio_ws: WebSocket,
    agent: ReceptionistAgent,
    settings: Settings,
) -> None:
    """
    Production bidirectional audio bridge:
    Twilio Media Streams (8kHz g711_ulaw) <-> OpenAI Realtime API (speech-to-speech + server VAD + tools).
    """
    url = f"wss://api.openai.com/v1/realtime?model={settings.openai_realtime_model}"
    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "OpenAI-Beta": "realtime=v1",
    }

    stream_sid = ""
    call_sid = "CA-REALTIME"
    caller_number = ""

    try:
        async with websockets.connect(url, additional_headers=headers) as openai_ws:
            greeting = agent.db.get_profile().get("greeting") or settings.resolved_greeting()
            session_update = {
                "type": "session.update",
                "session": {
                    "turn_detection": {"type": "server_vad"},
                    "input_audio_format": "g711_ulaw",
                    "output_audio_format": "g711_ulaw",
                    "voice": settings.openai_realtime_voice,
                    "instructions": (
                        f"{agent.build_system_prompt()}\n"
                        f"Greet the caller warmly first by saying: '{greeting}'"
                    ),
                    "modalities": ["text", "audio"],
                    "temperature": 0.6,
                    "input_audio_transcription": {"model": "whisper-1"},
                    "tools": _realtime_tool_definitions(settings),
                    "tool_choice": "auto",
                },
            }
            await openai_ws.send(json.dumps(session_update))

            async def twilio_to_openai() -> None:
                nonlocal stream_sid, call_sid, caller_number
                try:
                    while True:
                        raw = await twilio_ws.receive_text()
                        data = json.loads(raw)
                        ev = data.get("event")
                        if ev == "start":
                            info = data.get("start", {})
                            stream_sid = info.get("streamSid", "")
                            call_sid = info.get("callSid", "CA-REALTIME")
                            custom = info.get("customParameters") or {}
                            caller_number = str(custom.get("caller") or "")
                            agent.start_session(
                                call_sid=call_sid,
                                channel="twilio_stream",
                                caller_number=caller_number,
                                record_greeting=False,
                            )
                            # Prompt initial spoken greeting once stream starts
                            await openai_ws.send(json.dumps({"type": "response.create"}))
                        elif ev == "media":
                            payload = data.get("media", {}).get("payload")
                            if payload:
                                await openai_ws.send(
                                    json.dumps({"type": "input_audio_buffer.append", "audio": payload})
                                )
                        elif ev == "stop":
                            agent.finish_session(call_sid, status="completed")
                            await openai_ws.close()
                            break
                except WebSocketDisconnect:
                    agent.finish_session(call_sid, status="completed")
                    await openai_ws.close()

            async def openai_to_twilio() -> None:
                try:
                    async for raw_msg in openai_ws:
                        resp = json.loads(raw_msg)
                        rtype = resp.get("type", "")

                        if rtype == "response.audio.delta" and resp.get("delta") and stream_sid:
                            await twilio_ws.send_json(
                                {
                                    "event": "media",
                                    "streamSid": stream_sid,
                                    "media": {"payload": resp["delta"]},
                                }
                            )

                        elif rtype == "input_audio_buffer.speech_started" and stream_sid:
                            # Instant caller barge-in: clear Twilio playback buffer and cancel active response
                            await twilio_ws.send_json({"event": "clear", "streamSid": stream_sid})
                            await openai_ws.send(json.dumps({"type": "response.cancel"}))

                        elif rtype == "conversation.item.input_audio_transcription.completed":
                            transcript = (resp.get("transcript") or "").strip()
                            if transcript:
                                agent.db.append_call_message(
                                    call_sid, "user", transcript, channel="twilio_stream"
                                )

                        elif rtype == "response.audio_transcript.done":
                            transcript = (resp.get("transcript") or "").strip()
                            if transcript:
                                agent.db.append_call_message(
                                    call_sid, "assistant", transcript, channel="twilio_stream"
                                )

                        elif rtype == "response.function_call_arguments.done":
                            fn_name = resp.get("name", "")
                            call_id = resp.get("call_id", "")
                            try:
                                args = json.loads(resp.get("arguments") or "{}")
                            except json.JSONDecodeError:
                                args = {}
                            ctx = CallSessionContext(
                                call_sid=call_sid,
                                channel="twilio_stream",
                                caller_number=caller_number,
                            )
                            result = agent.tool_executor.execute(fn_name, args, ctx)
                            await openai_ws.send(
                                json.dumps(
                                    {
                                        "type": "conversation.item.create",
                                        "item": {
                                            "type": "function_call_output",
                                            "call_id": call_id,
                                            "output": json.dumps(result),
                                        },
                                    }
                                )
                            )
                            await openai_ws.send(json.dumps({"type": "response.create"}))
                except Exception as exc:
                    logger.debug("OpenAI Realtime downstream closed (%s)", type(exc).__name__)

            await asyncio.wait_for(
                asyncio.gather(twilio_to_openai(), openai_to_twilio()),
                timeout=float(settings.max_call_duration_sec),
            )
    except asyncio.TimeoutError:
        logger.warning("OpenAI Realtime session reached MAX_CALL_DURATION_SEC (%ss)", settings.max_call_duration_sec)
        agent.finish_session(call_sid, status="completed")
    except Exception as exc:
        logger.warning("OpenAI Realtime bridge connection failed (%s)", type(exc).__name__)
        agent.finish_session(call_sid, status="failed")
