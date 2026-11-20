import { ChangeEvent, useEffect, useMemo, useRef, useState } from "react";
import { api, type Direction } from "../api";
import { ErrorBox, MONTHS, PeriodPicker, fmtDate, fmtDateTime, fmtMoney, useData } from "../components/ui";

interface Props {
  period: { year: number; month: number };
  setPeriod: (p: { year: number; month: number }) => void;
  clientId: number | null;
  setClientId: (id: number) => void;
}

const TIPO: Record<string, string> = { I: "Ingreso", E: "Egreso", P: "Pago", N: "Nómina", T: "Traslado" };

export default function Cfdis({ period, setPeriod, clientId, setClientId }: Props) {
  const { year, month } = period;
  const clients = useData(api.clients, []);
  const [direction, setDirection] = useState<Direction>("emitidos");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (clientId == null && clients.data?.length) setClientId(clients.data[0].id);
  }, [clients.data, clientId, setClientId]);

  useEffect(() => {
    const t = setTimeout(() => setSearch(query), 300);
    return () => clearTimeout(t);
  }, [query]);

  const [verifying, setVerifying] = useState(false);
  const cfdis = useData(
    () => (clientId ? api.cfdis(clientId, year, month, direction, search) : Promise.resolve([])),
    [clientId, year, month, direction, search],
    verifying ? 2000 : undefined,
  );
  const rows = cfdis.data ?? [];
  const pendingChecks = rows.filter((r) => r.status_check_due).length;

  useEffect(() => {
    if (verifying && cfdis.data && pendingChecks === 0) {
      setVerifying(false);
      setNotice("Verificación terminada: los estatus están actualizados con el SAT.");
    }
  }, [verifying, cfdis.data, pendingChecks]);
  const client = clients.data?.find((c) => c.id === clientId);

  const totals = useMemo(() => {
    const vig = rows.filter((r) => r.estatus !== "cancelado");
    const sum = (k: "subtotal" | "iva_trasladado" | "total") => vig.reduce((a, r) => a + Number(r[k] ?? 0), 0).toFixed(2);
    return { count: vig.length, subtotal: sum("subtotal"), iva: sum("iva_trasladado"), total: sum("total") };
  }, [rows]);

  const run = async (fn: () => Promise<unknown>) => {
    setNotice(null);
    try {
      await fn();
    } catch (e) {
      setNotice((e as Error).message);
    }
  };

  const onImport = (e: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    if (!clientId || !files.length) return;
    run(async () => {
      const r = await api.importFiles(clientId, files);
      setNotice(`${r.imported} XML importados (${r.new} nuevos)${r.errors.length ? `. ${r.errors.length} con error: ${r.errors.slice(0, 3).join("; ")}` : ""}`);
      cfdis.reload();
    });
  };

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>CFDIs de {MONTHS[month - 1].toLowerCase()} {year}</h1>
          <p className="sub">{client ? `${client.nombre} (${client.rfc})` : "Selecciona un cliente"}</p>
        </div>
        <div className="actions">
          <select value={clientId ?? ""} onChange={(e) => setClientId(Number(e.target.value))} aria-label="Cliente">
            {clients.data?.map((c) => <option key={c.id} value={c.id}>{c.nombre}</option>)}
          </select>
          <PeriodPicker year={year} month={month} onChange={setPeriod} />
        </div>
      </header>

      <div className="toolbar">
        <div className="tabs">
          {(["emitidos", "recibidos"] as Direction[]).map((d) => (
            <button key={d} className={direction === d ? "active" : ""} onClick={() => setDirection(d)}>
              {d === "emitidos" ? "Emitidos" : "Recibidos"}
            </button>
          ))}
        </div>
        <input className="search" placeholder="Buscar UUID, RFC o nombre…" value={query} onChange={(e) => setQuery(e.target.value)} />
        <div className="spacer" />
        <button
          disabled={!clientId || verifying}
          onClick={() =>
            clientId &&
            run(async () => {
              const r = await api.verifyStatus(clientId, year, month);
              setNotice(`Verificando ${r.queued} facturas con el SAT…`);
              setVerifying(r.queued > 0);
              cfdis.reload();
            })
          }
        >
          {verifying ? `Verificando… ${pendingChecks}` : "Verificar estatus"}
        </button>
        <button disabled={!clientId} onClick={() => fileInput.current?.click()}>Importar XML/ZIP</button>
        <input ref={fileInput} type="file" accept=".xml,.zip" multiple hidden onChange={onImport} />
        <button disabled={!clientId} onClick={() => clientId && run(() => api.openFolder(clientId))}>Abrir carpeta</button>
        <button className="primary" disabled={!clientId} onClick={() => clientId && run(() => api.exportExcel(clientId, year, month))}>Exportar a Excel</button>
      </div>

      {notice && <div className="notice">{notice}</div>}
      <ErrorBox error={cfdis.error ?? clients.error} />

      {rows.length === 0 ? (
        <div className="empty">No hay CFDIs {direction} en este periodo. Descárgalos desde el Resumen o importa archivos XML.</div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Fecha</th><th>Tipo</th><th className="nowrap">Serie y folio</th>
              <th>{direction === "emitidos" ? "Receptor" : "Emisor"}</th>
              <th>Método</th><th className="num">Subtotal</th><th className="num">IVA</th><th className="num">Total</th>
              <th>Estatus</th><th>XML</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const rfc = direction === "emitidos" ? r.receptor_rfc : r.emisor_rfc;
              const name = direction === "emitidos" ? r.receptor_nombre : r.emisor_nombre;
              return (
                <tr key={r.id} className={r.estatus === "cancelado" ? "cancelled" : ""} title={r.uuid}>
                  <td className="nowrap">{fmtDate(r.fecha)}</td>
                  <td>{TIPO[r.tipo_comprobante ?? ""] ?? r.tipo_comprobante}</td>
                  <td className="mono nowrap">{[r.serie, r.folio].filter(Boolean).join("-")}</td>
                  <td>{name} <span className="mono muted">{rfc}</span></td>
                  <td>{r.metodo_pago}</td>
                  <td className="num">{fmtMoney(r.subtotal)}</td>
                  <td className="num">{fmtMoney(r.iva_trasladado)}</td>
                  <td className="num">{fmtMoney(r.total)}</td>
                  <td title={r.status_checked_at ? `Verificado con el SAT el ${fmtDateTime(r.status_checked_at)}` : "Sin verificar"}>
                    <span className={`badge ${r.status_check_due ? "info" : r.estatus === "vigente" ? "ok" : r.estatus === "cancelado" ? "bad" : "muted"}`}>
                      {r.status_check_due ? "verificando" : r.estatus}
                    </span>
                  </td>
                  <td>{r.has_xml ? <button className="link" onClick={() => run(() => api.downloadXml(r))}>XML</button> : <span className="muted">—</span>}</td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={5}>{totals.count} vigentes</td>
              <td className="num">{fmtMoney(totals.subtotal)}</td>
              <td className="num">{fmtMoney(totals.iva)}</td>
              <td className="num">{fmtMoney(totals.total)}</td>
              <td colSpan={2} />
            </tr>
          </tfoot>
        </table>
      )}
    </section>
  );
}
