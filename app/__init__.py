"""FastAPI application factory for the AI Call Agent."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import httpx

from .agent import ReceptionistAgent
from .booking_adapter import BookingAdapter
from .config import Settings
from .conversation import ConversationStore
from .database import AgentDatabase
from .llm import LLMClient, build_llm
from .redaction import install_redacting_log_filter
from .routes import voice_router
from .routes_api import api_router
from .security import AdminAuthRateLimiter, is_https_request
from .simulator import simulator_router
from .tools import ToolExecutor


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    db_path: str | None = None,
    booking_http_client: httpx.Client | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    """Create and configure the FastAPI voice, WebSocket, and REST control plane application."""
    install_redacting_log_filter()

    resolved_settings = settings or Settings.from_env()
    resolved_settings.validate_security_posture()
    resolved_db_path = db_path or resolved_settings.database_path
    db = AgentDatabase(db_path=resolved_db_path, settings=resolved_settings)

    if settings is None and llm is None:
        persisted_provider = (db.get_profile().get("active_llm_provider") or "").strip().lower()
        prefer_env_cloud = (
            persisted_provider == "rule"
            and resolved_settings.llm_provider in {"groq", "gemini", "openai"}
        )
        if persisted_provider and not prefer_env_cloud and persisted_provider != resolved_settings.llm_provider:
            try:
                candidate_settings = replace(resolved_settings, llm_provider=persisted_provider)
                resolved_llm = build_llm(candidate_settings)
                resolved_settings = candidate_settings
            except ValueError:
                resolved_llm = build_llm(resolved_settings)
        else:
            resolved_llm = build_llm(resolved_settings)
    else:
        resolved_llm = llm or build_llm(resolved_settings)

    store = ConversationStore(system_prompt=resolved_settings.agent_system_prompt)
    booking = BookingAdapter(db=db, http_client=booking_http_client)
    tool_executor = ToolExecutor(db=db, booking=booking, settings=resolved_settings)
    agent = ReceptionistAgent(
        db=db,
        store=store,
        llm=resolved_llm,
        tool_executor=tool_executor,
        settings=resolved_settings,
    )

    app = FastAPI(
        title="AI Call Agent",
        description="Hybrid Realtime + TwiML AI Receptionist & Appointment Voice Agent",
        version="2.0.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_allow_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Admin-Key"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data:; media-src 'self' blob: data:; "
            "connect-src 'self' ws: wss: http: https:; frame-ancestors 'none'; base-uri 'self'",
        )
        if is_https_request(request):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.exception_handler(Exception)
    async def generic_exception_handler(request: Request, exc: Exception):
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    app.state.settings = resolved_settings
    app.state.llm = resolved_llm
    app.state.db = db
    app.state.store = store
    app.state.booking = booking
    app.state.tool_executor = tool_executor
    app.state.agent = agent
    app.state.auth_rate_limiter = AdminAuthRateLimiter()

    app.include_router(voice_router)
    app.include_router(api_router)
    app.include_router(simulator_router)

    web_dist = (static_dir or (Path(__file__).resolve().parent.parent / "web" / "dist")).resolve()
    if (web_dist / "index.html").is_file():
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/", include_in_schema=False)
        async def serve_spa_root() -> FileResponse:
            return FileResponse(web_dist / "index.html")

        @app.get("/{static_path:path}", include_in_schema=False)
        async def serve_spa_files(static_path: str) -> FileResponse:
            reserved_prefixes = ("api/", "voice", "ws/", "health", "simulator", "docs", "openapi.json")
            if static_path.startswith(reserved_prefixes):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (web_dist / static_path).resolve()
            if candidate.is_relative_to(web_dist) and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(web_dist / "index.html")

    else:

        @app.get("/", include_in_schema=False)
        async def root_redirect() -> RedirectResponse:
            return RedirectResponse(url="/simulator")

    return app
