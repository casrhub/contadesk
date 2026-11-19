from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import String, TypeDecorator, event
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class DecimalText(TypeDecorator):
    """Stores money as exact decimal text. SQLite has no native decimal and floats lose cents."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else str(Decimal(value))

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


def make_engine(db_path) -> Engine:
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")  # API and worker thread read/write concurrently
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    return engine


def init_db(engine: Engine) -> None:
    # Import models so they register on SQLModel.metadata.
    from app.core import models as _core  # noqa: F401
    from app.modules.cfdi_sync import models as _cfdi  # noqa: F401

    SQLModel.metadata.create_all(engine)


def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session
