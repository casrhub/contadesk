"""Job state machine. `advance()` moves one job a single step and persists the result.

pendiente ──request──▶ solicitado ──poll…──▶ descargando ──package by package──▶ completado
     │                     │                                                    sin_resultados
     └──── network/SAT failure: retry with backoff, after MAX_ATTEMPTS ──▶ error
"""

from __future__ import annotations

import calendar
import logging
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func
from sqlmodel import Session, select

from app.core.efirma import load_signer
from app.core.models import Client
from app.core.vault import Vault
from app.db import utcnow
from app.modules.cfdi_sync.gateway import (
    COD_ACCEPTED, COD_DUPLICATE, COD_LIFETIME_LIMIT, COD_NO_DATA, COD_SAT_OUTAGE, SatGateway, SatSession, SatState, explain_rejection,
)
from app.modules.cfdi_sync.models import JobKind, JobStatus, SyncJob
from app.modules.cfdi_sync.parser import CfdiParseError
from app.modules.cfdi_sync.store import iter_zip, save_cfdi_xml, save_metadata

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 8
# Seconds between checks of a request SAT is still preparing. XML packages usually take 5-30 min,
# sometimes hours: check every minute for the first ~10 min, every 2 min until ~30 min, then every 5.
POLL_DELAYS = [30] + [60] * 9 + [120] * 10 + [300]
MAX_POLLS = 800  # ~2.7 days at 5 min; SAT expires requests after 72h


# Waits after SAT fails a request on its side (COD_SAT_OUTAGE): ~1.5 days in all, then give up.
OUTAGE_DELAYS = [timedelta(minutes=30), timedelta(hours=1), timedelta(hours=2), timedelta(hours=4),
                 timedelta(hours=8), timedelta(hours=12), timedelta(hours=12)]


def month_range(year: int, month: int) -> tuple[datetime, datetime]:
    last = calendar.monthrange(year, month)[1]
    return datetime(year, month, 1), datetime(year, month, last, 23, 59, 59)


def retry_delay(attempts: int) -> timedelta:
    return timedelta(seconds=min(60 * 2 ** (attempts - 1), 3600))


class SessionCache:
    """One SAT session per client, so the auth token is reused across steps."""

    def __init__(self, gateway: SatGateway, vault: Vault):
        self.gateway, self.vault = gateway, vault
        self._cache: dict[tuple[int, str | None], SatSession] = {}

    def get(self, client: Client) -> SatSession:
        key = (client.id, client.efirma_serial)
        if key not in self._cache:
            signer = None
            if client.has_efirma:
                signer = load_signer(
                    self.vault.decrypt(client.efirma_cer),
                    self.vault.decrypt(client.efirma_key),
                    self.vault.decrypt(client.efirma_password).decode(),
                )
            elif self.gateway.requires_efirma:
                raise PermanentJobError("El cliente no tiene e.firma cargada")
            self._cache[key] = self.gateway.session(client.rfc, client.nombre, signer)
        return self._cache[key]


class PermanentJobError(Exception):
    """A failure that retrying will not fix (rejected request, expired e.firma…)."""


class SatOutage(Exception):
    """SAT failed the request on its side ("Error no controlado"). A new request later usually works."""


def _local_hhmm(delay: timedelta) -> str:
    return f"{datetime.now() + delay:%H:%M}"


def _finish(job: SyncJob, status: JobStatus, message: str | None = None) -> None:
    job.status = status
    job.message = message
    job.finished_at = utcnow()


