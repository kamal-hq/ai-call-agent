"""Secret, token, and phone-number masking helpers plus a global logging redaction filter."""

from __future__ import annotations

import logging
import re
from typing import Iterable

_TWILIO_SID_RE = re.compile(r"\b(?:AC|SK|US)[0-9a-fA-F]{32}\b")
_OPENAI_KEY_RE = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b")
_GROQ_KEY_RE = re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b")
_GOOGLE_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s\-()]{6,}\d)(?!\w)")


def mask_secret(value: str) -> str:
    """Mask an API key or auth token while preserving at most a short suffix."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:3]}****{cleaned[-4:]}"


def mask_phone(value: str) -> str:
    """Mask a phone number to prevent full PII leakage in logs."""
    raw = (value or "").strip()
    if not raw:
        return ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) < 4:
        return "***"
    prefix = "+" if raw.startswith("+") else ""
    lead = digits[:2] if len(digits) >= 7 else ""
    return f"{prefix}{lead}****{digits[-2:]}"


def redact_text(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Redact API keys, Twilio SIDs, Bearer tokens, and phone numbers from log text."""
    if not text:
        return text
    out = str(text)
    for secret in extra_secrets:
        s = (secret or "").strip()
        if len(s) >= 6 and s in out:
            out = out.replace(s, mask_secret(s))

    out = _TWILIO_SID_RE.sub(lambda m: mask_secret(m.group(0)), out)
    out = _OPENAI_KEY_RE.sub(lambda m: mask_secret(m.group(0)), out)
    out = _GROQ_KEY_RE.sub(lambda m: mask_secret(m.group(0)), out)
    out = _GOOGLE_KEY_RE.sub(lambda m: mask_secret(m.group(0)), out)
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)}****", out)
    out = _PHONE_RE.sub(lambda m: mask_phone(m.group(0)), out)
    return out


class RedactingLogFilter(logging.Filter):
    """Logging filter that scrubs tokens and phone numbers from records before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_text(rendered)
        record.args = ()
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


def install_redacting_log_filter() -> None:
    """Attach RedactingLogFilter idempotently to app and dependency loggers."""
    logger_names = ("", "app", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "twilio")
    for name in logger_names:
        lg = logging.getLogger(name)
        if not any(isinstance(f, RedactingLogFilter) for f in lg.filters):
            lg.addFilter(RedactingLogFilter())
