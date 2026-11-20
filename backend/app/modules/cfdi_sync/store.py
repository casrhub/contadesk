"""Saving CFDIs to disk and to the database (idempotent: re-downloading never duplicates)."""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

from sqlmodel import Session, select

from app.core.models import Client
from app.db import utcnow
from app.modules.cfdi_sync.models import Cfdi, CfdiStatusEvent, Direction, StatusSource
from app.modules.cfdi_sync.parser import CfdiParseError, parse_cfdi, parse_metadata

MAX_ZIP_MEMBER = 20 * 1024 * 1024  # guard against zip bombs


def xml_relpath(client_rfc: str, direction: Direction, fecha, uuid: str) -> Path:
    """Folder layout the accountants already know: RFC/año/mes/emitidos|recibidos/UUID.xml"""
    return Path(client_rfc) / f"{fecha:%Y}" / f"{fecha:%m}" / direction.value / f"{uuid}.xml"


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _infer_direction(client: Client, fields: dict) -> Direction | None:
    if fields["emisor_rfc"] == client.rfc:
        return Direction.EMITIDOS
    if fields["receptor_rfc"] == client.rfc:
        return Direction.RECIBIDOS
    return None


def _upsert(session: Session, client_id: int, uuid: str, values: dict) -> bool:
    """Insert or update one Cfdi. Returns True if it was new."""
    existing = session.exec(
        select(Cfdi).where(Cfdi.client_id == client_id, Cfdi.uuid == uuid)
    ).first()
    if existing is None:
        session.add(Cfdi(client_id=client_id, uuid=uuid, **values))
        return True
    new_status = values.get("estatus")
    if new_status is not None:
        record_status_change(session, existing, new_status, StatusSource.DESCARGA)
    for k, v in values.items():
        if v is not None:
            setattr(existing, k, v)
    existing.updated_at = utcnow()
    return False


KNOWN_STATUSES = ("vigente", "cancelado")


def record_status_change(session: Session, cfdi: Cfdi, new_status: str, source: StatusSource) -> bool:
    """Log a change between known statuses (the first status a CFDI gets is not a "change").
    Returns True if an event was recorded. Does not modify cfdi.estatus itself."""
    if cfdi.estatus not in KNOWN_STATUSES or new_status not in KNOWN_STATUSES or new_status == cfdi.estatus:
        return False
    if cfdi.id is None:
        session.flush()
    session.add(CfdiStatusEvent(cfdi_id=cfdi.id, client_id=cfdi.client_id,
                                old_status=cfdi.estatus, new_status=new_status, source=source))
    return True


def save_cfdi_xml(
    session: Session, cfdi_dir: Path, client: Client, xml: bytes,
    direction: Direction | None = None, source: str = "sat",
) -> bool:
    """Parse, store the file and upsert the row. Returns True if new. Raises CfdiParseError."""
    fields = parse_cfdi(xml)
    inferred = _infer_direction(client, fields)
    if inferred is None:
        raise CfdiParseError(
            f"El CFDI {fields['uuid']} no es de {client.rfc} (emisor {fields['emisor_rfc']}, "
            f"receptor {fields['receptor_rfc']})"
        )
    direction = direction or inferred
    rel = xml_relpath(client.rfc, direction, fields["fecha"], fields["uuid"])
    _write_atomic(cfdi_dir / rel, xml)
    uuid = fields.pop("uuid")
    values = {**fields, "direction": direction, "xml_path": rel.as_posix(), "source": source}
    if source == "manual":
        values["status_check_due"] = True  # imported files carry no status: ask SAT
    return _upsert(session, client.id, uuid, values)


def save_metadata(session: Session, client: Client, text: str, direction: Direction) -> tuple[int, int]:
    """Upsert metadata rows (status, parties, total). Rows with no XML yet show up as
    "solo metadata", which is how missing XMLs are detected. Returns (processed, new)."""
    processed = new = 0
    for row in parse_metadata(text):
        uuid = row.pop("uuid")
        is_new = _upsert(session, client.id, uuid, {**row, "direction": direction, "status_checked_at": utcnow()})
        processed += 1
        new += int(is_new)
    return processed, new


def iter_zip(data: bytes, suffixes: tuple[str, ...]):
    """Yield (name, bytes) for members of a SAT package with the given suffixes."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.lower().endswith(suffixes):
                continue
            if info.file_size > MAX_ZIP_MEMBER:
                continue
            yield info.filename, zf.read(info)
