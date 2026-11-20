"""Real-SAT code paths, exercised without the network."""

from datetime import UTC, datetime, timedelta

import pytest
from lxml import etree
from sqlmodel import Session

from app.config import Settings, claim_data_dir
from app.core.efirma import load_signer
from app.modules.cfdi_sync.engine import SessionCache, advance, sat_window
from app.modules.cfdi_sync.gateway import SAT_TIMEOUT, SatcfdiSession, SatError, explain_rejection
from app.modules.cfdi_sync.models import Direction, JobKind, JobStatus, SyncJob
from tests.conftest import TEST_PASSWORD, TEST_RFC, make_efirma
from tests.test_api import _create_client, _upload_efirma

NS = 'xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"'


def _auth_response():
    now = datetime.now(UTC).replace(tzinfo=None)
    return etree.fromstring(f"""<s:Envelope {NS} xmlns:u="u" xmlns:o="o"><s:Header><o:Security><u:Timestamp>
        <u:Created>{now:%Y-%m-%dT%H:%M:%S.000Z}</u:Created><u:Expires>{now + timedelta(minutes=5):%Y-%m-%dT%H:%M:%S.000Z}</u:Expires>
        </u:Timestamp></o:Security></s:Header><s:Body><AutenticaResponse><AutenticaResult>TOKEN</AutenticaResult>
        </AutenticaResponse></s:Body></s:Envelope>""".encode())


def _request_response(code="5000", rid="REQ-1"):
    return etree.fromstring(f"""<s:Envelope {NS}><s:Body><SolicitaDescargaRecibidosResponse>
        <SolicitaDescargaRecibidosResult IdSolicitud="{rid}" CodEstatus="{code}" Mensaje="Solicitud Aceptada"/>
        </SolicitaDescargaRecibidosResponse></s:Body></s:Envelope>""".encode())


class _Resp:
    def __init__(self, xml=None, status=200, text=""):
        self.ok, self.status_code, self.reason = status < 400, status, "Internal Server Error"
        self.content = etree.tostring(xml) if xml is not None else text.encode()
        self.text = text


@pytest.fixture
def real_session(monkeypatch):
    import requests

    sent = []

    def fake_post(url, data, headers, verify, timeout):
        action = headers["SOAPAction"]
        sent.append((action, data, timeout))
        return _Resp(_auth_response() if action.endswith("Autentica") else _request_response())

    monkeypatch.setattr(requests, "post", fake_post)
    cer, key = make_efirma()
    return SatcfdiSession(load_signer(cer, key, TEST_PASSWORD)), sent


def test_real_request_payload(real_session):
    sat, sent = real_session
    r = sat.request(Direction.RECIBIDOS, JobKind.CFDI, datetime(2026, 9, 30, 23, 59, 59), datetime(2026, 10, 31, 23, 59, 59))
    assert (r.request_id, r.code) == ("REQ-1", "5000")
    actions = [a.rsplit("/", 1)[-1] for a, _, _ in sent]
    assert actions == ["Autentica", "SolicitaDescargaRecibidos"]
    assert all(t == SAT_TIMEOUT for _, _, t in sent)  # a dropped connection must never hang the worker
    payload = sent[1][1]
    solicitud = etree.fromstring(payload if isinstance(payload, bytes) else payload.encode()).find(".//{*}solicitud")
    assert solicitud.get("RfcSolicitante") == TEST_RFC and solicitud.get("RfcReceptor") == TEST_RFC
    assert solicitud.get("FechaInicial") == "2026-09-30T23:59:59"
    assert solicitud.get("EstadoComprobante") == "Vigente"  # SAT refuses XML of cancelled received CFDIs
    assert solicitud.get("TipoSolicitud") == "CFDI"


def test_http_fault_becomes_readable_error(monkeypatch):
    import requests

    fault = "<s:Envelope><s:Body><s:Fault><faultstring xml:lang='es'>Certificado revocado</faultstring></s:Fault></s:Body></s:Envelope>"
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(status=500, text=fault))
    cer, key = make_efirma()
    with pytest.raises(SatError, match="HTTP 500: Certificado revocado"):
        SatcfdiSession(load_signer(cer, key, TEST_PASSWORD)).authenticate()


def test_public_status_check_has_timeout(monkeypatch):
    import requests

    from app.modules.cfdi_sync.gateway import CfdiState, SatcfdiGateway

    seen = []
    xml = etree.fromstring(f"""<s:Envelope {NS}><s:Body><ConsultaResponse><ConsultaResult>
        <Estado>Cancelado</Estado></ConsultaResult></ConsultaResponse></s:Body></s:Envelope>""".encode())
    monkeypatch.setattr(requests, "post", lambda url, data, headers, verify, timeout: seen.append(timeout) or _Resp(xml))
    assert SatcfdiGateway().check_status("U", "A", "B", "1.00") == CfdiState.CANCELADO
    assert seen == [SAT_TIMEOUT]


