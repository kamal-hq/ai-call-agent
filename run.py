"""Local & production ASGI server entry point (Uvicorn)."""

import uvicorn

from app import create_app
from app.config import Settings

app = create_app()

if __name__ == "__main__":
    settings = Settings.from_env()
    uvicorn.run("run:app", host="0.0.0.0", port=settings.port, reload=not settings.is_production())
