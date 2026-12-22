"""Excel in the firm's CONTPAQi layout, local taxes and the Pago/Nómina filter."""

import io
from decimal import Decimal

from openpyxl import load_workbook
from sqlmodel import Session, select

from app.modules.cfdi_sync.models import Cfdi
from app.modules.cfdi_sync.parser import PARSER_VERSION, parse_cfdi
from app.modules.cfdi_sync.store import reparse_outdated
from tests.conftest import TEST_RFC
from tests.test_api import _create_client

HOTEL = "AAAA0000-0000-4000-8000-000000000001"
PAGO = "AAAA0000-0000-4000-8000-000000000002"
TFD = 'xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"'


def _hotel_xml():
    """A received hotel invoice with ISH (impuesto sobre hospedaje) in the implocal complement."""
    return f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:implocal="http://www.sat.gob.mx/implocal"
      Version="4.0" Fecha="2026-10-20T12:00:00" Serie="H" Folio="77" SubTotal="1000.00" Total="1190.00"
      Moneda="MXN" TipoDeComprobante="I" MetodoPago="PUE" FormaPago="04">
      <cfdi:Emisor Rfc="HOT010101AA1" Nombre="HOTEL DEL MAR" RegimenFiscal="601"/>
      <cfdi:Receptor Rfc="{TEST_RFC}" Nombre="ESCUELA KEMPER URGATE" RegimenFiscalReceptor="603" UsoCFDI="G03"/>
      <cfdi:Impuestos TotalImpuestosTrasladados="160.00">
        <cfdi:Traslados><cfdi:Traslado Impuesto="002" Base="1000.00" Importe="160.00"/></cfdi:Traslados>
      </cfdi:Impuestos>
      <cfdi:Complemento>
        <implocal:ImpuestosLocales version="1.0" TotaldeRetenciones="0.00" TotaldeTraslados="30.00">
          <implocal:TrasladosLocales ImpLocTrasladado="ISH" TasadeTraslado="3.00" Importe="30.00"/>
        </implocal:ImpuestosLocales>
        <tfd:TimbreFiscalDigital {TFD} UUID="{HOTEL}"/>
      </cfdi:Complemento>
    </cfdi:Comprobante>""".encode()


def _pago_xml():
    return f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Version="4.0" Fecha="2026-10-21T12:00:00"
      SubTotal="0" Total="0" Moneda="XXX" TipoDeComprobante="P">
      <cfdi:Emisor Rfc="HOT010101AA1" Nombre="HOTEL DEL MAR" RegimenFiscal="601"/>
      <cfdi:Receptor Rfc="{TEST_RFC}" Nombre="ESCUELA KEMPER URGATE" RegimenFiscalReceptor="603" UsoCFDI="CP01"/>
      <cfdi:Complemento><tfd:TimbreFiscalDigital {TFD} UUID="{PAGO}"/></cfdi:Complemento>
    </cfdi:Comprobante>""".encode()


def test_parse_regimen_and_local_taxes():
    f = parse_cfdi(_hotel_xml())
    assert (f["emisor_regimen"], f["receptor_regimen"]) == ("601", "603")
    assert f["implocal_nombre"] == "ISH" and f["implocal_trasladado"] == Decimal("30.00")
    assert f["implocal_retenido"] is None
    assert f["parser_version"] == PARSER_VERSION


def _import(api, client_id):
    files = [("files", ("hotel.xml", _hotel_xml())), ("files", ("pago.xml", _pago_xml()))]
    assert api.post(f"/clients/{client_id}/cfdis/import", files=files).json()["imported"] == 2


def test_filter_leaves_out_pagos_and_nominas(api):
    c = _create_client(api)
    _import(api, c["id"])
    params = {"client_id": c["id"], "year": 2026, "month": 10}
    assert {x["uuid"] for x in api.get("/cfdis", params=params).json()} == {HOTEL, PAGO}
    assert [x["uuid"] for x in api.get("/cfdis", params={**params, "sin_pagos_nomina": True}).json()] == [HOTEL]

    r = api.get("/cfdis/export", params={**params, "sin_pagos_nomina": True})
    assert "sin_pagos_nomina" in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content))["Recibidos"]
    assert ws.max_row == 5  # header, one CFDI, blank, totals, warning
    assert ws["A5"].value.startswith("Atención: 1 CFDI sin estatus del SAT")  # imported XMLs carry no status
    assert ws["D2"].value == HOTEL


def test_export_follows_contpaqi_columns(api):
    c = _create_client(api)
    _import(api, c["id"])
    r = api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 10})
    ws = load_workbook(io.BytesIO(r.content))["Recibidos"]
    header = [cell.value for cell in ws[1]]
    assert header[:5] == ["Fecha Comprobante", "Tipo Comprobante Desc", "Estatus SAT", "UUID", "Método Pago"]
    row = dict(zip(header, [cell.value for cell in ws[2]]))
    assert row["UUID"] == HOTEL and row["Tipo Comprobante Desc"] == "Ingreso"
    assert row["Régimen Fiscal Desc"] == "General de Ley Personas Morales"
    assert row["Régimen Fiscal Receptor Desc"] == "Personas Morales con Fines no Lucrativos"
    assert row["Uso CFDI Desc"] == "Gastos en general" and row["Forma Pago Desc"] == "Tarjeta de crédito"
    assert row["ImpLoc Nombre Trasladado"] == "ISH" and row["ImpLoc Importe Trasladado"] == 30
    assert row["Fecha Comprobante"].strftime("%d/%m/%Y") == "20/10/2026"
    assert ws.cell(2, 1).number_format == "dd/mm/yyyy"
    pago = dict(zip(header, [cell.value for cell in ws[3]]))
    assert pago["Tipo Comprobante Desc"] == "Pago" and pago["Uso CFDI Desc"] == "Pagos"


def test_stored_xmls_are_reread_by_newer_parser(api, ctx):
    c = _create_client(api)
    _import(api, c["id"])
    with Session(ctx.engine) as s:
        old = s.exec(select(Cfdi).where(Cfdi.uuid == HOTEL)).one()
        old.parser_version, old.implocal_trasladado, old.emisor_regimen = 0, None, None
        s.commit()
        assert reparse_outdated(s, ctx.settings.cfdi_dir) == 1
        s.refresh(old)
        assert old.implocal_trasladado == Decimal("30.00") and old.emisor_regimen == "601"
        assert reparse_outdated(s, ctx.settings.cfdi_dir) == 0
