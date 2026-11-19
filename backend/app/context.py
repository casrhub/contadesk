"""Shared application services, created once at startup and handed to routers and the worker."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.config import Settings
from app.core.vault import Vault
from app.modules.cfdi_sync.gateway import SatGateway


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    vault: Vault
    gateway: SatGateway
    worker: object | None = None  # SyncWorker; typed loosely to avoid an import cycle


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def get_session(ctx: AppContext = Depends(get_ctx)) -> Iterator[Session]:
    with Session(ctx.engine) as session:
        yield session
