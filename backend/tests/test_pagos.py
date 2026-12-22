"""Complementos de pago: parsing, linking to PPD invoices, and the Pagos / PPD sheets."""

import io
from decimal import Decimal

from openpyxl import load_workbook
from sqlmodel import Session, delete, select

from app.modules.cfdi_sync.models import Cfdi, PagoDocto
from app.modules.cfdi_sync.parser import parse_cfdi
from app.modules.cfdi_sync.store import reparse_outdated
from tests.conftest import TEST_RFC
from tests.test_api import _create_client

FACTURA = "BBBB0000-0000-4000-8000-000000000001"
PAGO1 = "BBBB0000-0000-4000-8000-000000000002"
PAGO2 = "BBBB0000-0000-4000-8000-000000000003"
OTRA = "BBBB0000-0000-4000-8000-0000000000FF"  # invoice from a month not downloaded
TFD = 'xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"'
PARTES = f"""<cfdi:Emisor Rfc="PRO010101AA1" Nombre="PROVEEDOR SA" RegimenFiscal="601"/>
      <cfdi:Receptor Rfc="{TEST_RFC}" Nombre="ESCUELA KEMPER URGATE" RegimenFiscalReceptor="603" UsoCFDI="{{uso}}"/>"""


def _factura_xml():
    """A received PPD invoice of 1,160.00 (IVA 160.00), issued in October."""
    return f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Version="4.0" Fecha="2026-10-05T10:00:00"
      Serie="F" Folio="10" SubTotal="1000.00" Total="1160.00" Moneda="MXN" TipoDeComprobante="I"
      MetodoPago="PPD" FormaPago="99">
      {PARTES.format(uso="G03")}
      <cfdi:Impuestos TotalImpuestosTrasladados="160.00">
        <cfdi:Traslados><cfdi:Traslado Impuesto="002" Base="1000.00" Importe="160.00"/></cfdi:Traslados>
      </cfdi:Impuestos>
      <cfdi:Complemento><tfd:TimbreFiscalDigital {TFD} UUID="{FACTURA}"/></cfdi:Complemento>
    </cfdi:Comprobante>""".encode()


def _docto(uuid, parcialidad, saldo_ant, pagado, saldo, base, iva):
    return f"""<pago20:DoctoRelacionado IdDocumento="{uuid.lower()}" Serie="F" Folio="10" MonedaDR="MXN"
          EquivalenciaDR="1" NumParcialidad="{parcialidad}" ImpSaldoAnt="{saldo_ant}" ImpPagado="{pagado}"
          ImpSaldoInsoluto="{saldo}" ObjetoImpDR="02">
          <pago20:ImpuestosDR><pago20:TrasladosDR>
            <pago20:TrasladoDR BaseDR="{base}" ImpuestoDR="002" TipoFactorDR="Tasa" TasaOCuotaDR="0.160000" ImporteDR="{iva}"/>
          </pago20:TrasladosDR></pago20:ImpuestosDR>
        </pago20:DoctoRelacionado>"""


def _pago_xml(uuid, fecha, fecha_pago, doctos, monto="0", totales=""):
    return f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:pago20="http://www.sat.gob.mx/Pagos20"
      Version="4.0" Fecha="{fecha}" SubTotal="0" Total="0" Moneda="XXX" TipoDeComprobante="P">
      {PARTES.format(uso="CP01")}
      <cfdi:Complemento>
        <pago20:Pagos Version="2.0">{totales}
          <pago20:Pago FechaPago="{fecha_pago}" FormaDePagoP="03" MonedaP="MXN" TipoCambioP="1" Monto="{monto}">
            {"".join(doctos)}
          </pago20:Pago>
        </pago20:Pagos>
        <tfd:TimbreFiscalDigital {TFD} UUID="{uuid}"/>
      </cfdi:Complemento>
    </cfdi:Comprobante>""".encode()


def _pago1():
    """October payment: first installment of 580.00, plus an invoice from another month."""
    return _pago_xml(PAGO1, "2026-10-20T09:00:00", "2026-10-18T12:00:00", [
        _docto(FACTURA, 1, "1160.00", "580.00", "580.00", "500.00", "80.00"),
        _docto(OTRA, 2, "300.00", "300.00", "0.00", "258.62", "41.38"),
    ], monto="880.00", totales='<pago20:Totales MontoTotalPagos="880.00" TotalTrasladosImpuestoIVA16="121.38"/>')


def _pago2():
    """Second installment, paid on the last day of October but issued in November."""
    return _pago_xml(PAGO2, "2026-11-03T09:00:00", "2026-10-31T17:00:00", [
        _docto(FACTURA, 2, "580.00", "580.00", "0.00", "500.00", "80.00"),
    ], monto="580.00")  # no Totales node: the amount comes from Pago@Monto


