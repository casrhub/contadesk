"""Automatic downloads (days 1, 6, 12), retries when SAT fails on its side, and the Avisos tab."""

import io
import json
from datetime import datetime, timedelta

from openpyxl import load_workbook
from sqlmodel import Session, select

from app.core.models import Client
from app.db import utcnow
from app.modules.cfdi_sync.automation import (
    check_batches, check_efirmas, due_run, get_schedule, period_label, run_schedule,
)
from app.modules.cfdi_sync.engine import OUTAGE_DELAYS, _schedule_after_outage
from app.modules.cfdi_sync.models import AppSetting, Cfdi, JobStatus, Notification, SyncBatch, SyncJob
from tests.test_api import _create_client, _drain

SINCE = datetime(2026, 11, 20, 9, 0)


def _cfg(session, **changes):
    """The default schedule, enabled since SINCE (as if turned on weeks ago)."""
    cfg = {**get_schedule(session), "since": SINCE.isoformat(), **changes}
    session.get(AppSetting, "schedule").value_json = json.dumps(cfg)
    session.commit()
    return cfg


def _notices(ctx):
    with Session(ctx.engine) as s:
        return [(n.level, n.title, n.body) for n in s.exec(select(Notification).order_by(Notification.id))]


def test_due_run_follows_the_firms_month(ctx):
    with Session(ctx.engine) as s:
        cfg = _cfg(s)
        # Day 6 brings last month again plus this month so far (complements due on the 5th).
        assert due_run(s, cfg, datetime(2026, 12, 6, 8, 0)) == ("2026-12-d6", [(2026, 11), (2026, 12)], "del día 6")
        # Before 7:00 on day 6, the day-1 run is the one due.
        assert due_run(s, cfg, datetime(2026, 12, 6, 6, 0))[0] == "2026-12-d1"
        assert due_run(s, cfg, datetime(2026, 12, 13, 8, 0)) == ("2026-12-d12", [(2026, 11)], "del día 12")
        # January: last month is December of the previous year.
        assert due_run(s, cfg, datetime(2027, 1, 1, 7, 0))[1] == [(2026, 12)]

        # Computer off on days 1 and 6: on day 8 only the day-6 run happens, not both.
        s.add(SyncBatch(slot="2026-12-d6"))
        s.commit()
        assert due_run(s, cfg, datetime(2026, 12, 8, 9, 0)) is None
        assert due_run(s, cfg, datetime(2026, 12, 12, 7, 0))[0] == "2026-12-d12"

        assert due_run(s, {**cfg, "enabled": False}, datetime(2026, 12, 12, 7, 0)) is None


def test_first_start_does_not_download_at_once(ctx):
    with Session(ctx.engine) as s:
        cfg = get_schedule(s)  # first read turns the schedule on from now
        assert due_run(s, cfg) is None


def test_weekly_run_is_off_by_default_and_skips_weeks_with_a_day_run(ctx):
    with Session(ctx.engine) as s:
        cfg = _cfg(s, days=[])
        assert due_run(s, cfg, datetime(2026, 12, 14, 8, 0)) is None
        cfg = _cfg(s, days=[], weekly={"enabled": True, "weekday": 0})
        assert due_run(s, cfg, datetime(2026, 12, 14, 8, 0)) == ("2026-W51", [(2026, 12)], "semanal (lunes)")


def test_scheduled_run_downloads_and_reports(api, ctx):
    _create_client(api)
    _create_client(api, rfc="CACX7605101P8", nombre="XOCHILT CASAS CHAVEZ")
    with Session(ctx.engine) as s:
        _cfg(s)
        batch = run_schedule(s, ctx.gateway, datetime(2026, 12, 6, 8, 0))
        assert batch.slot == "2026-12-d6" and batch.periods == "2026-11,2026-12"
        assert len(s.exec(select(SyncJob).where(SyncJob.batch_id == batch.id)).all()) == 2 * 2 * 4
        assert run_schedule(s, ctx.gateway, datetime(2026, 12, 6, 9, 0)) is None  # once per slot
    level, title, body = _notices(ctx)[-1]
    assert title == "Descarga automática del día 6 iniciada"
    assert "Noviembre 2026 y diciembre 2026 (hasta hoy) para 2 cliente(s)" in body

    _drain(ctx, max_ticks=40)
    with Session(ctx.engine) as s:
        assert check_batches(s) == 1
        assert check_batches(s) == 0  # reported once
    level, title, body = _notices(ctx)[-1]
    assert (level, title) == ("ok", "Descarga automática terminada")
    assert body.startswith("Noviembre 2026 y diciembre 2026: 2 cliente(s), ")


