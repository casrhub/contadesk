from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import Table, delete, func, update
from sqlmodel import Session, SQLModel, select

from app.context import AppContext, get_ctx, get_session
from app.core.efirma import EfirmaError, inspect_efirma
from app.core.models import Client, ClientCreate, ClientRead, ClientUpdate

router = APIRouter(prefix="/clients", tags=["clientes"])

MAX_EFIRMA_FILE = 64 * 1024  # .cer and .key are ~2 KB; anything larger is the wrong file

# Modules register checks that can block deleting a client (e.g. a download in progress).
# Each returns a reason in Spanish, or None when deleting is fine.
DELETE_GUARDS: list[Callable[[Session, int], str | None]] = []


def _get_client(session: Session, client_id: int) -> Client:
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Cliente no encontrado")
    return client


@router.get("", response_model=list[ClientRead])
def list_clients(include_inactive: bool = False, session: Session = Depends(get_session)):
    q = select(Client).order_by(Client.nombre)
    if not include_inactive:
        q = q.where(Client.activo)
    return [ClientRead.from_client(c) for c in session.exec(q)]


@router.post("", response_model=ClientRead, status_code=201)
def create_client(data: ClientCreate, session: Session = Depends(get_session)):
    if session.exec(select(Client).where(Client.rfc == data.rfc)).first():
        raise HTTPException(409, f"Ya existe un cliente con RFC {data.rfc}")
    client = Client.model_validate(data)
    session.add(client)
    session.commit()
    session.refresh(client)
    return ClientRead.from_client(client)


@router.get("/{client_id}", response_model=ClientRead)
def get_client(client_id: int, session: Session = Depends(get_session)):
    return ClientRead.from_client(_get_client(session, client_id))


@router.patch("/{client_id}", response_model=ClientRead)
def update_client(client_id: int, data: ClientUpdate, session: Session = Depends(get_session)):
    client = _get_client(session, client_id)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(client, k, v)
    session.commit()
    session.refresh(client)
    return ClientRead.from_client(client)


async def _read_limited(f: UploadFile, label: str) -> bytes:
    data = await f.read(MAX_EFIRMA_FILE + 1)
    if not data or len(data) > MAX_EFIRMA_FILE:
        raise HTTPException(422, f"El archivo {label} no es válido")
    return data


@router.put("/{client_id}/efirma", response_model=ClientRead)
async def upload_efirma(
    client_id: int,
    cer: UploadFile = File(..., description="Certificado .cer"),
    key: UploadFile = File(..., description="Llave privada .key"),
    password: str = Form(...),
    session: Session = Depends(get_session),
    ctx: AppContext = Depends(get_ctx),
):
    client = _get_client(session, client_id)
    cer_bytes = await _read_limited(cer, ".cer")
    key_bytes = await _read_limited(key, ".key")
    try:
        info = inspect_efirma(cer_bytes, key_bytes, password)
    except EfirmaError as e:
        raise HTTPException(422, str(e)) from e
    if info.rfc != client.rfc:
        raise HTTPException(
            422, f"La e.firma pertenece al RFC {info.rfc}, pero el cliente es {client.rfc}."
        )

    client.efirma_cer = ctx.vault.encrypt(cer_bytes)
    client.efirma_key = ctx.vault.encrypt(key_bytes)
    client.efirma_password = ctx.vault.encrypt(password.encode())
    client.efirma_serial = info.serial
    client.efirma_valid_to = info.valid_to
    session.commit()
    session.refresh(client)
    return ClientRead.from_client(client)


@router.delete("/{client_id}/efirma", response_model=ClientRead)
def delete_efirma(client_id: int, session: Session = Depends(get_session)):
    client = _get_client(session, client_id)
    client.efirma_cer = client.efirma_key = client.efirma_password = None
    client.efirma_serial = client.efirma_valid_to = None
    session.commit()
    session.refresh(client)
    return ClientRead.from_client(client)


def _client_tables() -> list[tuple[Table, object]]:
    """(table, client_id column) of every table that points at a client, dependents first."""
    found = []
    for table in reversed(SQLModel.metadata.sorted_tables):
        for column in table.columns:
            if any(fk.column.table.name == Client.__tablename__ for fk in column.foreign_keys):
                found.append((table, column))
    return found


@router.get("/{client_id}/usage")
def client_usage(client_id: int, session: Session = Depends(get_session)) -> dict[str, int]:
    """How many rows each table holds for the client, to show before deleting it."""
    _get_client(session, client_id)
    counts = {t.name: session.exec(select(func.count()).select_from(t).where(c == client_id)).one()
              for t, c in _client_tables()}
    return {k: v for k, v in counts.items() if v}


@router.delete("/{client_id}", status_code=204)
def delete_client(client_id: int, session: Session = Depends(get_session)):
    """Delete the client, its e.firma and its records in the database. Downloaded XML files stay on disk."""
    client = _get_client(session, client_id)
    for guard in DELETE_GUARDS:
        if reason := guard(session, client_id):
            raise HTTPException(409, reason)
    for table, column in _client_tables():
        if column.nullable:  # e.g. notices: keep the history, just unlink it
            session.exec(update(table).where(column == client_id).values({column.name: None}))
        else:
            session.exec(delete(table).where(column == client_id))
    session.delete(client)
    session.commit()
