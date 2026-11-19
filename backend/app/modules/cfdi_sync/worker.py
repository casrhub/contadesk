"""Background thread that advances due jobs. One thread keeps SAT traffic polite and SQLite simple."""

from __future__ import annotations

import logging
import threading

from sqlmodel import Session, col, select

from app.db import utcnow
from app.modules.cfdi_sync.engine import SessionCache, advance
from app.modules.cfdi_sync.models import ACTIVE_STATUSES, SyncJob

log = logging.getLogger(__name__)


def run_due_jobs(ctx, sessions: SessionCache, limit: int = 20) -> int:
    """Advance every job that is due, once. Returns how many were advanced."""
    with Session(ctx.engine) as session:
        jobs = session.exec(
            select(SyncJob)
            .where(col(SyncJob.status).in_(ACTIVE_STATUSES), SyncJob.next_run_at <= utcnow())
            .order_by(SyncJob.next_run_at)
            .limit(limit)
        ).all()
        for job in jobs:
            advance(session, job, sessions, ctx.settings.cfdi_dir)
        return len(jobs)


class SyncWorker:
    def __init__(self, ctx):
        self.ctx = ctx
        self.sessions = SessionCache(ctx.gateway, ctx.vault)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cfdi-sync-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=10)

    def wake(self) -> None:
        """Called when new jobs are queued so they start without waiting for the next tick."""
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                busy = run_due_jobs(self.ctx, self.sessions)
            except Exception:
                log.exception("worker tick failed")
                busy = 0
            if not busy:
                self._wake.wait(self.ctx.settings.worker_interval)
                self._wake.clear()
