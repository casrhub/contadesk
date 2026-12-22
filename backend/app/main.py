from __future__ import annotations

import hmac
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlmodel import Session

from app.config import Settings, claim_data_dir, load_settings
from app.context import AppContext
from app.core import clients
from app.core.desktop import open_path
from app.core.parent_watch import watch_parent
from app.core.vault import load_vault
from app.db import init_db, make_engine
from app.logging_setup import setup_logging
from app.modules.cfdi_sync import router as cfdi_router
from app.modules.impuestos import router as impuestos_router
from app.modules.cfdi_sync.gateway import FakeSatGateway, SatcfdiGateway, SatGateway
from app.modules.cfdi_sync.store import reparse_outdated
from app.modules.cfdi_sync.worker import SyncWorker

VERSION = "0.1.0"

# Vite dev server and the Tauri webview origins (Windows uses http://tauri.localhost).
ALLOWED_ORIGINS = ["http://localhost:1420", "http://127.0.0.1:1420", "tauri://localhost", "http://tauri.localhost"]


def create_app(settings: Settings | None = None, gateway: SatGateway | None = None) -> FastAPI:
    settings = settings or load_settings()
    log = logging.getLogger("contadesk")
    t = time.monotonic()

    def step(name: str) -> None:
        # Startup timings in the log, to tell a slow disk or antivirus from a slow step on a client's PC.
        nonlocal t
        now = time.monotonic()
        log.info("startup: %s %.1fs", name, now - t)
        t = now

    claim_data_dir(settings)
    engine = make_engine(settings.db_path)
    init_db(engine)
    step("database")
    with Session(engine) as session:
        reparse_outdated(session, settings.cfdi_dir)
    step("reparse")
    if gateway is None:
        gateway = SatcfdiGateway() if settings.sat_mode == "real" else FakeSatGateway()
    step("SAT gateway")
    vault = load_vault(settings.vault_key)
    step("e.firma vault")
    ctx = AppContext(settings=settings, engine=engine, vault=vault, gateway=gateway)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.start_worker:
            ctx.worker = SyncWorker(ctx)
            ctx.worker.start()
        yield
        if ctx.worker is not None:
            ctx.worker.stop()

    app = FastAPI(title="Contadesk", version=VERSION, lifespan=lifespan)
    app.state.ctx = ctx

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        # The desktop shell sets CFDI_API_TOKEN so other local programs cannot drive the API.
        if settings.api_token and request.method != "OPTIONS" and request.url.path != "/health":
            sent = request.headers.get("x-api-token", "")
            if not hmac.compare_digest(sent, settings.api_token):
                return JSONResponse({"detail": "No autorizado"}, status_code=401)
        return await call_next(request)

    # Added last so it is the outermost layer: even 401s carry CORS headers.
    app.add_middleware(
        CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_methods=["*"], allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    @app.get("/health")
    def health():
        return {
            "ok": True,
            "version": VERSION,
            "sat_mode": settings.sat_mode,
            "port": settings.port,
            "data_dir": str(settings.data_dir),
            "log_file": str(settings.log_file),
        }

    @app.post("/support/open-logs")
    def open_logs():
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        open_path(settings.log_dir)
        return {"path": str(settings.log_dir)}

    @app.post("/support/open-data")
    def open_data():
        open_path(settings.data_dir)
        return {"path": str(settings.data_dir)}

    app.include_router(clients.router)
    app.include_router(cfdi_router.router)
    app.include_router(impuestos_router.router)
    return app


def run() -> None:
    import uvicorn

    settings = load_settings()
    setup_logging(settings)
    log = logging.getLogger("contadesk")
    log.info(
        "Contadesk %s starting: http://%s:%s, SAT mode=%s, data=%s, token=%s",
        VERSION, settings.host, settings.port, settings.sat_mode, settings.data_dir,
        "on" if settings.api_token else "off",
    )
    watch_parent(os.environ.get("CFDI_PARENT_PID"))
    try:
        app = create_app(settings)
        log.info("startup: app ready")
    except Exception:
        log.exception("startup failed")
        raise
    # log_config=None: keep our handlers (console + file) instead of uvicorn's defaults.
    uvicorn.run(app, host=settings.host, port=settings.port, log_config=None)


if __name__ == "__main__":
    run()
