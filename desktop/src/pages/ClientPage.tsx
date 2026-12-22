import { ChangeEvent, useEffect, useRef, useState } from "react";
import { api, type ClientMonth } from "../api";
import CfdiTable from "../components/CfdiTable";
import TaxWorksheet from "../components/TaxWorksheet";
import { DeleteDialog, DownloadDialog, EditClientDialog, EfirmaDialog, REGIMEN_LABEL } from "../components/ClientDialogs";
import { EfirmaBadge, ErrorBox, MONTHS, MonthBadge, fmtDate, fmtDateTime, isBusy, monthName, useData } from "../components/ui";

type Period = { year: number; month: number };
type Dialog = "download" | "efirma" | "edit" | "delete" | null;

interface Props {
  clientId: number;
  period: Period;
  setPeriod: (p: Period) => void;
  onBack: () => void;
  onDeleted: (message: string) => void;
}

function useSinPagosNomina() {
  // Pago and Nómina CFDIs are usually left out of the review; the choice also applies to the Excel.
  const [value, setValue] = useState(() => {
    try {
      return localStorage.getItem("cfdis.sinPagosNomina") === "1";
    } catch {
      return false;
    }
  });
  const set = (v: boolean) => {
    setValue(v);
    try {
      localStorage.setItem("cfdis.sinPagosNomina", v ? "1" : "0");
    } catch {
      /* preference only */
    }
  };
  return [value, set] as const;
}

