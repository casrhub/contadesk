"""Automatic monthly downloads and the notices of the Avisos tab.

The schedule follows the firm's month: taxes of month M are filed by the 17th of M+1, and the
complementos de pago for M's payments are due by the 5th. Default runs:

  day 1   last month                     the month's invoices, to start the work
  day 6   last month + this month so far complements for last month's payments have arrived
  day 12  last month                     last check before filing: late complements, cancellations

Runs happen while Contadesk is open. If the computer was off on a scheduled day, the most recent
missed run of the month happens the next time it starts (earlier ones are covered by it).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, func, select

from app.core.models import Client
from app.db import utcnow
from app.modules.cfdi_sync.engine import month_range
from app.modules.cfdi_sync.models import (
    ACTIVE_STATUSES, AppSetting, BatchOrigin, CfdiStatusEvent, Direction, JobKind, JobStatus,
    NoticeLevel, Notification, StatusSource, SyncBatch, SyncJob,
)

log = logging.getLogger(__name__)

MONTH_NAMES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

SCHEDULE_KEY = "schedule"
DEFAULT_SCHEDULE = {
    "enabled": True,
    "hour": 7,  # local time; a run waits until this hour on its day
    "days": [
        {"day": 1, "current": False},
        {"day": 6, "current": True},
        {"day": 12, "current": False},
    ],
    "weekly": {"enabled": False, "weekday": 0},  # this month so far, every week (0 = Monday)
    "since": None,  # runs scheduled before this moment are not caught up (set when enabled)
}


# ---------------------------------------------------------------- queuing downloads


def queue_period(
    session: Session, gateway, year: int, month: int, client_ids: list[int] | None = None,
    directions: list[Direction] | None = None, include_metadata: bool = True, batch_id: int | None = None,
) -> tuple[int, list[dict]]:
    """Create the SAT jobs of one month. Skips clients without a usable e.firma and jobs already running.
    Returns (created, skipped)."""
    start, end = month_range(year, month)
    return queue_range(session, gateway, start, end, client_ids, directions, include_metadata, batch_id)


def split_by_month(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """[start, end] cut at month boundaries: one SAT request per month, like the rest of Contadesk."""
    out = []
    cur = start
    while cur <= end:
        _, month_end = month_range(cur.year, cur.month)
        out.append((cur, min(month_end, end)))
        cur = month_end + timedelta(seconds=1)
    return out


def queue_range(
    session: Session, gateway, start: datetime, end: datetime, client_ids: list[int] | None = None,
    directions: list[Direction] | None = None, include_metadata: bool = True, batch_id: int | None = None,
) -> tuple[int, list[dict]]:
    """Create the SAT jobs for [start, end], which must fall within one month. See queue_period."""
    q = select(Client).where(Client.activo)
    if client_ids:
        q = q.where(col(Client.id).in_(client_ids))
    kinds = [JobKind.CFDI] + ([JobKind.METADATA] if include_metadata else [])
    created, skipped = 0, []
    for client in session.exec(q):
        status = client.efirma_status()
        if gateway.requires_efirma and status in ("sin_efirma", "vencida"):
            skipped.append({"client_id": client.id, "rfc": client.rfc, "nombre": client.nombre, "reason": f"e.firma: {status}"})
            continue
        for direction in directions or list(Direction):
            for kind in kinds:
                active = session.exec(select(SyncJob).where(
                    SyncJob.client_id == client.id, SyncJob.direction == direction, SyncJob.kind == kind,
                    SyncJob.fecha_inicial == start, SyncJob.fecha_final == end,
                    col(SyncJob.status).in_(ACTIVE_STATUSES),
                )).first()
                if active:
                    continue
                session.add(SyncJob(client_id=client.id, direction=direction, kind=kind,
                                    fecha_inicial=start, fecha_final=end, batch_id=batch_id))
                created += 1
    return created, skipped


def new_batch(session: Session, origin: BatchOrigin, periods: list[tuple[int, int]], slot: str | None = None) -> SyncBatch:
    batch = SyncBatch(origin=origin, slot=slot, periods=",".join(f"{y}-{m:02d}" for y, m in periods))
    session.add(batch)
    session.flush()
    return batch


def date_label(start: datetime, end: datetime) -> str:
    """'del 10 al 20 de noviembre 2026', 'del 25 de noviembre al 3 de diciembre 2026', ..."""
    if (start.year, start.month) == (end.year, end.month):
        if start.day == end.day:
            return f"el {start.day} de {MONTH_NAMES[start.month - 1]} {start.year}"
        return f"del {start.day} al {end.day} de {MONTH_NAMES[end.month - 1]} {end.year}"
    first = f"{start.day} de {MONTH_NAMES[start.month - 1]}" + (f" {start.year}" if start.year != end.year else "")
    return f"del {first} al {end.day} de {MONTH_NAMES[end.month - 1]} {end.year}"


def batch_label(batch: SyncBatch) -> str:
    if batch.rango:
        a, b = batch.rango.split(",")
        return date_label(datetime.fromisoformat(a), datetime.fromisoformat(b))
    return period_label(batch.periods)


def period_label(periods: str) -> str:
    """'octubre 2026', 'noviembre 2026 y diciembre 2026', or for 3+ consecutive months 'enero a diciembre 2026'."""
    months = [tuple(map(int, p.split("-"))) for p in filter(None, periods.split(","))]
    name = lambda y, m: f"{MONTH_NAMES[m - 1]} {y}"  # noqa: E731
    index = [y * 12 + m for y, m in months]
    if len(months) >= 3 and index == list(range(index[0], index[0] + len(index))):
        (y0, m0), (y1, m1) = months[0], months[-1]
        start = MONTH_NAMES[m0 - 1] if y0 == y1 else name(y0, m0)
        return f"{start} a {name(y1, m1)}"
    return " y ".join(name(y, m) for y, m in months)


# ---------------------------------------------------------------- schedule


def get_schedule(session: Session) -> dict:
    row = session.get(AppSetting, SCHEDULE_KEY)
    if row is None:
        # First start: turn the schedule on from now, so installing does not trigger a run at once.
        cfg = {**DEFAULT_SCHEDULE, "since": datetime.now().replace(microsecond=0).isoformat()}
        session.add(AppSetting(key=SCHEDULE_KEY, value_json=json.dumps(cfg)))
        session.commit()
        return cfg
    return {**DEFAULT_SCHEDULE, **json.loads(row.value_json)}


def set_schedule(session: Session, cfg: dict) -> dict:
    old = get_schedule(session)
    if cfg.get("enabled") and not old.get("enabled"):
        cfg["since"] = datetime.now().replace(microsecond=0).isoformat()  # don't catch up while it was off
    else:
        cfg["since"] = old.get("since")
    row = session.get(AppSetting, SCHEDULE_KEY)
    row.value_json = json.dumps(cfg)
    session.commit()
    return cfg


def _prev_month(y: int, m: int) -> tuple[int, int]:
    return (y - 1, 12) if m == 1 else (y, m - 1)


def _slots_of_month(cfg: dict, y: int, m: int):
    """(slot key, local datetime, periods, label) of the day runs of month y-m."""
    for d in sorted(cfg["days"], key=lambda d: d["day"]):
        periods = [_prev_month(y, m)] + ([(y, m)] if d.get("current") else [])
        yield f"{y}-{m:02d}-d{d['day']}", datetime(y, m, d["day"], cfg["hour"]), periods, f"del día {d['day']}"


def _weekly_slot(cfg: dict, now: datetime):
    monday = (now - timedelta(days=now.weekday())).date()
    when = datetime.combine(monday + timedelta(days=cfg["weekly"]["weekday"]), datetime.min.time()).replace(hour=cfg["hour"])
    iso = when.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}", when, [(when.year, when.month)], f"semanal ({WEEKDAYS[when.weekday()]})"


def due_run(session: Session, cfg: dict, now: datetime | None = None):
    """The schedule run that should start now, or None. Returns (slot, periods, label)."""
    if not cfg.get("enabled"):
        return None
    now = now or datetime.now()
    since = datetime.fromisoformat(cfg["since"]) if cfg.get("since") else datetime.min

    def done(slot: str) -> bool:
        return session.exec(select(SyncBatch.id).where(SyncBatch.slot == slot)).first() is not None

    # Only the latest day run reached this month; it covers any earlier one that was missed.
    reached = [s for s in _slots_of_month(cfg, now.year, now.month) if since <= s[1] <= now]
    if reached:
        slot, _when, periods, label = reached[-1]
        if not done(slot):
            return slot, periods, label
    if cfg["weekly"].get("enabled"):
        slot, when, periods, label = _weekly_slot(cfg, now)
        recent_day_run = session.exec(select(SyncBatch.id).where(
            SyncBatch.origin == BatchOrigin.PROGRAMADA, col(SyncBatch.slot).contains("-d"),
            SyncBatch.created_at >= utcnow() - timedelta(days=2),
        )).first()
        if since <= when <= now and not done(slot) and not recent_day_run:
            return slot, periods, label
    return None


def next_run(cfg: dict, now: datetime | None = None) -> datetime | None:
    """When the next scheduled day run will happen (for the settings screen)."""
    if not cfg.get("enabled") or not cfg["days"]:
        return None
    now = now or datetime.now()
    y, m = now.year, now.month
    for _ in range(2):
        for _slot, when, _p, _l in _slots_of_month(cfg, y, m):
            if when > now:
                return when
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return None


def run_schedule(session: Session, gateway, now: datetime | None = None) -> SyncBatch | None:
    """Start the due run, if any. Called by the worker on every tick."""
    due = due_run(session, get_schedule(session), now)
    if due is None:
        return None
    slot, periods, label = due
    now = now or datetime.now()
    batch = new_batch(session, BatchOrigin.PROGRAMADA, periods, slot)
    created, skipped_all = 0, {}
    for y, m in periods:
        n, skipped = queue_period(session, gateway, y, m, batch_id=batch.id)
        created += n
        skipped_all.update({s["client_id"]: s for s in skipped})
    batch.skipped_json = json.dumps(list(skipped_all.values()))
    clients = session.exec(select(func.count(func.distinct(SyncJob.client_id))).where(SyncJob.batch_id == batch.id)).one()
    current = (now.year, now.month) in periods
    body = f"{batch_label(batch).capitalize()}{' (hasta hoy)' if current else ''} para {clients} cliente(s)."
    if skipped_all:
        body += f" {len(skipped_all)} sin e.firma vigente no se descargaron: {_names(skipped_all.values())}."
    if created == 0:
        body += " No hubo nada nuevo que pedir: esos meses ya se estaban descargando."
    notify(session, NoticeLevel.INFO, f"Descarga automática {label} iniciada", body, batch_id=batch.id)
    session.commit()
    log.info("scheduled run %s: %s jobs for %s", slot, created, batch.periods)
    return batch


# ---------------------------------------------------------------- notices


def notify(session: Session, level: NoticeLevel, title: str, body: str = "", client_id: int | None = None,
           batch_id: int | None = None, dedupe_key: str | None = None) -> Notification | None:
    if dedupe_key and session.exec(select(Notification.id).where(Notification.dedupe_key == dedupe_key)).first():
        return None
    n = Notification(level=level, title=title, body=body, client_id=client_id, batch_id=batch_id, dedupe_key=dedupe_key)
    session.add(n)
    return n


def _names(items, limit: int = 4) -> str:
    names = [i["nombre"] if isinstance(i, dict) else i for i in items]
    extra = f" y {len(names) - limit} más" if len(names) > limit else ""
    return ", ".join(names[:limit]) + extra


def _utc_to_local(dt: datetime) -> datetime:
    return dt + (datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None))


def check_batches(session: Session) -> int:
    """Notice for batches whose jobs all finished, and one warning when SAT starts failing. Returns notices made."""
    made = 0
    for batch in session.exec(select(SyncBatch).where(col(SyncBatch.finished_at).is_(None))).all():
        jobs = session.exec(select(SyncJob).where(SyncJob.batch_id == batch.id)).all()
        active = [j for j in jobs if j.status in ACTIVE_STATUSES]
        auto = batch.origin == BatchOrigin.PROGRAMADA
        if active:
            waiting = [j for j in active if j.sat_outages > 0]
            if waiting and not batch.outage_notified:
                at = _utc_to_local(min(j.next_run_at for j in waiting))
                notify(session, NoticeLevel.WARN, "El SAT está fallando",
                       f"El SAT no entregó {len(waiting)} descarga(s) de {batch_label(batch)} "
                       f"(«Error no controlado», una falla del lado del SAT). Contadesk las pedirá de nuevo "
                       f"a las {at:%H:%M} y seguirá intentando; no hace falta hacer nada.", batch_id=batch.id)
                batch.outage_notified = True
                made += 1
            continue

        batch.finished_at = utcnow()
        if not jobs and not auto:
            continue
        clients = {j.client_id for j in jobs}
        names = {c.id: c.nombre for c in session.exec(select(Client).where(col(Client.id).in_(clients)))} if clients else {}
        errors = [j for j in jobs if j.status == JobStatus.ERROR]
        new = sum(j.new for j in jobs)  # first seen in this batch, by XML or by metadata
        cancelled = session.exec(select(func.count()).select_from(CfdiStatusEvent).where(
            col(CfdiStatusEvent.client_id).in_(clients), CfdiStatusEvent.source == StatusSource.DESCARGA,
            CfdiStatusEvent.detected_at >= batch.created_at, CfdiStatusEvent.new_status == "cancelado",
        )).one() if clients else 0

        label = batch_label(batch)
        xml = sum(j.processed for j in jobs if j.kind == JobKind.CFDI)
        who = names.get(next(iter(clients)), "1 cliente") if len(clients) == 1 else f"{len(clients)} cliente(s)"
        parts = [f"{label.capitalize()}: {who}, {xml} XML descargado(s), {new} CFDI nuevo(s)."]
        if cancelled:
            parts.append(f"{cancelled} CFDI se cancelaron después de descargarse; aparecen al inicio de Clientes para revisarlos.")
        if errors:
            parts.append(f"{len(errors)} descarga(s) con error ({_names(sorted({names.get(j.client_id, '?') for j in errors}))}). "
                         "Abra el cliente para reintentar.")
        skipped = json.loads(batch.skipped_json)
        if skipped:
            parts.append(f"Sin e.firma vigente: {_names(skipped)}.")
        level = NoticeLevel.ERROR if errors else NoticeLevel.WARN if cancelled else NoticeLevel.OK
        title = ("Descarga automática terminada" if auto else "Descarga terminada") + (" con errores" if errors else "")
        notify(session, level, title, " ".join(parts),
               client_id=next(iter(clients)) if len(clients) == 1 else None, batch_id=batch.id)
        made += 1
    session.commit()
    return made


def check_efirmas(session: Session) -> int:
    """One notice per client and certificate when its e.firma is about to expire or has expired."""
    made = 0
    for c in session.exec(select(Client).where(Client.activo)).all():
        status = c.efirma_status()
        if status not in ("por_vencer", "vencida"):
            continue
        when = f"{c.efirma_valid_to:%d/%m/%Y}" if c.efirma_valid_to else ""
        if status == "por_vencer":
            n = notify(session, NoticeLevel.WARN, f"La e.firma de {c.nombre} vence pronto",
                       f"Vence el {when}. Pida al cliente que la renueve y cárguela en Clientes para que las descargas sigan.",
                       client_id=c.id, dedupe_key=f"efirma-por-vencer-{c.id}-{c.efirma_serial}")
        else:
            n = notify(session, NoticeLevel.ERROR, f"La e.firma de {c.nombre} venció",
                       f"Venció el {when}. Sus CFDI no se descargarán hasta cargar una e.firma vigente en Clientes.",
                       client_id=c.id, dedupe_key=f"efirma-vencida-{c.id}-{c.efirma_serial}")
        made += n is not None
    session.commit()
    return made


def notify_verified_cancellations(session: Session, count: int) -> None:
    """Cancellations found by the periodic status verification (not by a download)."""
    if count:
        notify(session, NoticeLevel.WARN, f"{count} CFDI cancelado(s) después de descargarse",
               "El SAT ahora los reporta como cancelados. Aparecen al inicio de Clientes para revisarlos; si el mes ya se "
               "declaró, puede requerir una declaración complementaria.")
        session.commit()