def test_manual_download_reports_when_done(api, ctx):
    c = _create_client(api)
    assert api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]]}).json()["created"] == 4
    _drain(ctx)
    with Session(ctx.engine) as s:
        check_batches(s)
    level, title, body = _notices(ctx)[-1]
    assert (level, title) == ("ok", "Descarga terminada") and body.startswith("Octubre 2026: ESCUELA KEMPER URGATE, ")


def test_sat_outage_is_retried_later(api, ctx, gateway):
    c = _create_client(api)
    gateway.outages = 1
    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]], "include_metadata": False,
                            "directions": ["emitidos"]})
    with Session(ctx.engine) as s:
        from app.modules.cfdi_sync.engine import SessionCache, advance
        job = s.exec(select(SyncJob)).one()
        advance(s, job, SessionCache(ctx.gateway, ctx.vault), ctx.settings.cfdi_dir)
        s.refresh(job)
        assert job.status == JobStatus.PENDIENTE and job.sat_outages == 1 and job.sat_request_id is None
        assert job.next_run_at > utcnow() + gateway.outage_delays[0] - timedelta(seconds=5)
        assert "El SAT falló de su lado" in job.message
        check_batches(s)
        check_batches(s)
    warnings = [n for n in _notices(ctx) if n[1] == "El SAT está fallando"]
    assert len(warnings) == 1 and "no hace falta hacer nada" in warnings[0][2]

    _drain(ctx)  # later, SAT works again
    with Session(ctx.engine) as s:
        assert s.exec(select(SyncJob)).one().status == JobStatus.COMPLETADO
        check_batches(s)
    assert _notices(ctx)[-1][1] == "Descarga terminada"


def test_sat_outage_gives_up_after_a_day_and_a_half(api, ctx, gateway):
    c = _create_client(api)
    gateway.outages = len(gateway.outage_delays) + 1
    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]], "include_metadata": False,
                            "directions": ["emitidos"]})
    _drain(ctx, max_ticks=len(gateway.outage_delays) + 3)
    with Session(ctx.engine) as s:
        job = s.exec(select(SyncJob)).one()
        assert job.status == JobStatus.ERROR and "siguió fallando" in job.message
        job_id = job.id
        check_batches(s)
    level, title, body = _notices(ctx)[-1]
    assert (level, title) == ("error", "Descarga terminada con errores") and "ESCUELA KEMPER URGATE" in body

    # A manual retry starts the count again.
    r = api.post(f"/sync/jobs/{job_id}/retry")
    assert r.status_code == 200
    _drain(ctx)
    with Session(ctx.engine) as s:
        assert s.exec(select(SyncJob)).one().status == JobStatus.COMPLETADO


def test_efirma_notice_once_per_certificate(api, ctx):
    c = _create_client(api)
    with Session(ctx.engine) as s:
        client = s.get(Client, c["id"])
        client.efirma_cer, client.efirma_serial = b"x", "123"
        client.efirma_valid_to = utcnow() + timedelta(days=10)
        s.commit()
        assert check_efirmas(s) == 1
        assert check_efirmas(s) == 0
        client.efirma_valid_to = utcnow() - timedelta(days=1)
        s.commit()
        assert check_efirmas(s) == 1
    assert [n[0] for n in _notices(ctx)] == ["warn", "error"]


def test_notifications_api(api, ctx):
    c = _create_client(api)
    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]]})
    _drain(ctx)
    with Session(ctx.engine) as s:
        check_batches(s)
    rows = api.get("/notifications").json()
    assert rows[0]["title"] == "Descarga terminada" and rows[0]["read_at"] is None
    assert api.get("/notifications/unread").json() == {"unread": 1, "errors": 0}
    assert api.post("/notifications/read", json={}).json()["unread"] == 0


def test_schedule_api(api):
    s = api.get("/schedule").json()
    assert s["enabled"] and [d["day"] for d in s["days"]] == [1, 6, 12] and s["next_run_at"]
    r = api.put("/schedule", json={**s, "days": [{"day": 12}, {"day": 3, "current": True}, {"day": 12}]})
    assert [d["day"] for d in r.json()["days"]] == [3, 12]
    assert api.put("/schedule", json={**s, "days": [{"day": 31}]}).status_code == 422


def test_real_outage_waits_add_up_to_about_a_day_and_a_half():
    assert sum(OUTAGE_DELAYS, timedelta()) == timedelta(hours=39, minutes=30)
    job = SyncJob(client_id=1, direction="emitidos", kind="cfdi", fecha_inicial=datetime(2026, 10, 1),
                  fecha_final=datetime(2026, 10, 31))
    _schedule_after_outage(job, "404: Error no controlado.")
    assert job.status == JobStatus.PENDIENTE and "intento 1 de 7" in job.message


