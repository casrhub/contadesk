"""Nómina emitida broken down by concept in the Excel export (Nómina and Nómina resumen sheets)."""

import io

from openpyxl import load_workbook

from tests.conftest import TEST_RFC
from tests.test_api import _create_client
from tests.test_pagos import _import

RECIBO1 = "CCCC0000-0000-4000-8000-000000000001"
RECIBO2 = "CCCC0000-0000-4000-8000-000000000002"


def _recibo(uuid, empleado, sueldo, horas_extra, isr, infonavit, subsidio_causado="0.00"):
    """A weekly payroll receipt: sueldo + séptimo día + horas extra, minus IMSS, ISR and Infonavit."""
    percepciones = float(sueldo) + 317 + 2 * float(horas_extra)
    deducciones = 55.37 + float(isr) + float(infonavit)
    total = round(percepciones - deducciones, 2)
    return f"""<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:nomina12="http://www.sat.gob.mx/nomina12"
      Version="4.0" Fecha="2026-11-14T10:00:00" SubTotal="{percepciones:.2f}" Descuento="{deducciones:.2f}"
      Total="{total:.2f}" Moneda="MXN" TipoDeComprobante="N" MetodoPago="PUE">
      <cfdi:Emisor Rfc="{TEST_RFC}" Nombre="ESCUELA KEMPER URGATE" RegimenFiscal="601"/>
      <cfdi:Receptor Rfc="XAXX010101000" Nombre="EMPLEADO {empleado}" RegimenFiscalReceptor="605" UsoCFDI="CN01"/>
      <cfdi:Complemento>
        <nomina12:Nomina Version="1.2" TipoNomina="O" FechaPago="2026-11-14" FechaInicialPago="2026-11-09"
          FechaFinalPago="2026-11-15" NumDiasPagados="7">
          <nomina12:Receptor Curp="XEXX010101HNEXXXA4" NumEmpleado="{empleado}" PeriodicidadPago="02"
            SalarioDiarioIntegrado="334.82" Departamento="Reparto" Puesto="Chofer"/>
          <nomina12:Percepciones TotalSueldos="{percepciones:.2f}">
            <nomina12:Percepcion TipoPercepcion="001" Clave="SALARIO" Concepto="Sueldos y salarios" ImporteGravado="{sueldo}" ImporteExento="0.00"/>
            <nomina12:Percepcion TipoPercepcion="001" Clave="7MO" Concepto="Séptimo día proporcional" ImporteGravado="317.00" ImporteExento="0.00"/>
            <nomina12:Percepcion TipoPercepcion="019" Clave="019" Concepto="Horas extra" ImporteGravado="{horas_extra}" ImporteExento="{horas_extra}">
              <nomina12:HorasExtra Dias="1" TipoHoras="01" HorasExtra="3" ImportePagado="{2 * float(horas_extra):.2f}"/>
            </nomina12:Percepcion>
          </nomina12:Percepciones>
          <nomina12:Deducciones>
            <nomina12:Deduccion TipoDeduccion="001" Clave="001" Concepto="Seguridad social" Importe="55.37"/>
            <nomina12:Deduccion TipoDeduccion="002" Clave="002" Concepto="ISR" Importe="{isr}"/>
            <nomina12:Deduccion TipoDeduccion="010" Clave="CREDVIV" Concepto="Infonavit" Importe="{infonavit}"/>
          </nomina12:Deducciones>
          <nomina12:OtrosPagos>
            <nomina12:OtroPago TipoOtroPago="002" Clave="002" Concepto="Subsidio para el empleo" Importe="0.00">
              <nomina12:SubsidioAlEmpleo SubsidioCausado="{subsidio_causado}"/>
            </nomina12:OtroPago>
          </nomina12:OtrosPagos>
        </nomina12:Nomina>
        <tfd:TimbreFiscalDigital xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" UUID="{uuid}"/>
      </cfdi:Complemento>
    </cfdi:Comprobante>""".encode()


def _sheet(ws):
    header = [c.value for c in ws[1]]
    return [dict(zip(header, [c.value for c in r])) for r in ws.iter_rows(min_row=2) if r[1].value]


def test_nomina_sheets(api):
    c = _create_client(api)
    _import(api, c["id"], _recibo(RECIBO1, "1941", "1902.00", "356.62", "72.46", "558.29", "268.11"),
            _recibo(RECIBO2, "2009", "2000.00", "100.00", "90.00", "0.00"))
    wb = load_workbook(io.BytesIO(api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 11}).content))
    assert "Nómina" in wb.sheetnames and "Nómina resumen" in wb.sheetnames

    rows = _sheet(wb["Nómina"])
    r1 = [r for r in rows if r["UUID"] == RECIBO1]
    assert len(r1) == 7  # 3 percepciones, 3 deducciones, 1 otro pago
    assert [r["Tipo Concepto"] for r in r1] == ["PER"] * 3 + ["DED"] * 3 + ["OTR"]
    horas = next(r for r in r1 if r["Clave SAT"] == "019")
    assert (horas["Gravado"], horas["Exento"], horas["Clave SAT Desc"]) == (356.62, 356.62, "Horas extra")
    isr = next(r for r in r1 if r["Tipo Concepto"] == "DED" and r["Clave SAT"] == "002")
    assert isr["Importe Deducción/Otro Pago"] == 72.46 and isr["Gravado"] == 0
    assert r1[0]["Código Empleado"] == "1941" and r1[0]["Subsidio Causado"] == 268.11 and r1[0]["SDI"] == 334.82
    assert r1[0]["Clave SAT Desc"] == "Sueldos, Salarios  Rayas y Jornales"  # SAT's wording, double space included

    res = wb["Nómina resumen"]
    vals = {(r[0].value, r[3].value): r[7].value for r in res.iter_rows(min_row=2) if r[3].value}
    assert vals[("Percepción", "Sueldos y salarios")] == 3902.00
    assert vals[("Deducción", "ISR")] == 162.46
    assert vals[("Deducción", "Infonavit")] == 558.29
    checks = {r[0].value: r[7].value for r in res.iter_rows(min_row=2) if r[0].value}
    assert checks["Recibos vigentes"] == 2
    assert abs(checks["Diferencia"]) < 0.005  # net of the concepts equals the receipts' own Total


def test_no_nomina_sheets_without_payroll(api):
    c = _create_client(api)
    wb = load_workbook(io.BytesIO(api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 11}).content))
    assert "Nómina" not in wb.sheetnames
