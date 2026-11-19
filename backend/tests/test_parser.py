from datetime import datetime
from decimal import Decimal

import pytest

from app.modules.cfdi_sync.gateway import fake_cfdi_xml
from app.modules.cfdi_sync.parser import CfdiParseError, parse_cfdi, parse_metadata

UUID = "6F8E2A7B-0C1D-4E5F-9A8B-7C6D5E4F3A2B"


def test_parse_cfdi_40_amounts_are_exact():
    xml = fake_cfdi_xml(("EKU9003173C9", "ESCUELA"), ("XAXX010101000", "PUBLICO"),
                        datetime(2026, 10, 5, 10, 0), 1000.10, UUID, "PPD")
    f = parse_cfdi(xml)
    assert f["uuid"] == UUID
    assert f["version"] == "4.0"
    assert f["emisor_rfc"] == "EKU9003173C9"
    assert f["metodo_pago"] == "PPD"
    assert f["subtotal"] == Decimal("1000.10")
    assert f["iva_trasladado"] == Decimal("160.02")  # summary level only, not doubled by concepts
    assert f["total"] == Decimal("1160.12")
    assert f["isr_retenido"] is None


def test_parse_cfdi_33_with_retenciones():
    xml = f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/3" Version="3.3" Fecha="2021-03-01T09:00:00"
      SubTotal="10000.00" Total="10266.67" TipoDeComprobante="I" MetodoPago="PUE">
      <cfdi:Emisor Rfc="CACX7605101P8"/><cfdi:Receptor Rfc="EKU9003173C9" UsoCFDI="G03"/>
      <cfdi:Impuestos TotalImpuestosRetenidos="1066.66" TotalImpuestosTrasladados="1600.00">
        <cfdi:Retenciones><cfdi:Retencion Impuesto="001" Importe="1000.00"/><cfdi:Retencion Impuesto="002" Importe="1066.66"/></cfdi:Retenciones>
        <cfdi:Traslados><cfdi:Traslado Impuesto="002" Importe="1600.00"/></cfdi:Traslados>
      </cfdi:Impuestos>
      <cfdi:Complemento><tfd:TimbreFiscalDigital xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" UUID="{UUID.lower()}"/></cfdi:Complemento>
    </cfdi:Comprobante>""".encode()
    f = parse_cfdi(xml)
    assert f["uuid"] == UUID  # normalized to upper case
    assert f["isr_retenido"] == Decimal("1000.00")
    assert f["iva_retenido"] == Decimal("1066.66")


@pytest.mark.parametrize("xml", [
    b"not xml",
    b'<x:Comprobante xmlns:x="urn:other"/>',
    b'<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Fecha="2026-01-01T00:00:00"><cfdi:Emisor Rfc="A"/><cfdi:Receptor Rfc="B"/></cfdi:Comprobante>',
])
def test_parse_cfdi_rejects_invalid(xml):
    with pytest.raises(CfdiParseError):
        parse_cfdi(xml)


def test_parse_cfdi_does_not_resolve_external_entities(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    xml = f"""<?xml version="1.0"?><!DOCTYPE c [<!ENTITY x SYSTEM "file://{secret}">]>
    <cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Fecha="2026-01-01T00:00:00" Serie="&x;">
    <cfdi:Emisor Rfc="A"/><cfdi:Receptor Rfc="B"/>
    <cfdi:Complemento><tfd:TimbreFiscalDigital xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" UUID="{UUID}"/></cfdi:Complemento>
    </cfdi:Comprobante>""".encode()
    try:
        f = parse_cfdi(xml)
    except CfdiParseError:
        return  # rejected outright: safe
    assert "TOP-SECRET" not in (f["serie"] or "")


def test_parse_metadata():
    text = ("Uuid~RfcEmisor~NombreEmisor~RfcReceptor~NombreReceptor~RfcPac~FechaEmision~FechaCertificacionSat~"
            "Monto~EfectoComprobante~Estatus~FechaCancelacion\r\n"
            f"{UUID.lower()}~EKU9003173C9~ESCUELA~XAXX010101000~PUBLICO~SAT970701NN3~2026-10-01 10:00:00~"
            "2026-10-01 10:01:00~116.00~I~0~2026-10-03 12:00:00\r\n")
    [row] = parse_metadata(text)
    assert row["uuid"] == UUID
    assert row["estatus"] == "cancelado"
    assert row["total"] == Decimal("116.00")
    assert row["fecha_cancelacion"] == datetime(2026, 10, 3, 12, 0)
