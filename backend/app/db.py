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
    from app.modules.impuestos import models as _impuestos  # noqa: F401

    SQLModel.metadata.create_all(engine)
    _add_missing_columns(engine)


def _add_missing_columns(engine: Engine) -> None:
    """Minimal forward migration: add new nullable/defaulted columns to existing tables.

    create_all() only creates missing tables. Good enough while the schema only grows;
    switch to Alembic once a release needs renames or data changes.
    """
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(engine.dialect)}'
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                if default is None and not col.nullable:
                    # SQLModel keeps Python-side defaults off the column; SQLite needs one to add NOT NULL.
                    py = getattr(col.type, "python_type", None)
                    default = {bool: False, int: 0, float: 0.0, str: ""}.get(py) if py else None
                    if default is None:
                        raise RuntimeError(f"Cannot add NOT NULL column {table.name}.{col.name} without a default")
                if isinstance(default, bool):
                    ddl += f" NOT NULL DEFAULT {int(default)}"
                elif isinstance(default, (int, float)):
                    ddl += f" NOT NULL DEFAULT {default}"
                elif isinstance(default, str):
                    ddl += " NOT NULL DEFAULT '" + default.replace("'", "''") + "'"
                conn.execute(text(ddl))


def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session