def test_download_a_range_of_months_for_one_client(api, ctx):
    c = _create_client(api)
    other = _create_client(api, rfc="CACX7605101P8", nombre="XOCHILT CASAS CHAVEZ")
    r = api.post("/sync", json={"year": 2025, "month": 11, "to_year": 2026, "to_month": 2, "client_ids": [c["id"]]})
    assert r.status_code == 201 and r.json()["months"] == 4 and r.json()["created"] == 4 * 4
    with Session(ctx.engine) as s:
        jobs = s.exec(select(SyncJob)).all()
        assert {j.client_id for j in jobs} == {c["id"]} != {other["id"]}
        assert sorted({j.fecha_inicial.strftime("%Y-%m") for j in jobs}) == ["2025-11", "2025-12", "2026-01", "2026-02"]
        assert len({j.batch_id for j in jobs}) == 1  # one notice for the whole range
    _drain(ctx, max_ticks=60)
    with Session(ctx.engine) as s:
        check_batches(s)
    level, title, body = _notices(ctx)[-1]
    assert title == "Descarga terminada" and body.startswith("Noviembre 2025 a febrero 2026: ESCUELA KEMPER URGATE, ")


def test_range_is_validated(api):
    c = _create_client(api)
    ask = lambda **kw: api.post("/sync", json={"client_ids": [c["id"]], **kw}).status_code  # noqa: E731
    assert ask(year=2026, month=5, to_year=2026, to_month=3) == 422  # inverted
    assert ask(year=2019, month=1, to_year=2026, to_month=1) == 422  # more than six years
    assert ask(year=2026, month=1, to_year=2099, to_month=1) == 422  # future


def test_period_label():
    assert period_label("2026-10") == "octubre 2026"
    assert period_label("2026-11,2026-12") == "noviembre 2026 y diciembre 2026"
    assert period_label(",".join(f"2026-{m:02d}" for m in range(1, 13))) == "enero a diciembre 2026"


def test_rejected_with_5004_means_no_cfdis():
    """Seen with real SAT: verification says 'rechazada', code 5004, message 'Solicitud Aceptada'."""
    from app.modules.cfdi_sync.engine import _do_poll
    from app.modules.cfdi_sync.gateway import SatState, StatusResult

    class Sat:
        def status(self, _id):
            return StatusResult(SatState.RECHAZADA, [], 0, "5004", "Solicitud Aceptada")

    job = SyncJob(client_id=1, direction="emitidos", kind="cfdi", fecha_inicial=datetime(2026, 11, 1),
                  fecha_final=datetime(2026, 11, 30), sat_request_id="x")
    _do_poll(job, Sat(), [1])
    assert job.status == JobStatus.SIN_RESULTADOS and job.message == "Sin CFDIs en el periodo"


def test_month_states_for_the_client_list_and_month_strip(api, ctx, gateway):
    c = _create_client(api)
    months = lambda: {m["month"]: m for m in api.get(f"/clients/{c['id']}/months", params={"year": 2026}).json()}  # noqa: E731
    assert months()[10]["estado"] == "sin_descargar"

    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]]})
    assert months()[10]["estado"] == "en_proceso"
    _drain(ctx)
    m = months()[10]
    assert m["estado"] == "listo" and m["emitidos"] + m["recibidos"] > 0 and m["actualizado"]
    assert months()[9]["estado"] == "sin_descargar"
    row = next(r for r in api.get("/cfdis/summary", params={"year": 2026, "month": 10}).json() if r["client_id"] == c["id"])
    assert row["estado"] == "listo"

    # A month that failed is retried in one call.
    gateway.outages = len(gateway.outage_delays) + 1
    api.post("/sync", json={"year": 2026, "month": 9, "client_ids": [c["id"]], "directions": ["emitidos"],
                            "include_metadata": False})
    _drain(ctx, max_ticks=len(gateway.outage_delays) + 3)
    assert months()[9]["estado"] == "error"
    assert api.post(f"/clients/{c['id']}/months/2026/9/retry").json()["created"] == 1
    _drain(ctx)
    assert months()[9]["estado"] == "parcial"  # retried fine, but requested without the SAT metadata
    assert "Faltan los estatus del SAT" in months()[9]["estado_detalle"]


def test_download_exact_dates(api, ctx):
    c = _create_client(api)
    r = api.post("/sync", json={"desde": "2026-10-25", "hasta": "2026-11-05", "client_ids": [c["id"]]})
    assert r.status_code == 201 and r.json()["months"] == 2 and r.json()["created"] == 2 * 4
    with Session(ctx.engine) as s:
        ranges = sorted({(j.fecha_inicial, j.fecha_final) for j in s.exec(select(SyncJob))})
    assert ranges == [(datetime(2026, 10, 25), datetime(2026, 10, 31, 23, 59, 59)),
                      (datetime(2026, 11, 1), datetime(2026, 11, 5, 23, 59, 59))]
    _drain(ctx)
    with Session(ctx.engine) as s:
        check_batches(s)
    assert _notices(ctx)[-1][2].startswith("Del 25 de octubre al 5 de noviembre 2026: ESCUELA KEMPER URGATE, ")

    months = {m["month"]: m for m in api.get(f"/clients/{c['id']}/months", params={"year": 2026}).json()}
    assert months[10]["estado"] == "parcial" and "del 25 al 31 de octubre" in months[10]["estado_detalle"]
    row = next(r for r in api.get("/cfdis/summary", params={"year": 2026, "month": 11}).json() if r["client_id"] == c["id"])
    assert row["estado"] == "parcial"  # the client list sees downloads that start mid-month
    # The whole month afterwards: no longer partial.
    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]]})
    _drain(ctx)
    months = {m["month"]: m for m in api.get(f"/clients/{c['id']}/months", params={"year": 2026}).json()}
    assert months[10]["estado"] == "listo"


