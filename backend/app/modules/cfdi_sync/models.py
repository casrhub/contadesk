from __future__ import annotations

import json

from decimal import Decimal
from enum import StrEnum

from sqlalchemy import UniqueConstraint
from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel

from app.db import DecimalText, utcnow


class Direction(StrEnum):
    EMITIDOS = "emitidos"
    RECIBIDOS = "recibidos"


class JobKind(StrEnum):
    CFDI = "cfdi"  # the XML files
    METADATA = "metadata"  # one row per CFDI incl. vigente/cancelado status


class JobStatus(StrEnum):
    PENDIENTE = "pendiente"  # not yet sent to SAT
    SOLICITADO = "solicitado"  # SAT accepted the request; polling until packages are ready
    DESCARGANDO = "descargando"  # downloading and processing packages
    COMPLETADO = "completado"
    SIN_RESULTADOS = "sin_resultados"  # SAT found no CFDIs for that period
    ERROR = "error"  # gave up; can be retried by the user


ACTIVE_STATUSES = (JobStatus.PENDIENTE, JobStatus.SOLICITADO, JobStatus.DESCARGANDO)


class SyncJob(SQLModel, table=True):
    """One SAT bulk-download request: client × direction × kind × period.

    Every state change is persisted, so closing the app mid-download resumes where it left off.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    direction: Direction
    kind: JobKind
    fecha_inicial: NaiveDatetime
    fecha_final: NaiveDatetime
    status: JobStatus = Field(default=JobStatus.PENDIENTE, index=True)
    sat_request_id: str | None = None
    packages_json: str = "[]"
    packages_done: int = 0
    sat_count: int = 0  # NumeroCFDIs reported by SAT
    processed: int = 0
    new: int = 0
    attempts: int = 0  # consecutive failures
    sat_outages: int = 0
    # When SAT's verification first reported each stage: how long a request waits in SAT's queue
    # (aceptada) versus how long SAT takes to build its packages (en proceso).
    sat_en_proceso_at: NaiveDatetime | None = None
    sat_terminada_at: NaiveDatetime | None = None  # times SAT failed the request on its side ("Error no controlado"); retried later
    batch_id: int | None = Field(default=None, foreign_key="syncbatch.id", index=True)
    polls: int = 0
    sat_requests: int = 0  # requests sent to SAT for this job (each one counts against SAT's limits)
    next_run_at: NaiveDatetime = Field(default_factory=utcnow, index=True)
    message: str | None = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: NaiveDatetime | None = None

    @property
    def packages(self) -> list[str]:
        return json.loads(self.packages_json)

    @packages.setter
    def packages(self, value: list[str]) -> None:
        self.packages_json = json.dumps(value)


class BatchOrigin(StrEnum):
    MANUAL = "manual"  # someone clicked Descargar
    PROGRAMADA = "programada"  # the automatic schedule (days 1, 6, 12…)


class SyncBatch(SQLModel, table=True):
    """The jobs started together, by a person or by the schedule. One notice when they all finish."""

    id: int | None = Field(default=None, primary_key=True)
    origin: BatchOrigin = BatchOrigin.MANUAL
    slot: str | None = Field(default=None, index=True)  # schedule slot, e.g. "2026-12-d6"; None for manual
    periods: str = ""  # "2026-11,2026-12"
    rango: str | None = None  # exact dates when not whole months: "2026-11-10,2026-11-20"
    skipped_json: str = "[]"  # clients left out (e.firma missing or expired)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: NaiveDatetime | None = None
    outage_notified: bool = False


class AppSetting(SQLModel, table=True):
    """Small JSON settings edited from the app (e.g. the download schedule)."""

    key: str = Field(primary_key=True)
    value_json: str = "{}"


class NoticeLevel(StrEnum):
    INFO = "info"
    OK = "ok"
    WARN = "warn"
    ERROR = "error"


class Notification(SQLModel, table=True):
    """An entry in the Avisos tab."""

    id: int | None = Field(default=None, primary_key=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow, index=True)
    level: NoticeLevel = NoticeLevel.INFO
    title: str
    body: str = ""
    client_id: int | None = Field(default=None, foreign_key="client.id")
    batch_id: int | None = Field(default=None, foreign_key="syncbatch.id")
    dedupe_key: str | None = Field(default=None, index=True)  # one notice per key, e.g. an expiring e.firma
    read_at: NaiveDatetime | None = Field(default=None, index=True)


class Cfdi(SQLModel, table=True):
    """A CFDI seen from one client's point of view.

    The same UUID can appear twice when two clients of the firm invoice each other,
    once as "emitidos" for one and once as "recibidos" for the other.
    """

    __table_args__ = (UniqueConstraint("client_id", "uuid"),)

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    uuid: str = Field(index=True)
    direction: Direction
    version: str | None = None
    tipo_comprobante: str | None = None  # I, E, P, N, T
    serie: str | None = None
    folio: str | None = None
    fecha: NaiveDatetime = Field(index=True)
    fecha_timbrado: NaiveDatetime | None = None
    emisor_rfc: str
    emisor_nombre: str | None = None
    emisor_regimen: str | None = None
    receptor_rfc: str
    receptor_nombre: str | None = None
    receptor_regimen: str | None = None
    uso_cfdi: str | None = None
    metodo_pago: str | None = None  # PUE / PPD
    forma_pago: str | None = None
    moneda: str | None = None
    tipo_cambio: Decimal | None = Field(default=None, sa_type=DecimalText)
    subtotal: Decimal | None = Field(default=None, sa_type=DecimalText)
    descuento: Decimal | None = Field(default=None, sa_type=DecimalText)
    total: Decimal | None = Field(default=None, sa_type=DecimalText)
    iva_trasladado: Decimal | None = Field(default=None, sa_type=DecimalText)
    ieps_trasladado: Decimal | None = Field(default=None, sa_type=DecimalText)
    iva_retenido: Decimal | None = Field(default=None, sa_type=DecimalText)
    isr_retenido: Decimal | None = Field(default=None, sa_type=DecimalText)
    implocal_nombre: str | None = None  # local tax names, e.g. "ISH"
    implocal_trasladado: Decimal | None = Field(default=None, sa_type=DecimalText)
    implocal_retenido: Decimal | None = Field(default=None, sa_type=DecimalText)
    # Complementos de pago only (their Total is 0): amount applied to invoices, the Monto the
    # complement declares (can be higher), and IVA of the paid invoices.
    monto_pagos: Decimal | None = Field(default=None, sa_type=DecimalText)
    monto_declarado: Decimal | None = Field(default=None, sa_type=DecimalText)
    iva_pagos: Decimal | None = Field(default=None, sa_type=DecimalText)
    parser_version: int = 0  # PARSER_VERSION that read the XML; older rows get re-read
    estatus: str = "desconocido"  # vigente / cancelado / desconocido (until metadata arrives)
    fecha_cancelacion: NaiveDatetime | None = None
    xml_path: str | None = None  # relative to data_dir/cfdi; None = known from metadata only
    source: str = "sat"  # sat / manual
    updated_at: NaiveDatetime = Field(default_factory=utcnow)

    # Status verification (cancellations can happen months after issue)
    status_checked_at: NaiveDatetime | None = None
    status_check_due: bool = False  # verify on the next worker pass (manual request or import)


class StatusSource(StrEnum):
    VERIFICACION = "verificacion"  # SAT CFDI status service, checked by Contadesk
    DESCARGA = "descarga"  # metadata of a new monthly download


class CfdiStatusEvent(SQLModel, table=True):
    """A status change noticed after the CFDI was already known (e.g. vigente -> cancelado)."""

    id: int | None = Field(default=None, primary_key=True)
    cfdi_id: int = Field(foreign_key="cfdi.id", index=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    old_status: str
    new_status: str
    source: StatusSource
    detected_at: NaiveDatetime = Field(default_factory=utcnow, index=True)
    acknowledged_at: NaiveDatetime | None = Field(default=None, index=True)


class PagoDocto(SQLModel, table=True):
    """One invoice paid by a complemento de pagos (a DoctoRelacionado).

    Links a PPD invoice to its payments, which usually arrive in later months.
    Rows are rebuilt from the payment CFDI's XML every time it is saved or re-read.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    pago_cfdi_id: int = Field(foreign_key="cfdi.id", index=True)  # the tipo P CFDI
    docto_uuid: str = Field(index=True)  # the paid invoice
    docto_serie: str | None = None
    docto_folio: str | None = None
    fecha_pago: NaiveDatetime | None = None
    forma_pago: str | None = None
    moneda_pago: str | None = None
    moneda_docto: str | None = None
    num_parcialidad: int | None = None
    saldo_anterior: Decimal | None = Field(default=None, sa_type=DecimalText)
    pagado: Decimal | None = Field(default=None, sa_type=DecimalText)
    saldo_insoluto: Decimal | None = Field(default=None, sa_type=DecimalText)
    iva_base: Decimal | None = Field(default=None, sa_type=DecimalText)
    iva_trasladado: Decimal | None = Field(default=None, sa_type=DecimalText)
    iva_retenido: Decimal | None = Field(default=None, sa_type=DecimalText)
    isr_retenido: Decimal | None = Field(default=None, sa_type=DecimalText)
