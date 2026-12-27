"""Security primitives: Twilio webhook & WebSocket signature checks, HTTPS enforcement, operator auth, and SSRF validation."""

from __future__ import annotations

from collections import deque
import hmac
import ipaddress
import threading
import time
from typing import Mapping
from urllib.parse import urlparse

from fastapi import HTTPException, Request, WebSocket
from starlette.requests import HTTPConnection
from twilio.request_validator import RequestValidator

from .config import Settings

_BLOCKED_METADATA_HOSTS = {"metadata.google.internal", "metadata.goog", "instance-data"}


class AdminAuthRateLimiter:
    """Thread-safe sliding-window rate limiter for failed operator authentication attempts."""

    def __init__(self, max_attempts: int = 10, window_seconds: int = 300) -> None:
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self._window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    def is_blocked(self, client_ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._failures.get(client_ip)
            if not bucket:
                return False
            self._prune(bucket, now)
            if not bucket:
                self._failures.pop(client_ip, None)
                return False
            return len(bucket) >= self._max_attempts

    def record_failure(self, client_ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            bucket = self._failures.setdefault(client_ip, deque())
            self._prune(bucket, now)
            bucket.append(now)

    def reset(self, client_ip: str) -> None:
        with self._lock:
            self._failures.pop(client_ip, None)


def get_client_ip(conn: HTTPConnection) -> str:
    forwarded = conn.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if conn.client and conn.client.host:
        return conn.client.host
    return "unknown"


def is_https_request(conn: HTTPConnection) -> bool:
    forwarded_proto = conn.headers.get("x-forwarded-proto", "").strip().lower()
    if forwarded_proto:
        first_proto = forwarded_proto.split(",")[0].strip()
        return first_proto in {"https", "wss"}
    return conn.url.scheme.lower() in {"https", "wss"}


def extract_admin_token(headers: Mapping[str, str]) -> str:
    auth = headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return headers.get("x-admin-key", "").strip()


def verify_admin_token(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def is_admin_authenticated(conn: HTTPConnection, settings: Settings) -> bool:
    expected = settings.admin_api_key.strip()
    if not expected:
        return not settings.is_production()
    provided = extract_admin_token(conn.headers)
    return verify_admin_token(provided, expected)


def require_admin_auth(request: Request, *, force_require: bool = False) -> None:
    """Enforce operator Bearer/X-Admin-Key auth with constant-time compare and brute-force rate limiting."""
    settings: Settings = request.app.state.settings
    must_auth = force_require or settings.is_production() or bool(settings.admin_api_key.strip())
    if not must_auth:
        return

    expected = settings.admin_api_key.strip()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="Operator authentication required, but ADMIN_API_KEY is not configured.",
        )

    limiter: AdminAuthRateLimiter | None = getattr(request.app.state, "auth_rate_limiter", None)
    client_ip = get_client_ip(request)
    if limiter and limiter.is_blocked(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many failed authentication attempts. Please wait before retrying.",
        )

    provided = extract_admin_token(request.headers)
    if not verify_admin_token(provided, expected):
        if limiter:
            limiter.record_failure(client_ip)
        raise HTTPException(
            status_code=401,
            detail="Valid operator authentication is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if limiter:
        limiter.reset(client_ip)


def _rebuild_public_url(conn: HTTPConnection, public_base_url: str, *, websocket_scheme: bool = False) -> str:
    base = public_base_url.rstrip("/")
    if websocket_scheme:
        if base.startswith("https://"):
            base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://") :]
    url = f"{base}{conn.url.path}"
    if conn.url.query:
        url = f"{url}?{conn.url.query}"
    return url


def verify_twilio_signature(
    request: Request,
    form_data: Mapping[str, str],
    settings: Settings,
) -> None:
    """Validate HTTPS requirement and X-Twilio-Signature on incoming Twilio webhooks."""
    if settings.require_https_webhooks and not is_https_request(request):
        raise HTTPException(status_code=403, detail="HTTPS is required for Twilio webhooks.")

    if not settings.validate_twilio_signature:
        return

    signature = request.headers.get("X-Twilio-Signature", "")
    if not signature or not settings.twilio_auth_token:
        raise HTTPException(status_code=403, detail="Missing Twilio signature or auth token.")

    validator = RequestValidator(settings.twilio_auth_token)
    if settings.public_base_url.strip():
        signed_url = _rebuild_public_url(request, settings.public_base_url, websocket_scheme=False)
    else:
        signed_url = str(request.url)

    if not validator.validate(signed_url, dict(form_data), signature):
        raise HTTPException(status_code=403, detail="Invalid Twilio signature.")


def verify_twilio_websocket_signature(
    websocket: WebSocket,
    settings: Settings,
) -> bool:
    """Validate HTTPS/WSS requirement and X-Twilio-Signature on Twilio Media Streams upgrades."""
    if settings.require_https_webhooks and not is_https_request(websocket):
        return False

    if not settings.validate_twilio_signature:
        return True

    signature = websocket.headers.get("X-Twilio-Signature", "")
    if not signature or not settings.twilio_auth_token:
        return False

    validator = RequestValidator(settings.twilio_auth_token)
    candidates: list[str] = []
    if settings.public_base_url.strip():
        candidates.append(_rebuild_public_url(websocket, settings.public_base_url, websocket_scheme=True))
        candidates.append(_rebuild_public_url(websocket, settings.public_base_url, websocket_scheme=False))
    else:
        raw_url = str(websocket.url)
        candidates.append(raw_url)
        if raw_url.startswith("ws://"):
            candidates.append("http://" + raw_url[len("ws://") :])
        elif raw_url.startswith("wss://"):
            candidates.append("https://" + raw_url[len("wss://") :])

    return any(validator.validate(url, {}, signature) for url in candidates)


def validate_safe_service_url(raw_url: str, *, allow_localhost: bool = True) -> str:
    """Validate external integration URLs (booking-engine / Ollama) against SSRF and bad schemes."""
    cleaned = (raw_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL must use http:// or https:// with a valid hostname.")

    host = parsed.hostname.lower().strip(".")
    if host in _BLOCKED_METADATA_HOSTS:
        raise ValueError("Cloud metadata hosts are not allowed.")

    if not allow_localhost and host in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Localhost targets are not allowed in this context.")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise ValueError("Link-local, multicast, or unspecified IP addresses are not allowed.")
        if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
            raise ValueError("Carrier-grade NAT / metadata addresses are not allowed.")
        if not allow_localhost and (ip.is_loopback or ip.is_private):
            raise ValueError("Private/loopback IP targets are not allowed.")

    return cleaned
