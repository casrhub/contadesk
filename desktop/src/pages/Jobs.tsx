import { Fragment, useMemo, useState } from "react";
import { api, type Direction, type Job } from "../api";
import { ErrorBox, JobBadge, MONTHS, fmtDateTime, useData } from "../components/ui";

const ACTIVE = new Set(["pendiente", "solicitado", "descargando"]);
const isOutage = (j: Job) => (j.message ?? "").startsWith("El SAT falló");

/** One client and month: the four SAT requests behind it (XML and estatus, emitidos and recibidos). */
interface Download {
  key: string;
  client: string;
  rfc: string;
  periodo: string;
  jobs: Job[]; // latest request of each kind
  state: { label: string; tone: string };
  detail: string;
  updated: string;
}

function periodLabel(periodo: string) {
  const [y, m] = periodo.split("-");
  return `${MONTHS[Number(m) - 1]} ${y}`;
}

function summarize(key: string, all: Job[]): Download {
  // Keep the newest request of each kind; older ones were retried or repeated.
  const latest = new Map<string, Job>();
  for (const j of all) {
    const k = `${j.direction}-${j.kind}`;
    if (!latest.has(k) || j.id > latest.get(k)!.id) latest.set(k, j);
  }
  const jobs = [...latest.values()].sort((a, b) => a.direction.localeCompare(b.direction) || a.kind.localeCompare(b.kind));
  const active = jobs.filter((j) => ACTIVE.has(j.status));
  const errors = jobs.filter((j) => j.status === "error");

  let state = { label: "Listo", tone: "ok" };
  let detail = "";
  if (active.length) {
    const outage = active.find(isOutage);
    if (outage) {
      state = { label: "Esperando al SAT", tone: "warn" };
      detail = outage.message ?? "";
    } else {
      state = { label: active.some((j) => j.status === "descargando") ? "Descargando" : "SAT preparando", tone: "info" };
    }
  } else if (errors.length) {
    state = { label: "Error", tone: "bad" };
    detail = [...new Set(errors.map((j) => j.message ?? ""))].join(" ");
  } else if (jobs.every((j) => j.status === "sin_resultados")) {
    state = { label: "Sin CFDIs", tone: "muted" };
  }
  const times = jobs.map((j) => j.finished_at ?? j.created_at).sort();
  return {
    key, client: jobs[0].client_nombre, rfc: jobs[0].client_rfc, periodo: jobs[0].periodo,
    jobs, state, detail, updated: times[times.length - 1],
  };
}

/** XML count of one direction, as the accountant reads it. */
function XmlCell({ jobs, direction }: { jobs: Job[]; direction: Direction }) {
  const j = jobs.find((x) => x.direction === direction && x.kind === "cfdi");
  if (!j) return <span className="muted">—</span>;
  if (j.status === "completado") return <>{j.processed} XML</>;
  if (j.status === "sin_resultados") return <span className="muted">0</span>;
  if (j.status === "error") return <span className="muted">—</span>;
  return <span className="muted">…</span>;
}

export default function Jobs() {
  const [activeOnly, setActiveOnly] = useState(false);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const jobs = useData(() => api.jobs(), [], 3000);

  const [checking, setChecking] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const waiting = jobs.data?.filter((j) => j.status === "solicitado").length ?? 0;

  const downloads = useMemo(() => {
    const groups = new Map<string, Job[]>();
    for (const j of jobs.data ?? []) {
      const key = `${j.client_id}|${j.periodo}`;
      groups.set(key, [...(groups.get(key) ?? []), j]);
    }
    const rows = [...groups.entries()].map(([k, js]) => summarize(k, js));
    // Newest month first, then clients alphabetically: easy to scan 50 clients for the one that failed.
    rows.sort((a, b) => b.periodo.localeCompare(a.periodo) || a.client.localeCompare(b.client, "es"));
    return activeOnly ? rows.filter((r) => r.jobs.some((j) => ACTIVE.has(j.status))) : rows;
  }, [jobs.data, activeOnly]);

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

  const retry = async (d: Download) => {
    for (const j of d.jobs.filter((x) => x.status === "error")) await api.retryJob(j.id);
    jobs.reload();
  };

  const toggle = (key: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(key)) n.delete(key);
      else n.add(key);
      return n;
    });

  return (
    <>
      <header className="section-head">
        <div>
          <p className="sub">Cada descarga por cliente y mes, para revisar a detalle una que falló. Los fallos del SAT se reintentan solos, incluso por horas si el SAT está caído.</p>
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

      {jobs.data && downloads.length === 0 ? (
        <div className="empty">
          {activeOnly ? "No hay descargas en proceso." : "No hay descargas todavía. Inícialas desde Clientes o espera la próxima descarga automática."}
        </div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Cliente</th><th>Periodo</th><th>Estado</th><th className="num">Emitidos</th><th className="num">Recibidos</th>
              <th>Detalle</th><th>Actualizado</th><th />
            </tr>
          </thead>
          <tbody>
            {downloads.map((d) => (
              <Fragment key={d.key}>
                <tr>
                  <td><div className="client-name">{d.client}</div><div className="mono muted small">{d.rfc}</div></td>
                  <td className="nowrap">{periodLabel(d.periodo)}</td>
                  <td><span className={`badge ${d.state.tone}`}>{d.state.label}</span></td>
                  <td className="num nowrap"><XmlCell jobs={d.jobs} direction="emitidos" /></td>
                  <td className="num nowrap"><XmlCell jobs={d.jobs} direction="recibidos" /></td>
                  <td className="muted detail">{d.detail}</td>
                  <td className="muted nowrap">{fmtDateTime(d.updated)}</td>
                  <td className="nowrap row-end">
                    {d.state.label === "Error" && <button onClick={() => retry(d)}>Reintentar</button>}
                    <button className="link" aria-expanded={open.has(d.key)} onClick={() => toggle(d.key)}>
                      {open.has(d.key) ? "Ocultar solicitudes" : "Ver solicitudes"}
                    </button>
                  </td>
                </tr>
                {open.has(d.key) && (
                  <tr className="sub-row">
                    <td colSpan={8}>
                      <table className="requests">
                        <thead>
                          <tr><th>Solicitud al SAT</th><th>Estado</th><th className="num">CFDI</th><th className="num">Nuevos</th><th>Detalle</th></tr>
                        </thead>
                        <tbody>
                          {d.jobs.map((j) => (
                            <tr key={j.id}>
                              <td>{j.direction === "emitidos" ? "Emitidos" : "Recibidos"}: {j.kind === "cfdi" ? "archivos XML" : "lista con estatus (vigente o cancelado)"}</td>
                              <td><JobBadge status={j.status} /></td>
                              <td className="num">{j.processed || ""}</td>
                              <td className="num">{j.new || ""}</td>
                              <td className="muted">{j.message}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      <p className="muted small">
                        "Nuevos" cuenta los CFDI que Contadesk no conocía. La lista con estatus suele llegar primero, por eso los XML pueden decir 0 nuevos aunque sí se hayan descargado.
                      </p>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
