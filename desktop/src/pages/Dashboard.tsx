import { useState } from "react";
import { api } from "../api";
import CancellationAlerts from "../components/CancellationAlerts";
import { EfirmaBadge, ErrorBox, JobBadge, MONTHS, PeriodPicker, fmtDateTime, useData } from "../components/ui";

interface Props {
  period: { year: number; month: number };
  setPeriod: (p: { year: number; month: number }) => void;
  onOpenClient: (id: number) => void;
}

export default function Dashboard({ period, setPeriod, onOpenClient }: Props) {
  const { year, month } = period;
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const summary = useData(() => api.summary(year, month), [year, month], 5000);
  const rows = summary.data ?? [];

  const syncAll = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const r = await api.startSync(year, month);
      const skipped = r.skipped.length ? `. Se omitieron ${r.skipped.length} cliente(s): ${r.skipped.map((s) => `${s.rfc} (${s.reason})`).join(", ")}` : "";
      setNotice(r.created ? `${r.created} solicitudes enviadas al SAT${skipped}` : `Todo ya estaba en proceso${skipped}`);
      summary.reload();
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const total = (k: "emitidos" | "recibidos" | "sin_xml") => rows.reduce((a, r) => a + r[k], 0);
  const done = rows.filter((r) => r.last_sync_status === "completado" || r.last_sync_status === "sin_resultados").length;

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>{MONTHS[month - 1]} {year}</h1>
          <p className="sub">Descarga los CFDIs del mes de todos tus clientes. El SAT puede tardar varios minutos; si cierras la app, la descarga continúa al volver a abrirla.</p>
        </div>
        <div className="actions">
          <PeriodPicker year={year} month={month} onChange={setPeriod} />
          <button className="primary" onClick={syncAll} disabled={busy || rows.length === 0}>
            {busy ? "Enviando…" : "Descargar todos los clientes"}
          </button>
        </div>
      </header>

      {notice && <div className="notice">{notice}</div>}
      <ErrorBox error={summary.error} />
      <CancellationAlerts onOpenClient={onOpenClient} />

      <div className="month-band">
        <div>
          <div className="progress-label">
            <strong>{done} de {rows.length}</strong>clientes descargados
          </div>
          <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={rows.length} aria-valuenow={done}>
            <span style={{ width: `${rows.length ? (done / rows.length) * 100 : 0}%` }} />
          </div>
        </div>
        <dl className="stats">
          <div><dt>Emitidos</dt><dd>{total("emitidos")}</dd></div>
          <div><dt>Recibidos</dt><dd>{total("recibidos")}</dd></div>
          <div className={total("sin_xml") ? "warn" : ""}><dt>Vigentes sin XML</dt><dd>{total("sin_xml")}</dd></div>
        </dl>
      </div>

      {rows.length === 0 && summary.data ? (
        <div className="empty">Aún no hay clientes. Agrégalos en la sección <b>Clientes</b>.</div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Cliente</th><th>RFC</th><th>e.firma</th><th className="num">Emitidos</th>
              <th className="num">Recibidos</th><th className="num">Cancelados</th><th className="num">Sin XML</th>
              <th>Descarga</th><th>Actualizado</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.client_id} className="clickable" onClick={() => onOpenClient(r.client_id)}>
                <td>{r.nombre}</td>
                <td className="mono">{r.rfc}</td>
                <td><EfirmaBadge status={r.efirma_status} /></td>
                <td className="num">{r.emitidos}</td>
                <td className="num">{r.recibidos}</td>
                <td className="num">{r.cancelados || ""}</td>
                <td className={`num ${r.sin_xml ? "warn-text" : ""}`}>{r.sin_xml || ""}</td>
                <td><JobBadge status={r.last_sync_status} /></td>
                <td className="muted">{fmtDateTime(r.last_sync_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