def test_exact_dates_are_validated(api):
    c = _create_client(api)
    ask = lambda **kw: api.post("/sync", json={"client_ids": [c["id"]], **kw}).status_code  # noqa: E731
    assert ask(desde="2026-11-10", hasta="2026-11-01") == 422
    assert ask(desde="2013-12-31", hasta="2014-01-05") == 422
    assert ask(desde="2099-01-01", hasta="2099-01-02") == 422
    assert ask(desde="2026-11-10") == 422
    assert ask() == 422


def test_request_already_made_by_another_program_is_retried_with_a_new_start(api, ctx):
    """Seen with real SAT: 5002 on the first request, because another tool had asked for the same month."""
    from app.modules.cfdi_sync.engine import _do_request
    from app.modules.cfdi_sync.gateway import RequestResult

    class Sat:
        def __init__(self):
            self.windows = []

        def request(self, direction, kind, start, end):
            self.windows.append(start)
            if len(self.windows) == 1:
                return RequestResult(None, "5002", "Se han agotado las solicitudes de por vida")
            return RequestResult("abc", "5000", "Solicitud Aceptada")

    c = _create_client(api)
    sat = Sat()
    with Session(ctx.engine) as s:
        job = SyncJob(client_id=c["id"], direction="recibidos", kind="cfdi", fecha_inicial=datetime(2026, 11, 1),
                      fecha_final=datetime(2026, 11, 30, 23, 59, 59))
        s.add(job)
        s.commit()
        _do_request(s, job, sat, [1])
        assert job.status == JobStatus.PENDIENTE and "otra hora de inicio" in job.message
        _do_request(s, job, sat, [1])
        assert job.status == JobStatus.SOLICITADO
    assert sat.windows == [datetime(2026, 11, 1), datetime(2026, 10, 31, 23, 59, 59)]


def test_month_downloaded_in_weeks_counts_as_complete(api, ctx):
    c = _create_client(api)
    for a, b in [("2026-10-01", "2026-10-07"), ("2026-10-08", "2026-10-14"), ("2026-10-15", "2026-10-21")]:
        api.post("/sync", json={"desde": a, "hasta": b, "client_ids": [c["id"]], "include_metadata": False})
    _drain(ctx)
    month = lambda: next(m for m in api.get(f"/clients/{c['id']}/months", params={"year": 2026}).json() if m["month"] == 10)  # noqa: E731
    assert month()["estado"] == "parcial" and "del 1 al 21" in month()["estado_detalle"]
    api.post("/sync", json={"desde": "2026-10-22", "hasta": "2026-10-31", "client_ids": [c["id"]], "include_metadata": False})
    _drain(ctx)
    # Every XML is there, but without the SAT metadata nobody knows which are cancelled.
    assert month()["estado"] == "parcial" and "Faltan los estatus del SAT" in month()["estado_detalle"]
    with Session(ctx.engine) as s:
        assert {cf.estatus for cf in s.exec(select(Cfdi))} == {"desconocido"}
    ws = load_workbook(io.BytesIO(api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 10}).content))["Emitidos"]
    assert any(str(cell.value).startswith("Atención:") for cell in ws["A"])
    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]]})  # whole month, with metadata
    _drain(ctx)
    assert month()["estado"] == "listo"
    ws = load_workbook(io.BytesIO(api.get("/cfdis/export", params={"client_id": c["id"], "year": 2026, "month": 10}).content))["Emitidos"]
    assert not any(str(cell.value).startswith("Atención:") for cell in ws["A"])


def test_exact_dates_up_to_today_cover_the_current_month(api, ctx):
    from app.modules.cfdi_sync.engine import month_range
    c = _create_client(api)
    today = datetime.now().date()
    api.post("/sync", json={"desde": today.replace(day=1).isoformat(), "hasta": today.isoformat(),
                            "client_ids": [c["id"]], "include_metadata": False})
    with Session(ctx.engine) as s:
        assert {j.fecha_final for j in s.exec(select(SyncJob))} == {month_range(today.year, today.month)[1]}
