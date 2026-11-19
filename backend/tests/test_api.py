import io
import zipfile
from datetime import datetime, timedelta

from sqlmodel import Session, select

from app.core.models import Client
from app.db import utcnow
from app.modules.cfdi_sync import engine as engine_mod
from app.modules.cfdi_sync.engine import SessionCache, advance
from app.modules.cfdi_sync.gateway import fake_cfdi_xml
from app.modules.cfdi_sync.models import Cfdi, JobStatus, SyncJob
from app.modules.cfdi_sync.worker import run_due_jobs
from tests.conftest import TEST_PASSWORD, TEST_RFC, make_efirma


def _create_client(api, rfc=TEST_RFC, nombre="ESCUELA KEMPER URGATE"):
    r = api.post("/clients", json={"rfc": rfc.lower(), "nombre": nombre, "regimen": "moral"})
    assert r.status_code == 201, r.text
    return r.json()


def _upload_efirma(api, client_id, cer, key, password=TEST_PASSWORD):
    return api.put(f"/clients/{client_id}/efirma",
                   files={"cer": ("a.cer", cer), "key": ("a.key", key)}, data={"password": password})


def _drain(ctx, max_ticks=20):
    """Run the worker loop synchronously, ignoring scheduled delays."""
    sessions = SessionCache(ctx.gateway, ctx.vault)
    for _ in range(max_ticks):
        with Session(ctx.engine) as s:
            for job in s.exec(select(SyncJob)):
                job.next_run_at = utcnow() - timedelta(seconds=1)
            s.commit()
        if run_due_jobs(ctx, sessions) == 0:
            return


def test_client_crud_normalizes_rfc(api):
    c = _create_client(api)
    assert c["rfc"] == TEST_RFC
    assert c["efirma_status"] == "sin_efirma"
    assert api.post("/clients", json={"rfc": TEST_RFC, "nombre": "x"}).status_code == 409
    assert api.post("/clients", json={"rfc": "BAD", "nombre": "x"}).status_code == 422


def test_efirma_upload_is_validated_and_encrypted(api, ctx):
    c = _create_client(api)
    cer, key = make_efirma()

    assert _upload_efirma(api, c["id"], cer, key, "wrong").status_code == 422
    other_cer, other_key = make_efirma(rfc="CACX7605101P8")
    r = _upload_efirma(api, c["id"], other_cer, other_key)
    assert r.status_code == 422 and "CACX7605101P8" in r.json()["detail"]
    csd_cer, csd_key = make_efirma(csd=True)
    r = _upload_efirma(api, c["id"], csd_cer, csd_key)
    assert r.status_code == 422 and "CSD" in r.json()["detail"]

    r = _upload_efirma(api, c["id"], cer, key)
    assert r.status_code == 200, r.text
    assert r.json()["efirma_status"] == "vigente"
    assert "efirma_key" not in r.json()
    with Session(ctx.engine) as s:
        stored = s.get(Client, c["id"])
        assert stored.efirma_key != key and TEST_PASSWORD.encode() not in stored.efirma_password
        assert ctx.vault.decrypt(stored.efirma_key) == key


def test_efirma_expiring_soon(api):
    c = _create_client(api)
    cer, key = make_efirma(days=10)
    assert _upload_efirma(api, c["id"], cer, key).json()["efirma_status"] == "por_vencer"


