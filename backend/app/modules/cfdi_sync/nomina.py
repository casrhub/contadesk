"""Breakdown of CFDI de nómina (complemento Nómina 1.2) into its concepts, for the Excel export.

One row per percepción, deducción and otro pago of each receipt, like CONTPAQi's "nóminas desglose de
conceptos" report, so the accountant can match each concept (sueldo, ISR, puntualidad…) against the
payroll entry in their books.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from lxml import etree

from app.modules.cfdi_sync.models import Cfdi, Direction
from app.modules.cfdi_sync.parser import _XML_PARSER, _dec, _dt

NOMINA_NS = "http://www.sat.gob.mx/nomina12"

TIPO_CONCEPTO = {"PER": "Percepción", "DED": "Deducción", "OTR": "Otro pago"}

# SAT catalogs c_TipoPercepcion, c_TipoDeduccion and c_TipoOtroPago (Nómina 1.2), as SAT words them.
TIPO_PERCEPCION = {
    "001": "Sueldos, Salarios  Rayas y Jornales",
    "002": "Gratificación Anual (Aguinaldo)",
    "003": "Participación de los Trabajadores en las Utilidades PTU",
    "004": "Reembolso de Gastos Médicos Dentales y Hospitalarios",
    "005": "Fondo de Ahorro",
    "006": "Caja de ahorro",
    "009": "Contribuciones a Cargo del Trabajador Pagadas por el Patrón",
    "010": "Premios por puntualidad",
    "011": "Prima de Seguro de vida",
    "012": "Seguro de Gastos Médicos Mayores",
    "013": "Cuotas Sindicales Pagadas por el Patrón",
    "014": "Subsidios por incapacidad",
    "015": "Becas para trabajadores y/o hijos",
    "019": "Horas extra",
    "020": "Prima dominical",
    "021": "Prima vacacional",
    "022": "Prima por antigüedad",
    "023": "Pagos por separación",
    "024": "Seguro de retiro",
    "025": "Indemnizaciones",
    "026": "Reembolso por funeral",
    "027": "Cuotas de seguridad social pagadas por el patrón",
    "028": "Comisiones",
    "029": "Vales de despensa",
    "030": "Vales de restaurante",
    "031": "Vales de gasolina",
    "032": "Vales de ropa",
    "033": "Ayuda para renta",
    "034": "Ayuda para artículos escolares",
    "035": "Ayuda para anteojos",
    "036": "Ayuda para transporte",
    "037": "Ayuda para gastos de funeral",
    "038": "Otros ingresos por salarios",
    "039": "Jubilaciones, pensiones o haberes de retiro",
    "044": "Jubilaciones, pensiones o haberes de retiro en parcialidades",
    "045": "Ingresos en acciones o títulos valor que representan bienes",
    "046": "Ingresos asimilados a salarios",
    "047": "Alimentación diferentes a los establecidos en el Art 94 último párrafo LISR",
    "048": "Habitación",
    "049": "Premios por asistencia",
    "050": "Viáticos",
}
TIPO_DEDUCCION = {
    "001": "Seguridad social",
    "002": "ISR",
    "003": "Aportaciones a retiro, cesantía en edad avanzada y vejez.",
    "004": "Otros",
    "005": "Aportaciones a Fondo de vivienda",
    "006": "Descuento por incapacidad",
    "007": "Pensión alimenticia",
    "008": "Renta",
    "009": "Préstamos provenientes del Fondo Nacional de la Vivienda para los Trabajadores",
    "010": "Pago por crédito de vivienda",
    "011": "Pago de abonos INFONACOT",
    "012": "Anticipo de salarios",
    "013": "Pagos hechos con exceso al trabajador",
    "014": "Errores",
    "015": "Pérdidas",
    "016": "Averías",
    "017": "Adquisición de artículos producidos por la empresa o establecimiento",
    "018": "Cuotas para la constitución y fomento de sociedades cooperativas y de cajas de ahorro",
    "019": "Cuotas sindicales",
    "020": "Ausencia (Ausentismo)",
    "021": "Cuotas obrero patronales",
    "022": "Impuestos Locales",
    "023": "Aportaciones voluntarias",
    "024": "Ajuste en Gratificación Anual (Aguinaldo) Exento",
    "025": "Ajuste en Gratificación Anual (Aguinaldo) Gravado",
}
TIPO_OTRO_PAGO = {
    "001": "Reintegro de ISR pagado en exceso (siempre que no haya sido enterado al SAT).",
    "002": "Subsidio para el empleo (efectivamente entregado al trabajador).",
    "003": "Viáticos (entregados al trabajador).",
    "004": "Aplicación de saldo a favor por compensación anual.",
    "005": "Reintegro de ISR retenido en exceso de ejercicio anterior (siempre que no haya sido enterado al SAT).",
    "006": "Alimentos en bienes (Servicios de comedor y comida) Art 94 último párrafo LISR.",
    "007": "ISR ajustado por subsidio.",
    "008": "Subsidio efectivamente entregado que no correspondía.",
    "009": "Reembolso de descuentos efectuados para el crédito de vivienda.",
    "999": "Pagos distintos a los listados y que no deben considerarse como ingreso por sueldos, salarios o ingresos asimilados.",
}
_CATALOG = {"PER": TIPO_PERCEPCION, "DED": TIPO_DEDUCCION, "OTR": TIPO_OTRO_PAGO}
_ORDER = {"PER": 0, "DED": 1, "OTR": 2}


@dataclass
class ConceptoNomina:
    cfdi: Cfdi
    curp: str | None
    fecha_inicial: date | None
    fecha_final: date | None
    fecha_pago: date | None
    periodicidad: str | None
    num_empleado: str | None
    departamento: str | None
    puesto: str | None
    sdi: Decimal | None
    tipo: str  # PER, DED or OTR
    clave_sat: str | None
    clave: str | None  # the employer's own key
    concepto: str | None  # the employer's own name for it
    gravado: Decimal | None
    exento: Decimal | None
    importe: Decimal | None  # deducciones and otros pagos
    subsidio_causado: Decimal | None  # per receipt, repeated on each of its rows

    @property
    def clave_sat_desc(self) -> str:
        return _CATALOG[self.tipo].get(self.clave_sat or "", "")

    @property
    def total_concepto(self) -> Decimal:
        if self.tipo == "PER":
            return (self.gravado or 0) + (self.exento or 0)
        return self.importe or Decimal(0)


def _date(value: str | None) -> date | None:
    dt = _dt(value)
    return dt.date() if dt else None


def conceptos(cfdi: Cfdi, xml: bytes) -> list[ConceptoNomina]:
    """Every concept of one receipt. Empty if the XML has no Nómina 1.2 complement."""
    try:
        root = etree.fromstring(xml, parser=_XML_PARSER)
    except etree.XMLSyntaxError:
        return []
    out: list[ConceptoNomina] = []
    for nom in root.iter(f"{{{NOMINA_NS}}}Nomina"):
        rec = nom.find(f"{{{NOMINA_NS}}}Receptor")
        rec = rec if rec is not None else {}
        subsidio = None
        for s in nom.iter(f"{{{NOMINA_NS}}}SubsidioAlEmpleo"):
            subsidio = (subsidio or Decimal(0)) + (_dec(s.get("SubsidioCausado")) or 0)
        common = dict(
            cfdi=cfdi, curp=rec.get("Curp"), fecha_inicial=_date(nom.get("FechaInicialPago")),
            fecha_final=_date(nom.get("FechaFinalPago")), fecha_pago=_date(nom.get("FechaPago")),
            periodicidad=rec.get("PeriodicidadPago"), num_empleado=rec.get("NumEmpleado"),
            departamento=rec.get("Departamento"), puesto=rec.get("Puesto"),
            sdi=_dec(rec.get("SalarioDiarioIntegrado")), subsidio_causado=subsidio,
        )
        for p in nom.iter(f"{{{NOMINA_NS}}}Percepcion"):
            out.append(ConceptoNomina(**common, tipo="PER", clave_sat=p.get("TipoPercepcion"), clave=p.get("Clave"),
                                      concepto=p.get("Concepto"), gravado=_dec(p.get("ImporteGravado")),
                                      exento=_dec(p.get("ImporteExento")), importe=None))
        for d in nom.iter(f"{{{NOMINA_NS}}}Deduccion"):
            out.append(ConceptoNomina(**common, tipo="DED", clave_sat=d.get("TipoDeduccion"), clave=d.get("Clave"),
                                      concepto=d.get("Concepto"), gravado=None, exento=None,
                                      importe=_dec(d.get("Importe"))))
        for o in nom.iter(f"{{{NOMINA_NS}}}OtroPago"):
            out.append(ConceptoNomina(**common, tipo="OTR", clave_sat=o.get("TipoOtroPago"), clave=o.get("Clave"),
                                      concepto=o.get("Concepto"), gravado=None, exento=None,
                                      importe=_dec(o.get("Importe"))))
    out.sort(key=lambda c: (_ORDER[c.tipo], c.clave_sat or "", c.concepto or ""))
    return out


def conceptos_del_periodo(cfdis: list[Cfdi], cfdi_dir: Path) -> tuple[list[ConceptoNomina], list[Cfdi]]:
    """Concepts of the emitted nómina receipts, read from their stored XMLs.

    Returns (concepts, receipts without XML): a cancelled receipt known only from SAT metadata has no
    breakdown.
    """
    rows: list[ConceptoNomina] = []
    missing: list[Cfdi] = []
    base = cfdi_dir.resolve()
    for c in sorted(cfdis, key=lambda c: (c.fecha, c.receptor_nombre or "", c.uuid)):
        if c.tipo_comprobante != "N" or c.direction != Direction.EMITIDOS:
            continue
        path = (base / c.xml_path).resolve() if c.xml_path else None
        if path is None or not path.is_relative_to(base) or not path.exists():
            missing.append(c)
            continue
        rows.extend(conceptos(c, path.read_bytes()))
    return rows, missing
