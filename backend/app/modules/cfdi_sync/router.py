from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import Session, col, select

from app.context import AppContext, get_ctx, get_session
from app.core.desktop import open_path, reveal_path
from app.core.models import Client
from app.db import utcnow
from app.modules.cfdi_sync.engine import PermanentJobError, SessionCache, month_range
from app.modules.cfdi_sync.export import build_workbook
from app.modules.cfdi_sync.models import (
    ACTIVE_STATUSES, Cfdi, CfdiStatusEvent, Direction, JobKind, JobStatus, StatusSource, SyncJob,
)
from app.modules.cfdi_sync.parser import CfdiParseError
from app.modules.cfdi_sync.store import iter_zip, save_cfdi_xml

router = APIRouter(tags=["cfdi"])
log = logging.getLogger(__name__)

MAX_UPLOAD = 200 * 1024 * 1024


# ------------------------------------------------------------------ sync jobs


class SyncRequest(BaseModel):
    year: int = Field(ge=2014, le=2100)
    month: int = Field(ge=1, le=12)
    client_ids: list[int] | None = None  # None = all active clients
    directions: list[Direction] = [Direction.EMITIDOS, Direction.RECIBIDOS]
    include_metadata: bool = True  # needed to know vigente/cancelado


class SyncResponse(BaseModel):
    created: int
    skipped: list[dict]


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
    start, end = month_range(req.year, req.month)
    if start > utcnow():
        raise HTTPException(422, "No se puede descargar un periodo futuro")
    q = select(Client).where(Client.activo)
    if req.client_ids:
        q = q.where(col(Client.id).in_(req.client_ids))
    kinds = [JobKind.CFDI] + ([JobKind.METADATA] if req.include_metadata else [])

    created, skipped = 0, []
    for client in session.exec(q):
        status = client.efirma_status()
        if ctx.gateway.requires_efirma and status in ("sin_efirma", "vencida"):
            skipped.append({"client_id": client.id, "rfc": client.rfc, "reason": f"e.firma: {status}"})
            continue
        for direction in req.directions:
            for kind in kinds:
                active = session.exec(select(SyncJob).where(
                    SyncJob.client_id == client.id, SyncJob.direction == direction, SyncJob.kind == kind,
                    SyncJob.fecha_inicial == start, col(SyncJob.status).in_(ACTIVE_STATUSES),
                )).first()
                if active:
                    continue
                session.add(SyncJob(client_id=client.id, direction=direction, kind=kind,
                                    fecha_inicial=start, fecha_final=end))
                created += 1
    session.commit()
    if ctx.worker is not None:
        ctx.worker.wake()
    return SyncResponse(created=created, skipped=skipped)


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
    # Resume from where it failed: if packages were known, keep downloading them.
    job.status = JobStatus.DESCARGANDO if job.packages and job.packages_done < len(job.packages) else JobStatus.PENDIENTE
    if job.status == JobStatus.PENDIENTE:
        job.sat_request_id, job.polls = None, 0
    job.attempts, job.message, job.finished_at = 0, "Reintento solicitado", None
    job.next_run_at = utcnow()
    session.commit()
    session.refresh(job)
    if ctx.worker is not None:
        ctx.worker.wake()
    return _job_read(job, session.get(Client, job.client_id))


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


def _period_filter(q, year: int | None, month: int | None):
    if year and month:
        start, end = month_range(year, month)
        q = q.where(Cfdi.fecha >= start, Cfdi.fecha <= end)
    elif year:
        q = q.where(Cfdi.fecha >= datetime(year, 1, 1), Cfdi.fecha < datetime(year + 1, 1, 1))
    return q


@router.get("/cfdis", response_model=list[CfdiRead])
def list_cfdis(
    client_id: int,
    year: int | None = None,
    month: int | None = Query(None, ge=1, le=12),
    direction: Direction | None = None,
    q: str | None = Query(None, description="Busca en UUID, RFC o nombre"),
    limit: int = Query(2000, le=10000),
    session: Session = Depends(get_session),
):
    query = _period_filter(select(Cfdi).where(Cfdi.client_id == client_id), year, month)
    if direction:
        query = query.where(Cfdi.direction == direction)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            col(Cfdi.uuid).ilike(like) | col(Cfdi.emisor_rfc).ilike(like) | col(Cfdi.receptor_rfc).ilike(like)
            | col(Cfdi.emisor_nombre).ilike(like) | col(Cfdi.receptor_nombre).ilike(like)
        )
    rows = session.exec(query.order_by(col(Cfdi.fecha).desc()).limit(limit)).all()
    return [CfdiRead(**c.model_dump(), has_xml=c.xml_path is not None) for c in rows]


class ClientMonthSummary(BaseModel):
    client_id: int
    rfc: str
    nombre: str
    efirma_status: str
    emitidos: int
    recibidos: int
    cancelados: int
    sin_xml: int
    last_sync_status: JobStatus | None
    last_sync_at: datetime | None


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

    out = []
    for client in session.exec(select(Client).where(Client.activo).order_by(Client.nombre)):
        last = session.exec(
            select(SyncJob).where(SyncJob.client_id == client.id, SyncJob.fecha_inicial == start)
            .order_by(col(SyncJob.updated_at).desc())
        ).first()
        c = counts.get(client.id, {"emitidos": 0, "recibidos": 0, "cancelados": 0, "sin_xml": 0})
        out.append(ClientMonthSummary(
            client_id=client.id, rfc=client.rfc, nombre=client.nombre, efirma_status=client.efirma_status(),
            **c, last_sync_status=last.status if last else None, last_sync_at=last.updated_at if last else None,
        ))
    return out


def _build_export(session: Session, client_id: int, year: int, month: int) -> tuple[Client, str, bytes]:
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Cliente no encontrado")
    q = _period_filter(select(Cfdi).where(Cfdi.client_id == client_id), year, month)
    cfdis = list(session.exec(q.order_by(Cfdi.fecha)))
    period = f"{year}-{month:02d}"
    return client, f"CFDI_{client.rfc}_{period}.xlsx", build_workbook(client.rfc, client.nombre, period, cfdis)


@router.get("/cfdis/export")
def export_xlsx(client_id: int, year: int, month: int = Query(ge=1, le=12), session: Session = Depends(get_session)):
    _client, filename, data = _build_export(session, client_id, year, month)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class PathResult(BaseModel):
    path: str


@router.post("/cfdis/export/open", response_model=PathResult)
def export_xlsx_and_open(
    client_id: int, year: int, month: int = Query(ge=1, le=12),
    session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx),
):
    """Desktop flow: write the workbook next to the client's XMLs and open it in Excel."""
    client, filename, data = _build_export(session, client_id, year, month)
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