def advance(session: Session, job: SyncJob, sessions: SessionCache, cfdi_dir: Path) -> None:
    client = session.get(Client, job.client_id)
    try:
        if client is None or not client.activo:
            raise PermanentJobError("Cliente inactivo o eliminado")
        if client.efirma_status() == "vencida":
            raise PermanentJobError("La e.firma del cliente está vencida; cargue una vigente")
        sat = sessions.get(client)
        delays = getattr(sessions.gateway, "poll_delays", POLL_DELAYS)

        if job.status == JobStatus.PENDIENTE:
            _do_request(session, job, sat, delays)
        elif job.status == JobStatus.SOLICITADO:
            _do_poll(job, sat, delays)
        elif job.status == JobStatus.DESCARGANDO:
            _do_download(session, job, sat, client, cfdi_dir)
        job.attempts = 0
    except PermanentJobError as e:
        session.rollback()
        _finish(job, JobStatus.ERROR, str(e))
    except SatOutage as e:
        session.rollback()
        _schedule_after_outage(job, str(e), getattr(sessions.gateway, "outage_delays", OUTAGE_DELAYS))
    except Exception as e:  # network errors, SAT 500s, timeouts: transient by default
        # Drop half-processed package rows; the package is re-downloaded and upserts are idempotent.
        session.rollback()
        log.warning("job %s failed: %s", job.id, e, exc_info=True)
        job.attempts += 1
        if job.attempts >= MAX_ATTEMPTS:
            _finish(job, JobStatus.ERROR, f"SAT no respondió tras {MAX_ATTEMPTS} intentos: {e}")
        else:
            delay = retry_delay(job.attempts)
            job.next_run_at = utcnow() + delay
            job.message = f"SAT no respondió, reintento {job.attempts}/{MAX_ATTEMPTS - 1} a las {_local_hhmm(delay)}"
    job.updated_at = utcnow()
    session.add(job)
    session.commit()


def _schedule_after_outage(job: SyncJob, detail: str, delays: list[timedelta] = OUTAGE_DELAYS) -> None:
    """Start the request over later. Each new request moves the dates a second (see sat_window)."""
    job.sat_outages += 1
    if job.sat_outages > len(delays):
        _finish(job, JobStatus.ERROR, f"El SAT siguió fallando durante más de un día ({detail}). Reintente más tarde.")
        return
    delay = delays[job.sat_outages - 1]
    job.status = JobStatus.PENDIENTE
    job.sat_request_id, job.polls = None, 0
    job.next_run_at = utcnow() + delay
    job.message = (f"El SAT falló de su lado ({detail}); se pedirá de nuevo a las {_local_hhmm(delay)} "
                   f"(intento {job.sat_outages} de {len(delays)})")


MAX_WINDOW_SHIFTS = 8  # tries with a new start second when SAT says it already has the request


def sat_window(session: Session, job: SyncJob, now: datetime | None = None) -> tuple[datetime, datetime]:
    """The dates actually sent to SAT for this job.

    SAT refuses a request identical to one still in process (5005) and caps identical CFDI requests
    for life (5002), so each repeat of the same period starts one second earlier than the last. Those
    extra seconds belong to the previous month; their CFDIs are filed under their own month and the
    upsert makes them harmless. SAT also rejects final dates in the future, so the current month ends
    a minute ago (local time, which is what SAT compares against).
    """
    earlier = session.exec(
        select(func.coalesce(func.sum(SyncJob.sat_requests), 0)).where(
            SyncJob.client_id == job.client_id, SyncJob.direction == job.direction,
            SyncJob.kind == job.kind, SyncJob.fecha_inicial == job.fecha_inicial, SyncJob.id != job.id,
        )
    ).one()
    start = job.fecha_inicial - timedelta(seconds=earlier + job.sat_requests)
    now = (now or datetime.now()).replace(microsecond=0)
    return start, min(job.fecha_final, now - timedelta(minutes=1))


def _do_request(session: Session, job: SyncJob, sat: SatSession, delays: list[int]) -> None:
    start, end = sat_window(session, job)
    # Count the request before sending it: if the answer is lost, SAT may still have registered it.
    job.sat_requests += 1
    session.add(job)
    session.commit()
    r = sat.request(job.direction, job.kind, start, end)
    if r.code == COD_NO_DATA:
        _finish(job, JobStatus.SIN_RESULTADOS, r.message)
    elif r.code == COD_ACCEPTED and r.request_id:
        job.sat_request_id = r.request_id
        job.status = JobStatus.SOLICITADO
        job.message = "Solicitud aceptada por el SAT; esperando paquetes"
        job.next_run_at = utcnow() + timedelta(seconds=delays[0])
    elif str(r.code) == COD_SAT_OUTAGE:
        raise SatOutage(f"{r.code}: {r.message}")
    elif str(r.code) in (COD_LIFETIME_LIMIT, COD_DUPLICATE) and job.sat_requests < MAX_WINDOW_SHIFTS:
        # SAT already got this exact request, maybe from another program the firm used. sat_requests
        # just went up, so the next try starts one second earlier: a request SAT has not seen.
        job.next_run_at = utcnow() + (timedelta(seconds=5) if str(r.code) == COD_LIFETIME_LIMIT else timedelta(minutes=2))
        job.message = "El SAT ya tenía una solicitud igual (quizá de otro programa); se pide de nuevo con otra hora de inicio"
    else:
        raise PermanentJobError(explain_rejection(r.code, r.message))