/** One client: its months at a glance, and the CFDIs of the chosen month. */
export default function ClientPage({ clientId, period, setPeriod, onBack, onDeleted }: Props) {
  const { year, month } = period;
  const client = useData(() => api.client(clientId), [clientId]);
  const [polling, setPolling] = useState(false);
  const months = useData(() => api.clientMonths(clientId, year), [clientId, year], polling ? 3000 : undefined);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [menu, setMenu] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [sinPagosNomina, setSinPagosNomina] = useSinPagosNomina();
  const [view, setView] = useState<"cfdis" | "impuestos">("cfdis");
  const fileInput = useRef<HTMLInputElement>(null);

  const anyBusy = months.data?.some((m) => isBusy(m.estado)) ?? false;
  useEffect(() => {
    // When a download finishes, refresh the table too.
    if (polling && !anyBusy) setReloadKey((k) => k + 1);
    setPolling(anyBusy);
  }, [anyBusy, polling]);

  const c = client.data;
  const now = new Date();
  const current = { year: now.getFullYear(), month: now.getMonth() + 1 };
  const selected = months.data?.find((m) => m.month === month);
  const label = `${monthName(month)} ${year}`;
  const canDownload = c && c.efirma_status !== "sin_efirma" && c.efirma_status !== "vencida";
  const years = Array.from({ length: 6 }, (_, i) => current.year - i);

  const run = async (fn: () => Promise<string | void>) => {
    setNotice(null);
    setMenu(false);
    try {
      const text = await fn();
      if (text) setNotice({ ok: true, text });
    } catch (e) {
      setNotice({ ok: false, text: (e as Error).message });
    }
  };

  const refresh = () => {
    months.reload();
    setReloadKey((k) => k + 1);
  };

  const downloadMonth = () => run(async () => {
    const r = await api.startSync(year, month, [clientId]);
    months.reload();
    return r.created ? `Descargando ${label}. Te llegará un aviso al terminar.` : `${label} ya se estaba descargando.`;
  });

  const onImport = (e: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    if (!files.length) return;
    run(async () => {
      const r = await api.importFiles(clientId, files);
      refresh();
      return `${r.imported} XML importados (${r.new} nuevos)${r.errors.length ? `. ${r.errors.length} con error: ${r.errors.slice(0, 3).join("; ")}` : ""}`;
    });
  };

  const testEfirma = () => run(async () => {
    const r = await api.testEfirma(clientId);
    if (!r.ok) throw new Error(r.message);
    return r.message;
  });

  if (client.error) return <section><button className="link back" onClick={onBack}>‹ Clientes</button><ErrorBox error={client.error} /></section>;
  if (!c) return null;

  return (
    <section>
      <button className="link back" onClick={onBack}>‹ Clientes</button>
      <header className="page-head">
        <div>
          <h1>{c.nombre}</h1>
          <p className="sub client-meta">
            <span className="mono">{c.rfc}</span>
            {c.regimen && <span>{REGIMEN_LABEL[c.regimen]}</span>}
            <span><EfirmaBadge status={c.efirma_status} />{c.efirma_valid_to && c.efirma_status !== "sin_efirma" && ` hasta ${fmtDate(c.efirma_valid_to)}`}</span>
          </p>
        </div>
        <div className="actions">
          {canDownload
            ? <button className="primary" onClick={() => setDialog("download")}>Descargar del SAT</button>
            : <button className="primary" onClick={() => setDialog("efirma")}>{c.efirma_status === "vencida" ? "Actualizar e.firma" : "Cargar e.firma"}</button>}
          <div className="menu-wrap">
            <button aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu((m) => !m)} aria-label="Más acciones">⋯</button>
            {menu && (
              <>
                <div className="menu-backdrop" onClick={() => setMenu(false)} />
                <div className="menu" role="menu">
                  <button role="menuitem" onClick={() => { setMenu(false); fileInput.current?.click(); }}>Importar XML o ZIP</button>
                  <button role="menuitem" onClick={() => run(() => api.openFolder(clientId).then(() => undefined))}>Abrir carpeta de XML</button>
                  <hr />
                  {c.efirma_status !== "sin_efirma" && <button role="menuitem" onClick={testEfirma}>Probar e.firma con el SAT</button>}
                  <button role="menuitem" onClick={() => { setMenu(false); setDialog("efirma"); }}>
                    {c.efirma_status === "sin_efirma" ? "Cargar e.firma" : "Actualizar e.firma"}
                  </button>
                  <button role="menuitem" onClick={() => { setMenu(false); setDialog("edit"); }}>Editar datos</button>
                  <hr />
                  <button role="menuitem" className="danger-text" onClick={() => { setMenu(false); setDialog("delete"); }}>Borrar cliente</button>
                </div>
              </>
            )}
          </div>
          <input ref={fileInput} type="file" accept=".xml,.zip" multiple hidden onChange={onImport} />
        </div>
      </header>

      {notice && <div className={notice.ok ? "notice" : "error-box"}>{notice.text}</div>}
      <ErrorBox error={months.error} />

      <div className="month-strip" role="tablist" aria-label="Meses">
        <select value={year} onChange={(e) => setPeriod({ year: Number(e.target.value), month })} aria-label="Año">
          {years.map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
        {MONTHS.map((name, i) => {
          const m = i + 1;
          const future = year * 12 + m > current.year * 12 + current.month;
          const info = months.data?.find((x) => x.month === m);
          return (
            <button key={m} role="tab" aria-selected={m === month} disabled={future}
              className={`month ${m === month ? "active" : ""} state-${info?.estado ?? "sin_descargar"}`}
              title={info ? stripTitle(info) : undefined}
              onClick={() => setPeriod({ year, month: m })}>
              <span>{name.slice(0, 3)}</span>
              <i aria-hidden="true" />
            </button>
          );
        })}
      </div>
      <p className="legend small muted">
        <i className="state-listo" /> descargado <i className="state-parcial" /> parcial <i className="state-en_proceso" /> descargando <i className="state-error" /> error <i className="state-sin_descargar" /> sin descargar
      </p>

      <div className="month-head">
        <div>
          <h2>{label[0].toUpperCase() + label.slice(1)}</h2>
          {selected && <MonthSummaryLine m={selected} />}
        </div>
        <div className="actions">
          {!!selected?.errores && (
            <button onClick={() => run(async () => { await api.retryMonth(clientId, year, month); months.reload(); return `Reintentando ${label}.`; })}>Reintentar</button>
          )}
          {canDownload && selected && selected.estado !== "sin_descargar" && !isBusy(selected.estado) && (
            selected.estado === "parcial"
              ? <button onClick={downloadMonth}>Descargar {monthName(month)} completo</button>
              : <button onClick={downloadMonth} title="Trae lo nuevo y los cambios de estatus">Actualizar {monthName(month)}</button>
          )}
          <button className="primary" disabled={!selected || selected.estado === "sin_descargar"}
            onClick={() => run(() => api.exportExcel(clientId, year, month, sinPagosNomina).then(() => undefined))}
            title={sinPagosNomina ? "Exporta lo que ves: sin complementos de pago ni nóminas" : undefined}>
            Exportar a Excel
          </button>
        </div>
      </div>

      <div className="tabs view-tabs" role="tablist">
        <button role="tab" aria-selected={view === "cfdis"} className={view === "cfdis" ? "active" : ""} onClick={() => setView("cfdis")}>CFDIs</button>
        <button role="tab" aria-selected={view === "impuestos"} className={view === "impuestos" ? "active" : ""} onClick={() => setView("impuestos")}>Impuestos</button>
      </div>

      {view === "impuestos" ? (
        <TaxWorksheet key={`${reloadKey}`} clientId={clientId} period={period} />
      ) : selected?.estado === "sin_descargar" ? (
        <div className="empty">
          <p>No has descargado {label} de este cliente.</p>
          {canDownload
            ? <button className="primary" onClick={downloadMonth}>Descargar {monthName(month)}</button>
            : <button className="primary" onClick={() => setDialog("efirma")}>Cargar e.firma para descargar</button>}
        </div>
      ) : selected && isBusy(selected.estado) && selected.emitidos + selected.recibidos === 0 ? (
        <div className="empty">
          <p>{selected.estado === "esperando_sat"
            ? "El SAT está fallando de su lado; Contadesk lo vuelve a intentar solo."
            : `Descargando ${label} del SAT. Suele tardar unos minutos; puedes seguir trabajando.`}</p>
        </div>
      ) : (
        <CfdiTable clientId={clientId} year={year} month={month} reloadKey={reloadKey}
          sinPagosNomina={sinPagosNomina} setSinPagosNomina={setSinPagosNomina} />
      )}

      {dialog === "download" && <DownloadDialog client={c} initial={period} onClose={() => setDialog(null)}
        onDone={(text) => { setDialog(null); setNotice({ ok: true, text }); months.reload(); }} />}
      {dialog === "efirma" && <EfirmaDialog client={c} onClose={() => setDialog(null)}
        onSaved={() => { setDialog(null); client.reload(); setNotice({ ok: true, text: "e.firma guardada." }); }} />}
      {dialog === "edit" && <EditClientDialog client={c} onClose={() => setDialog(null)}
        onSaved={() => { setDialog(null); client.reload(); }} />}
      {dialog === "delete" && <DeleteDialog client={c} onClose={() => setDialog(null)}
        onDeleted={() => onDeleted(`Se borró a ${c.nombre} (${c.rfc}).`)} />}
    </section>
  );
}

function stripTitle(m: ClientMonth) {
  const counts = m.emitidos + m.recibidos ? `: ${m.emitidos} emitidos, ${m.recibidos} recibidos` : "";
  return `${MONTHS[m.month - 1]}${counts}${m.estado_detalle ? `. ${m.estado_detalle}` : ""}`;
}

function MonthSummaryLine({ m }: { m: ClientMonth }) {
  return (
    <p className="sub">
      <MonthBadge state={m.estado} detail={m.estado_detalle} />{" "}
      {m.emitidos + m.recibidos > 0 && `${m.emitidos} emitidos, ${m.recibidos} recibidos.`}
      {m.actualizado && !isBusy(m.estado) && <span className="muted"> Descargado el {fmtDateTime(m.actualizado).replace(/\.$/, "")}.</span>}
      {m.errores > 0 && m.estado_detalle && <span className="error-text small"> {m.estado_detalle}</span>}
      {m.estado === "parcial" && m.estado_detalle && <span className="warn-text small"> {m.estado_detalle}</span>}
    </p>
  );
}

