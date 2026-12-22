"""Boundary with the SAT "Descarga Masiva" web service.

The engine only talks to the SatSession protocol, so the real service and the fake one
(for demos, development and tests) are interchangeable.

SAT flow: request (solicitud) -> verify (verificación, poll until ready) -> download packages (zip).
"""

from __future__ import annotations

import base64
import calendar
import io
import random
import re
import uuid as uuidlib
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from contextlib import contextmanager
from typing import Protocol

from satcfdi.models import Signer

from app.modules.cfdi_sync.models import Direction, JobKind

# SAT CodEstatus values that matter to us
COD_ACCEPTED = "5000"
COD_NO_DATA = "5004"
COD_LIFETIME_LIMIT = "5002"  # this exact request was already made twice, ever
COD_DUPLICATE = "5005"  # this exact request is already in process
# "Error no controlado": SAT failed on its side. Seen on whole days when its XML service is down,
# while metadata keeps working. Not the request's fault, so it is retried hours later.
COD_SAT_OUTAGE = "404"


class SatState(StrEnum):
    ACEPTADA = "aceptada"
    EN_PROCESO = "en_proceso"
    TERMINADA = "terminada"
    ERROR = "error"
    RECHAZADA = "rechazada"
    VENCIDA = "vencida"


_STATE_BY_CODE = {1: SatState.ACEPTADA, 2: SatState.EN_PROCESO, 3: SatState.TERMINADA,
                  4: SatState.ERROR, 5: SatState.RECHAZADA, 6: SatState.VENCIDA}


@dataclass
class RequestResult:
    request_id: str | None
    code: str | None
    message: str | None


@dataclass
class StatusResult:
    state: SatState
    packages: list[str]
    count: int
    code: str | None
    message: str | None


class SatSession(Protocol):
    def authenticate(self) -> None:
        """Log in to SAT with the e.firma. Raises SatError if SAT does not accept it."""
        ...

    def request(self, direction: Direction, kind: JobKind, start: datetime, end: datetime) -> RequestResult: ...
    def status(self, request_id: str) -> StatusResult: ...
    def download(self, package_id: str) -> bytes: ...


class CfdiState(StrEnum):
    VIGENTE = "vigente"
    CANCELADO = "cancelado"
    NO_ENCONTRADO = "no_encontrado"  # new CFDIs can take up to 72h to appear in the SAT service


class SatGateway(Protocol):
    requires_efirma: bool

    def session(self, rfc: str, name: str, signer: Signer | None) -> SatSession: ...

    def check_status(self, uuid: str, emisor_rfc: str, receptor_rfc: str, total: str) -> CfdiState:
        """Current status from SAT's public CFDI verification service (no e.firma needed)."""
        ...


# ---------------------------------------------------------------- real SAT

# CodEstatus values SAT returns when it refuses a request, explained for the accountant.
SAT_REJECTIONS = {
    "300": "el SAT no reconoce al usuario de la e.firma",
    "301": "el SAT recibió una solicitud mal formada",
    "302": "el SAT rechazó el sello de la solicitud",
    "303": "la e.firma no corresponde al RFC del cliente",
    "304": "la e.firma está revocada o caducada",
    "305": "la e.firma no es válida",
    "5002": "se agotaron las solicitudes de por vida para este periodo; use Importar XML/ZIP",
    "5003": "el periodo supera el máximo de CFDI que el SAT entrega por solicitud",
    "5005": "ya hay una solicitud igual en proceso en el SAT",
}


# (connect, read) seconds for every SAT call. satcfdi calls requests without a timeout, which waits
# forever: a connection dropped while the computer slept froze all downloads until a restart.
SAT_TIMEOUT = (20, 120)


def _sat_client(signer: Signer | None = None):
    """satcfdi's SAT client, with a timeout on every HTTP call."""
    import requests
    from lxml import etree
    from satcfdi.exceptions import ResponseError
    from satcfdi.pacs import sat as sat_module

    class TimeoutSAT(sat_module.SAT):
        # Same as satcfdi's SAT._request (26.10.1), plus the timeout.
        def _request(self, soap_url, data, soap_action, needs_token_fn, verify=True):
            response = requests.post(
                url=soap_url, data=data, verify=verify, timeout=SAT_TIMEOUT,
                headers=self._get_headers(soap_action, needs_token_fn=needs_token_fn),
            )
            if not response.ok:
                raise ResponseError(response)
            return etree.fromstring(response.content, parser=sat_module.parser)

    return TimeoutSAT(signer=signer)


