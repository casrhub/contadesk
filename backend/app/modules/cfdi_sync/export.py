"""Excel workbook per client and month: one sheet per direction, with totals.

Columns follow CONTPAQi's "CFDI desglose general" report, which the firm already works with,
minus CONTPAQi's own workflow columns (Proceso, Asociado, Guid…) that no XML contains.
"""

from __future__ import annotations

import io
from decimal import Decimal
from collections.abc import Callable

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.modules.cfdi_sync.catalogs import FORMA_PAGO, REGIMEN_FISCAL, TIPO_COMPROBANTE, USO_CFDI
from app.modules.cfdi_sync.models import Cfdi, Direction

MONEY_FMT = '"$"#,##0.00'
DATE_FMT = "dd/mm/yyyy"
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")


def _attr(name: str) -> Callable[[Cfdi], object]:
    return lambda c: getattr(c, name)


def _desc(name: str, catalog: dict[str, str]) -> Callable[[Cfdi], object]:
    return lambda c: catalog.get(getattr(c, name) or "", "")


def _money(name: str) -> Callable[[Cfdi], object]:
    return lambda c: None if getattr(c, name) is None else float(getattr(c, name))


# (header, value, width, kind) — kind: "money" columns get totals, "date" a date format.
COLUMNS: list[tuple[str, Callable[[Cfdi], object], float, str]] = [
    ("Fecha Comprobante", lambda c: c.fecha.date(), 12, "date"),
    ("Tipo Comprobante Desc", _desc("tipo_comprobante", TIPO_COMPROBANTE), 11, ""),
    ("Estatus SAT", _attr("estatus"), 11, "status"),
    ("UUID", _attr("uuid"), 38, ""),
    ("Método Pago", _attr("metodo_pago"), 8, ""),
    ("Serie", _attr("serie"), 8, ""),
    ("Folio", _attr("folio"), 12, ""),
    ("RFC Emisor", _attr("emisor_rfc"), 15, ""),
    ("Nombre Emisor", _attr("emisor_nombre"), 36, ""),
    ("Régimen Fiscal", _attr("emisor_regimen"), 8, ""),
    ("Régimen Fiscal Desc", _desc("emisor_regimen", REGIMEN_FISCAL), 30, ""),
    ("RFC Receptor", _attr("receptor_rfc"), 15, ""),
    ("Nombre Receptor", _attr("receptor_nombre"), 36, ""),
    ("Régimen Fiscal Receptor", _attr("receptor_regimen"), 8, ""),
    ("Régimen Fiscal Receptor Desc", _desc("receptor_regimen", REGIMEN_FISCAL), 30, ""),
    ("Uso CFDI", _attr("uso_cfdi"), 7, ""),
    ("Uso CFDI Desc", _desc("uso_cfdi", USO_CFDI), 24, ""),
    ("Forma Pago", _attr("forma_pago"), 7, ""),
    ("Forma Pago Desc", _desc("forma_pago", FORMA_PAGO), 26, ""),
    ("Moneda", _attr("moneda"), 7, ""),
    ("Tipo Cambio", lambda c: float(c.tipo_cambio) if c.tipo_cambio is not None else 1, 8, ""),
    ("Subtotal", _money("subtotal"), 14, "money"),
    ("Total Descuento", _money("descuento"), 12, "money"),
    ("Total IEPS Trasladado", _money("ieps_trasladado"), 12, "money"),
    ("Total IVA Trasladado", _money("iva_trasladado"), 13, "money"),
    ("Total ISR Retenido", _money("isr_retenido"), 12, "money"),
    ("Total IVA Retenido", _money("iva_retenido"), 12, "money"),
    ("ImpLoc Nombre Trasladado", _attr("implocal_nombre"), 12, ""),
    ("ImpLoc Importe Trasladado", _money("implocal_trasladado"), 12, "money"),
    ("ImpLoc Importe Retenido", _money("implocal_retenido"), 12, "money"),
    ("Total", _money("total"), 14, "money"),
    ("Fecha de Cancelación del Documento", lambda c: c.fecha_cancelacion.date() if c.fecha_cancelacion else None, 12, "date"),
    ("Tipo Comprobante", _attr("tipo_comprobante"), 6, ""),
    ("Versión Comprobante", _attr("version"), 6, ""),
    ("XML", lambda c: "sí" if c.xml_path else "falta", 6, ""),
    # Complementos de pago: their Total is 0 by SAT rule; the amount paid is inside the complement.
    ("Monto Pagos", _money("monto_pagos"), 14, "money"),  # applied to invoices
    ("Monto Declarado Pagos", lambda c: float(c.monto_declarado)
     if c.monto_declarado is not None and c.monto_pagos is not None and abs(c.monto_declarado - c.monto_pagos) > Decimal("0.01")
     else None, 14, ""),  # only when the complement declares a different Monto
    ("IVA Pagos", _money("iva_pagos"), 13, "money"),
]


