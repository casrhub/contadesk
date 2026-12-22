"""Provisional ISR and IVA for actividad empresarial (612), modeled on a real 2026 worksheet."""

from decimal import Decimal

from app.modules.impuestos.tarifas import isr_tarifa
from tests.conftest import TEST_RFC
from tests.test_api import _create_client
from tests.test_pagos import _import

TFD = 'xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"'
CLIENTE = "GES790913CT0"
FACTURA = "CCCC0000-0000-4000-8000-000000000001"


def _cfdi(uuid, fecha, emisor, receptor, subtotal, iva, metodo="PUE", tipo="I", uso="G03", regimen_receptor="612",
          isr_ret="0", forma="03", complemento=""):
    total = Decimal(subtotal) + Decimal(iva) - Decimal(isr_ret)
    ret = (f'<cfdi:Retenciones><cfdi:Retencion Impuesto="001" Importe="{isr_ret}"/></cfdi:Retenciones>'
           if Decimal(isr_ret) else "")
    ret_attr = f' TotalImpuestosRetenidos="{isr_ret}"' if Decimal(isr_ret) else ""
    return f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:pago20="http://www.sat.gob.mx/Pagos20"
      Version="4.0" Fecha="{fecha}" SubTotal="{subtotal}" Total="{total}" Moneda="MXN" TipoDeComprobante="{tipo}"
      MetodoPago="{metodo}" FormaPago="{forma}">
      <cfdi:Emisor Rfc="{emisor}" Nombre="EMISOR" RegimenFiscal="612"/>
      <cfdi:Receptor Rfc="{receptor}" Nombre="RECEPTOR" RegimenFiscalReceptor="{regimen_receptor}" UsoCFDI="{uso}"/>
      <cfdi:Impuestos TotalImpuestosTrasladados="{iva}"{ret_attr}>{ret}
        <cfdi:Traslados><cfdi:Traslado Impuesto="002" Base="{subtotal}" Importe="{iva}"/></cfdi:Traslados>
      </cfdi:Impuestos>
      <cfdi:Complemento>{complemento}<tfd:TimbreFiscalDigital {TFD} UUID="{uuid}"/></cfdi:Complemento>
    </cfdi:Comprobante>""".encode()


def _pago(uuid, fecha, fecha_pago, docto, pagado, base, iva, isr):
    pagos = f"""<pago20:Pagos Version="2.0"><pago20:Totales MontoTotalPagos="{pagado}"/>
      <pago20:Pago FechaPago="{fecha_pago}" FormaDePagoP="03" MonedaP="MXN" TipoCambioP="1" Monto="{pagado}">
        <pago20:DoctoRelacionado IdDocumento="{docto}" MonedaDR="MXN" EquivalenciaDR="1" NumParcialidad="1"
          ImpSaldoAnt="{pagado}" ImpPagado="{pagado}" ImpSaldoInsoluto="0" ObjetoImpDR="02">
          <pago20:ImpuestosDR>
            <pago20:RetencionesDR><pago20:RetencionDR BaseDR="{base}" ImpuestoDR="001" TipoFactorDR="Tasa" TasaOCuotaDR="0.100000" ImporteDR="{isr}"/></pago20:RetencionesDR>
            <pago20:TrasladosDR><pago20:TrasladoDR BaseDR="{base}" ImpuestoDR="002" TipoFactorDR="Tasa" TasaOCuotaDR="0.160000" ImporteDR="{iva}"/></pago20:TrasladosDR>
          </pago20:ImpuestosDR>
        </pago20:DoctoRelacionado>
      </pago20:Pago></pago20:Pagos>"""
    return _cfdi(uuid, fecha, TEST_RFC, CLIENTE, "0", "0", metodo="", tipo="P", uso="CP01", complemento=pagos)


def _setup(api):
    c = _create_client(api)
    _import(api, c["id"],
            # October: a PPD invoice (not income yet) and three expenses.
            _cfdi(FACTURA, "2026-10-30T12:00:00", TEST_RFC, CLIENTE, "55000.00", "8800.00", metodo="PPD", isr_ret="5500.00"),
            _cfdi("CCCC0000-0000-4000-8000-000000000002", "2026-10-08T10:00:00", "PRO010101AA1", TEST_RFC, "1000.00", "160.00"),
            _cfdi("CCCC0000-0000-4000-8000-000000000003", "2026-10-16T10:00:00", "CEN171221EE0", TEST_RFC, "500.00", "80.00",
                  regimen_receptor="621"),
            _cfdi("CCCC0000-0000-4000-8000-000000000004", "2026-10-26T10:00:00", "HPH921116CI1", TEST_RFC, "560.34", "89.65",
                  uso="D01"),
            # November: the invoice is paid on the 20th (complement issued in December, like the real one).
            _pago("CCCC0000-0000-4000-8000-000000000005", "2026-12-15T09:00:00", "2026-11-20T12:00:00", FACTURA.lower(),
                  "58300.00", "55000.00", "8800.00", "5500.00"))
    assert api.put(f"/clients/{c['id']}/perfil-fiscal", json={"regimen_sat": "612", "inicio": "2026-10"}).status_code == 200
    return c


def _meses(api, c, month=11):
    r = api.get(f"/clients/{c['id']}/provisional", params={"year": 2026, "month": month})
    return {m["month"]: m for m in r.json()["meses"] if m["activo"]}


def test_tariff_brackets_match_the_firms_november_table():
    # The real worksheet used the second bracket (9,290.50, 6.4%) for a base of ~147k: the fourth applies.
    assert isr_tarifa(Decimal("149323.37"), 2026, 11)[0] == Decimal("12847.70")
    _, tramo = isr_tarifa(Decimal("146929.74"), 2026, 11)
    assert tramo.limite_inferior == Decimal("138578.23") and tramo.cuota_fija == Decimal("11128.48")
    assert isr_tarifa(Decimal("0"), 2026, 11)[0] == 0


def test_october_and_november(api):
    c = _setup(api)
    oct_, nov = _meses(api, c).values()
    # October: the PPD invoice is not income until paid; only the 1,000 expense is deductible.
    assert Decimal(oct_["ingresos"]) == 0 and Decimal(oct_["deducciones"]) == Decimal("1000.00")
    assert Decimal(oct_["isr_a_cargo"]) == 0 and Decimal(oct_["perdida"]) == Decimal("1000.00")
    assert Decimal(oct_["iva_acreditable"]) == Decimal("160.00") and Decimal(oct_["iva_saldo_favor"]) == Decimal("160.00")
    # November: collected through the complement, by its payment date.
    assert Decimal(nov["ingresos"]) == Decimal("55000.00") and Decimal(nov["deducciones_acumuladas"]) == Decimal("1000.00")
    assert Decimal(nov["base"]) == Decimal("54000.00")
    assert Decimal(nov["isr_causado"]) == Decimal("3039.83")  # 178.42 + (54,000 − 9,290.50) × 6.4%
    assert Decimal(nov["isr_retenido_acumulado"]) == Decimal("5500.00")
    assert Decimal(nov["isr_a_cargo"]) == 0 and Decimal(nov["isr_retenciones_excedentes"]) == Decimal("2460.17")
    assert Decimal(nov["iva_trasladado"]) == Decimal("8800.00") and Decimal(nov["iva_saldo_favor_previo"]) == Decimal("160.00")
    assert Decimal(nov["iva_a_cargo"]) == Decimal("8640.00")


def test_suggestions_and_the_accountants_decision(api):
    c = _setup(api)
    d = api.get(f"/clients/{c['id']}/provisional/2026/10").json()
    by_rfc = {x["rfc"]: x for x in d["deducciones"]}
    assert by_rfc["PRO010101AA1"]["incluido"] is True
    assert by_rfc["CEN171221EE0"]["incluido"] is False and "régimen 621" in by_rfc["CEN171221EE0"]["motivo"]
    assert by_rfc["HPH921116CI1"]["incluido"] is False and "personal" in by_rfc["HPH921116CI1"]["motivo"]

    # The accountant includes the 621 one anyway: deductions go up, and the note is kept.
    clave = by_rfc["CEN171221EE0"]["clave"]
    api.put(f"/clients/{c['id']}/provisional/ajustes", json={"clave": clave, "incluir": True, "nota": "Ya se pidió corregir"})
    assert Decimal(_meses(api, c, 10)[10]["deducciones"]) == Decimal("1500.00")
    line = next(x for x in api.get(f"/clients/{c['id']}/provisional/2026/10").json()["deducciones"] if x["clave"] == clave)
    assert line["incluido"] and line["ajustado"] and line["nota"] == "Ya se pidió corregir"
    # And back to the suggestion.
    api.delete(f"/clients/{c['id']}/provisional/ajustes/{clave}")
    assert Decimal(_meses(api, c, 10)[10]["deducciones"]) == Decimal("1000.00")


def test_warns_when_months_are_not_downloaded(api):
    c = _setup(api)
    avisos = _meses(api, c)[11]["avisos"]
    assert any("Noviembre 2026 no está descargado" in a for a in avisos)
    assert any("diciembre" in a for a in avisos)


def test_profile_is_required_and_validated(api):
    c = _create_client(api)
    assert api.get(f"/clients/{c['id']}/provisional", params={"year": 2026}).json()["perfil"] is None
    assert api.put(f"/clients/{c['id']}/perfil-fiscal", json={"regimen_sat": "626", "inicio": "2026-01"}).status_code == 422
    assert api.put(f"/clients/{c['id']}/perfil-fiscal", json={"regimen_sat": "612", "inicio": "2026-13"}).status_code == 422


def test_rates_are_not_rounded(api):
    c = _setup(api)
    nov = _meses(api, c)[11]
    assert nov["tramo_tasa"] == "0.064" and nov["tramo_limite_inferior"] == "9290.50"


def test_large_expenses_ask_for_review_until_decided(api):
    c = _setup(api)
    big = _cfdi("CCCC0000-0000-4000-8000-000000000009", "2026-11-27T10:00:00", "GAS010101AA1", TEST_RFC, "123750.00", "19800.00")
    _import(api, c["id"], big)
    line = lambda: next(x for x in api.get(f"/clients/{c['id']}/provisional/2026/11").json()["deducciones"]  # noqa: E731
                        if x["rfc"] == "GAS010101AA1")
    assert line()["incluido"] and "Gasto grande" in line()["revisar"]
    api.put(f"/clients/{c['id']}/provisional/ajustes", json={"clave": line()["clave"], "incluir": False, "nota": "Parte relacionada"})
    assert line()["revisar"] is None and not line()["incluido"]


def test_expense_ieps_is_part_of_the_deduction(api):
    """Seen in the firm's worksheet: 511.02 + 37.78 of IEPS deducted as 548.80; only the IVA is credited."""
    c = _setup(api)
    xml = _cfdi("CCCC0000-0000-4000-8000-00000000000A", "2026-10-06T10:00:00", "SRF080527U49", TEST_RFC, "511.02", "6.21")
    xml = xml.replace(b'TotalImpuestosTrasladados="6.21">', b'TotalImpuestosTrasladados="43.99">').replace(
        b'<cfdi:Traslado Impuesto="002" Base="511.02" Importe="6.21"/>',
        b'<cfdi:Traslado Impuesto="002" Base="38.79" Importe="6.21"/><cfdi:Traslado Impuesto="003" Base="472.22" Importe="37.78"/>')
    _import(api, c["id"], xml)
    line = next(x for x in api.get(f"/clients/{c['id']}/provisional/2026/10").json()["deducciones"] if x["rfc"] == "SRF080527U49")
    assert line["base"] == "548.80" and line["iva"] == "6.21"