class SatError(Exception):
    """SAT answered with an error. The message is readable by the accountant."""


def explain_rejection(code: str | None, message: str | None) -> str:
    reason = SAT_REJECTIONS.get(code or "")
    detail = f"{reason} ({code}: {message})" if reason else f"{code}: {message}"
    return f"SAT rechazó la solicitud: {detail}"


@contextmanager
def _sat_errors():
    """Turn satcfdi's HTTP errors into SatError carrying SAT's own SOAP fault text."""
    from satcfdi.exceptions import ResponseError

    try:
        yield
    except ResponseError as e:
        response = e.response
        fault = re.search(r"<(?:\w+:)?faultstring[^>]*>(.*?)</", response.text or "", re.S)
        text = fault.group(1).strip() if fault else (response.text or "")[:200].strip()
        raise SatError(f"SAT respondió HTTP {response.status_code}: {text or response.reason}") from e



class SatcfdiSession:
    def __init__(self, signer: Signer):
        self._sat = _sat_client(signer)  # caches the auth token internally

    def authenticate(self) -> None:
        with _sat_errors():
            self._sat._get_token_comprobante()

    def request(self, direction, kind, start, end) -> RequestResult:
        with _sat_errors():
            return self._request(direction, kind, start, end)

    def _request(self, direction, kind, start, end) -> RequestResult:
        from satcfdi.pacs.sat import EstadoComprobante, TipoDescargaMasivaTerceros

        kwargs = {
            "fecha_inicial": start,
            "fecha_final": end,
            "tipo_solicitud": TipoDescargaMasivaTerceros.CFDI if kind == JobKind.CFDI
            else TipoDescargaMasivaTerceros.METADATA,
        }
        if direction == Direction.EMITIDOS:
            r = self._sat.recover_comprobante_emitted_request(**kwargs)
        else:
            if kind == JobKind.CFDI:
                # SAT does not serve XML of cancelled received CFDIs; asking for them fails the request.
                # Cancellations still show up through the metadata job.
                kwargs["estado_comprobante"] = EstadoComprobante.VIGENTE
            r = self._sat.recover_comprobante_received_request(**kwargs)
        return RequestResult(r.get("IdSolicitud") or None, r.get("CodEstatus"), r.get("Mensaje"))

    def status(self, request_id) -> StatusResult:
        with _sat_errors():
            r = self._sat.recover_comprobante_status(request_id)
        return StatusResult(
            state=_STATE_BY_CODE.get(r["EstadoSolicitud"], SatState.ERROR),
            packages=r.get("IdsPaquetes") or [],
            count=r.get("NumeroCFDIs", 0),
            code=r.get("CodigoEstadoSolicitud") or r.get("CodEstatus"),
            message=r.get("Mensaje"),
        )

    def download(self, package_id) -> bytes:
        with _sat_errors():
            header, paquete = self._sat.recover_comprobante_download(package_id)
        if not paquete:
            raise RuntimeError(f"SAT no entregó el paquete {package_id}: {header.get('Mensaje')}")
        return base64.b64decode(paquete)


_SAT_ESTADO = {"Vigente": CfdiState.VIGENTE, "Cancelado": CfdiState.CANCELADO, "No Encontrado": CfdiState.NO_ENCONTRADO}


class SatcfdiGateway:
    requires_efirma = True

    def __init__(self):
        self._public = _sat_client()  # the verification service is public: no signer

    def check_status(self, uuid, emisor_rfc, receptor_rfc, total) -> CfdiState:
        # satcfdi only reads these keys; a plain dict avoids re-parsing the XML.
        cfdi = {"Emisor": {"Rfc": emisor_rfc}, "Receptor": {"Rfc": receptor_rfc}, "Total": total,
                "Complemento": {"TimbreFiscalDigital": {"UUID": uuid}}}
        with _sat_errors():
            r = self._public.status(cfdi)
        estado = (r.get("Estado") or "").strip()
        if estado not in _SAT_ESTADO:
            raise RuntimeError(f"Respuesta inesperada del SAT al verificar {uuid}: {r}")
        return _SAT_ESTADO[estado]

    def session(self, rfc: str, name: str, signer: Signer | None) -> SatSession:
        if signer is None:
            raise ValueError("Se requiere la e.firma para consultar al SAT")
        return SatcfdiSession(signer)


