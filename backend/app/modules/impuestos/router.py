"""Provisional payment worksheet (ISR and IVA) per client and month."""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, field_validator
from sqlmodel import Session, select

from app.context import get_session
from app.core.models import Client
from app.db import utcnow
from app.modules.impuestos import actividad_empresarial as ae
from app.modules.impuestos.models import AjusteDeduccion, PerfilFiscal
from app.modules.impuestos.tarifas import MONTHLY

router = APIRouter(tags=["impuestos"])

SUPPORTED = {"612": "Personas Físicas con Actividades Empresariales y Profesionales"}


def _client(session: Session, client_id: int) -> Client:
    c = session.get(Client, client_id)
    if c is None:
        raise HTTPException(404, "Cliente no encontrado")
    return c


class PerfilIn(BaseModel):
    regimen_sat: str
    inicio: str  # "2026-10"

    @field_validator("regimen_sat")
    @classmethod
    def _regimen(cls, v: str) -> str:
        if v not in SUPPORTED:
            raise ValueError("Por ahora el cálculo solo está disponible para el régimen 612")
        return v

    @field_validator("inicio")
    @classmethod
    def _inicio(cls, v: str) -> str:
        if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", v):
            raise ValueError("Indica el mes como AAAA-MM")
        return v


@router.get("/clients/{client_id}/perfil-fiscal", response_model=PerfilFiscal | None)
def get_perfil(client_id: int, session: Session = Depends(get_session)):
    _client(session, client_id)
    return session.get(PerfilFiscal, client_id)


@router.put("/clients/{client_id}/perfil-fiscal", response_model=PerfilFiscal)
def put_perfil(client_id: int, data: PerfilIn, session: Session = Depends(get_session)):
    _client(session, client_id)
    p = session.get(PerfilFiscal, client_id) or PerfilFiscal(client_id=client_id, regimen_sat=data.regimen_sat, inicio=data.inicio)
    p.regimen_sat, p.inicio, p.updated_at = data.regimen_sat, data.inicio, utcnow()
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


@router.get("/clients/{client_id}/provisional")
def provisional(client_id: int, year: int = Query(ge=2014, le=2100), month: int | None = Query(None, ge=1, le=12),
                session: Session = Depends(get_session)):
    """The year's worksheet up to `month` (default: the last month that has ended)."""
    _client(session, client_id)
    if year not in MONTHLY:
        raise HTTPException(422, f"Aún no está cargada la tarifa de ISR de {year}")
    now = datetime.now()
    until = month or (12 if year < now.year else max(now.month - 1, 1))
    perfil, meses = ae.calcular(session, client_id, year, until)
    return {"perfil": perfil, "meses": [ae.as_dict(m) for m in meses]}


@router.get("/clients/{client_id}/provisional/{year}/{month}")
def provisional_detalle(client_id: int, year: int, month: int, session: Session = Depends(get_session)):
    _client(session, client_id)
    ingresos, deducciones = ae.detalle(session, client_id, year, month)
    return {"ingresos": [ae.as_dict(x) for x in ingresos], "deducciones": [ae.as_dict(x) for x in deducciones]}


class AjusteIn(BaseModel):
    clave: str
    incluir: bool
    nota: str | None = None


@router.put("/clients/{client_id}/provisional/ajustes", response_model=AjusteDeduccion)
def put_ajuste(client_id: int, data: AjusteIn, session: Session = Depends(get_session)):
    _client(session, client_id)
    a = session.exec(select(AjusteDeduccion).where(
        AjusteDeduccion.client_id == client_id, AjusteDeduccion.clave == data.clave)).first()
    if a is None:
        a = AjusteDeduccion(client_id=client_id, clave=data.clave, incluir=data.incluir)
    a.incluir, a.nota, a.updated_at = data.incluir, (data.nota or "").strip() or None, utcnow()
    session.add(a)
    session.commit()
    session.refresh(a)
    return a


@router.delete("/clients/{client_id}/provisional/ajustes/{clave}", status_code=204)
def delete_ajuste(client_id: int, clave: str, session: Session = Depends(get_session)):
    """Back to Contadesk's suggestion for that line."""
    for a in session.exec(select(AjusteDeduccion).where(
            AjusteDeduccion.client_id == client_id, AjusteDeduccion.clave == clave)):
        session.delete(a)
    session.commit()
