from __future__ import annotations

import json
import logging
from datetime import date, datetime, time
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Path, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import Session, col, select

from app.context import AppContext, get_ctx, get_session
from app.core.clients import DELETE_GUARDS
from app.core.desktop import open_path, reveal_path
from app.core.models import Client
from app.db import utcnow
from app.modules.cfdi_sync.automation import (
    DEFAULT_SCHEDULE, get_schedule, new_batch, next_run, queue_range, set_schedule, split_by_month,
)
from app.modules.cfdi_sync.engine import PermanentJobError, SessionCache, month_range
from app.modules.cfdi_sync.nomina import conceptos_del_periodo
from app.modules.cfdi_sync.export import build_workbook
from app.modules.cfdi_sync.models import (
    ACTIVE_STATUSES, BatchOrigin, Cfdi, CfdiStatusEvent, Direction, JobKind, JobStatus, NoticeLevel, Notification,
    PagoDocto, StatusSource, SyncBatch, SyncJob,
)
from app.modules.cfdi_sync.pagos import estado_ppd, pagos_del_periodo
from app.modules.cfdi_sync.parser import CfdiParseError
from app.modules.cfdi_sync.progress import MonthState, jobs_by_client_month, month_jobs, month_progress
from app.modules.cfdi_sync.store import iter_zip, save_cfdi_xml

router = APIRouter(tags=["cfdi"])
log = logging.getLogger(__name__)


def _no_download_running(session: Session, client_id: int) -> str | None:
    running = session.exec(select(func.count()).select_from(SyncJob).where(
        SyncJob.client_id == client_id, col(SyncJob.status).in_(ACTIVE_STATUSES))).one()
    if running:
        return f"El cliente tiene {running} descarga(s) en curso. Espera a que terminen para borrarlo."
    return None


DELETE_GUARDS.append(_no_download_running)

MAX_UPLOAD = 200 * 1024 * 1024


# ------------------------------------------------------------------ sync jobs


MAX_RANGE_MONTHS = 72  # six years, as far back as the period pickers go