# ---------------------------------------------------------------- fake SAT

_FAKE_PARTIES = [
    ("XAXX010101000", "PUBLICO EN GENERAL"),
    ("CACX7605101P8", "XOCHILT CASAS CHAVEZ"),
    ("EKU9003173C9", "ESCUELA KEMPER URGATE"),
    ("IIA040805DZ4", "INDISTRIA ILUMINADORA DE ALMACENES"),
    ("URE180429TM6", "UNIVERSIDAD ROBOTICA ESPAÑOLA"),
]


def fake_cfdi_xml(emisor: tuple[str, str], receptor: tuple[str, str], fecha: datetime,
                  subtotal: float, uuid: str, metodo: str = "PUE") -> bytes:
    iva = round(subtotal * 0.16, 2)
    total = round(subtotal + iva, 2)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
 Version="4.0" Serie="A" Folio="{uuid[:6]}" Fecha="{fecha:%Y-%m-%dT%H:%M:%S}" SubTotal="{subtotal:.2f}" Moneda="MXN"
 Total="{total:.2f}" TipoDeComprobante="I" Exportacion="01" MetodoPago="{metodo}" FormaPago="{'03' if metodo == 'PUE' else '99'}" LugarExpedicion="64000">
 <cfdi:Emisor Rfc="{emisor[0]}" Nombre="{emisor[1]}" RegimenFiscal="601"/>
 <cfdi:Receptor Rfc="{receptor[0]}" Nombre="{receptor[1]}" DomicilioFiscalReceptor="64000" RegimenFiscalReceptor="601" UsoCFDI="G03"/>
 <cfdi:Conceptos>
  <cfdi:Concepto ClaveProdServ="84111506" Cantidad="1" ClaveUnidad="E48" Descripcion="Servicio" ValorUnitario="{subtotal:.2f}" Importe="{subtotal:.2f}" ObjetoImp="02">
   <cfdi:Impuestos><cfdi:Traslados><cfdi:Traslado Base="{subtotal:.2f}" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="{iva:.2f}"/></cfdi:Traslados></cfdi:Impuestos>
  </cfdi:Concepto>
 </cfdi:Conceptos>
 <cfdi:Impuestos TotalImpuestosTrasladados="{iva:.2f}">
  <cfdi:Traslados><cfdi:Traslado Base="{subtotal:.2f}" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="{iva:.2f}"/></cfdi:Traslados>
 </cfdi:Impuestos>
 <cfdi:Complemento><tfd:TimbreFiscalDigital Version="1.1" UUID="{uuid}" FechaTimbrado="{fecha:%Y-%m-%dT%H:%M:%S}" RfcProvCertif="SAT970701NN3" SelloCFD="x" NoCertificadoSAT="0" SelloSAT="x"/></cfdi:Complemento>
