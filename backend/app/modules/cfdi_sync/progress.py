"""Where a client's month stands, as the accountant reads it: one state instead of four SAT requests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlmodel import Session, col, select

from app.modules.cfdi_sync.engine import month_range
from app.modules.cfdi_sync.models import ACTIVE_STATUSES, JobKind, JobStatus, SyncJob

OUTAGE_PREFIX = "El SAT falló"


class MonthState(StrEnum):
    SIN_DESCARGAR = "sin_descargar"
    EN_PROCESO = "en_proceso"
    ESPERANDO_SAT = "esperando_sat"  # SAT failing on its side; retried automatically
    ERROR = "error"
    LISTO = "listo"
    SIN_CFDIS = "sin_cfdis"
    PARCIAL = "parcial"  # downloaded, but only some days of the month


@dataclass
class MonthProgress:
    state: MonthState
    detail: str | None  # why, for errors and SAT outages
    updated_at: datetime | None
    error_job_ids: list[int]


DONE = (JobStatus.COMPLETADO, JobStatus.SIN_RESULTADOS)
MONTHS_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]


def _covers_month(jobs: list[SyncJob]) -> bool:
    """True when the finished requests, together, cover the whole month (one whole-month request or
    several pieces, e.g. weeks). Gaps of up to a second between pieces don't count."""
    if not jobs:
        return False
    start, end = month_range(jobs[0].fecha_inicial.year, jobs[0].fecha_inicial.month)
    reached = start - timedelta(seconds=1)
    for j in sorted(jobs, key=lambda j: j.fecha_inicial):
        if j.fecha_inicial > reached + timedelta(seconds=1):
            return False
        reached = max(reached, j.fecha_final)
    return reached >= end


def _coverage(jobs: list[SyncJob]) -> str | None:
    """None when every direction's finished downloads cover the month; else which days they do."""
    done = [j for j in jobs if j.status in DONE and j.kind == "cfdi"]
    directions = {j.direction for j in jobs}
    if all(_covers_month([j for j in done if j.direction == d]) for d in directions):
        return None
    if not done:
        return None
    a, b = min(j.fecha_inicial for j in done), max(j.fecha_final for j in done)
    days = f"el {a.day}" if a.day == b.day else f"del {a.day} al {b.day}"
    return f"Solo se descargó {days} de {MONTHS_ES[a.month - 1]}. Descarga el mes completo para tenerlo todo."


def _missing_status(jobs: list[SyncJob]) -> str | None:
    """The XMLs alone don't say whether a CFDI was cancelled; that comes from the SAT metadata.

    A direction whose XMLs were downloaded needs its metadata for the whole month too, unless the SAT
    had no CFDIs at all for it.
    """
    done = [j for j in jobs if j.status in DONE]
    for d in {j.direction for j in jobs}:
        cfdi = [j for j in done if j.direction == d and j.kind == JobKind.CFDI]
        if all(j.status == JobStatus.SIN_RESULTADOS for j in cfdi):
            continue
        if not _covers_month([j for j in done if j.direction == d and j.kind == JobKind.METADATA]):
            return ("Faltan los estatus del SAT (vigente o cancelado): los cancelados se cuentan como vigentes. "
                    "Descarga el mes completo para tenerlos.")
    return None


def latest_jobs(jobs: list[SyncJob]) -> list[SyncJob]:
    """The newest request of each direction and kind; older ones were retried or repeated."""
    latest: dict[tuple, SyncJob] = {}
    for j in jobs:
        k = (j.direction, j.kind)
        if k not in latest or j.id > latest[k].id:
            latest[k] = j
    return list(latest.values())


def month_progress(jobs: list[SyncJob]) -> MonthProgress:
    all_jobs, jobs = jobs, latest_jobs(jobs)
    if not jobs:
        return MonthProgress(MonthState.SIN_DESCARGAR, None, None, [])
    active = [j for j in jobs if j.status in ACTIVE_STATUSES]
    errors = [j for j in jobs if j.status == JobStatus.ERROR]
    updated = max(j.finished_at or j.updated_at for j in jobs)
    failed = [j.id for j in errors]  # retryable even while the month's other requests still run
    if active:
        outage = next((j for j in active if (j.message or "").startswith(OUTAGE_PREFIX)), None)
        if outage:
            return MonthProgress(MonthState.ESPERANDO_SAT, outage.message, updated, failed)
        detail = " ".join(dict.fromkeys(j.message or "" for j in errors)).strip() or None
        return MonthProgress(MonthState.EN_PROCESO, detail, updated, failed)
    if errors:
        detail = " ".join(dict.fromkeys(j.message or "" for j in errors)).strip()
        return MonthProgress(MonthState.ERROR, detail, updated, [j.id for j in errors])
    partial = _coverage(all_jobs) or _missing_status(all_jobs)
    if partial:
        return MonthProgress(MonthState.PARCIAL, partial, updated, [])
    if all(j.status == JobStatus.SIN_RESULTADOS for j in jobs):
        return MonthProgress(MonthState.SIN_CFDIS, None, updated, [])
    return MonthProgress(MonthState.LISTO, None, updated, [])


def jobs_by_client_month(session: Session, start: datetime, end: datetime,
                         client_id: int | None = None) -> dict[tuple[int, int, int], list[SyncJob]]:
    """Jobs whose month starts within [start, end], keyed by (client_id, year, month)."""
    q = select(SyncJob).where(SyncJob.fecha_inicial >= start, SyncJob.fecha_inicial <= end)
    if client_id is not None:
        q = q.where(SyncJob.client_id == client_id)
    out: dict[tuple[int, int, int], list[SyncJob]] = {}
    for j in session.exec(q.order_by(col(SyncJob.id))):
        out.setdefault((j.client_id, j.fecha_inicial.year, j.fecha_inicial.month), []).append(j)
    return out


def month_jobs(session: Session, client_id: int, year: int, month: int) -> list[SyncJob]:
    start, end = month_range(year, month)
    return list(session.exec(select(SyncJob).where(
        SyncJob.client_id == client_id, SyncJob.fecha_inicial >= start, SyncJob.fecha_inicial <= end)))
