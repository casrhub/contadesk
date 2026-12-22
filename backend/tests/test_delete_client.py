"""Deleting a client removes it, its e.firma and its records, but not the XML files on disk."""

from sqlmodel import Session, select

from app.core.models import Client
from app.modules.cfdi_sync.models import Cfdi, Notification, PagoDocto, SyncJob
from tests.test_api import _create_client, _drain
from tests.test_pagos import _factura_xml, _import, _pago1


def test_delete_client_with_data(api, ctx):
    c = _create_client(api)
    keep = _create_client(api, rfc="CACX7605101P8", nombre="XOCHILT CASAS CHAVEZ")
    _import(api, c["id"], _factura_xml(), _pago1())
    api.post("/sync", json={"year": 2026, "month": 10, "client_ids": [c["id"]]})

    # Not while a download is running.
    r = api.delete(f"/clients/{c['id']}")
    assert r.status_code == 409 and "en curso" in r.json()["detail"]

    _drain(ctx)
    with Session(ctx.engine) as s:
        s.add(Notification(level="info", title="x", client_id=c["id"]))
        s.commit()
        xml = ctx.settings.cfdi_dir / s.exec(select(Cfdi).where(Cfdi.client_id == c["id"])).first().xml_path

    usage = api.get(f"/clients/{c['id']}/usage").json()
    assert usage["cfdi"] >= 2 and usage["syncjob"] == 4

    assert api.delete(f"/clients/{c['id']}").status_code == 204
    assert api.get(f"/clients/{c['id']}").status_code == 404
    with Session(ctx.engine) as s:
        assert s.get(Client, c["id"]) is None
        for model in (Cfdi, SyncJob, PagoDocto):
            assert not s.exec(select(model).where(model.client_id == c["id"])).all()
        assert s.exec(select(Notification).where(Notification.title == "x")).one().client_id is None
        assert s.get(Client, keep["id"]) is not None  # other client untouched
    assert xml.exists()


def test_delete_client_without_data(api):
    c = _create_client(api)
    assert api.get(f"/clients/{c['id']}/usage").json() == {}
    assert api.delete(f"/clients/{c['id']}").status_code == 204
    assert api.delete(f"/clients/{c['id']}").status_code == 404