</cfdi:Comprobante>""".encode()


@dataclass
class _FakeRequest:
    direction: Direction
    kind: JobKind
    start: datetime
    end: datetime
    polls: int = 0


@dataclass
class FakeSatGateway:
    """Behaves like SAT (async, packages, metadata) with deterministic synthetic data per RFC/period."""

    per_month: int = 12
    polls_until_ready: int = 1
    requests: dict[str, _FakeRequest] = field(default_factory=dict)
    rfcs: dict[str, str] = field(default_factory=dict)  # request_id -> client rfc

    requires_efirma = False
    poll_delays: list[int] = field(default_factory=lambda: [2, 3])  # demo mode: seconds, not minutes
    cancelled: set[str] = field(default_factory=set)  # UUIDs "cancelled at SAT" after download (demo)
    recheck_after: timedelta = timedelta(seconds=30)  # demo: re-verify quickly so cancellations show live
    outages: int = 0  # demo/tests: fail this many requests with SAT's "Error no controlado"
    outage_delays: list[timedelta] = field(default_factory=lambda: [timedelta(seconds=20)] * 3)  # demo: seconds

    def check_status(self, uuid, emisor_rfc, receptor_rfc, total) -> CfdiState:
        return CfdiState.CANCELADO if uuid.upper() in self.cancelled else CfdiState.VIGENTE

    def session(self, rfc: str, name: str, signer: Signer | None) -> SatSession:
        return _FakeSession(self, rfc, name)

    def _invoices(self, rfc: str, name: str, req: _FakeRequest):
        rng = random.Random(f"{rfc}-{req.direction}-{req.start:%Y%m}")
        days = max((req.end - req.start).days, 1)
        for i in range(self.per_month):
            other = rng.choice([p for p in _FAKE_PARTIES if p[0] != rfc])
            me = (rfc, name)
            emisor, receptor = (me, other) if req.direction == Direction.EMITIDOS else (other, me)
            fecha = req.start + timedelta(days=rng.randrange(days), hours=rng.randrange(8, 19))
            uid = str(uuidlib.UUID(int=rng.getrandbits(128), version=4)).upper()
            cancelled = rng.random() < 0.08 or uid in self.cancelled
            yield emisor, receptor, fecha, round(rng.uniform(500, 60000), 2), uid, rng.choice(["PUE", "PUE", "PPD"]), cancelled


class _FakeSession:
    def __init__(self, gw: FakeSatGateway, rfc: str, name: str):
        self.gw, self.rfc, self.name = gw, rfc, name

    def authenticate(self) -> None:
        pass

    def request(self, direction, kind, start, end) -> RequestResult:
        # The engine nudges dates by seconds to avoid SAT duplicate limits and stops the current month at
        # "now"; the demo data is generated per calendar month so repeated downloads match.
        month = datetime(end.year, end.month, 1)
        month_end = datetime(end.year, end.month, calendar.monthrange(end.year, end.month)[1], 23, 59, 59)
        if self.gw.outages > 0:
            self.gw.outages -= 1
            return RequestResult(None, COD_SAT_OUTAGE, "Error no controlado.")
        rid = str(uuidlib.uuid4())
        self.gw.requests[rid] = _FakeRequest(direction, kind, month, month_end)
        self.gw.rfcs[rid] = self.rfc
        return RequestResult(rid, COD_ACCEPTED, "Solicitud Aceptada")

    def status(self, request_id) -> StatusResult:
        req = self.gw.requests[request_id]
        req.polls += 1
        if req.polls <= self.gw.polls_until_ready:
            return StatusResult(SatState.EN_PROCESO, [], 0, COD_ACCEPTED, "En proceso")
        return StatusResult(SatState.TERMINADA, [f"{request_id}_01"], self.gw.per_month, COD_ACCEPTED, "Terminada")

    def download(self, package_id) -> bytes:
        req = self.gw.requests[package_id.rsplit("_", 1)[0]]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            invoices = list(self.gw._invoices(self.rfc, self.name, req))
            if req.kind == JobKind.CFDI:
                for em, rec, fecha, sub, uid, metodo, cancelled in invoices:
                    if cancelled and req.direction == Direction.RECIBIDOS:
                        continue  # same rule as real SAT
                    zf.writestr(f"{uid}.xml", fake_cfdi_xml(em, rec, fecha, sub, uid, metodo))
            else:
                lines = ["Uuid~RfcEmisor~NombreEmisor~RfcReceptor~NombreReceptor~RfcPac~FechaEmision~"
                         "FechaCertificacionSat~Monto~EfectoComprobante~Estatus~FechaCancelacion"]
                for em, rec, fecha, sub, uid, _m, cancelled in invoices:
                    total = round(sub * 1.16, 2)
                    canc = f"{fecha + timedelta(days=2):%Y-%m-%d %H:%M:%S}" if cancelled else ""
                    lines.append(f"{uid}~{em[0]}~{em[1]}~{rec[0]}~{rec[1]}~SAT970701NN3~{fecha:%Y-%m-%d %H:%M:%S}~"
                                 f"{fecha:%Y-%m-%d %H:%M:%S}~{total:.2f}~I~{0 if cancelled else 1}~{canc}")
                zf.writestr(f"{package_id}.txt", "\r\n".join(lines))
        return buf.getvalue()
