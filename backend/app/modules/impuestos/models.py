"""What the accountant tells Contadesk once per client, and the decisions they make on expenses."""

from __future__ import annotations

from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel, UniqueConstraint

from app.db import utcnow


class PerfilFiscal(SQLModel, table=True):
    """Tax profile used for the provisional payment worksheet."""

    client_id: int = Field(foreign_key="client.id", primary_key=True)
    regimen_sat: str  # c_RegimenFiscal, e.g. "612" Actividades Empresariales y Profesionales
    inicio: str  # "2026-10": first month with activity in the year being calculated
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class AjusteDeduccion(SQLModel, table=True):
    """The accountant's decision on one expense line, overriding Contadesk's suggestion.

    clave: the invoice UUID, or "<complemento UUID>:<invoice UUID>" for a payment of a PPD invoice.
    """

    __table_args__ = (UniqueConstraint("client_id", "clave"),)

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    clave: str
    incluir: bool
    nota: str | None = None
    updated_at: NaiveDatetime = Field(default_factory=utcnow)
