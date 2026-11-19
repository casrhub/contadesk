"""Validation of a client's e.firma (FIEL) before it is stored."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from satcfdi.models import Signer
from satcfdi.models.certificate import CertificateType


class EfirmaError(ValueError):
    pass


@dataclass(frozen=True)
class EfirmaInfo:
    rfc: str
    legal_name: str | None
    serial: str
    valid_from: datetime
    valid_to: datetime


def load_signer(cer: bytes, key: bytes, password: str) -> Signer:
    try:
        return Signer.load(certificate=cer, key=key, password=password)
    except Exception as e:  # satcfdi/cryptography raise several types; the message is what matters
        raise EfirmaError(
            "No se pudo abrir la e.firma. Verifique que el .cer y el .key sean del mismo "
            "certificado y que la contraseña sea correcta."
        ) from e


def inspect_efirma(cer: bytes, key: bytes, password: str) -> EfirmaInfo:
    signer = load_signer(cer, key, password)
    if signer.type == CertificateType.CSD:
        raise EfirmaError(
            "Este certificado es un CSD (sello digital para facturar), no una e.firma. "
            "La descarga masiva del SAT requiere la e.firma (FIEL)."
        )
    if signer.rfc is None:
        raise EfirmaError("El certificado no contiene un RFC; no parece una e.firma del SAT.")
    x509 = signer.certificate.to_cryptography()
    return EfirmaInfo(
        rfc=str(signer.rfc).upper(),
        legal_name=signer.legal_name,
        serial=signer.certificate_number,
        valid_from=x509.not_valid_before_utc.replace(tzinfo=None),
        valid_to=x509.not_valid_after_utc.replace(tzinfo=None),
    )