def test_full_sync_flow(api, ctx, monkeypatch):
    from app.modules.cfdi_sync import router as cfdi_router

    opened: list = []
    monkeypatch.setattr(cfdi_router, "open_path", opened.append)
    monkeypatch.setattr(cfdi_router, "reveal_path", opened.append)
    c = _create_client(api)
    r = api.post("/sync", json={"year": 2026, "month": 10})
    assert r.json() == {"created": 4, "skipped": []}  # emitidos/recibidos × cfdi/metadata
    assert api.post("/sync", json={"year": 2026, "month": 10}).json()["created"] == 0  # no duplicates

    _drain(ctx)
    jobs = api.get("/sync/jobs").json()
    assert {j["status"] for j in jobs} == {"completado"}, jobs

    cfdis = api.get("/cfdis", params={"client_id": c["id"], "year": 2026, "month": 10}).json()
    emitidos = [x for x in cfdis if x["direction"] == "emitidos"]
    recibidos = [x for x in cfdis if x["direction"] == "recibidos"]
    assert len(emitidos) == 10 and len(recibidos) == 10
    assert all(x["estatus"] in ("vigente", "cancelado") for x in cfdis)
    # cancelled received CFDIs are known only from metadata (SAT doesn't serve their XML)
    assert all(x["has_xml"] for x in cfdis if x["estatus"] == "vigente")
    assert all(x["emisor_rfc"] == TEST_RFC for x in emitidos)

    some = next(x for x in cfdis if x["has_xml"])
    xml = api.get(f"/cfdis/{some['id']}/xml")
    assert xml.status_code == 200 and some["uuid"].encode() in xml.content
    assert (ctx.settings.cfdi_dir / TEST_RFC / "2026" / "10" / "emitidos").is_dir()

    [summary] = api.get("/cfdis/summary", params={"year": 2026, "month": 10}).json()
    assert summary["emitidos"] == 10 and summary["sin_xml"] == 0
    assert summary["last_sync_status"] == "completado"

    xlsx = api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 10})
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    saved = api.post("/cfdis/export/open", params={"client_id": c["id"], "year": 2026, "month": 10}).json()
    assert saved["path"].endswith(f"{TEST_RFC}_2026-10.xlsx")
    assert api.post(f"/cfdis/{some['id']}/xml/reveal").status_code == 200
    assert api.post(f"/clients/{c['id']}/folder/open").status_code == 200
    assert [p.name for p in opened] == [f"CFDI_{TEST_RFC}_2026-10.xlsx", f"{some['uuid']}.xml", TEST_RFC]


def test_resync_is_idempotent(api, ctx):
    c = _create_client(api)
    api.post("/sync", json={"year": 2026, "month": 9})
    _drain(ctx)
    api.post("/sync", json={"year": 2026, "month": 9})
    _drain(ctx)
    with Session(ctx.engine) as s:
        assert len(s.exec(select(Cfdi).where(Cfdi.client_id == c["id"])).all()) == 20


def test_transient_sat_failure_retries_then_errors(api, ctx, monkeypatch):
    _create_client(api)
    api.post("/sync", json={"year": 2026, "month": 10, "directions": ["emitidos"], "include_metadata": False})

    class Down:
        def request(self, *a):
            raise ConnectionError("SAT caído")

    sessions = SessionCache(ctx.gateway, ctx.vault)
    monkeypatch.setattr(sessions, "get", lambda client: Down())
    with Session(ctx.engine) as s:
        job = s.exec(select(SyncJob)).one()
        advance(s, job, sessions, ctx.settings.cfdi_dir)
        assert job.status == JobStatus.PENDIENTE and job.attempts == 1
        assert job.next_run_at > utcnow() and "reintento" in job.message
        for _ in range(engine_mod.MAX_ATTEMPTS):
            advance(s, job, sessions, ctx.settings.cfdi_dir)
        assert job.status == JobStatus.ERROR

    r = api.post(f"/sync/jobs/{job.id}/retry")
    assert r.json()["status"] == "pendiente"
    _drain(ctx)
    assert api.get("/sync/jobs").json()[0]["status"] == "completado"


def test_real_mode_skips_clients_without_efirma(api, ctx):
    _create_client(api)
    ctx.gateway.requires_efirma = True
    r = api.post("/sync", json={"year": 2026, "month": 10}).json()
    assert r["created"] == 0 and r["skipped"][0]["reason"] == "e.firma: sin_efirma"


def test_manual_import_zip(api):
    c = _create_client(api)
    mine = fake_cfdi_xml((TEST_RFC, "YO"), ("XAXX010101000", "P"), datetime(2026, 8, 1), 100, "11111111-1111-4111-8111-111111111111")
    other = fake_cfdi_xml(("CACX7605101P8", "X"), ("XAXX010101000", "P"), datetime(2026, 8, 1), 100, "22222222-2222-4222-8222-222222222222")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.xml", mine)
        zf.writestr("b.xml", other)
        zf.writestr("readme.txt", "ignored")
    r = api.post(f"/clients/{c['id']}/cfdis/import", files=[("files", ("lote.zip", buf.getvalue()))]).json()
    assert r["imported"] == 1 and r["new"] == 1
    assert len(r["errors"]) == 1 and "no es de" in r["errors"][0]


def test_api_token_required_when_configured(tmp_path, gateway):
    from cryptography.fernet import Fernet
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    s = Settings(data_dir=tmp_path, vault_key=Fernet.generate_key().decode(), api_token="t0k3n", start_worker=False)
    with TestClient(create_app(s, gateway=gateway)) as c:
        assert c.get("/health").status_code == 200
        assert c.get("/clients").status_code == 401
        assert c.get("/clients", headers={"X-Api-Token": "t0k3n"}).status_code == 200
