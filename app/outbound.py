"""Outbound call placement via Twilio REST API with allowlist, country, rate, and duration caps."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
import re
import threading
import time
import uuid

from twilio.rest import Client

from .config import Settings
from .database import AgentDatabase

_E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")
_FALLBACK_LOCK = threading.Lock()
_FALLBACK_TIMESTAMPS: deque[float] = deque()


class OutboundRateLimitError(RuntimeError):
    """Raised when hourly or daily real outbound call caps are exceeded."""


def _enforce_rate_caps(settings: Settings, db: AgentDatabase | None) -> None:
    if db is not None:
        now = datetime.now(timezone.utc).replace(microsecond=0)
        hour_ago = (now - timedelta(hours=1)).isoformat()
        day_ago = (now - timedelta(hours=24)).isoformat()
        hourly_count = db.count_outbound_calls_since(hour_ago)
        if hourly_count >= settings.max_outbound_calls_per_hour:
            raise OutboundRateLimitError(
                f"Hourly outbound call cap reached ({settings.max_outbound_calls_per_hour}/hour)."
            )
        daily_count = db.count_outbound_calls_since(day_ago)
        if daily_count >= settings.max_outbound_calls_per_day:
            raise OutboundRateLimitError(
                f"Daily outbound call cap reached ({settings.max_outbound_calls_per_day}/day)."
            )
        return

    now_mono = time.monotonic()
    with _FALLBACK_LOCK:
        while _FALLBACK_TIMESTAMPS and _FALLBACK_TIMESTAMPS[0] < now_mono - 86400:
            _FALLBACK_TIMESTAMPS.popleft()
        hourly = sum(1 for ts in _FALLBACK_TIMESTAMPS if ts >= now_mono - 3600)
        daily = len(_FALLBACK_TIMESTAMPS)
        if hourly >= settings.max_outbound_calls_per_hour:
            raise OutboundRateLimitError(
                f"Hourly outbound call cap reached ({settings.max_outbound_calls_per_hour}/hour)."
            )
        if daily >= settings.max_outbound_calls_per_day:
            raise OutboundRateLimitError(
                f"Daily outbound call cap reached ({settings.max_outbound_calls_per_day}/day)."
            )
        _FALLBACK_TIMESTAMPS.append(now_mono)


def place_call(
    settings: Settings,
    to_number: str,
    db: AgentDatabase | None = None,
    simulate: bool = False,
) -> str:
    """Validate destination allowlist, rate limits, and Twilio config, then place an outbound call."""
    clean_to = to_number.strip()
    if not clean_to:
        raise ValueError("Destination phone number is required.")

    if simulate:
        sim_sid = f"CA-SIM-OUT-{uuid.uuid4().hex[:8].upper()}"
        if db is not None:
            db.start_call(
                call_sid=sim_sid,
                channel="simulated_outbound",
                direction="outbound",
                caller_number=settings.twilio_phone_number or "simulator",
                to_number=clean_to,
            )
            db.append_call_message(
                sim_sid,
                "assistant",
                f"Simulated outbound call initiated to {clean_to}.",
                channel="simulated_outbound",
            )
            db.end_call(sim_sid, status="completed", summary=f"Simulated outbound test dial to {clean_to}.")
        return sim_sid

    if not _E164_RE.fullmatch(clean_to):
        raise ValueError("Destination phone number must be in E.164 format (e.g. +923001234567).")

    if not settings.outbound_allowlist:
        raise PermissionError(
            "Real outbound calling is disabled until OUTBOUND_ALLOWLIST is set to phone numbers you own or have consent to call."
        )

    if clean_to not in settings.outbound_allowlist:
        raise PermissionError("Destination number is not permitted by OUTBOUND_ALLOWLIST.")

    if settings.outbound_allowed_country_codes and not any(
        clean_to.startswith(prefix) for prefix in settings.outbound_allowed_country_codes
    ):
        raise PermissionError("Destination country prefix is not permitted by OUTBOUND_ALLOWED_COUNTRY_CODES.")

    missing = []
    if not settings.twilio_account_sid:
        missing.append("TWILIO_ACCOUNT_SID")
    if not settings.twilio_auth_token:
        missing.append("TWILIO_AUTH_TOKEN")
    if not settings.twilio_phone_number:
        missing.append("TWILIO_PHONE_NUMBER")
    if not settings.public_base_url:
        missing.append("PUBLIC_BASE_URL")
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    base = settings.public_base_url.rstrip("/")
    if settings.require_https_webhooks and not base.lower().startswith("https://"):
        raise RuntimeError("PUBLIC_BASE_URL must use https:// when REQUIRE_HTTPS_WEBHOOKS is enabled.")

    _enforce_rate_caps(settings, db)

    client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    call = client.calls.create(
        to=clean_to,
        from_=settings.twilio_phone_number,
        url=f"{base}/voice/incoming",
        status_callback=f"{base}/voice/status",
        status_callback_event=["completed"],
        time_limit=settings.max_call_duration_sec,
    )
    if db is not None:
        db.start_call(
            call_sid=call.sid,
            channel=f"twilio_{settings.voice_mode}",
            direction="outbound",
            caller_number=settings.twilio_phone_number,
            to_number=clean_to,
        )
    return call.sid
