import { useCallback, useEffect, useRef, useState } from "react";
import type { EfirmaStatus, JobStatus, MonthState } from "../api";

export const MONTHS = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
  "Septiembre", "Octubre", "Noviembre", "Diciembre"];

const money = new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN" });
export const fmtMoney = (v: string | null) => (v == null ? "" : money.format(Number(v)));
export const fmtDate = (v: string | null) =>
  v ? new Date(v).toLocaleDateString("es-MX", { day: "2-digit", month: "short", year: "numeric" }) : "";
export const fmtDateTime = (v: string | null) =>
  v ? new Date(v.endsWith("Z") ? v : v + "Z").toLocaleString("es-MX", { dateStyle: "short", timeStyle: "short" }) : "";

/** Previous month: accountants usually close the month that just ended. */
export function defaultPeriod() {
  const d = new Date();
  d.setDate(1);
  d.setMonth(d.getMonth() - 1);
  return { year: d.getFullYear(), month: d.getMonth() + 1 };
}

export function PeriodPicker({ year, month, onChange }: {
  year: number; month: number; onChange: (p: { year: number; month: number }) => void;
}) {
  const now = new Date();
  const years = Array.from({ length: 6 }, (_, i) => now.getFullYear() - i);
  return (
    <div className="period">
      <select value={month} onChange={(e) => onChange({ year, month: Number(e.target.value) })} aria-label="Mes">
        {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
      </select>
      <select value={year} onChange={(e) => onChange({ year: Number(e.target.value), month })} aria-label="Año">
        {years.map((y) => <option key={y} value={y}>{y}</option>)}
      </select>
    </div>
  );
}

const EFIRMA_LABEL: Record<EfirmaStatus, [string, string]> = {
  vigente: ["Vigente", "ok"],
  por_vencer: ["Por vencer", "warn"],
  vencida: ["Vencida", "bad"],
  sin_efirma: ["Sin e.firma", "muted"],
};

export function EfirmaBadge({ status }: { status: EfirmaStatus }) {
  const [label, tone] = EFIRMA_LABEL[status];
  return <span className={`badge ${tone}`}>{label}</span>;
}

const JOB_LABEL: Record<JobStatus, [string, string]> = {
  pendiente: ["En cola", "info"],
  solicitado: ["SAT preparando", "info"],
  descargando: ["Descargando", "info"],
  completado: ["Listo", "ok"],
  sin_resultados: ["Sin CFDIs", "muted"],
  error: ["Error", "bad"],
};

export function JobBadge({ status }: { status: JobStatus | null }) {
  if (!status) return <span className="badge muted">Sin descargar</span>;
  const [label, tone] = JOB_LABEL[status];
  return <span className={`badge ${tone}`}>{label}</span>;
}

/** Load data, with optional polling while `pollMs` is set. */
export function useData<T>(load: () => Promise<T>, deps: unknown[], pollMs?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;

  const reload = useCallback(async () => {
    try {
      setData(await loadRef.current());
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(() => {
    if (!pollMs) return;
    const t = setInterval(reload, pollMs);
    return () => clearInterval(t);
  }, [pollMs, reload]);

  return { data, error, reload, setData };
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? <div className="error-box" role="alert">{error}</div> : null;
}

const MONTH_STATE: Record<MonthState, [string, string]> = {
  sin_descargar: ["Sin descargar", "muted"],
  en_proceso: ["Descargando…", "info"],
  esperando_sat: ["Esperando al SAT", "warn"],
  error: ["Error", "bad"],
  listo: ["Descargado", "ok"],
  sin_cfdis: ["Sin CFDIs", "muted"],
  parcial: ["Parcial", "warn"],
};

export const monthStateLabel = (s: MonthState) => MONTH_STATE[s][0];
export const isBusy = (s: MonthState) => s === "en_proceso" || s === "esperando_sat";

export function MonthBadge({ state, detail }: { state: MonthState; detail?: string | null }) {
  const [label, tone] = MONTH_STATE[state];
  return <span className={`badge ${tone}`} title={detail ?? undefined}>{label}</span>;
}

export const monthName = (m: number) => MONTHS[m - 1].toLowerCase();