def _money_of(get: Callable[[object], object]) -> Callable[[object], object]:
    def f(r):
        v = get(r)
        return None if v is None else float(v)
    return f


def _dir_label(d: Direction) -> str:
    return d.value.capitalize()


# Payments made in the period, one row per paid invoice. Rows are pagos.PagoRow.
PAGO_COLUMNS: list[tuple[str, Callable, float, str]] = [
    ("Dirección", lambda r: _dir_label(r.complemento.direction), 10, ""),
    ("Fecha Pago", lambda r: r.pago.fecha_pago.date() if r.pago.fecha_pago else None, 12, "date"),
    ("Forma Pago", lambda r: r.pago.forma_pago, 7, ""),
    ("Forma Pago Desc", lambda r: FORMA_PAGO.get(r.pago.forma_pago or "", ""), 24, ""),
    ("UUID Complemento", lambda r: r.complemento.uuid, 38, ""),
    ("Fecha Complemento", lambda r: r.complemento.fecha.date(), 12, "date"),
    ("RFC Emisor", lambda r: r.complemento.emisor_rfc, 15, ""),
    ("Nombre Emisor", lambda r: r.complemento.emisor_nombre, 32, ""),
    ("RFC Receptor", lambda r: r.complemento.receptor_rfc, 15, ""),
    ("Nombre Receptor", lambda r: r.complemento.receptor_nombre, 32, ""),
    ("UUID Factura", lambda r: r.pago.docto_uuid, 38, ""),
    ("Serie", lambda r: r.pago.docto_serie, 8, ""),
    ("Folio", lambda r: r.pago.docto_folio, 10, ""),
    ("Fecha Factura", lambda r: r.factura.fecha.date() if r.factura else None, 12, "date"),
    ("Total Factura", _money_of(lambda r: r.factura.total if r.factura else None), 14, "money"),
    ("Moneda", lambda r: r.pago.moneda_docto or r.pago.moneda_pago, 7, ""),
    ("Parcialidad", lambda r: r.pago.num_parcialidad, 8, ""),
    ("Saldo Anterior", _money_of(lambda r: r.pago.saldo_anterior), 14, "money"),
    ("Importe Pagado", _money_of(lambda r: r.pago.pagado), 14, "money"),
    ("Saldo Insoluto", _money_of(lambda r: r.pago.saldo_insoluto), 14, "money"),
    ("Base IVA", _money_of(lambda r: r.pago.iva_base), 14, "money"),
    ("IVA Trasladado", _money_of(lambda r: r.pago.iva_trasladado), 13, "money"),
    ("IVA Retenido", _money_of(lambda r: r.pago.iva_retenido), 12, "money"),
    ("ISR Retenido", _money_of(lambda r: r.pago.isr_retenido), 12, "money"),
    ("Factura Descargada", lambda r: "sí" if r.factura else "no (otro periodo)", 12, ""),
]

ESTADO_LABEL = {"pagada": "Pagada", "parcial": "Pago parcial", "sin_pago": "Sin pago"}

