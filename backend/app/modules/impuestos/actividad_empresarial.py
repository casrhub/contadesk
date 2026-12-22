"""Provisional ISR and monthly IVA of a persona física with actividades empresariales (régimen 612).

Both taxes follow cash flow: income when collected and deductions when paid (arts. 102, 105 and 106
LISR; art. 1-B LIVA). So a month's figures come from:

- PUE invoices dated in the month (paid when issued),
- payments of PPD invoices made in the month, read from complementos de pago (by FechaPago),
- credit notes (tipo E, PUE) subtracting.

Contadesk suggests which expenses count and says why; the accountant decides (AjusteDeduccion).
Everything is a draft for the accountant to review, not a filed return.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlmodel import Session, col, select

from app.modules.cfdi_sync.catalogs import REGIMEN_FISCAL
from app.modules.cfdi_sync.engine import month_range
from app.modules.cfdi_sync.models import Cfdi, Direction
from app.modules.cfdi_sync.pagos import pagos_del_periodo
from app.modules.cfdi_sync.progress import MonthState, month_jobs, month_progress
from app.modules.impuestos.models import AjusteDeduccion, PerfilFiscal
from app.modules.impuestos.tarifas import isr_tarifa

ZERO = Decimal("0")
CASH_LIMIT = Decimal("2000")  # art. 27 fr. III LISR: cash payments above this are not deductible
LARGE_EXPENSE = Decimal("20000")  # expenses this big get a "Revisar" until the accountant decides
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre"]


def _d(v) -> Decimal:
    return Decimal(v) if v is not None else ZERO


@dataclass
class Linea:
    """One income or expense line: a PUE invoice, a credit note, or one payment of a PPD invoice."""

    clave: str
    fecha: datetime
    tipo: str  # "factura" | "nota de crédito" | "pago"
    uuid: str  # the invoice (for a payment, the paid invoice)
    complemento_uuid: str | None
    rfc: str
    nombre: str | None
    base: Decimal  # without IVA
    iva: Decimal
    iva_retenido: Decimal
    isr_retenido: Decimal
    uso_cfdi: str | None = None
    incluido: bool = True
    sugerido: bool = True  # Contadesk's suggestion, before the accountant's decision
    motivo: str | None = None  # why Contadesk suggests leaving it out
    nota: str | None = None  # the accountant's note
    ajustado: bool = False
    aviso: str | None = None  # data caveat (e.g. paid invoice not downloaded)
    revisar: str | None = None  # counted, but worth the accountant confirming (large amounts)


@dataclass
class Mes:
    month: int
    activo: bool
    ingresos: Decimal = ZERO
    ingresos_acumulados: Decimal = ZERO
    deducciones: Decimal = ZERO
    deducciones_acumuladas: Decimal = ZERO
    base: Decimal = ZERO
    perdida: Decimal = ZERO  # deductions above income, accumulated
    tramo_limite_inferior: Decimal | None = None
    tramo_cuota_fija: Decimal | None = None
    tramo_tasa: Decimal | None = None
    isr_causado: Decimal = ZERO
    pagos_provisionales_previos: Decimal = ZERO
    isr_retenido: Decimal = ZERO
    isr_retenido_acumulado: Decimal = ZERO
    isr_a_cargo: Decimal = ZERO
    isr_retenciones_excedentes: Decimal = ZERO  # withheld above the tax: nothing to pay
    iva_trasladado: Decimal = ZERO
    iva_retenido: Decimal = ZERO
    iva_acreditable: Decimal = ZERO
    iva_saldo_favor_previo: Decimal = ZERO
    iva_a_cargo: Decimal = ZERO
    iva_saldo_favor: Decimal = ZERO  # balance carried to next month
    avisos: list[str] = field(default_factory=list)


def _fx(c: Cfdi) -> Decimal:
    return _d(c.tipo_cambio) if c.moneda not in (None, "MXN", "XXX") and c.tipo_cambio else Decimal(1)


def _invoice_line(c: Cfdi, sign: int, counterpart_is_emisor: bool) -> Linea:
    fx = _fx(c)
    base = _d(c.subtotal) - _d(c.descuento)
    if counterpart_is_emisor:
        # An expense's IEPS can't be credited by someone who doesn't charge IEPS: it is part of the cost.
        base += _d(c.ieps_trasladado)
    return Linea(
        clave=c.uuid, fecha=c.fecha, tipo="nota de crédito" if sign < 0 else "factura", uuid=c.uuid,
        complemento_uuid=None,
        rfc=c.emisor_rfc if counterpart_is_emisor else c.receptor_rfc,
        nombre=c.emisor_nombre if counterpart_is_emisor else c.receptor_nombre,
        base=sign * base * fx, iva=sign * _d(c.iva_trasladado) * fx,
        iva_retenido=sign * _d(c.iva_retenido) * fx, isr_retenido=sign * _d(c.isr_retenido) * fx,
        uso_cfdi=c.uso_cfdi,
    )


def _lines(session: Session, client_id: int, direction: Direction, year: int,
           month: int) -> list[tuple[Linea, Cfdi | None]]:
    """Lines of the month with the invoice behind each (None when the paid invoice isn't downloaded)."""
    start, end = month_range(year, month)
    out: list[tuple[Linea, Cfdi | None]] = []
    invoices = session.exec(select(Cfdi).where(
        Cfdi.client_id == client_id, Cfdi.direction == direction, Cfdi.estatus != "cancelado",
        Cfdi.fecha >= start, Cfdi.fecha <= end, Cfdi.metodo_pago == "PUE",
        col(Cfdi.tipo_comprobante).in_(["I", "E"]),
    ).order_by(Cfdi.fecha)).all()
    emisor = direction == Direction.RECIBIDOS
    for c in invoices:
        line = _invoice_line(c, -1 if c.tipo_comprobante == "E" else 1, emisor)
        line.aviso = None if c.xml_path else "Solo se tiene la lista del SAT, sin XML: faltan los impuestos"
        out.append((line, c))
    for row in pagos_del_periodo(session, client_id, start, end):
        if row.complemento.direction != direction:
            continue
        p, comp, factura = row.pago, row.complemento, row.factura
        aviso = None if factura else "La factura pagada no está descargada (es de otro mes)"
        if p.moneda_docto not in (None, "MXN"):
            aviso = f"Pago en {p.moneda_docto}: revisar la conversión"
        out.append((Linea(
            clave=f"{comp.uuid}:{p.docto_uuid}", fecha=p.fecha_pago or comp.fecha, tipo="pago", uuid=p.docto_uuid,
            complemento_uuid=comp.uuid, rfc=comp.emisor_rfc if emisor else comp.receptor_rfc,
            nombre=comp.emisor_nombre if emisor else comp.receptor_nombre,
            base=_d(p.iva_base) if p.iva_base is not None else _d(p.pagado), iva=_d(p.iva_trasladado),
            iva_retenido=_d(p.iva_retenido), isr_retenido=_d(p.isr_retenido),
            uso_cfdi=factura.uso_cfdi if factura else None, aviso=aviso,
        ), factura))
    out.sort(key=lambda lc: lc[0].fecha)
    return out


def _suggest(line: Linea, invoice: Cfdi | None, regimen: str) -> str | None:
    """Why an expense should be left out of the provisional payment, or None to include it."""
    uso = line.uso_cfdi or ""
    if uso in ("S01", "CP01"):
        return f"Uso {uso}: sin efectos fiscales"
    if uso.startswith("D"):
        return f"Deducción personal (uso {uso}): se aplica en la declaración anual, no en el pago provisional"
    if invoice is not None and invoice.receptor_regimen and invoice.receptor_regimen != regimen:
        desc = REGIMEN_FISCAL.get(invoice.receptor_regimen, "")
        return f"Emitida al régimen {invoice.receptor_regimen}{f' ({desc})' if desc else ''}, no al {regimen} del cliente"
    if invoice is not None and invoice.forma_pago == "01" and _d(invoice.total) > CASH_LIMIT:
        return "Pagada en efectivo por más de $2,000: no es deducible"
    return None


def detalle(session: Session, client_id: int, year: int, month: int) -> tuple[list[Linea], list[Linea]]:
    """(income lines, expense lines) of one month, with Contadesk's suggestions and the accountant's decisions."""
    perfil = session.get(PerfilFiscal, client_id)
    regimen = perfil.regimen_sat if perfil else "612"
    ajustes = {a.clave: a for a in session.exec(select(AjusteDeduccion).where(AjusteDeduccion.client_id == client_id))}
    ingresos = [line for line, _ in _lines(session, client_id, Direction.EMITIDOS, year, month)]
    deducciones = []
    for line, invoice in _lines(session, client_id, Direction.RECIBIDOS, year, month):
        line.motivo = _suggest(line, invoice, regimen)
        line.sugerido = line.incluido = line.motivo is None
        a = ajustes.get(line.clave)
        if a is not None:
            line.incluido, line.nota, line.ajustado = a.incluir, a.nota, a.incluir != line.sugerido or bool(a.nota)
        elif line.incluido and line.base >= LARGE_EXPENSE:
            line.revisar = ("Gasto grande: confirma que es del negocio. Si es un activo (equipo, vehículo), "
                            "no se deduce completo en el mes sino por depreciación.")
        deducciones.append(line)
    return ingresos, deducciones


def _data_warnings(session: Session, client_id: int, year: int, month: int) -> list[str]:
    out = []
    p = month_progress(month_jobs(session, client_id, year, month))
    name = f"{MONTHS[month - 1]} {year}"
    if p.state == MonthState.SIN_DESCARGAR:
        out.append(f"{name.capitalize()} no está descargado: faltan sus CFDI.")
    elif p.state in (MonthState.EN_PROCESO, MonthState.ESPERANDO_SAT):
        out.append(f"{name.capitalize()} se está descargando: las cifras pueden cambiar.")
    elif p.state in (MonthState.ERROR, MonthState.PARCIAL):
        out.append(f"{name.capitalize()} no está completo ({p.detail or p.state}).")
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    nxt = month_progress(month_jobs(session, client_id, ny, nm))
    if nxt.state in (MonthState.SIN_DESCARGAR, MonthState.PARCIAL, MonthState.ERROR):
        if datetime(ny, nm, 1) <= datetime.now():
            out.append(f"Los complementos de pago de {MONTHS[month - 1]} pueden estar en {MONTHS[nm - 1]}, "
                       "que no está completo: descárgalo para no omitir cobros o pagos.")
    return out


def calcular(session: Session, client_id: int, year: int, until_month: int) -> tuple[PerfilFiscal | None, list[Mes]]:
    perfil = session.get(PerfilFiscal, client_id)
    if perfil is None:
        return None, []
    inicio_y, inicio_m = map(int, perfil.inicio.split("-"))
    first = 1 if inicio_y < year else inicio_m if inicio_y == year else 13
    meses: list[Mes] = []
    acc_ing = acc_ded = acc_ret = previos = saldo_iva = ZERO
    for m in range(1, until_month + 1):
        if m < first:
            meses.append(Mes(month=m, activo=False))
            continue
        ingresos, deducciones = detalle(session, client_id, year, m)
        mes = Mes(month=m, activo=True)
        mes.ingresos = sum((x.base for x in ingresos), ZERO)
        mes.deducciones = sum((x.base for x in deducciones if x.incluido), ZERO)
        mes.isr_retenido = sum((x.isr_retenido for x in ingresos), ZERO)
        acc_ing += mes.ingresos
        acc_ded += mes.deducciones
        acc_ret += mes.isr_retenido
        mes.ingresos_acumulados, mes.deducciones_acumuladas, mes.isr_retenido_acumulado = acc_ing, acc_ded, acc_ret
        diff = acc_ing - acc_ded
        mes.base, mes.perdida = max(diff, ZERO), max(-diff, ZERO)
        mes.isr_causado, tramo = isr_tarifa(mes.base, year, m)
        if tramo:
            mes.tramo_limite_inferior, mes.tramo_cuota_fija, mes.tramo_tasa = tramo.limite_inferior, tramo.cuota_fija, tramo.tasa
        mes.pagos_provisionales_previos = previos
        result = mes.isr_causado - previos - acc_ret
        mes.isr_a_cargo, mes.isr_retenciones_excedentes = max(result, ZERO), max(-result, ZERO)
        previos += mes.isr_a_cargo

        mes.iva_trasladado = sum((x.iva for x in ingresos), ZERO)
        mes.iva_retenido = sum((x.iva_retenido for x in ingresos), ZERO)
        mes.iva_acreditable = sum((x.iva for x in deducciones if x.incluido), ZERO)
        mes.iva_saldo_favor_previo = saldo_iva
        iva = mes.iva_trasladado - mes.iva_retenido - mes.iva_acreditable
        if iva > 0:
            applied = min(iva, saldo_iva)
            mes.iva_a_cargo, saldo_iva = iva - applied, saldo_iva - applied
        else:
            saldo_iva += -iva
        mes.iva_saldo_favor = saldo_iva
        mes.avisos = _data_warnings(session, client_id, year, m)
        meses.append(mes)
    return perfil, meses


def as_dict(obj) -> dict:
    """For the API: money as exact text to the cent (JSON numbers would turn it into floats); rates as is."""
    def conv(key: str, v):
        if isinstance(v, Decimal):
            return str(v) if "tasa" in key else str(v.quantize(Decimal("0.01")))
        return v
    return {k: conv(k, v) for k, v in asdict(obj).items()}