def _import(api, client_id, *xmls):
    files = [("files", (f"{i}.xml", x)) for i, x in enumerate(xmls)]
    assert api.post(f"/clients/{client_id}/cfdis/import", files=files).json()["imported"] == len(xmls)


def _factura_row(api, client_id):
    rows = api.get("/cfdis", params={"client_id": client_id, "year": 2026, "month": 10}).json()
    return next(r for r in rows if r["uuid"] == FACTURA)


def test_parse_pagos_20():
    f = parse_cfdi(_pago1())
    assert f["tipo_comprobante"] == "P"
    first, other = f["pagos"]
    assert first["docto_uuid"] == FACTURA  # normalized to upper case
    assert first["num_parcialidad"] == 1 and first["pagado"] == Decimal("580.00")
    assert first["saldo_insoluto"] == Decimal("580.00")
    assert first["iva_base"] == Decimal("500.00") and first["iva_trasladado"] == Decimal("80.00")
    assert first["fecha_pago"].date().isoformat() == "2026-10-18" and first["forma_pago"] == "03"
    assert other["docto_uuid"] == OTRA
    assert parse_cfdi(_factura_xml())["pagos"] == []


def test_ppd_status_follows_payments(api, ctx):
    c = _create_client(api)
    _import(api, c["id"], _factura_xml())
    row = _factura_row(api, c["id"])
    assert row["pago_estado"] == "sin_pago" and Decimal(row["pago_saldo"]) == Decimal("1160.00")

    _import(api, c["id"], _pago1())
    row = _factura_row(api, c["id"])
    assert row["pago_estado"] == "parcial"
    assert Decimal(row["pago_pagado"]) == Decimal("580.00") and Decimal(row["pago_saldo"]) == Decimal("580.00")

    _import(api, c["id"], _pago2())  # issued in November, still found from the October invoice
    row = _factura_row(api, c["id"])
    assert row["pago_estado"] == "pagada" and Decimal(row["pago_saldo"]) == 0

    # A cancelled complement no longer counts.
    with Session(ctx.engine) as s:
        s.exec(select(Cfdi).where(Cfdi.uuid == PAGO2)).one().estatus = "cancelado"
        s.commit()
    assert _factura_row(api, c["id"])["pago_estado"] == "parcial"

    # Re-importing a complement does not duplicate its payments.
    _import(api, c["id"], _pago1())
    assert Decimal(_factura_row(api, c["id"])["pago_pagado"]) == Decimal("580.00")


def test_export_pagos_and_ppd_sheets(api):
    c = _create_client(api)
    _import(api, c["id"], _factura_xml(), _pago1(), _pago2())
    params = {"client_id": c["id"], "year": 2026, "month": 10}
    wb = load_workbook(io.BytesIO(api.get("/cfdis/export", params=params).content))
    assert wb.sheetnames == ["Emitidos", "Recibidos", "Pagos", "PPD"]

    # October payments by payment date: both installments, incl. the one issued in November.
    ws = wb["Pagos"]
    header = [cell.value for cell in ws[1]]
    pagos = [dict(zip(header, [cell.value for cell in r])) for r in ws.iter_rows(min_row=2, max_row=4)]
    assert sorted((p["UUID Factura"], p["Parcialidad"]) for p in pagos) == [(FACTURA, 1), (FACTURA, 2), (OTRA, 2)]
    otra = next(p for p in pagos if p["UUID Factura"] == OTRA)
    assert otra["Factura Descargada"] == "no (otro periodo)" and otra["Total Factura"] is None
    assert sum(p["IVA Trasladado"] for p in pagos) == 80 + 80 + 41.38

    ws = wb["PPD"]
    header = [cell.value for cell in ws[1]]
    ppd = dict(zip(header, [cell.value for cell in ws[2]]))
    assert ppd["UUID"] == FACTURA and ppd["Estado"] == "Pagada" and ppd["Pagado"] == 1160 and ppd["Pagos"] == 2
    assert ppd["Último Pago"].strftime("%d/%m/%Y") == "31/10/2026"

    wb = load_workbook(io.BytesIO(api.get("/cfdis/export", params={**params, "sin_pagos_nomina": True}).content))
    # "Sin pagos" keeps the Pagos sheet; it only takes complements out of Emitidos and Recibidos.
    assert wb.sheetnames == ["Emitidos", "Recibidos", "Pagos", "PPD"]
    assert PAGO2 not in [c.value for c in wb["Recibidos"]["D"]]
    assert len([r for r in wb["Pagos"].iter_rows(min_row=2, values_only=True) if r[0]]) == 4  # 3 payments + total