def test_rejection_messages_are_explained():
    assert "límite" not in explain_rejection("9999", "x")
    assert "agotaron" in explain_rejection("5002", "Se agotó las solicitudes de por vida")


def _job(session, client_id, **kw):
    job = SyncJob(client_id=client_id, direction=Direction.EMITIDOS, kind=JobKind.CFDI,
                  fecha_inicial=datetime(2026, 10, 1), fecha_final=datetime(2026, 10, 31, 23, 59, 59), **kw)
    session.add(job)
    session.commit()
    return job


def test_repeat_requests_never_repeat_sat_parameters(api, ctx):
    c = _create_client(api)
    with Session(ctx.engine) as s:
        first = _job(s, c["id"])
        assert sat_window(s, first, now=datetime(2026, 11, 19)) == (datetime(2026, 10, 1), datetime(2026, 10, 31, 23, 59, 59))
        first.sat_requests = 2  # sent, then re-sent after SAT expired it
        second = _job(s, c["id"])
        assert sat_window(s, second, now=datetime(2026, 11, 19))[0] == datetime(2026, 9, 30, 23, 59, 58)
        # current month: SAT rejects a final date in the future
        assert sat_window(s, second, now=datetime(2026, 10, 15, 12, 0, 0, 5))[1] == datetime(2026, 10, 15, 11, 59)


def test_request_is_counted_even_if_sat_does_not_answer(api, ctx):
    c = _create_client(api)

    class Down:
        def request(self, *a):
            raise ConnectionError("timeout")

    class Cache:
        gateway = ctx.gateway

        def get(self, client):
            return Down()

    with Session(ctx.engine) as s:
        job = _job(s, c["id"])
        advance(s, job, Cache(), ctx.settings.cfdi_dir)
        s.refresh(job)
        assert job.sat_requests == 1 and job.status == JobStatus.PENDIENTE and job.attempts == 1


def test_efirma_test_endpoint(api, ctx, monkeypatch):
    c = _create_client(api)
    assert api.post(f"/clients/{c['id']}/efirma/test").json()["ok"]  # demo mode

    ctx.gateway.requires_efirma = True
    assert api.post(f"/clients/{c['id']}/efirma/test").status_code == 409
    cer, key = make_efirma()
    _upload_efirma(api, c["id"], cer, key)

    calls = []

    class Session_:
        def authenticate(self):
            calls.append(1)
            raise SatError("SAT respondió HTTP 500: Certificado revocado")

    monkeypatch.setattr(ctx.gateway, "session", lambda rfc, name, signer: calls.append(signer.rfc) or Session_())
    r = api.post(f"/clients/{c['id']}/efirma/test").json()
    assert not r["ok"] and "Certificado revocado" in r["message"] and calls == [TEST_RFC, 1]


def test_demo_and_real_data_are_never_mixed(tmp_path):
    claim_data_dir(Settings(data_dir=tmp_path, sat_mode="fake"))
    claim_data_dir(Settings(data_dir=tmp_path, sat_mode="fake"))
    with pytest.raises(RuntimeError, match="CFDI_DATA_DIR"):
        claim_data_dir(Settings(data_dir=tmp_path, sat_mode="real"))


def test_session_cache_builds_real_signer(api, ctx, monkeypatch):
    c = _create_client(api)
    cer, key = make_efirma()
    _upload_efirma(api, c["id"], cer, key)
    seen = []
    monkeypatch.setattr(ctx.gateway, "session", lambda rfc, name, signer: seen.append(signer.rfc))
    from app.core.models import Client

    with Session(ctx.engine) as s:
        SessionCache(ctx.gateway, ctx.vault).get(s.get(Client, c["id"]))
    assert seen == [TEST_RFC]


def test_check_now_moves_waiting_requests_up(api, ctx):
    c = _create_client(api)
    with Session(ctx.engine) as s:
        waiting = _job(s, c["id"], status=JobStatus.SOLICITADO, sat_request_id="R", next_run_at=datetime(2099, 1, 1))
        done = _job(s, c["id"], status=JobStatus.COMPLETADO, next_run_at=datetime(2099, 1, 1))
        ids = waiting.id, done.id
    assert api.post("/sync/jobs/check-now").json() == {"checked": 1}
    with Session(ctx.engine) as s:
        assert s.get(SyncJob, ids[0]).next_run_at < datetime(2099, 1, 1)
        assert s.get(SyncJob, ids[1]).next_run_at == datetime(2099, 1, 1)