class SyncRequest(BaseModel):
    """Whole months (year/month, optionally up to to_year/to_month) or exact dates (desde/hasta)."""
    year: int | None = Field(default=None, ge=2014, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    # Optional last month of a range, inclusive. Without it only year/month is downloaded.
    to_year: int | None = Field(default=None, ge=2014, le=2100)
    to_month: int | None = Field(default=None, ge=1, le=12)
    # Exact days, both inclusive. Split into one download per month.
    desde: date | None = None
    hasta: date | None = None
    client_ids: list[int] | None = None  # None = all active clients
    directions: list[Direction] = [Direction.EMITIDOS, Direction.RECIBIDOS]
    include_metadata: bool = True  # needed to know vigente/cancelado


class SyncResponse(BaseModel):
    created: int
    skipped: list[dict]
    months: int = 1


FIRST_DAY = date(2014, 1, 1)


def _dates(req: SyncRequest) -> tuple[datetime, datetime]:
    """The exact range asked for, from 00:00:00 to 23:59:59. Raises 422 when it can't be downloaded."""
    if req.desde is None or req.hasta is None:
        raise HTTPException(422, "Indica la fecha inicial y la final")
    if req.hasta < req.desde:
        raise HTTPException(422, "La fecha final es anterior a la inicial")
    if req.desde < FIRST_DAY:
        raise HTTPException(422, "El SAT solo tiene CFDI desde 2014")
    if req.desde > datetime.now().date():
        raise HTTPException(422, "No se puede descargar una fecha futura")
    if (req.hasta.year * 12 + req.hasta.month) - (req.desde.year * 12 + req.desde.month) + 1 > MAX_RANGE_MONTHS:
        raise HTTPException(422, f"Se pueden pedir hasta {MAX_RANGE_MONTHS} meses a la vez")
    today = datetime.now().date()
    start = datetime.combine(req.desde, time())
    if req.hasta >= today:
        # Up to today = the current month so far, the same request as "Un mes" for this month
        # (SAT gets "a minute ago" as the end either way), so the month isn't left as "Parcial".
        return start, month_range(today.year, today.month)[1]
    return start, datetime.combine(req.hasta, time(23, 59, 59))


def _months(req: SyncRequest) -> list[tuple[int, int]]:
    """The months asked for, oldest first. Raises 422 for an inverted, future or too long range."""
    if req.year is None or req.month is None:
        raise HTTPException(422, "Indica el mes a descargar")
    end_y, end_m = (req.to_year, req.to_month) if req.to_year and req.to_month else (req.year, req.month)
    first, last = req.year * 12 + req.month - 1, end_y * 12 + end_m - 1
    if last < first:
        raise HTTPException(422, "El mes final es anterior al inicial")
    if last - first + 1 > MAX_RANGE_MONTHS:
        raise HTTPException(422, f"Se pueden pedir hasta {MAX_RANGE_MONTHS} meses a la vez")
    if month_range(end_y, end_m)[0] > utcnow():
        raise HTTPException(422, "No se puede descargar un periodo futuro")
    return [(i // 12, i % 12 + 1) for i in range(first, last + 1)]


class JobRead(BaseModel):
    id: int
    client_id: int
    client_rfc: str
    client_nombre: str
    direction: Direction
    kind: JobKind
    periodo: str
    status: JobStatus
    message: str | None
    sat_count: int
    processed: int
    new: int
    packages_done: int
    packages_total: int
    next_run_at: datetime
    created_at: datetime
    finished_at: datetime | None


def _job_read(job: SyncJob, client: Client) -> JobRead:
    return JobRead(
        id=job.id, client_id=job.client_id, client_rfc=client.rfc, client_nombre=client.nombre,
        direction=job.direction, kind=job.kind, periodo=f"{job.fecha_inicial:%Y-%m}",
        status=job.status, message=job.message, sat_count=job.sat_count, processed=job.processed,
        new=job.new, packages_done=job.packages_done, packages_total=len(job.packages),
        next_run_at=job.next_run_at, created_at=job.created_at, finished_at=job.finished_at,
    )


@router.post("/sync", response_model=SyncResponse, status_code=201)
def start_sync(req: SyncRequest, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    if req.desde or req.hasta:
        start, end = _dates(req)
        pieces = split_by_month(start, end)
        batch = new_batch(session, BatchOrigin.MANUAL, [(a.year, a.month) for a, _ in pieces])
        batch.rango = f"{start.date().isoformat()},{end.date().isoformat()}"
    else:
        pieces = [month_range(y, m) for y, m in _months(req)]
        batch = new_batch(session, BatchOrigin.MANUAL, [(a.year, a.month) for a, _ in pieces])
    created, skipped = 0, {}
    for a, b in pieces:
        n, sk = queue_range(session, ctx.gateway, a, b, req.client_ids, req.directions,
                            req.include_metadata, batch_id=batch.id)
        created += n
        skipped.update({s["client_id"]: s for s in sk})
    months = pieces
    batch.skipped_json = json.dumps(list(skipped.values()))
    session.commit()
    if ctx.worker is not None:
        ctx.worker.wake()
    return SyncResponse(created=created, skipped=list(skipped.values()), months=len(months))


class EfirmaTest(BaseModel):
    ok: bool
    message: str


@router.post("/clients/{client_id}/efirma/test", response_model=EfirmaTest)
def test_efirma(client_id: int, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    """Log in to SAT's bulk-download service with the client's e.firma, without requesting anything."""
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Cliente no encontrado")
    if not ctx.gateway.requires_efirma:
        return EfirmaTest(ok=True, message="Modo demostración: no se conecta al SAT real.")
    if not client.has_efirma:
        raise HTTPException(409, "El cliente no tiene e.firma cargada")
    try:
        SessionCache(ctx.gateway, ctx.vault).get(client).authenticate()  # fresh session: a real login
    except PermanentJobError as e:
        return EfirmaTest(ok=False, message=str(e))
    except Exception as e:
        log.warning("e.firma test failed for %s: %s", client.rfc, e)
        return EfirmaTest(ok=False, message=f"El SAT no aceptó la e.firma de {client.rfc}. {e}")
    return EfirmaTest(ok=True, message=f"El SAT aceptó la e.firma de {client.rfc}. Ya se puede descargar.")


@router.get("/sync/jobs", response_model=list[JobRead])
def list_jobs(
    client_id: int | None = None,
    active_only: bool = False,
    limit: int = Query(200, le=1000),
    session: Session = Depends(get_session),
):
    q = select(SyncJob, Client).join(Client).order_by(col(SyncJob.created_at).desc(), col(SyncJob.id).desc()).limit(limit)
    if client_id:
        q = q.where(SyncJob.client_id == client_id)
    if active_only:
        q = q.where(col(SyncJob.status).in_(ACTIVE_STATUSES))
    return [_job_read(j, c) for j, c in session.exec(q)]


class CheckNow(BaseModel):
    checked: int


@router.post("/sync/jobs/check-now", response_model=CheckNow)
def check_now(session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    """Ask SAT right away about every request it is still preparing, instead of waiting for the next check."""
    jobs = session.exec(select(SyncJob).where(SyncJob.status == JobStatus.SOLICITADO, SyncJob.next_run_at > utcnow())).all()
    for job in jobs:
        job.next_run_at = utcnow()
    session.commit()
    if ctx.worker is not None:
        ctx.worker.wake()
    return CheckNow(checked=len(jobs))


@router.post("/sync/jobs/{job_id}/retry", response_model=JobRead)
def retry_job(job_id: int, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    job = session.get(SyncJob, job_id)
    if job is None:
        raise HTTPException(404, "Solicitud no encontrada")
    if job.status != JobStatus.ERROR:
        raise HTTPException(409, "Solo se pueden reintentar solicitudes con error")
    _retry(session, job)
    session.commit()
    session.refresh(job)
    if ctx.worker is not None:
        ctx.worker.wake()
    return _job_read(job, session.get(Client, job.client_id))


def _retry(session: Session, job: SyncJob) -> None:
    # Resume from where it failed: if packages were known, keep downloading them.
    job.status = JobStatus.DESCARGANDO if job.packages and job.packages_done < len(job.packages) else JobStatus.PENDIENTE
    if job.status == JobStatus.PENDIENTE:
        job.sat_request_id, job.polls = None, 0
    job.attempts, job.sat_outages, job.message, job.finished_at = 0, 0, "Reintento solicitado", None
    batch = session.get(SyncBatch, job.batch_id) if job.batch_id is not None else None
    if batch is None:  # jobs from before batches existed
        batch = new_batch(session, BatchOrigin.MANUAL, [(job.fecha_inicial.year, job.fecha_inicial.month)])
        job.batch_id = batch.id
    batch.finished_at = None  # the batch reports again when this job finishes
    job.next_run_at = utcnow()


@router.post("/clients/{client_id}/months/{year}/{month}/retry", response_model=SyncResponse)
def retry_month(client_id: int, year: int, month: int = Path(ge=1, le=12),
                session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    """Retry every failed request of one client and month."""
    failed = month_progress(month_jobs(session, client_id, year, month)).error_job_ids
    for job_id in failed:
        _retry(session, session.get(SyncJob, job_id))
    session.commit()
    if failed and ctx.worker is not None:
        ctx.worker.wake()
    return SyncResponse(created=len(failed), skipped=[])


# ------------------------------------------------------------------ CFDIs


class CfdiRead(BaseModel):
    id: int
    client_id: int
    uuid: str
    direction: Direction
    tipo_comprobante: str | None
    serie: str | None
    folio: str | None
    fecha: datetime
    emisor_rfc: str
    emisor_nombre: str | None
    receptor_rfc: str
    receptor_nombre: str | None
    metodo_pago: str | None
    uso_cfdi: str | None
    moneda: str | None
    subtotal: Decimal | None
    iva_trasladado: Decimal | None
    iva_retenido: Decimal | None
    isr_retenido: Decimal | None
    total: Decimal | None
    estatus: str
    status_checked_at: datetime | None
    status_check_due: bool
    has_xml: bool
    # Complementos de pago only: amount paid and IVA of the paid invoices (their Total is always 0).
    monto_pagos: Decimal | None = None
    monto_declarado: Decimal | None = None
    iva_pagos: Decimal | None = None
    # PPD invoices only: what the downloaded complementos de pago have paid so far.
    pago_estado: str | None = None  # pagada / parcial / sin_pago
    pago_pagado: Decimal | None = None
    pago_saldo: Decimal | None = None
    # Complementos de pago only: when the payment was made (earliest FechaPago in it).
    pago_fecha: datetime | None = None
    # Complemento issued in another month whose payment falls in the month asked for.
    otro_periodo: bool = False


def _period_filter(q, year: int | None, month: int | None):
    if year and month:
        start, end = month_range(year, month)
        q = q.where(Cfdi.fecha >= start, Cfdi.fecha <= end)
    elif year:
        q = q.where(Cfdi.fecha >= datetime(year, 1, 1), Cfdi.fecha < datetime(year + 1, 1, 1))
    return q


# Pago (complemento de pago) and Nómina CFDIs, which the firm usually leaves out of the expense review.
PAGO_NOMINA = ("P", "N")


def _search_filter(query, q: str | None):
    if not q:
        return query
    like = f"%{q.strip()}%"
    return query.where(
        col(Cfdi.uuid).ilike(like) | col(Cfdi.emisor_rfc).ilike(like) | col(Cfdi.receptor_rfc).ilike(like)
        | col(Cfdi.emisor_nombre).ilike(like) | col(Cfdi.receptor_nombre).ilike(like)
    )


def _tipo_filter(q, sin_pagos_nomina: bool):
    if sin_pagos_nomina:
        q = q.where(col(Cfdi.tipo_comprobante).is_(None) | col(Cfdi.tipo_comprobante).not_in(PAGO_NOMINA))
    return q


@router.get("/cfdis", response_model=list[CfdiRead])
def list_cfdis(
    client_id: int,
    year: int | None = None,
    month: int | None = Query(None, ge=1, le=12),
    direction: Direction | None = None,
    q: str | None = Query(None, description="Busca en UUID, RFC o nombre"),
    sin_pagos_nomina: bool = False,
    limit: int = Query(2000, le=10000),
    session: Session = Depends(get_session),
):
    query = _tipo_filter(_period_filter(select(Cfdi).where(Cfdi.client_id == client_id), year, month), sin_pagos_nomina)
    if direction:
        query = query.where(Cfdi.direction == direction)
    query = _search_filter(query, q)
    rows = session.exec(query.order_by(col(Cfdi.fecha).desc()).limit(limit)).all()
    period_ids = {c.id for c in rows}
    if year and month and not sin_pagos_nomina:
        # Complementos issued in another month (usually by the 5th of the next one) for payments made in this
        # month: shown here too, marked, because this is the month whose IVA they affect.
        start, end = month_range(year, month)
        paid_here = select(PagoDocto.pago_cfdi_id).where(
            PagoDocto.client_id == client_id, PagoDocto.fecha_pago >= start, PagoDocto.fecha_pago <= end)
        # Same filters as the main query, without the period one.
        extra = select(Cfdi).where(Cfdi.client_id == client_id, Cfdi.tipo_comprobante == "P",
                                   col(Cfdi.id).in_(paid_here), ~((Cfdi.fecha >= start) & (Cfdi.fecha <= end)))
        if direction:
            extra = extra.where(Cfdi.direction == direction)
        rows = list(rows) + list(session.exec(_search_filter(extra, q).limit(limit)).all())
    pago_ids = [c.id for c in rows if c.tipo_comprobante == "P"]
    fechas = dict(session.exec(
        select(PagoDocto.pago_cfdi_id, func.min(PagoDocto.fecha_pago))
        .where(col(PagoDocto.pago_cfdi_id).in_(pago_ids)).group_by(PagoDocto.pago_cfdi_id)
    ).all()) if pago_ids else {}
    estados = estado_ppd(session, client_id, [c for c in rows if c.estatus != "cancelado"])
    out = []
    for c in rows:
        e = estados.get(c.uuid)
        out.append(CfdiRead(
            **c.model_dump(), has_xml=c.xml_path is not None,
            pago_estado=e.estado if e else None, pago_pagado=e.pagado if e else None, pago_saldo=e.saldo if e else None,
            pago_fecha=fechas.get(c.id), otro_periodo=c.id not in period_ids,
        ))
    # Newest first, placing the other month's complementos by their payment date.
    out.sort(key=lambda r: (r.pago_fecha if r.otro_periodo and r.pago_fecha else r.fecha), reverse=True)
    return out


class ClientMonthSummary(BaseModel):
    client_id: int
    rfc: str
    nombre: str
    efirma_status: str
    emitidos: int
    recibidos: int
    cancelados: int
    sin_xml: int
    estado: MonthState
    estado_detalle: str | None
    actualizado: datetime | None
    errores: int = 0  # failed requests, retryable even while others still run


@router.get("/cfdis/summary", response_model=list[ClientMonthSummary])
def monthly_summary(year: int, month: int = Query(ge=1, le=12), session: Session = Depends(get_session)):
    """Dashboard: one row per active client for the given month."""
    start, end = month_range(year, month)
    counts: dict[int, dict[str, int]] = {}
    rows = session.exec(
        select(Cfdi.client_id, Cfdi.direction, Cfdi.estatus, Cfdi.xml_path.is_(None), func.count())
        .where(Cfdi.fecha >= start, Cfdi.fecha <= end)
        .group_by(Cfdi.client_id, Cfdi.direction, Cfdi.estatus, Cfdi.xml_path.is_(None))
    ).all()
    for client_id, direction, estatus, no_xml, n in rows:
        c = counts.setdefault(client_id, {"emitidos": 0, "recibidos": 0, "cancelados": 0, "sin_xml": 0})
        c[direction] += n
        if estatus == "cancelado":
            c["cancelados"] += n
        elif no_xml:  # cancelled received CFDIs have no XML by design; not "missing"
            c["sin_xml"] += n

    jobs = jobs_by_client_month(session, start, end)
    out = []
    for client in session.exec(select(Client).where(Client.activo).order_by(Client.nombre)):
        p = month_progress(jobs.get((client.id, year, month), []))
        c = counts.get(client.id, {"emitidos": 0, "recibidos": 0, "cancelados": 0, "sin_xml": 0})
        out.append(ClientMonthSummary(
            client_id=client.id, rfc=client.rfc, nombre=client.nombre, efirma_status=client.efirma_status(),
            **c, estado=p.state, estado_detalle=p.detail, actualizado=p.updated_at, errores=len(p.error_job_ids),
        ))
    return out


class ClientMonth(BaseModel):
    month: int
    estado: MonthState
    estado_detalle: str | None
    actualizado: datetime | None
    errores: int = 0
    emitidos: int
    recibidos: int


@router.get("/clients/{client_id}/months", response_model=list[ClientMonth])
def client_months(client_id: int, year: int = Query(ge=2014, le=2100), session: Session = Depends(get_session)):
    """The 12 months of a year for one client: downloaded or not, and how many CFDIs."""
    if session.get(Client, client_id) is None:
        raise HTTPException(404, "Cliente no encontrado")
    start, end = datetime(year, 1, 1), datetime(year, 12, 31, 23, 59, 59)
    counts: dict[tuple[int, str], int] = {}
    for m, direction, n in session.exec(
        select(func.strftime("%m", Cfdi.fecha), Cfdi.direction, func.count())
        .where(Cfdi.client_id == client_id, Cfdi.fecha >= start, Cfdi.fecha <= end)
        .group_by(func.strftime("%m", Cfdi.fecha), Cfdi.direction)
    ):
        counts[(int(m), direction)] = n
    jobs = jobs_by_client_month(session, start, end, client_id)
    out = []
    for m in range(1, 13):
        p = month_progress(jobs.get((client_id, year, m), []))
        emitidos, recibidos = counts.get((m, "emitidos"), 0), counts.get((m, "recibidos"), 0)
        state = p.state
        if state == MonthState.SIN_DESCARGAR and (emitidos or recibidos):
            state = MonthState.LISTO  # imported XML: the month has data even without a download
        out.append(ClientMonth(month=m, estado=state, estado_detalle=p.detail, actualizado=p.updated_at,
                               errores=len(p.error_job_ids),
                               emitidos=emitidos, recibidos=recibidos))
    return out


def _build_export(
    session: Session, ctx: AppContext, client_id: int, year: int, month: int, sin_pagos_nomina: bool = False,
) -> tuple[Client, str, bytes]:
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Cliente no encontrado")
    q = _tipo_filter(_period_filter(select(Cfdi).where(Cfdi.client_id == client_id), year, month), sin_pagos_nomina)
    cfdis = list(session.exec(q.order_by(Cfdi.fecha)))
    period = f"{year}-{month:02d}"
    suffix = "_sin_pagos_nomina" if sin_pagos_nomina else ""
    estados = estado_ppd(session, client_id, [c for c in cfdis if c.estatus != "cancelado"])
    ppd = [(c, estados[c.uuid]) for c in cfdis if c.uuid in estados]
    # The Pagos sheet always goes: "sin pagos" only takes the complements out of Emitidos and Recibidos.
    pagos = pagos_del_periodo(session, client_id, *month_range(year, month))
    ids = {c.id for c in cfdis}
    otros = [] if sin_pagos_nomina else sorted(
        {p.complemento.id: p.complemento for p in pagos if p.complemento.id not in ids}.values(), key=lambda c: c.fecha)
    nomina, nomina_sin_xml = conceptos_del_periodo(cfdis, ctx.settings.cfdi_dir)
    data = build_workbook(client.rfc, client.nombre, period, cfdis, pagos=pagos, ppd=ppd, otros=otros,
                          nomina=nomina, nomina_sin_xml=nomina_sin_xml)
    return client, f"CFDI_{client.rfc}_{period}{suffix}.xlsx", data


@router.get("/cfdis/export")
def export_xlsx(
    client_id: int, year: int, month: int = Query(ge=1, le=12), sin_pagos_nomina: bool = False,
    session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx),
):
    _client, filename, data = _build_export(session, ctx, client_id, year, month, sin_pagos_nomina)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class PathResult(BaseModel):
    path: str


@router.post("/cfdis/export/open", response_model=PathResult)
def export_xlsx_and_open(
    client_id: int, year: int, month: int = Query(ge=1, le=12), sin_pagos_nomina: bool = False,
    session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx),
):
    """Desktop flow: write the workbook next to the client's XMLs and open it in Excel."""
    client, filename, data = _build_export(session, ctx, client_id, year, month, sin_pagos_nomina)
    path = ctx.settings.cfdi_dir / client.rfc / f"{year}" / f"{month:02d}" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    open_path(path)
    return PathResult(path=str(path))


@router.post("/clients/{client_id}/folder/open", response_model=PathResult)
def open_client_folder(client_id: int, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Cliente no encontrado")
    path = ctx.settings.cfdi_dir / client.rfc
    path.mkdir(parents=True, exist_ok=True)
    open_path(path)
    return PathResult(path=str(path))


def _xml_file(session: Session, ctx: AppContext, cfdi_id: int):
    cfdi = session.get(Cfdi, cfdi_id)
    if cfdi is None or cfdi.xml_path is None:
        raise HTTPException(404, "XML no disponible")
    base = ctx.settings.cfdi_dir.resolve()
    path = (base / cfdi.xml_path).resolve()
    if not path.is_relative_to(base) or not path.exists():
        raise HTTPException(404, "XML no disponible")
    return cfdi, path


@router.post("/cfdis/{cfdi_id}/xml/reveal", response_model=PathResult)
def reveal_xml(cfdi_id: int, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    """Desktop flow: show the XML selected in Finder / Explorer."""
    _cfdi, path = _xml_file(session, ctx, cfdi_id)
    reveal_path(path)
    return PathResult(path=str(path))


@router.get("/cfdis/{cfdi_id}/xml")
def download_xml(cfdi_id: int, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    cfdi, path = _xml_file(session, ctx, cfdi_id)
    return FileResponse(path, media_type="application/xml", filename=f"{cfdi.uuid}.xml")


# ------------------------------------------------------------------ status verification


class VerifyResult(BaseModel):
    queued: int


@router.post("/cfdis/verify", response_model=VerifyResult)
def verify_status(
    client_id: int, year: int, month: int = Query(ge=1, le=12),
    session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx),
):
    """Queue every non-cancelled CFDI of the month for an immediate check against SAT."""
    q = _period_filter(select(Cfdi).where(Cfdi.client_id == client_id, Cfdi.estatus != "cancelado"), year, month)
    rows = session.exec(q).all()
    for c in rows:
        c.status_check_due = True
    session.commit()
    if ctx.worker is not None:
        ctx.worker.wake()
    return VerifyResult(queued=len(rows))


class CancellationAlert(BaseModel):
    id: int
    cfdi_id: int
    client_id: int
    client_rfc: str
    client_nombre: str
    uuid: str
    direction: Direction
    fecha: datetime
    contraparte_rfc: str
    contraparte_nombre: str | None
    total: Decimal | None
    source: StatusSource
    detected_at: datetime


@router.get("/alerts/cancellations", response_model=list[CancellationAlert])
def cancellation_alerts(session: Session = Depends(get_session)):
    """CFDIs that became cancelled after Contadesk had them as vigente, not yet reviewed."""
    rows = session.exec(
        select(CfdiStatusEvent, Cfdi, Client)
        .join(Cfdi, Cfdi.id == CfdiStatusEvent.cfdi_id)
        .join(Client, Client.id == CfdiStatusEvent.client_id)
        .where(CfdiStatusEvent.new_status == "cancelado", col(CfdiStatusEvent.acknowledged_at).is_(None))
        .order_by(col(CfdiStatusEvent.detected_at).desc())
    ).all()
    out = []
    for ev, c, client in rows:
        emitido = c.direction == Direction.EMITIDOS
        out.append(CancellationAlert(
            id=ev.id, cfdi_id=c.id, client_id=client.id, client_rfc=client.rfc, client_nombre=client.nombre,
            uuid=c.uuid, direction=c.direction, fecha=c.fecha,
            contraparte_rfc=c.receptor_rfc if emitido else c.emisor_rfc,
            contraparte_nombre=c.receptor_nombre if emitido else c.emisor_nombre,
            total=c.total, source=ev.source, detected_at=ev.detected_at,
        ))
    return out


class AckRequest(BaseModel):
    ids: list[int] | None = None  # None = all pending


@router.post("/alerts/cancellations/ack")
def acknowledge_cancellations(req: AckRequest, session: Session = Depends(get_session)):
    q = select(CfdiStatusEvent).where(col(CfdiStatusEvent.acknowledged_at).is_(None))
    if req.ids is not None:
        q = q.where(col(CfdiStatusEvent.id).in_(req.ids))
    events = session.exec(q).all()
    now = utcnow()
    for ev in events:
        ev.acknowledged_at = now
    session.commit()
    return {"acknowledged": len(events)}


@router.post("/demo/cancel")
def demo_cancel(client_id: int | None = None, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    """Demo mode only: make the fake SAT report one vigente CFDI as cancelled."""
    if ctx.settings.sat_mode != "fake" or not hasattr(ctx.gateway, "cancelled"):
        raise HTTPException(403, "Solo disponible en modo demostración")
    q = select(Cfdi).where(Cfdi.estatus == "vigente", col(Cfdi.uuid).not_in(ctx.gateway.cancelled))
    if client_id:
        q = q.where(Cfdi.client_id == client_id)
    cfdi = session.exec(q.order_by(func.random()).limit(1)).first()
    if cfdi is None:
        raise HTTPException(404, "No hay CFDIs vigentes para simular una cancelación")
    ctx.gateway.cancelled.add(cfdi.uuid)
    client = session.get(Client, cfdi.client_id)
    return {"uuid": cfdi.uuid, "client": client.nombre, "fecha": cfdi.fecha, "total": cfdi.total}


@router.post("/demo/sat-outage")
def demo_sat_outage(requests: int = Query(24, ge=1, le=500), ctx: AppContext = Depends(get_ctx)):
    """Demo mode only: the fake SAT fails the next requests with "Error no controlado", as the real one does."""
    if ctx.settings.sat_mode != "fake" or not hasattr(ctx.gateway, "outages"):
        raise HTTPException(403, "Solo disponible en modo demostración")
    ctx.gateway.outages = requests
    return {"outages": requests}


class ImportResult(BaseModel):
    imported: int
    new: int
    errors: list[str]


@router.post("/clients/{client_id}/cfdis/import", response_model=ImportResult)
async def import_files(
    client_id: int,
    files: list[UploadFile] = File(..., description="XML sueltos o .zip con XML"),
    session: Session = Depends(get_session),
    ctx: AppContext = Depends(get_ctx),
):
    """Manual fallback when SAT is down: drop XMLs or zips you already have."""
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Cliente no encontrado")
    imported = new = 0
    errors: list[str] = []
    for f in files:
        data = await f.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            errors.append(f"{f.filename}: archivo demasiado grande")
            continue
        name = (f.filename or "").lower()
        members = list(iter_zip(data, (".xml",))) if name.endswith(".zip") else [(f.filename, data)]
        for member_name, xml in members:
            try:
                new += int(save_cfdi_xml(session, ctx.settings.cfdi_dir, client, xml, source="manual"))
                imported += 1
            except CfdiParseError as e:
                errors.append(f"{member_name}: {e}")
    session.commit()
    return ImportResult(imported=imported, new=new, errors=errors[:200])


# ------------------------------------------------------------------ schedule and notices


class ScheduleDay(BaseModel):
    day: int = Field(ge=1, le=28)  # every month has it
    current: bool = False  # also download this month so far


class WeeklyRun(BaseModel):
    enabled: bool = False
    weekday: int = Field(0, ge=0, le=6)


class Schedule(BaseModel):
    enabled: bool = True
    hour: int = Field(DEFAULT_SCHEDULE["hour"], ge=0, le=23)
    days: list[ScheduleDay]
    weekly: WeeklyRun = WeeklyRun()


class ScheduleRun(BaseModel):
    id: int
    slot: str | None
    periods: str
    created_at: datetime
    finished_at: datetime | None


class ScheduleRead(Schedule):
    next_run_at: datetime | None  # local time
    recent: list[ScheduleRun]


def _schedule_read(session: Session, cfg: dict) -> ScheduleRead:
    recent = session.exec(
        select(SyncBatch).where(SyncBatch.origin == BatchOrigin.PROGRAMADA).order_by(col(SyncBatch.id).desc()).limit(5)
    ).all()
    return ScheduleRead(
        **Schedule(**cfg).model_dump(), next_run_at=next_run(cfg),
        recent=[ScheduleRun(**b.model_dump(include={"id", "slot", "periods", "created_at", "finished_at"})) for b in recent],
    )


@router.get("/schedule", response_model=ScheduleRead)
def read_schedule(session: Session = Depends(get_session)):
    return _schedule_read(session, get_schedule(session))


@router.put("/schedule", response_model=ScheduleRead)
def update_schedule(body: Schedule, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    days = sorted({d.day: d for d in body.days}.values(), key=lambda d: d.day)
    cfg = set_schedule(session, {**body.model_dump(), "days": [d.model_dump() for d in days]})
    if ctx.worker is not None:
        ctx.worker.wake()
    return _schedule_read(session, cfg)


class NotificationRead(BaseModel):
    id: int
    created_at: datetime
    level: NoticeLevel
    title: str
    body: str
    client_id: int | None
    batch_id: int | None
    read_at: datetime | None


@router.get("/notifications", response_model=list[NotificationRead])
def list_notifications(limit: int = Query(100, le=500), session: Session = Depends(get_session)):
    rows = session.exec(select(Notification).order_by(col(Notification.id).desc()).limit(limit)).all()
    return [NotificationRead(**n.model_dump()) for n in rows]


class UnreadCount(BaseModel):
    unread: int
    errors: int  # unread notices of level error


@router.get("/notifications/unread", response_model=UnreadCount)
def unread_notifications(session: Session = Depends(get_session)):
    rows = session.exec(
        select(Notification.level, func.count()).where(col(Notification.read_at).is_(None)).group_by(Notification.level)
    ).all()
    counts = dict(rows)
    return UnreadCount(unread=sum(counts.values()), errors=counts.get(NoticeLevel.ERROR, 0))


class MarkRead(BaseModel):
    ids: list[int] | None = None  # None = all


@router.post("/notifications/read", response_model=UnreadCount)
def mark_notifications_read(body: MarkRead, session: Session = Depends(get_session)):
    q = select(Notification).where(col(Notification.read_at).is_(None))
    if body.ids is not None:
        q = q.where(col(Notification.id).in_(body.ids))
    now = utcnow()
    for n in session.exec(q):
        n.read_at = now
    session.commit()
    return unread_notifications(session)