# PPD invoices of the period with what has been paid so far. Rows are (Cfdi, EstadoPago).
PPD_COLUMNS: list[tuple[str, Callable, float, str]] = [
    ("Dirección", lambda r: _dir_label(r[0].direction), 10, ""),
    ("Fecha Comprobante", lambda r: r[0].fecha.date(), 12, "date"),
    ("UUID", lambda r: r[0].uuid, 38, ""),
    ("Serie", lambda r: r[0].serie, 8, ""),
    ("Folio", lambda r: r[0].folio, 10, ""),
    ("RFC Emisor", lambda r: r[0].emisor_rfc, 15, ""),
    ("Nombre Emisor", lambda r: r[0].emisor_nombre, 32, ""),
    ("RFC Receptor", lambda r: r[0].receptor_rfc, 15, ""),
    ("Nombre Receptor", lambda r: r[0].receptor_nombre, 32, ""),
    ("Total", _money_of(lambda r: r[0].total), 14, "money"),
    ("Pagado", _money_of(lambda r: r[1].pagado), 14, "money"),
    ("Saldo", _money_of(lambda r: r[1].saldo), 14, "money"),
    ("Estado", lambda r: ESTADO_LABEL[r[1].estado], 12, ""),
    ("Pagos", lambda r: r[1].pagos, 6, ""),
    ("Último Pago", lambda r: r[1].ultimo_pago.date() if r[1].ultimo_pago else None, 12, "date"),
]


# Nómina emitida, one row per concept of each receipt. Rows are nomina.ConceptoNomina. Columns follow
# CONTPAQi's "nóminas desglose de conceptos" report, minus its own Guid column.
NOMINA_COLUMNS: list[tuple[str, Callable, float, str]] = [
    ("Fecha Comprobante", lambda r: r.cfdi.fecha.date(), 12, "date"),
    ("UUID", lambda r: r.cfdi.uuid, 38, ""),
    ("Nombre Receptor", lambda r: r.cfdi.receptor_nombre, 34, ""),
    ("RFC Receptor", lambda r: r.cfdi.receptor_rfc, 15, ""),
    ("CURP Empleado", lambda r: r.curp, 20, ""),
    ("Fecha Inicio Pago", lambda r: r.fecha_inicial, 12, "date"),
    ("Fecha Fin Pago", lambda r: r.fecha_final, 12, "date"),
    ("Fecha Pago", lambda r: r.fecha_pago, 12, "date"),
    ("Tipo Periodo", lambda r: r.periodicidad, 7, ""),
    ("Código Empleado", lambda r: r.num_empleado, 10, ""),
    ("SDI", _money_of(lambda r: r.sdi), 10, "rate"),
    ("Tipo Concepto", lambda r: r.tipo, 7, ""),
    ("Clave SAT", lambda r: r.clave_sat, 7, ""),
    ("Clave SAT Desc", lambda r: r.clave_sat_desc, 30, ""),
    ("Nombre Concepto", lambda r: r.concepto, 30, ""),
    ("Gravado", _money_of(lambda r: r.gravado if r.tipo == "PER" else 0), 12, "money"),
    ("Exento", _money_of(lambda r: r.exento if r.tipo == "PER" else 0), 12, "money"),
    ("Subsidio Causado", _money_of(lambda r: r.subsidio_causado or 0), 12, "rate"),
    ("Importe Deducción/Otro Pago", _money_of(lambda r: r.importe if r.tipo != "PER" else 0), 14, "money"),
    ("Total", _money_of(lambda r: r.cfdi.total), 12, "rate"),
    ("Estatus SAT", lambda r: r.cfdi.estatus, 10, "status"),
    ("Tipo Documento", lambda r: "CFDI", 8, ""),
    ("Versión Comprobante", lambda r: r.cfdi.version, 6, ""),
    ("Tipo Comprobante", lambda r: "Nomina", 9, ""),
    ("Departamento", lambda r: r.departamento, 16, ""),
    ("Puesto", lambda r: r.puesto, 18, ""),
]
NOMINA_STATUS_COL = get_column_letter(next(i for i, col in enumerate(NOMINA_COLUMNS, 1) if col[3] == "status"))


UNKNOWN_STATUS = "desconocido"


def _warn_unknown_status(ws, cfdis: list[Cfdi]) -> None:
    """Below the total: CFDIs whose vigente/cancelado status never came from the SAT count as vigentes."""
    n = sum(1 for c in cfdis if c.estatus == UNKNOWN_STATUS)
    if n:
        cell = ws.cell(row=ws.max_row + 1, column=1, value=(
            f"Atención: {n} CFDI sin estatus del SAT (vigente o cancelado). Se suman como vigentes; "
            "si alguno está cancelado, el total sale de más. Descarga el mes completo en Contadesk para tener los estatus."))
        cell.font = Font(bold=True, color="C00000")


