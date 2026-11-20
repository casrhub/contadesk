import { useState } from "react";
import { api } from "../api";
import { ErrorBox, JobBadge, fmtDateTime, useData } from "../components/ui";

export default function Jobs() {
  const [activeOnly, setActiveOnly] = useState(false);
  const jobs = useData(() => api.jobs(activeOnly), [activeOnly], 3000);

  const [checking, setChecking] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const waiting = jobs.data?.filter((j) => j.status === "solicitado").length ?? 0;

  const checkNow = async () => {
    setChecking(true);
    setNote(null);
    try {
      const r = await api.checkJobsNow();
      setNote(r.checked ? `Consultando al SAT ${r.checked} solicitud(es)…` : "Ya se está consultando al SAT.");
      setTimeout(jobs.reload, 2500);
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const retry = async (id: number) => {
    await api.retryJob(id);
    jobs.reload();
  };

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Descargas SAT</h1>
          <p className="sub">Cada cliente genera 4 solicitudes por mes: XML y estatus (metadata), emitidos y recibidos. Los fallos del SAT se reintentan solos.</p>
        </div>
        <div className="actions">
          {waiting > 0 && (
            <button className="primary" disabled={checking} onClick={checkNow}>
              {checking ? "Revisando…" : "Revisar ahora"}
            </button>
          )}
          <label className="check"><input type="checkbox" checked={activeOnly} onChange={(e) => setActiveOnly(e.target.checked)} /> Solo en proceso</label>
        </div>
      </header>
      <ErrorBox error={jobs.error} />
      {note && <div className="notice">{note}</div>}

      {jobs.data?.length === 0 ? (
        <div className="empty">No hay descargas. Inícialas desde el Resumen del mes.</div>
      ) : (
        <table>
          <thead>
            <tr><th>Cliente</th><th>Periodo</th><th>Tipo</th><th>Estado</th><th className="num">Procesados</th><th className="num">Nuevos</th><th>Detalle</th><th>Creada</th><th /></tr>
          </thead>
          <tbody>
            {jobs.data?.map((j) => (
              <tr key={j.id}>
                <td>{j.client_nombre} <span className="mono muted">{j.client_rfc}</span></td>
                <td className="mono">{j.periodo}</td>
                <td>{j.direction === "emitidos" ? "Emitidos" : "Recibidos"}, {j.kind === "cfdi" ? "XML" : "estatus"}</td>
                <td><JobBadge status={j.status} /></td>
                <td className="num">{j.processed || ""}</td>
                <td className="num">{j.new || ""}</td>
                <td className="muted detail">{j.message}</td>
                <td className="muted">{fmtDateTime(j.created_at)}</td>
                <td>{j.status === "error" && <button onClick={() => retry(j.id)}>Reintentar</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