def test_reread_fills_payments_of_stored_xmls(api, ctx):
    c = _create_client(api)
    _import(api, c["id"], _factura_xml(), _pago1())
    with Session(ctx.engine) as s:
        s.exec(delete(PagoDocto))
        for row in s.exec(select(Cfdi)):
            row.parser_version = 0
        s.commit()
        assert reparse_outdated(s, ctx.settings.cfdi_dir) == 2
        assert len(s.exec(select(PagoDocto)).all()) == 2
    assert _factura_row(api, c["id"])["pago_estado"] == "parcial"


def test_month_list_includes_complements_issued_later_for_its_payments(api):
    c = _create_client(api)
    _import(api, c["id"], _factura_xml(), _pago1(), _pago2())  # PAGO2: issued Nov 3, paid Oct 31

    def rows(month, **kw):
        return api.get("/cfdis", params={"client_id": c["id"], "year": 2026, "month": month, **kw}).json()

    october = {r["uuid"]: r for r in rows(10)}
    assert october[PAGO2]["otro_periodo"] is True and october[PAGO2]["pago_fecha"].startswith("2026-10-31")
    assert october[PAGO1]["otro_periodo"] is False and october[PAGO1]["pago_fecha"].startswith("2026-10-18")
    assert october[FACTURA]["pago_fecha"] is None
    assert list(october)[0] == PAGO2  # placed by its payment date, the newest in October

    november = {r["uuid"]: r for r in rows(11)}
    assert list(november) == [PAGO2] and november[PAGO2]["otro_periodo"] is False  # its own month

    assert PAGO2 not in {r["uuid"] for r in rows(10, sin_pagos_nomina=True)}
    assert PAGO2 not in {r["uuid"] for r in rows(10, direction="emitidos")}  # received, not issued
    assert [r["uuid"] for r in rows(10, q="000000000003")] == [PAGO2]


def test_excel_lists_complements_issued_later_below_the_total(api):
    c = _create_client(api)
    _import(api, c["id"], _factura_xml(), _pago1(), _pago2())  # PAGO2: issued Nov 3, paid Oct 31
    params = {"client_id": c["id"], "year": 2026, "month": 10}
    ws = load_workbook(io.BytesIO(api.get("/cfdis/export", params=params).content))["Recibidos"]
    col_a = [cell.value for cell in ws["A"]]
    uuids = [cell.value for cell in ws["D"]]
    total = col_a.index("Total vigentes") + 1
    block = next(i for i, v in enumerate(col_a, 1) if isinstance(v, str) and v.startswith("Complementos de pago emitidos en otro mes"))
    assert block > total and uuids.index(PAGO2) + 1 > block  # below the total, after its title
    assert PAGO1 in uuids[:total]  # October's own complement stays with the month


def test_complement_amount_paid(api):
    """A complemento's Total is 0 by SAT rule; the amount paid comes from inside the complement."""
    assert parse_cfdi(_pago1())["monto_pagos"] == Decimal("880.00")  # sum of ImpPagado
    assert parse_cfdi(_pago1())["monto_declarado"] == Decimal("880.00")  # Totales/MontoTotalPagos
    assert parse_cfdi(_pago2())["monto_declarado"] == Decimal("580.00")  # sum of Pago@Monto
    assert parse_cfdi(_pago1())["iva_pagos"] == Decimal("121.38")
    assert parse_cfdi(_factura_xml())["monto_pagos"] is None

    c = _create_client(api)
    _import(api, c["id"], _factura_xml(), _pago1())
    row = next(r for r in api.get("/cfdis", params={"client_id": c["id"], "year": 2026, "month": 10}).json()
               if r["uuid"] == PAGO1)
    assert Decimal(row["monto_pagos"]) == Decimal("880.00") and Decimal(row["total"]) == 0
    ws = load_workbook(io.BytesIO(api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 10}).content))["Recibidos"]
    header = [cell.value for cell in ws[1]]
    pago = next(dict(zip(header, [cell.value for cell in r])) for r in ws.iter_rows(min_row=2) if r[3].value == PAGO1)
    assert pago["Monto Pagos"] == 880 and pago["IVA Pagos"] == 121.38


def test_complement_declaring_more_than_it_applies():
    """Seen in a real complement: a Pago with Monto 174,900 applying 58,300 to its only invoice."""
    xml = _pago_xml(PAGO1, "2026-12-15T09:00:00", "2026-11-20T12:00:00",
                    [_docto(FACTURA, 1, "1160.00", "1160.00", "0.00", "1000.00", "160.00")], monto="3480.00",
                    totales='<pago20:Totales MontoTotalPagos="3480.00"/>')
    f = parse_cfdi(xml)
    assert f["monto_pagos"] == Decimal("1160.00") and f["monto_declarado"] == Decimal("3480.00")
