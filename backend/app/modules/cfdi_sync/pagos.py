"""Linking PPD invoices to the complementos de pago that pay them.

A PPD invoice is paid later, often in another month, and its IVA counts when the payment
arrives. Payments are matched by the invoice UUID (IdDocumento) across all downloaded months.
Cancelled payment CFDIs are ignored.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlmodel import Session, col, select

from app.modules.cfdi_sync.models import Cfdi, PagoDocto

PAID_TOLERANCE = Decimal("0.01")  # rounding between issuers


@dataclass
class EstadoPago:
    estado: str  # pagada / parcial / sin_pago
    pagado: Decimal
    saldo: Decimal | None
    pagos: int
    ultimo_pago: datetime | None


def _live_pagos(session: Session, client_id: int):
    """PagoDocto rows of this client whose payment CFDI is not cancelled, with that CFDI."""
    return (
        select(PagoDocto, Cfdi)
        .join(Cfdi, col(Cfdi.id) == col(PagoDocto.pago_cfdi_id))
        .where(PagoDocto.client_id == client_id, Cfdi.estatus != "cancelado")
    )


def estado_ppd(session: Session, client_id: int, invoices: list[Cfdi]) -> dict[str, EstadoPago]:
    """Payment status of each PPD invoice in `invoices`, keyed by UUID."""
    ppd = {c.uuid: c for c in invoices if c.metodo_pago == "PPD" and c.tipo_comprobante in ("I", None)}
    if not ppd:
        return {}
    rows = session.exec(_live_pagos(session, client_id).where(col(PagoDocto.docto_uuid).in_(list(ppd)))).all()
    by_uuid: dict[str, list[PagoDocto]] = {}
    for p, _ in rows:
        by_uuid.setdefault(p.docto_uuid, []).append(p)

    out = {}
    for uuid, inv in ppd.items():
        pagos = by_uuid.get(uuid, [])
        if not pagos:
            out[uuid] = EstadoPago("sin_pago", Decimal(0), inv.total, 0, None)
            continue
        pagado = sum((p.pagado or Decimal(0) for p in pagos), Decimal(0))
        # Remaining balance as stated by the most recent installment.
        last = max(pagos, key=lambda p: (p.num_parcialidad or 0, p.fecha_pago or datetime.min))
        saldo = last.saldo_insoluto
        if saldo is None and inv.total is not None:
            saldo = inv.total - pagado
        estado = "pagada" if saldo is not None and saldo <= PAID_TOLERANCE else "parcial"
        fechas = [p.fecha_pago for p in pagos if p.fecha_pago]
        out[uuid] = EstadoPago(estado, pagado, saldo, len(pagos), max(fechas) if fechas else None)
    return out


@dataclass
class PagoRow:
    pago: PagoDocto
    complemento: Cfdi  # the tipo P CFDI
    factura: Cfdi | None  # the paid invoice, when it has been downloaded


def pagos_del_periodo(session: Session, client_id: int, start: datetime, end: datetime) -> list[PagoRow]:
    """Payments made in the period (by FechaPago), wherever their complement was issued.

    A complement can be issued up to the 5th of the following month, so a month's payments
    are only complete once the next month is downloaded too.
    """
    q = _live_pagos(session, client_id).where(
        (col(PagoDocto.fecha_pago) >= start) & (col(PagoDocto.fecha_pago) <= end)
        | col(PagoDocto.fecha_pago).is_(None) & (col(Cfdi.fecha) >= start) & (col(Cfdi.fecha) <= end)
    )
    rows = session.exec(q).all()
    uuids = list({p.docto_uuid for p, _ in rows})
    facturas = {
        c.uuid: c for c in session.exec(
            select(Cfdi).where(Cfdi.client_id == client_id, col(Cfdi.uuid).in_(uuids))
        )
    } if uuids else {}
    out = [PagoRow(p, comp, facturas.get(p.docto_uuid)) for p, comp in rows]
    out.sort(key=lambda r: (r.complemento.direction, r.pago.fecha_pago or r.complemento.fecha))
    return out