def _write_nomina_resumen(ws, rows, sin_xml) -> None:
    """Total per concept of the month's vigente receipts, then a check against the receipts' totals."""
    from app.modules.cfdi_sync.nomina import TIPO_CONCEPTO

    vigentes = [r for r in rows if r.cfdi.estatus != "cancelado"]
    groups: dict[tuple, dict] = {}
    for r in vigentes:
        g = groups.setdefault((r.tipo, r.clave_sat or "", r.concepto or ""), {
            "row": r, "recibos": set(), "gravado": Decimal(0), "exento": Decimal(0), "importe": Decimal(0)})
        g["recibos"].add(r.cfdi.uuid)
        g["gravado"] += r.gravado or 0  # None outside percepciones
        g["exento"] += r.exento or 0
        g["importe"] += r.total_concepto
    order = {"PER": 0, "DED": 1, "OTR": 2}
    cols = [
        ("Tipo Concepto", lambda g: TIPO_CONCEPTO[g["row"].tipo], 12, ""),
        ("Clave SAT", lambda g: g["row"].clave_sat, 7, ""),
        ("Clave SAT Desc", lambda g: g["row"].clave_sat_desc, 34, ""),
        ("Nombre Concepto", lambda g: g["row"].concepto, 34, ""),
        ("Recibos", lambda g: len(g["recibos"]), 8, ""),
        ("Gravado", lambda g: float(g["gravado"]) if g["row"].tipo == "PER" else None, 14, "money"),
        ("Exento", lambda g: float(g["exento"]) if g["row"].tipo == "PER" else None, 14, "money"),
        ("Importe", lambda g: float(g["importe"]), 14, "money"),
    ]
    data = sorted(groups.values(), key=lambda g: (order[g["row"].tipo], g["row"].clave_sat or "", g["row"].concepto or ""))
    ws.append([h for h, _, _, _ in cols])
    for i, (_, _, width, _) in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        ws.column_dimensions[get_column_letter(i)].width = width
    for tipo in ("PER", "DED", "OTR"):
        part = [g for g in data if g["row"].tipo == tipo]
        if not part:
            continue
        first = ws.max_row + 1
        for g in part:
            ws.append([v(g) for _, v, _, _ in cols])
            _money_cells(ws, ws.max_row, 6, 8)
        last = ws.max_row
        label = {"PER": "Total percepciones", "DED": "Total deducciones", "OTR": "Total otros pagos"}[tipo]
        ws.append([label])
        tr = ws.max_row
        ws.cell(row=tr, column=1).font = Font(bold=True)
        for i, (_, _, _, kind) in enumerate(cols, start=1):
            if kind == "money" and (tipo == "PER" or cols[i - 1][0] == "Importe"):
                col = get_column_letter(i)
                c = ws.cell(row=tr, column=i, value=f"=SUM({col}{first}:{col}{last})")
                c.font = Font(bold=True)
                c.number_format = MONEY_FMT
        ws.append([])
    # Net pay = percepciones − deducciones + otros pagos, which must equal the receipts' own Total.
    sums = {t: sum((r.total_concepto for r in vigentes if r.tipo == t), Decimal(0)) for t in ("PER", "DED", "OTR")}
    recibos = {r.cfdi.uuid: r.cfdi for r in vigentes}
    neto = sums["PER"] - sums["DED"] + sums["OTR"]
    total_xml = sum((c.total or 0 for c in recibos.values()), Decimal(0))
    ws.append([])
    for label, value in (
        ("Recibos vigentes", len(recibos)),
        ("Neto (percepciones − deducciones + otros pagos)", float(neto)),
        ("Suma del Total de los recibos", float(total_xml)),
        ("Diferencia", float(neto - total_xml)),
    ):
        ws.append([label, None, None, None, None, None, None, value])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        if label != "Recibos vigentes":
            _money_cells(ws, ws.max_row, 8, 8)
    unknown = sum(1 for c in recibos.values() if c.estatus == UNKNOWN_STATUS)
    if unknown:
        ws.append([])
        ws.append([f"Atención: {unknown} recibo(s) sin estatus del SAT se cuentan como vigentes."])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True, color="C00000")
    if sin_xml:
        ws.append([])
        ws.append([f"{len(sin_xml)} recibo(s) sin XML no tienen desglose (cancelados que el SAT solo reporta en metadatos): "
                   + ", ".join(c.uuid for c in sin_xml)])
    ws.freeze_panes = "A2"


