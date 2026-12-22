import { useEffect, useState } from "react";
import { api, type Client, type MonthSummary } from "../api";
import CancellationAlerts from "../components/CancellationAlerts";
import { AddClientDialog, DownloadDialog, EfirmaDialog } from "../components/ClientDialogs";
import { EfirmaBadge, ErrorBox, MonthBadge, PeriodPicker, fmtDateTime, isBusy, monthName, useData } from "../components/ui";

type Period = { year: number; month: number };

interface Props {
  period: Period;
  setPeriod: (p: Period) => void;
  onOpenClient: (id: number) => void;
}

/** Home: every client with the chosen month's status. Download one client or all from here. */
export default function ClientsHome({ period, setPeriod, onOpenClient }: Props) {
  const { year, month } = period;
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState<number | "all" | null>(null);
  const [adding, setAdding] = useState(false);
  const [otherDates, setOtherDates] = useState(false);
  const [efirmaFor, setEfirmaFor] = useState<Client | null>(null);

  const clients = useData(api.clients, []);
  const [polling, setPolling] = useState(false);
  const summary = useData(() => api.summary(year, month), [year, month], polling ? 3000 : 15000);
  const schedule = useData(api.schedule, []);
  const rows = summary.data ?? [];
  const anyBusy = rows.some((r) => isBusy(r.estado));
  useEffect(() => setPolling(anyBusy), [anyBusy]);

  const byId = new Map((clients.data ?? []).map((c) => [c.id, c]));
  const ready = rows.filter((r) => r.estado === "listo" || r.estado === "sin_cfdis").length;
  const downloadable = rows.filter((r) => r.efirma_status !== "sin_efirma" && r.efirma_status !== "vencida");
  const label = `${monthName(month)} ${year}`;

  const act = async (key: number | "all", fn: () => Promise<string>) => {
    setBusy(key);
    setNotice(null);
    try {
      setNotice({ ok: true, text: await fn() });
      summary.reload();
    } catch (e) {
      setNotice({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const downloadAll = () => act("all", async () => {
    const r = await api.startSync(year, month);
    const skipped = r.skipped.length ? ` ${r.skipped.length} sin e.firma vigente no se descargan.` : "";
    return r.created ? `Descargando ${label} de todos los clientes.${skipped}` : `${label} ya se estaba descargando.${skipped}`;
  });

  const downloadOne = (r: MonthSummary) => act(r.client_id, async () => {
    const res = await api.startSync(year, month, [r.client_id]);
    return res.created ? `Descargando ${label} de ${r.nombre}.` : `${r.nombre}: ${label} ya se estaba descargando.`;
  });

  const retry = (r: MonthSummary) => act(r.client_id, async () => {
    await api.retryMonth(r.client_id, year, month);
    return `Reintentando ${label} de ${r.nombre}.`;
  });

  const next = schedule.data?.enabled && schedule.data.next_run_at
    ? new Date(schedule.data.next_run_at).toLocaleString("es-MX", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }).replace(/\.$/, "")
    : null;

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Clientes</h1>
          <p className="sub">
            {rows.length ? `${ready} de ${rows.length} con ${label} descargado. ` : ""}
            {next ? `Próxima descarga automática: ${next}.` : "Descargas automáticas apagadas (en Configuración)."}
          </p>
        </div>
        <div className="actions">
          <PeriodPicker year={year} month={month} onChange={setPeriod} />
          <button className="primary" onClick={downloadAll} disabled={busy !== null || downloadable.length === 0}>
            {busy === "all" ? "Enviando…" : "Descargar todos"}
          </button>
          <button onClick={() => setOtherDates(true)} disabled={busy !== null || downloadable.length === 0}
            title="Varios meses o fechas exactas, para todos los clientes">Otras fechas…</button>
          <button onClick={() => setAdding(true)}>Agregar cliente</button>
        </div>
      </header>

      {notice && <div className={notice.ok ? "notice" : "error-box"}>{notice.text}</div>}
      <ErrorBox error={summary.error ?? clients.error} />
      <CancellationAlerts onOpenClient={onOpenClient} />

      {summary.data && rows.length === 0 ? (
        <div className="empty">
          Agrega tu primer cliente con su RFC y razón social; después carga su e.firma para descargar sus CFDI del SAT.
          <div><button className="primary" onClick={() => setAdding(true)}>Agregar cliente</button></div>
        </div>
      ) : (
        <table className="client-list">
          <thead>
            <tr>
              <th>Cliente</th><th>e.firma</th><th className="num">Emitidos</th><th className="num">Recibidos</th>
              <th>{label[0].toUpperCase() + label.slice(1)}</th><th />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const client = byId.get(r.client_id);
              const noEfirma = r.efirma_status === "sin_efirma" || r.efirma_status === "vencida";
              return (
                <tr key={r.client_id} className="clickable" onClick={() => onOpenClient(r.client_id)}>
                  <td>
                    <div className="client-name">{r.nombre}</div>
                    <div className="mono muted small">{r.rfc}</div>
                  </td>
                  <td><EfirmaBadge status={r.efirma_status} /></td>
                  <td className="num">{r.estado === "sin_descargar" && !r.emitidos ? <span className="muted">—</span> : r.emitidos}</td>
                  <td className="num">{r.estado === "sin_descargar" && !r.recibidos ? <span className="muted">—</span> : r.recibidos}</td>
                  <td>
                    <MonthBadge state={r.estado} detail={r.estado_detalle} />
                    {r.actualizado && !isBusy(r.estado) && <div className="muted small">{fmtDateTime(r.actualizado)}</div>}
                  </td>
                  <td className="row-end" onClick={(e) => e.stopPropagation()}>
                    {noEfirma ? (
                      client && <button onClick={() => setEfirmaFor(client)}>{r.efirma_status === "vencida" ? "Actualizar e.firma" : "Cargar e.firma"}</button>
                    ) : r.errores > 0 ? (
                      <button disabled={busy !== null} onClick={() => retry(r)}>Reintentar</button>
                    ) : (
                      <button disabled={busy !== null || isBusy(r.estado)} onClick={() => downloadOne(r)}
                        title={r.estado === "listo" ? "Descargar de nuevo para traer lo nuevo y los cambios de estatus" : undefined}>
                        {busy === r.client_id ? "Enviando…" : r.estado === "listo" || r.estado === "sin_cfdis" ? "Actualizar" : "Descargar"}
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      {otherDates && <DownloadDialog client={null} initial={period} onClose={() => setOtherDates(false)}
        onDone={(text) => { setOtherDates(false); setNotice({ ok: true, text }); summary.reload(); }} />}
      {adding && <AddClientDialog onClose={() => setAdding(false)}
        onSaved={(c) => { setAdding(false); clients.reload(); summary.reload(); setEfirmaFor(c); }} />}
      {efirmaFor && <EfirmaDialog client={efirmaFor} onClose={() => setEfirmaFor(null)}
        onSaved={() => { setEfirmaFor(null); clients.reload(); summary.reload(); }} />}
    </section>
  );
}
