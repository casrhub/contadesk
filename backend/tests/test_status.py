import sqlite3
from datetime import datetime, timedelta

from sqlmodel import Session, select

from app.db import init_db, make_engine, utcnow
from app.modules.cfdi_sync.models import Cfdi, CfdiStatusEvent
from app.modules.cfdi_sync.status import cancellable_until, check_batch, due_query
from app.modules.cfdi_sync.worker import run_status_checks
from tests.test_api import _create_client, _drain

# The demo SAT dates CFDIs in the requested month; use one still inside the cancellation window.
NOW = utcnow()
YEAR, MONTH = (NOW.year, NOW.month - 1) if NOW.month > 1 else (NOW.year - 1, 12)


def _synced_client(api, ctx):
    c = _create_client(api)
    api.post("/sync", json={"year": YEAR, "month": MONTH})
    _drain(ctx)
    return c


def _vigentes(ctx, client_id):
    with Session(ctx.engine) as s:
        return s.exec(select(Cfdi).where(Cfdi.client_id == client_id, Cfdi.estatus == "vigente")).all()


def test_fresh_download_is_not_due_for_periodic_check(api, ctx):
    _synced_client(api, ctx)
    with Session(ctx.engine) as s:
        assert s.exec(due_query()).all() == []  # metadata just gave us today's status


def test_manual_verify_detects_cancellation_and_alerts(api, ctx):
    c = _synced_client(api, ctx)
    target = _vigentes(ctx, c["id"])[0]
    ctx.gateway.cancelled.add(target.uuid)  # supplier cancels it at SAT, after our download

    queued = api.post("/cfdis/verify", params={"client_id": c["id"], "year": YEAR, "month": MONTH}).json()["queued"]
    assert queued == len(_vigentes(ctx, c["id"]))
    while run_status_checks(ctx)[0]:
        pass

    with Session(ctx.engine) as s:
        cfdi = s.get(Cfdi, target.id)
        assert cfdi.estatus == "cancelado" and not cfdi.status_check_due and cfdi.status_checked_at
    [alert] = api.get("/alerts/cancellations").json()
    assert alert["uuid"] == target.uuid and alert["source"] == "verificacion"
    assert alert["client_rfc"] == c["rfc"]

    assert api.post("/alerts/cancellations/ack", json={}).json() == {"acknowledged": 1}
    assert api.get("/alerts/cancellations").json() == []
    # the CFDI stays cancelled; only the alert is dismissed
    assert api.get("/cfdis", params={"client_id": c["id"], "year": YEAR, "month": MONTH, "q": target.uuid}).json()[0]["estatus"] == "cancelado"


def test_periodic_recheck_after_a_week(api, ctx):
    c = _synced_client(api, ctx)
    target = _vigentes(ctx, c["id"])[0]
    ctx.gateway.cancelled.add(target.uuid)
    with Session(ctx.engine) as s:
        for cfdi in s.exec(select(Cfdi)):
            cfdi.status_checked_at = utcnow() - timedelta(days=8)
        s.commit()

    assert run_status_checks(ctx, force=False) == (0, False)  # nothing urgent: waits for the periodic pass
    checked, failed = run_status_checks(ctx, force=True)
    assert checked > 0 and not failed
    assert len(api.get("/alerts/cancellations").json()) == 1


def test_redownload_metadata_also_raises_alert(api, ctx):
    c = _synced_client(api, ctx)
    target = _vigentes(ctx, c["id"])[0]
    ctx.gateway.cancelled.add(target.uuid)
    api.post("/sync", json={"year": YEAR, "month": MONTH})
    _drain(ctx)
    [alert] = api.get("/alerts/cancellations").json()
    assert alert["uuid"] == target.uuid and alert["source"] == "descarga"


def test_first_status_is_not_an_alert(api, ctx):
    _synced_client(api, ctx)  # demo data includes CFDIs cancelled before we ever saw them
    with Session(ctx.engine) as s:
        assert s.exec(select(Cfdi).where(Cfdi.estatus == "cancelado")).first() is not None
        assert s.exec(select(CfdiStatusEvent)).all() == []


def test_sat_failure_stops_batch_and_keeps_cfdis_due(api, ctx, monkeypatch):
    c = _synced_client(api, ctx)
    api.post("/cfdis/verify", params={"client_id": c["id"], "year": YEAR, "month": MONTH})

    def down(*a):
        raise ConnectionError("SAT caído")

    monkeypatch.setattr(ctx.gateway, "check_status", down)
    assert run_status_checks(ctx) == (0, True)
    with Session(ctx.engine) as s:
        assert all(c.status_check_due for c in s.exec(select(Cfdi).where(Cfdi.estatus == "vigente")))


def test_old_cfdis_outside_cancellation_window_are_not_rechecked(api, ctx):
    c = _synced_client(api, ctx)
    with Session(ctx.engine) as s:
        for cfdi in s.exec(select(Cfdi)):
            cfdi.fecha = datetime(NOW.year - 3, 6, 1)
            cfdi.status_checked_at = None
        s.commit()
        assert s.exec(due_query()).all() == []
    assert cancellable_until(datetime(2025, 6, 1)) == datetime(2026, 4, 30, 23, 59, 59)


def test_demo_cancel_only_in_demo_mode(api, ctx):
    _synced_client(api, ctx)
    r = api.post("/demo/cancel").json()
    assert r["uuid"] in ctx.gateway.cancelled
    object.__setattr__(ctx.settings, "sat_mode", "real")
    assert api.post("/demo/cancel").status_code == 403


def test_manual_import_is_queued_for_verification(api, ctx):
    from app.modules.cfdi_sync.gateway import fake_cfdi_xml
    from tests.conftest import TEST_RFC

    c = _create_client(api)
    xml = fake_cfdi_xml((TEST_RFC, "YO"), ("XAXX010101000", "P"), datetime(NOW.year, NOW.month, 1), 100, "33333333-3333-4333-8333-333333333333")
    api.post(f"/clients/{c['id']}/cfdis/import", files=[("files", ("a.xml", xml))])
    run_status_checks(ctx)
    with Session(ctx.engine) as s:
        cfdi = s.exec(select(Cfdi)).one()
        assert cfdi.estatus == "vigente" and cfdi.status_checked_at is not None


def test_migration_adds_columns_to_existing_database(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE cfdi (id INTEGER PRIMARY KEY, client_id INTEGER, uuid VARCHAR, direction VARCHAR, "
                "fecha DATETIME, emisor_rfc VARCHAR, receptor_rfc VARCHAR, estatus VARCHAR, source VARCHAR, updated_at DATETIME)")
    con.execute("INSERT INTO cfdi (id, client_id, uuid, direction, fecha, emisor_rfc, receptor_rfc, estatus, source, updated_at) "
                "VALUES (1, 1, 'U', 'emitidos', '2026-10-01 00:00:00', 'A', 'B', 'vigente', 'sat', '2026-10-01 00:00:00')")
    con.commit()
    con.close()

    init_db(make_engine(db))
    cols = {r[1]: r for r in sqlite3.connect(db).execute("PRAGMA table_info(cfdi)")}
    assert "status_checked_at" in cols and "status_check_due" in cols
    assert sqlite3.connect(db).execute("SELECT status_check_due FROM cfdi").fetchone() == (0,)