def _do_poll(job: SyncJob, sat: SatSession, delays: list[int]) -> None:
    s = sat.status(job.sat_request_id)
    job.polls += 1
    if s.state == SatState.EN_PROCESO and job.sat_en_proceso_at is None:
        job.sat_en_proceso_at = utcnow()
    if s.state == SatState.TERMINADA and job.sat_terminada_at is None:
        job.sat_terminada_at = utcnow()
    if str(s.code) == COD_NO_DATA and s.state != SatState.TERMINADA:
        # SAT marks a request with nothing to deliver as "rechazada" with 5004 (its message may even say
        # "Solicitud Aceptada"). It means no CFDIs in the period, not a failure.
        _finish(job, JobStatus.SIN_RESULTADOS, "Sin CFDIs en el periodo")
    elif s.state == SatState.TERMINADA:
        if not s.packages or s.code == COD_NO_DATA:
            _finish(job, JobStatus.SIN_RESULTADOS, s.message or "Sin CFDIs en el periodo")
            return
        job.packages = s.packages
        job.sat_count = s.count
        job.status = JobStatus.DESCARGANDO
        job.message = f"{s.count} CFDIs en {len(s.packages)} paquete(s)"
        job.next_run_at = utcnow()
    elif s.state in (SatState.ACEPTADA, SatState.EN_PROCESO):
        if job.polls >= MAX_POLLS:
            raise PermanentJobError("El SAT no terminó la solicitud a tiempo; vuelva a intentarlo")
        delay = delays[min(job.polls, len(delays) - 1)]
        job.message = ("El SAT está armando los paquetes" if s.state == SatState.EN_PROCESO
                       else "Solicitud en la fila del SAT; aún no empieza")
        job.next_run_at = utcnow() + timedelta(seconds=delay)
    elif s.state == SatState.VENCIDA:
        # Request expired before we downloaded it: start over transparently.
        job.status = JobStatus.PENDIENTE
        job.sat_request_id = None
        job.polls = 0
        job.message = "La solicitud venció en el SAT; se solicitará de nuevo"
        job.next_run_at = utcnow()
    elif str(s.code) == COD_SAT_OUTAGE:
        raise SatOutage(f"{s.code}: {s.message}")
    else:
        raise PermanentJobError(f"SAT marcó la solicitud como {s.state} ({s.code}): {s.message}")


def _do_download(session: Session, job: SyncJob, sat: SatSession, client: Client, cfdi_dir: Path) -> None:
    packages = job.packages
    package_id = packages[job.packages_done]
    data = sat.download(package_id)

    errors = 0
    if job.kind == JobKind.CFDI:
        for name, xml in iter_zip(data, (".xml",)):
            try:
                job.new += int(save_cfdi_xml(session, cfdi_dir, client, xml, job.direction))
                job.processed += 1
            except CfdiParseError as e:
                errors += 1
                log.warning("skipping %s in package %s: %s", name, package_id, e)
    else:
        for _name, raw in iter_zip(data, (".txt",)):
            processed, new = save_metadata(session, client, raw.decode("utf-8-sig", errors="replace"), job.direction)
            job.processed += processed
            job.new += new

    job.packages_done += 1
    if job.packages_done >= len(packages):
        note = f"; {errors} archivo(s) no se pudieron leer" if errors else ""
        _finish(job, JobStatus.COMPLETADO, f"{job.processed} procesados, {job.new} nuevos{note}")
    else:
        job.message = f"Paquete {job.packages_done}/{len(packages)} descargado"
        job.next_run_at = utcnow()
