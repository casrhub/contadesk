"""Parsing of CFDI XML (versions 3.3 and 4.0) and SAT metadata files."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation

from lxml import etree

CFDI_NAMESPACES = ("http://www.sat.gob.mx/cfd/4", "http://www.sat.gob.mx/cfd/3")
TFD_NS = "http://www.sat.gob.mx/TimbreFiscalDigital"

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


def parse_cfdi(xml: bytes) -> dict:
    """Return the fields of a stamped CFDI as a dict ready for the Cfdi model."""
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
        "receptor_rfc": (receptor.get("Rfc") or "").upper(),
        "receptor_nombre": receptor.get("Nombre"),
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
