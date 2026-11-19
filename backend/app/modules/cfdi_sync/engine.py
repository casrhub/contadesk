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

from sqlmodel import Session

from app.core.efirma import load_signer
from app.core.models import Client
from app.core.vault import Vault
from app.db import utcnow
from app.modules.cfdi_sync.gateway import COD_ACCEPTED, COD_NO_DATA, SatGateway, SatSession, SatState
from app.modules.cfdi_sync.models import JobKind, JobStatus, SyncJob
from app.modules.cfdi_sync.parser import CfdiParseError
from app.modules.cfdi_sync.store import iter_zip, save_cfdi_xml, save_metadata

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 8
POLL_DELAYS = [30, 60, 120, 300, 600]  # seconds; SAT usually takes minutes, sometimes hours
MAX_POLLS = 300  # ~2 days at 10 min; SAT expires requests after 72h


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
            _do_request(job, sat, delays)
        elif job.status == JobStatus.SOLICITADO:
            _do_poll(job, sat, delays)
        elif job.status == JobStatus.DESCARGANDO:
            _do_download(session, job, sat, client, cfdi_dir)
        job.attempts = 0
    except PermanentJobError as e:
        session.rollback()
        _finish(job, JobStatus.ERROR, str(e))
    except Exception as e:  # network errors, SAT 500s, timeouts: transient by default
        # Drop half-processed package rows; the package is re-downloaded and upserts are idempotent.
        session.rollback()
        log.warning("job %s failed: %s", job.id, e, exc_info=True)
        job.attempts += 1
        if job.attempts >= MAX_ATTEMPTS:
            _finish(job, JobStatus.ERROR, f"SAT no respondió tras {MAX_ATTEMPTS} intentos: {e}")
        else:
            job.next_run_at = utcnow() + retry_delay(job.attempts)
            job.message = f"SAT no respondió, reintento {job.attempts}/{MAX_ATTEMPTS - 1} a las {job.next_run_at:%H:%M}"
    job.updated_at = utcnow()
    session.add(job)
    session.commit()


def _do_request(job: SyncJob, sat: SatSession, delays: list[int]) -> None:
    r = sat.request(job.direction, job.kind, job.fecha_inicial, job.fecha_final)
    if r.code == COD_NO_DATA:
        _finish(job, JobStatus.SIN_RESULTADOS, r.message)
    elif r.code == COD_ACCEPTED and r.request_id:
        job.sat_request_id = r.request_id
        job.status = JobStatus.SOLICITADO
        job.message = "Solicitud aceptada por el SAT; esperando paquetes"
        job.next_run_at = utcnow() + timedelta(seconds=delays[0])
    else:
        # 5002 (límite de solicitudes de por vida), 5005 (solicitud duplicada), 300x (auth) …
        raise PermanentJobError(f"SAT rechazó la solicitud ({r.code}): {r.message}")


def _do_poll(job: SyncJob, sat: SatSession, delays: list[int]) -> None:
    s = sat.status(job.sat_request_id)
    job.polls += 1
    if s.state == SatState.TERMINADA:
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
        job.message = "El SAT está preparando la descarga"
        job.next_run_at = utcnow() + timedelta(seconds=delay)
    elif s.state == SatState.VENCIDA:
        # Request expired before we downloaded it: start over transparently.
        job.status = JobStatus.PENDIENTE
        job.sat_request_id = None
        job.polls = 0
        job.message = "La solicitud venció en el SAT; se solicitará de nuevo"
        job.next_run_at = utcnow()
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
