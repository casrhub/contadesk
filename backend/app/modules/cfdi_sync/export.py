"""Excel workbook per client and month: one sheet per direction, with totals."""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.modules.cfdi_sync.models import Cfdi, Direction

COLUMNS = [
    ("UUID", "uuid", 38),
    ("Fecha", "fecha", 18),
    ("Tipo", "tipo_comprobante", 6),
    ("Serie", "serie", 8),
    ("Folio", "folio", 10),
    ("RFC emisor", "emisor_rfc", 15),
    ("Emisor", "emisor_nombre", 32),
    ("RFC receptor", "receptor_rfc", 15),
    ("Receptor", "receptor_nombre", 32),
    ("Uso CFDI", "uso_cfdi", 9),
    ("Método pago", "metodo_pago", 11),
    ("Forma pago", "forma_pago", 10),
    ("Moneda", "moneda", 8),
    ("Subtotal", "subtotal", 14),
    ("Descuento", "descuento", 12),
    ("IVA trasladado", "iva_trasladado", 14),
    ("IEPS", "ieps_trasladado", 12),
    ("IVA retenido", "iva_retenido", 13),
    ("ISR retenido", "isr_retenido", 13),
    ("Total", "total", 14),
    ("Estatus", "estatus", 11),
    ("XML", "xml_path", 10),
]
MONEY = {"subtotal", "descuento", "iva_trasladado", "ieps_trasladado", "iva_retenido", "isr_retenido", "total"}
MONEY_FMT = '"$"#,##0.00'
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")


def build_workbook(client_rfc: str, client_name: str, period: str, cfdis: list[Cfdi]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for direction in Direction:
        rows = [c for c in cfdis if c.direction == direction]
        ws = wb.create_sheet(direction.value.capitalize())
        ws.append([f"{client_name} ({client_rfc}) · {direction.value} · {period}"])
        ws["A1"].font = Font(bold=True, size=12)
        ws.append([h for h, _, _ in COLUMNS])
        for i, (_, _, width) in enumerate(COLUMNS, start=1):
            cell = ws.cell(row=2, column=i)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = HEADER_FILL
            ws.column_dimensions[get_column_letter(i)].width = width
        for c in rows:
            values = []
            for _, attr, _ in COLUMNS:
                v = getattr(c, attr)
                if attr == "xml_path":
                    v = "sí" if v else "falta"
                elif attr in MONEY and v is not None:
                    v = float(v)  # Excel stores doubles anyway; source of truth stays exact in the DB
                values.append(v)
            ws.append(values)
        last = ws.max_row
        if rows:
            # Totals exclude cancelled CFDIs, matching how they are declared.
            ws.append([])
            total_row = last + 2
            ws.cell(row=total_row, column=1, value="Total vigentes").font = Font(bold=True)
            status_col = get_column_letter(len(COLUMNS) - 1)
            for i, (_, attr, _) in enumerate(COLUMNS, start=1):
                if attr in MONEY:
                    col = get_column_letter(i)
                    cell = ws.cell(row=total_row, column=i,
                                   value=f'=SUMIFS({col}3:{col}{last},{status_col}3:{status_col}{last},"<>cancelado")')
                    cell.font = Font(bold=True)
                    cell.number_format = MONEY_FMT
        for i, (_, attr, _) in enumerate(COLUMNS, start=1):
            if attr in MONEY:
                for r in range(3, last + 1):
                    ws.cell(row=r, column=i).number_format = MONEY_FMT
            elif attr == "fecha":
                for r in range(3, last + 1):
                    ws.cell(row=r, column=i).number_format = "yyyy-mm-dd hh:mm"
        ws.freeze_panes = "A3"
        ws.auto_filter.ref = f"A2:{get_column_letter(len(COLUMNS))}{last}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
