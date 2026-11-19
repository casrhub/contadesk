from __future__ import annotations

import re
from datetime import datetime, timedelta
from enum import StrEnum

from pydantic import NaiveDatetime, field_validator
from sqlmodel import Field, SQLModel

from app.db import utcnow

RFC_PATTERN = r"^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$"
EFIRMA_WARN_DAYS = 30


class Regimen(StrEnum):
    PERSONA_MORAL = "moral"
    PERSONA_FISICA = "fisica"
    RESICO = "resico"


class Client(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    rfc: str = Field(index=True, unique=True)
    nombre: str
    regimen: Regimen | None = None
    notas: str | None = None
    activo: bool = True
    created_at: NaiveDatetime = Field(default_factory=utcnow)

    # e.firma, encrypted with the vault. Never returned by the API.
    efirma_cer: bytes | None = None
    efirma_key: bytes | None = None
    efirma_password: bytes | None = None
    efirma_serial: str | None = None
    efirma_valid_to: NaiveDatetime | None = None

    @property
    def has_efirma(self) -> bool:
        return self.efirma_cer is not None

    def efirma_status(self, now: datetime | None = None) -> str:
        now = now or utcnow()
        if not self.has_efirma or self.efirma_valid_to is None:
            return "sin_efirma"
        if self.efirma_valid_to <= now:
            return "vencida"
        if self.efirma_valid_to <= now + timedelta(days=EFIRMA_WARN_DAYS):
            return "por_vencer"
        return "vigente"


class ClientCreate(SQLModel):
    rfc: str
    nombre: str = Field(min_length=1)
    regimen: Regimen | None = None
    notas: str | None = None

    @field_validator("rfc")
    @classmethod
    def _normalize_rfc(cls, v: str) -> str:
        v = v.strip().upper()
        if not re.fullmatch(RFC_PATTERN, v):
            raise ValueError("RFC inválido (12 caracteres persona moral, 13 persona física)")
        return v


class ClientUpdate(SQLModel):
    nombre: str | None = None
    regimen: Regimen | None = None
    notas: str | None = None
    activo: bool | None = None


class ClientRead(SQLModel):
    id: int
    rfc: str
    nombre: str
    regimen: Regimen | None
    notas: str | None
    activo: bool
    efirma_status: str
    efirma_serial: str | None
    efirma_valid_to: NaiveDatetime | None

    @classmethod
    def from_client(cls, c: Client) -> ClientRead:
        return cls(
            id=c.id,
            rfc=c.rfc,
            nombre=c.nombre,
            regimen=c.regimen,
            notas=c.notas,
            activo=c.activo,
            efirma_status=c.efirma_status(),
            efirma_serial=c.efirma_serial,
            efirma_valid_to=c.efirma_valid_to,
        )
