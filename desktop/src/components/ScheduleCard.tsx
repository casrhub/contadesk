import { useEffect, useState } from "react";
import { api, type Schedule } from "../api";
import { ErrorBox, useData } from "./ui";

const WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];

const what = (current: boolean) => (current ? "el mes anterior y este mes hasta ese día" : "el mes anterior");

const fmtLocal = (v: string) =>
  new Date(v).toLocaleString("es-MX", { weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });

/** Automatic monthly downloads: days 1, 6 and 12 by default. */
export default function ScheduleCard() {
  const schedule = useData(api.schedule, []);
  const [draft, setDraft] = useState<Schedule | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (schedule.data && !editing) setDraft(schedule.data);
  }, [schedule.data, editing]);

  if (!draft || !schedule.data) return <ErrorBox error={schedule.error} />;
  const s = schedule.data;

  const save = async (next: Schedule) => {
    setSaving(true);
    setError(null);
    try {
      schedule.setData(await api.saveSchedule(next));
      setEditing(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const setDay = (i: number, patch: Partial<Schedule["days"][number]>) =>
    setDraft({ ...draft, days: draft.days.map((d, j) => (j === i ? { ...d, ...patch } : d)) });

  return (
    <div className="schedule-card">
      <div className="schedule-head">
        <div>
          <h2>Descargas automáticas</h2>
          <p className="muted">
            {s.enabled
              ? s.next_run_at
                ? `Próxima: ${fmtLocal(s.next_run_at).replace(/\.$/, "")}. Todos los clientes con e.firma vigente.`
                : "Activadas, sin días configurados."
              : "Desactivadas: las descargas solo se hacen a mano desde Clientes."}
          </p>
        </div>
        <div className="actions">
          <label className="check">
            <input type="checkbox" checked={s.enabled} disabled={saving} onChange={(e) => save({ ...s, enabled: e.target.checked })} />
            Activadas
          </label>
          {!editing && <button onClick={() => setEditing(true)}>Cambiar días</button>}
        </div>
      </div>
      <ErrorBox error={error} />

      {!editing ? (
        <ul className="schedule-days">
          {s.days.map((d) => (
            <li key={d.day}><strong>Día {d.day}</strong> {what(d.current)}</li>
          ))}
          {s.weekly.enabled && <li><strong>Cada {WEEKDAYS[s.weekly.weekday]}</strong> este mes hasta ese día</li>}
        </ul>
      ) : (
        <div className="schedule-edit">
          {draft.days.map((d, i) => (
            <div className="schedule-row" key={i}>
              <label>Día <input type="number" min={1} max={28} value={d.day}
                onChange={(e) => setDay(i, { day: Number(e.target.value) })} /></label>
              <label className="check"><input type="checkbox" checked={d.current}
                onChange={(e) => setDay(i, { current: e.target.checked })} /> También este mes</label>
              <button className="link" onClick={() => setDraft({ ...draft, days: draft.days.filter((_, j) => j !== i) })}>Quitar</button>
            </div>
          ))}
          <button className="link" onClick={() => setDraft({ ...draft, days: [...draft.days, { day: 15, current: false }] })}>Agregar día</button>
          <div className="schedule-row">
            <label className="check"><input type="checkbox" checked={draft.weekly.enabled}
              onChange={(e) => setDraft({ ...draft, weekly: { ...draft.weekly, enabled: e.target.checked } })} /> También cada semana, el</label>
            <select value={draft.weekly.weekday} disabled={!draft.weekly.enabled}
              onChange={(e) => setDraft({ ...draft, weekly: { ...draft.weekly, weekday: Number(e.target.value) } })}>
              {WEEKDAYS.map((w, i) => <option key={w} value={i}>{w}</option>)}
            </select>
          </div>
          <div className="schedule-row">
            <label>A partir de las <select value={draft.hour} onChange={(e) => setDraft({ ...draft, hour: Number(e.target.value) })}>
              {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
            </select></label>
          </div>
          <p className="muted small">Días del 1 al 28. Si la computadora estuvo apagada, la descarga se hace al abrir Contadesk.
            Cada descarga hace 4 solicitudes al SAT por cliente, así que la semanal conviene solo si se necesita.</p>
          <div className="actions">
            <button onClick={() => { setDraft(s); setEditing(false); }}>Cancelar</button>
            <button className="primary" disabled={saving || draft.days.some((d) => d.day < 1 || d.day > 28)} onClick={() => save(draft)}>
              {saving ? "Guardando…" : "Guardar"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
