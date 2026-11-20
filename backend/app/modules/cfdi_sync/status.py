"""Keeping CFDI status current after download.

A CFDI can be cancelled long after it was issued, until the deadline of the annual return
for its fiscal year. Monthly downloads only capture the status on that day, so Contadesk
re-verifies vigente CFDIs against SAT's public verification service:

- periodically: every CFDI still cancellable is re-checked every RECHECK_AFTER;
- on demand: "Verificar estatus" (or a manual import) flags CFDIs as status_check_due,
  which the worker checks first.

Each vigente -> cancelado change becomes a CfdiStatusEvent, shown as an alert until reviewed.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import or_
from sqlmodel import Session, col, select

from app.db import utcnow
from app.modules.cfdi_sync.gateway import CfdiState, SatGateway
from app.modules.cfdi_sync.models import Cfdi, StatusSource
from app.modules.cfdi_sync.store import record_status_change

log = logging.getLogger(__name__)

RECHECK_AFTER = timedelta(days=7)


def cancellable_until(fecha: datetime) -> datetime:
    """Last day a CFDI can still be cancelled: the annual return deadline of its fiscal year.
    Personas morales file by March 31 and personas físicas by April 30; use the later date."""
    return datetime(fecha.year + 1, 4, 30, 23, 59, 59)


def _window_start(now: datetime) -> datetime:
    # Anything issued before this date can no longer be cancelled on any regime.
    return datetime(now.year - 1, 1, 1) if now <= datetime(now.year, 4, 30, 23, 59, 59) else datetime(now.year, 1, 1)


def due_query(now: datetime | None = None, recheck_after: timedelta = RECHECK_AFTER):
    now = now or utcnow()
    stale = now - recheck_after
    periodic = (
        (Cfdi.estatus == "vigente")
        & (Cfdi.fecha >= _window_start(now))
        & or_(col(Cfdi.status_checked_at).is_(None), col(Cfdi.status_checked_at) < stale)
    )
    return (
        select(Cfdi)
        .where(or_(col(Cfdi.status_check_due), periodic))
        .order_by(col(Cfdi.status_check_due).desc(), col(Cfdi.status_checked_at).asc().nulls_first(), Cfdi.id)
    )


def has_urgent(session: Session) -> bool:
    return session.exec(select(Cfdi.id).where(col(Cfdi.status_check_due)).limit(1)).first() is not None


def check_batch(session: Session, gateway: SatGateway, limit: int) -> tuple[int, int, bool]:
    """Verify up to `limit` due CFDIs. Returns (checked, newly_cancelled, sat_failed).
    Stops at the first SAT failure so a down service is not hammered; the rest stay due."""
    checked = cancelled = 0
    failed = False
    recheck_after = getattr(gateway, "recheck_after", RECHECK_AFTER)  # demo SAT: seconds, not days
    for cfdi in session.exec(due_query(recheck_after=recheck_after).limit(limit)).all():
        if cfdi.total is None:
            cfdi.status_check_due = False
            cfdi.status_checked_at = utcnow()
            continue
        try:
            state = gateway.check_status(cfdi.uuid, cfdi.emisor_rfc, cfdi.receptor_rfc, str(cfdi.total))
        except Exception as e:
            log.warning("status check failed for %s, stopping batch: %s", cfdi.uuid, e)
            failed = True
            break
        if state != CfdiState.NO_ENCONTRADO:
            if record_status_change(session, cfdi, state.value, StatusSource.VERIFICACION):
                cancelled += int(state == CfdiState.CANCELADO)
                log.info("CFDI %s changed %s -> %s", cfdi.uuid, cfdi.estatus, state.value)
            cfdi.estatus = state.value
            if state == CfdiState.CANCELADO and cfdi.fecha_cancelacion is None:
                cfdi.fecha_cancelacion = utcnow()  # detection date; SAT's exact date comes with metadata
        cfdi.status_checked_at = utcnow()
        cfdi.status_check_due = False
        checked += 1
    session.commit()
    return checked, cancelled, failed
