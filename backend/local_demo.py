"""Loopback candidate entry point. Serve only the two assets used by the UI."""
from pathlib import Path

from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .app import create_app


ROOT = Path(__file__).resolve().parent.parent
app = create_app(origins=[])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.get("/")
async def home():
    return FileResponse(ROOT / "index.html", media_type="text/html")


@app.get("/backend/client.mjs")
async def client_module():
    return FileResponse(ROOT / "backend/client.mjs", media_type="text/javascript")
