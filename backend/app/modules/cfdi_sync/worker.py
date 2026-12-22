"""Background thread that advances due jobs. One thread keeps SAT traffic polite and SQLite simple."""

from __future__ import annotations

import logging
import threading
import time

from sqlmodel import Session, col, select

from app.db import utcnow
from app.modules.cfdi_sync.automation import (
    check_batches, check_efirmas, notify_verified_cancellations, run_schedule,
)
from app.modules.cfdi_sync.engine import SessionCache, advance
from app.modules.cfdi_sync.models import ACTIVE_STATUSES, SyncJob
from app.modules.cfdi_sync.status import check_batch, has_urgent

STATUS_BACKOFF = 60  # seconds to pause verification after SAT fails
EFIRMA_CHECK_EVERY = 3600  # seconds between e.firma expiry checks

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


def run_automation(ctx, check_efirma: bool = False) -> bool:
    """Start a due scheduled download and write notices. Returns True if a run started."""
    with Session(ctx.engine) as session:
        started = run_schedule(session, ctx.gateway) is not None
        check_batches(session)
        if check_efirma:
            check_efirmas(session)
        return started


def run_status_checks(ctx, force: bool = False) -> tuple[int, bool]:
    """One verification batch. Returns (checked, sat_failed)."""
    with Session(ctx.engine) as session:
        if not force and not has_urgent(session):
            return 0, False
        checked, cancelled, failed = check_batch(session, ctx.gateway, ctx.settings.status_batch)
        if cancelled:
            log.info("status check: %s CFDI(s) newly cancelled", cancelled)
            notify_verified_cancellations(session, cancelled)
        return checked, failed


class SyncWorker:
    def __init__(self, ctx):
        self.ctx = ctx
        self.sessions = SessionCache(ctx.gateway, ctx.vault)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cfdi-sync-worker", daemon=True)
        self._last_periodic = 0.0
        self._status_paused_until = 0.0
        self._last_efirma_check = float("-inf")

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
                now = time.monotonic()
                efirma = now - self._last_efirma_check >= EFIRMA_CHECK_EVERY
                if efirma:
                    self._last_efirma_check = now
                run_automation(self.ctx, check_efirma=efirma)
            except Exception:
                log.exception("automation tick failed")
            try:
                busy = run_due_jobs(self.ctx, self.sessions)
            except Exception:
                log.exception("worker tick failed")
                busy = 0
            try:
                now = time.monotonic()
                if now >= self._status_paused_until:
                    periodic = now - self._last_periodic >= self.ctx.settings.status_interval
                    if periodic:
                        self._last_periodic = now
                    checked, failed = run_status_checks(self.ctx, force=periodic)
                    busy += checked
                    if failed:
                        self._status_paused_until = now + STATUS_BACKOFF
            except Exception:
                log.exception("status check failed")
            if not busy:
                self._wake.wait(self.ctx.settings.worker_interval)
                self._wake.clear()