def _money_cells(ws, row: int, first_col: int, last_col: int) -> None:
    for i in range(first_col, last_col + 1):
        ws.cell(row=row, column=i).number_format = MONEY_FMT


def _write_sheet(ws, columns, rows, total_label: str, status_col: str | None = None) -> None:
    # Header on row 1 and data right below, like CONTPAQi, so the sheet pastes into existing files.
    ws.append([h for h, _, _, _ in columns])
    for i, (_, _, width, _) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        ws.column_dimensions[get_column_letter(i)].width = width
    for r in rows:
        ws.append([value(r) for _, value, _, _ in columns])
    last = ws.max_row
    for i, (_, _, _, kind) in enumerate(columns, start=1):
        fmt = MONEY_FMT if kind in ("money", "rate") else DATE_FMT if kind == "date" else None
        if fmt:
            for r in range(2, last + 1):
                ws.cell(row=r, column=i).number_format = fmt
    if rows:
        total_row = last + 2
        ws.cell(row=total_row, column=1, value=total_label).font = Font(bold=True)
        for i, (_, _, _, kind) in enumerate(columns, start=1):
            if kind == "money":
                col = get_column_letter(i)
                formula = (f'=SUMIFS({col}2:{col}{last},{status_col}2:{status_col}{last},"<>cancelado")'
                           if status_col else f"=SUM({col}2:{col}{last})")
                cell = ws.cell(row=total_row, column=i, value=formula)
                cell.font = Font(bold=True)
                cell.number_format = MONEY_FMT
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{last}"


def _write_block(ws, columns, title: str, rows) -> None:
    """Extra rows below the totals, with their own title, outside the total and the filter."""
    start = ws.max_row + 2
    ws.cell(row=start, column=1, value=title).font = Font(bold=True, italic=True)
    for r in rows:
        ws.append([value(r) for _, value, _, _ in columns])
    for i, (_, _, _, kind) in enumerate(columns, start=1):
        fmt = MONEY_FMT if kind == "money" else DATE_FMT if kind == "date" else None
        if fmt:
            for row in range(start + 1, ws.max_row + 1):
                ws.cell(row=row, column=i).number_format = fmt


STATUS_COL = get_column_letter(next(i for i, col in enumerate(COLUMNS, 1) if col[3] == "status"))


def build_workbook(
    client_rfc: str, client_name: str, period: str, cfdis: list[Cfdi],
    pagos: list | None = None, ppd: list | None = None, otros: list[Cfdi] | None = None,
    nomina: list | None = None, nomina_sin_xml: list[Cfdi] | None = None,
) -> bytes:
    """Sheets: Emitidos and Recibidos (CONTPAQi columns), then Pagos and PPD when given.

    pagos: pagos.PagoRow list (payments made in the period). ppd: (Cfdi, EstadoPago) pairs.
    otros: complementos de pago issued in another month for payments made in this one; listed
    below each sheet's total, as on screen, without adding to it.
    """
    wb = Workbook()
    wb.remove(wb.active)
    for direction in Direction:
        rows = [c for c in cfdis if c.direction == direction]
        ws = wb.create_sheet(direction.value.capitalize())
        # Totals exclude cancelled CFDIs, matching how they are declared.
        _write_sheet(ws, COLUMNS, rows, "Total vigentes", STATUS_COL)
        _warn_unknown_status(ws, rows)
        extra = [c for c in otros or [] if c.direction == direction]
        if extra:
            _write_block(ws, COLUMNS, "Complementos de pago emitidos en otro mes por pagos de este mes "
                         "(no suman en el total; su detalle está en la hoja Pagos)", extra)
    if pagos is not None:
        _write_sheet(wb.create_sheet("Pagos"), PAGO_COLUMNS, pagos, "Total")
    if ppd is not None:
        _write_sheet(wb.create_sheet("PPD"), PPD_COLUMNS, ppd, "Total")
    if nomina:
        ws = wb.create_sheet("Nómina")
        _write_sheet(ws, NOMINA_COLUMNS, nomina, "Total vigentes", NOMINA_STATUS_COL)
        _warn_unknown_status(ws, list({r.cfdi.uuid: r.cfdi for r in nomina}.values()))
        _write_nomina_resumen(wb.create_sheet("Nómina resumen"), nomina, nomina_sin_xml or [])
    wb.properties.title = f"CFDI {client_name} ({client_rfc}) {period}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
