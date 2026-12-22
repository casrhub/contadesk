"""Parsing of CFDI XML (versions 3.3 and 4.0) and SAT metadata files."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation

from lxml import etree

CFDI_NAMESPACES = ("http://www.sat.gob.mx/cfd/4", "http://www.sat.gob.mx/cfd/3")
TFD_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"
IMPLOCAL_NS = "http://www.sat.gob.mx/implocal"
# Complemento de pagos: 2.0 (CFDI 4.0) and 1.0 (CFDI 3.3).
PAGOS_NAMESPACES = ("http://www.sat.gob.mx/Pagos20", "http://www.sat.gob.mx/Pagos")

# Bump when parse_cfdi extracts new fields, so stored XMLs are re-read (see store.reparse_outdated).
PARSER_VERSION = 5

IMPUESTO_ISR = "001"
IMPUESTO_IVA = "002"
IMPUESTO_IEPS = "003"

# Hardened parser: no external entities, no network (XML from third parties is untrusted).
_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)


class CfdiParseError(ValueError):
    pass


def _dec(value: str | None) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def _sum_taxes(nodes, impuesto: str) -> Decimal | None:
    total = None
    for n in nodes:
        if n.get("Impuesto") == impuesto:
            amount = _dec(n.get("Importe"))
            if amount is not None:
                total = (total or Decimal(0)) + amount
    return total


def _sum_amounts(nodes) -> Decimal | None:
    amounts = [a for a in (_dec(n.get("Importe")) for n in nodes) if a is not None]
    return sum(amounts, Decimal(0)) if amounts else None


def _sum_values(values) -> Decimal | None:
    values = [v for v in values if v is not None]
    return sum(values, Decimal(0)) if values else None


def _sum_dr(nodes, impuesto: str, attr: str = "ImporteDR") -> Decimal | None:
    amounts = [a for a in (_dec(n.get(attr)) for n in nodes if n.get("ImpuestoDR") == impuesto) if a is not None]
    return sum(amounts, Decimal(0)) if amounts else None


def parse_pagos(root) -> list[dict]:
    """One dict per paid invoice (DoctoRelacionado) in a complemento de pagos; [] if there is none."""
    out = []
    for pns in PAGOS_NAMESPACES:
        for pago in root.iter(f"{{{pns}}}Pago"):
            fecha_pago = _dt(pago.get("FechaPago"))
            for dr in pago.findall(f"{{{pns}}}DoctoRelacionado"):
                tras = dr.findall(f"{{{pns}}}ImpuestosDR/{{{pns}}}TrasladosDR/{{{pns}}}TrasladoDR")
                ret = dr.findall(f"{{{pns}}}ImpuestosDR/{{{pns}}}RetencionesDR/{{{pns}}}RetencionDR")
                parcialidad = dr.get("NumParcialidad")
                out.append({
                    "fecha_pago": fecha_pago,
                    "forma_pago": pago.get("FormaDePagoP"),
                    "moneda_pago": pago.get("MonedaP"),
                    "docto_uuid": (dr.get("IdDocumento") or "").strip().upper(),
                    "docto_serie": dr.get("Serie"),
                    "docto_folio": dr.get("Folio"),
                    "moneda_docto": dr.get("MonedaDR"),
                    "num_parcialidad": int(parcialidad) if parcialidad and parcialidad.isdigit() else None,
                    "saldo_anterior": _dec(dr.get("ImpSaldoAnt")),
                    "pagado": _dec(dr.get("ImpPagado")),
                    "saldo_insoluto": _dec(dr.get("ImpSaldoInsoluto")),
                    "iva_base": _sum_dr(tras, IMPUESTO_IVA, "BaseDR"),
                    "iva_trasladado": _sum_dr(tras, IMPUESTO_IVA),
                    "iva_retenido": _sum_dr(ret, IMPUESTO_IVA),
                    "isr_retenido": _sum_dr(ret, IMPUESTO_ISR),
                })
    return out


def montos_pagos(root) -> tuple[Decimal | None, Decimal | None]:
    """(applied, declared) amounts of a complemento de pagos, in MXN. Its Total is always 0 by SAT rule.

    applied: what the payments apply to invoices (each ImpPagado, converted with EquivalenciaDR and
    TipoCambioP). This is the amount that counts. declared: Totales/MontoTotalPagos (2.0), or the sum of
    each Pago's Monto (1.0 has no Totales). SAT lets Monto exceed what is applied, so they can differ.
    """
    for pns in PAGOS_NAMESPACES:
        pagos = list(root.iter(f"{{{pns}}}Pago"))
        if not pagos:
            continue
        applied = declared = None
        for pago in pagos:
            rate = (_dec(pago.get("TipoCambioP")) or 1) if pago.get("MonedaP") not in (None, "MXN") else 1
            monto = _dec(pago.get("Monto"))
            if monto is not None:
                declared = (declared or Decimal(0)) + monto * rate
            for dr in pago.findall(f"{{{pns}}}DoctoRelacionado"):
                paid = _dec(dr.get("ImpPagado"))
                if paid is not None:
                    applied = (applied or Decimal(0)) + paid / (_dec(dr.get("EquivalenciaDR")) or 1) * rate
        totales = root.find(f".//{{{pns}}}Totales")
        if totales is not None and _dec(totales.get("MontoTotalPagos")) is not None:
            declared = _dec(totales.get("MontoTotalPagos"))
        q = Decimal("0.01")
        return (applied.quantize(q) if applied is not None else declared and declared.quantize(q),
                declared.quantize(q) if declared is not None else None)
    return None, None


def parse_cfdi(xml: bytes) -> dict:
    """Return the fields of a stamped CFDI as a dict for the Cfdi model.

    "pagos" (paid invoices of a complemento de pagos) is not a Cfdi column: callers pop it.
    """
    try:
        root = etree.fromstring(xml, parser=_XML_PARSER)
    except etree.XMLSyntaxError as e:
        raise CfdiParseError(f"XML inválido: {e}") from e

    ns = etree.QName(root).namespace
    if ns not in CFDI_NAMESPACES or etree.QName(root).localname != "Comprobante":
        raise CfdiParseError("El archivo no es un CFDI (no tiene cfdi:Comprobante)")

    tfd = root.find(f".//{{{TFD_NS}}}TimbreFiscalDigital")
    if tfd is None or not tfd.get("UUID"):
        raise CfdiParseError("El CFDI no está timbrado (no tiene TimbreFiscalDigital)")

    emisor = root.find(f"{{{ns}}}Emisor")
    receptor = root.find(f"{{{ns}}}Receptor")
    if emisor is None or receptor is None:
        raise CfdiParseError("El CFDI no tiene Emisor o Receptor")

    # Only the Comprobante-level Impuestos summary; Concepto-level taxes would double count.
    impuestos = root.find(f"{{{ns}}}Impuestos")
    traslados = impuestos.findall(f"{{{ns}}}Traslados/{{{ns}}}Traslado") if impuestos is not None else []
    retenciones = impuestos.findall(f"{{{ns}}}Retenciones/{{{ns}}}Retencion") if impuestos is not None else []

    # Local taxes (e.g. impuesto sobre hospedaje): complemento implocal, outside cfdi:Impuestos.
    loc_tras = root.findall(f".//{{{IMPLOCAL_NS}}}TrasladosLocales")
    loc_ret = root.findall(f".//{{{IMPLOCAL_NS}}}RetencionesLocales")
    loc_names = list(dict.fromkeys(n.get("ImpLocTrasladado") for n in loc_tras if n.get("ImpLocTrasladado")))

    pagos = parse_pagos(root)
    montos = montos_pagos(root)
    fecha = _dt(root.get("Fecha"))
    if fecha is None:
        raise CfdiParseError("El CFDI no tiene Fecha válida")

    return {
        "uuid": tfd.get("UUID").upper(),
        "version": root.get("Version"),
        "tipo_comprobante": root.get("TipoDeComprobante"),
        "serie": root.get("Serie"),
        "folio": root.get("Folio"),
        "fecha": fecha,
        "fecha_timbrado": _dt(tfd.get("FechaTimbrado")),
        "emisor_rfc": (emisor.get("Rfc") or "").upper(),
        "emisor_nombre": emisor.get("Nombre"),
        "emisor_regimen": emisor.get("RegimenFiscal"),
        "receptor_rfc": (receptor.get("Rfc") or "").upper(),
        "receptor_nombre": receptor.get("Nombre"),
        "receptor_regimen": receptor.get("RegimenFiscalReceptor"),  # CFDI 4.0 only
        "uso_cfdi": receptor.get("UsoCFDI"),
        "metodo_pago": root.get("MetodoPago"),
        "forma_pago": root.get("FormaPago"),
        "moneda": root.get("Moneda"),
        "tipo_cambio": _dec(root.get("TipoCambio")),
        "subtotal": _dec(root.get("SubTotal")),
        "descuento": _dec(root.get("Descuento")),
        "total": _dec(root.get("Total")),
        "iva_trasladado": _sum_taxes(traslados, IMPUESTO_IVA),
        "ieps_trasladado": _sum_taxes(traslados, IMPUESTO_IEPS),
        "iva_retenido": _sum_taxes(retenciones, IMPUESTO_IVA),
        "isr_retenido": _sum_taxes(retenciones, IMPUESTO_ISR),
        "implocal_nombre": ", ".join(loc_names) or None,
        "implocal_trasladado": _sum_amounts(loc_tras),
        "implocal_retenido": _sum_amounts(loc_ret),
        "parser_version": PARSER_VERSION,
        "monto_pagos": montos[0],
        "monto_declarado": montos[1],
        "iva_pagos": _sum_values(p["iva_trasladado"] for p in pagos),
        "pagos": pagos,
    }


_EFECTO = {"I": "I", "E": "E", "P": "P", "N": "N", "T": "T", "Ingreso": "I", "Egreso": "E",
           "Pago": "P", "Nómina": "N", "Nomina": "N", "Traslado": "T"}


def parse_metadata(text: str) -> list[dict]:
    """Parse a SAT metadata file: '~'-delimited, first row is the header.

    Columns (SAT): Uuid~RfcEmisor~NombreEmisor~RfcReceptor~NombreReceptor~RfcPac~
    FechaEmision~FechaCertificacionSat~Monto~EfectoComprobante~Estatus~FechaCancelacion
    """
    rows = []
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter="~", quoting=csv.QUOTE_NONE)
    for raw in reader:
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        uuid = row.get("Uuid")
        fecha = _dt(row.get("FechaEmision"))
        if not uuid or fecha is None:
            continue
        rows.append({
            "uuid": uuid.upper(),
            "emisor_rfc": row.get("RfcEmisor", "").upper(),
            "emisor_nombre": row.get("NombreEmisor") or None,
            "receptor_rfc": row.get("RfcReceptor", "").upper(),
            "receptor_nombre": row.get("NombreReceptor") or None,
            "fecha": fecha,
            "fecha_timbrado": _dt(row.get("FechaCertificacionSat")),
            "total": _dec(row.get("Monto")),
            "tipo_comprobante": _EFECTO.get(row.get("EfectoComprobante", ""), row.get("EfectoComprobante") or None),
            "estatus": "vigente" if row.get("Estatus") == "1" else "cancelado",
            "fecha_cancelacion": _dt(row.get("FechaCancelacion")),
        })
    return rows
