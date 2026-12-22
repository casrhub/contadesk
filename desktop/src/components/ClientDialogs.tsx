import { FormEvent, useState } from "react";
import { api, type Client, type Regimen } from "../api";
import DateField, { toIso } from "./DateField";
import { ErrorBox, MONTHS, PeriodPicker, useData } from "./ui";

export const REGIMEN_LABEL: Record<Regimen, string> = { moral: "Persona moral", fisica: "Persona física", resico: "RESICO" };

type Period = { year: number; month: number };
const index = (p: Period) => p.year * 12 + p.month - 1;
const label = (p: Period) => `${MONTHS[p.month - 1].toLowerCase()} ${p.year}`;

function Modal({ onClose, onSubmit, children }: { onClose: () => void; onSubmit: (e: FormEvent) => void; children: React.ReactNode }) {
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={onSubmit}>{children}</form>
    </div>
  );
}

/** Run an async submit with busy and error state. */
function useSubmit() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = (fn: () => Promise<void>) => async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return { error, setError, busy, run };
}

export function AddClientDialog({ onClose, onSaved }: { onClose: () => void; onSaved: (c: Client) => void }) {
  const [rfc, setRfc] = useState("");
  const [nombre, setNombre] = useState("");
  const [regimen, setRegimen] = useState<Regimen | "">("");
  const { error, busy, run } = useSubmit();

  return (
    <Modal onClose={onClose} onSubmit={run(async () => onSaved(await api.createClient({ rfc, nombre, regimen: regimen || null })))}>
      <h2>Nuevo cliente</h2>
      <label>RFC<input value={rfc} onChange={(e) => setRfc(e.target.value.toUpperCase())} maxLength={13} required autoFocus className="mono" /></label>
      <label>Nombre o razón social<input value={nombre} onChange={(e) => setNombre(e.target.value)} required /></label>
      <label>Régimen
        <select value={regimen} onChange={(e) => setRegimen(e.target.value as Regimen | "")}>
          <option value="">Sin especificar</option>
          {Object.entries(REGIMEN_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      <ErrorBox error={error} />
      <div className="modal-actions">
        <button type="button" onClick={onClose}>Cancelar</button>
        <button className="primary" disabled={busy}>Guardar y cargar e.firma</button>
      </div>
    </Modal>
  );
}

export function EditClientDialog({ client, onClose, onSaved }: { client: Client; onClose: () => void; onSaved: () => void }) {
  const [nombre, setNombre] = useState(client.nombre);
  const [regimen, setRegimen] = useState<Regimen | "">(client.regimen ?? "");
  const [notas, setNotas] = useState(client.notas ?? "");
  const { error, busy, run } = useSubmit();

  return (
    <Modal onClose={onClose} onSubmit={run(async () => {
      await api.updateClient(client.id, { nombre, regimen: regimen || null, notas: notas || null });
      onSaved();
    })}>
      <h2>Datos del cliente</h2>
      <p className="sub">RFC <span className="mono">{client.rfc}</span>. El RFC no se cambia; si está mal, borra el cliente y agrégalo de nuevo.</p>
      <label>Nombre o razón social<input value={nombre} onChange={(e) => setNombre(e.target.value)} required autoFocus /></label>
      <label>Régimen
        <select value={regimen} onChange={(e) => setRegimen(e.target.value as Regimen | "")}>
          <option value="">Sin especificar</option>
          {Object.entries(REGIMEN_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      <label>Notas<textarea value={notas} onChange={(e) => setNotas(e.target.value)} rows={3} /></label>
      <ErrorBox error={error} />
      <div className="modal-actions">
        <button type="button" onClick={onClose}>Cancelar</button>
        <button className="primary" disabled={busy}>Guardar</button>
      </div>
    </Modal>
  );
}

export function EfirmaDialog({ client, onClose, onSaved }: { client: Client; onClose: () => void; onSaved: () => void }) {
  const [cer, setCer] = useState<File | null>(null);
  const [key, setKey] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const { error, busy, run } = useSubmit();

  return (
    <Modal onClose={onClose} onSubmit={run(async () => {
      if (!cer || !key) return;
      await api.uploadEfirma(client.id, cer, key, password);
      onSaved();
    })}>
      <h2>e.firma de {client.nombre}</h2>
      <p className="sub">RFC {client.rfc}. Usa la e.firma (FIEL), no el sello digital (CSD) de facturación. Se guarda cifrada en esta computadora.</p>
      <label>Certificado (.cer)<input type="file" accept=".cer" onChange={(e) => setCer(e.target.files?.[0] ?? null)} required /></label>
      <label>Llave privada (.key)<input type="file" accept=".key" onChange={(e) => setKey(e.target.files?.[0] ?? null)} required /></label>
      <label>Contraseña de la llave<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="off" /></label>
      <ErrorBox error={error} />
      <div className="modal-actions">
        <button type="button" onClick={onClose}>Cancelar</button>
        <button className="primary" disabled={busy || !cer || !key}>{busy ? "Validando…" : "Validar y guardar"}</button>
      </div>
    </Modal>
  );
}

/** Download one month or exact dates, for one client or (client null) all of them. Starts on the month being viewed. */
export function DownloadDialog({ client, initial, onClose, onDone }: {
  client: Client | null; initial: Period; onClose: () => void; onDone: (message: string) => void;
}) {
  const now = new Date();
  const current = { year: now.getFullYear(), month: now.getMonth() + 1 };
  const today = toIso(now);
  const capToday = (iso: string) => (iso > today ? today : iso);
  const [mode, setMode] = useState<"mes" | "fechas">("mes");
  const [month, setMonth] = useState<Period>(initial);
  const [desde, setDesde] = useState(toIso(new Date(initial.year, initial.month - 1, 1)));
  const [hasta, setHasta] = useState(() => capToday(toIso(new Date(initial.year, initial.month, 0))));
  const { error, setError, busy, run } = useSubmit();

  const days = Math.round((new Date(hasta).getTime() - new Date(desde).getTime()) / 86400000) + 1;
  const problem = mode === "fechas"
    ? (!desde || !hasta ? "Escribe o elige las dos fechas."
      : hasta < desde ? "La fecha final es anterior a la inicial."
      : desde > today ? "Esa fecha todavía no llega."
      : desde < "2014-01-01" ? "El SAT solo tiene CFDI desde 2014."
      : days > 6 * 366 ? "Se pueden pedir hasta 6 años a la vez." : null)
    : index(month) > index(current) ? "Ese mes todavía no empieza." : null;
  const fmt = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("es-MX", { day: "numeric", month: "long", year: "numeric" });
  const preset = (a: Date, b: Date) => { setDesde(toIso(a)); setHasta(capToday(toIso(b))); };

  const who = client ? client.nombre : "todos los clientes";
  const ids = client ? [client.id] : undefined;

  const submit = run(async () => {
    const r = mode === "fechas" ? await api.syncDates(desde, hasta, ids) : await api.syncRange(month, month, ids);
    if (client && r.skipped.length) {
      setError(`No se descargó: ${r.skipped[0].reason}. Actualiza la e.firma del cliente.`);
      return;
    }
    const range = mode === "fechas"
      ? (desde === hasta ? `el ${fmt(desde)}` : `del ${fmt(desde)} al ${fmt(hasta)}`)
      : label(month);
    const skipped = !client && r.skipped.length
      ? ` ${r.skipped.length} cliente(s) sin e.firma vigente no se descargan: ${r.skipped.slice(0, 3).map((x) => x.nombre).join(", ")}${r.skipped.length > 3 ? "…" : ""}.`
      : "";
    onDone(r.created
      ? `Descargando ${range} de ${who}. Te llegará un aviso al terminar.${skipped}`
      : `${range[0].toUpperCase() + range.slice(1)} ya se estaba descargando.${skipped}`);
  });

  return (
    <Modal onClose={onClose} onSubmit={submit}>
      <h2>Descargar del SAT</h2>
      <p className="sub">{client ? client.nombre : "Todos los clientes con e.firma vigente"}. Se descargan emitidos y recibidos, incluidos los complementos de pago. Los XML que ya tienes no se duplican.</p>
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={mode === "mes"} className={mode === "mes" ? "active" : ""} onClick={() => setMode("mes")}>Un mes</button>
        <button type="button" role="tab" aria-selected={mode === "fechas"} className={mode === "fechas" ? "active" : ""} onClick={() => setMode("fechas")}>Fechas exactas</button>
      </div>
      {mode === "fechas" ? (
        <>
          <div className="date-range">
            <DateField label="Desde" value={desde} onChange={setDesde} min="2014-01-01" max={today} />
            <DateField label="Hasta" value={hasta} onChange={setHasta} min={desde} max={today} />
          </div>
          <div className="range-presets">
            <button type="button" onClick={() => preset(new Date(current.year, 0, 1), now)}>Este año</button>
            <button type="button" onClick={() => preset(new Date(current.year - 1, 0, 1), new Date(current.year - 1, 11, 31))}>{current.year - 1}</button>
            <button type="button" onClick={() => preset(new Date(current.year, current.month - 12, 1), now)}>Últimos 12 meses</button>
          </div>
        </>
      ) : (
        <label>Mes<PeriodPicker year={month.year} month={month.month} onChange={setMonth} /></label>
      )}
      <p className={problem ? "error-text small" : "sub small"}>
        {problem ?? (mode === "mes"
          ? "Suele tardar unos minutos; depende del SAT."
          : `${days} día${days === 1 ? "" : "s"}, del ${fmt(desde)} al ${fmt(hasta)}. Se pide al SAT un mes a la vez; si no cubre meses completos, esos meses quedan como «Parcial».`)}
      </p>
      <ErrorBox error={error} />
      <div className="modal-actions">
        <button type="button" onClick={onClose}>Cancelar</button>
        <button className="primary" disabled={busy || problem !== null}>
          {busy ? "Enviando…" : mode === "mes" ? `Descargar ${label(month)}` : `Descargar ${days > 0 ? days : ""} día${days === 1 ? "" : "s"}`}
        </button>
      </div>
    </Modal>
  );
}

/** Confirm deleting a client. With downloaded CFDIs, the RFC must be typed to confirm. */
export function DeleteDialog({ client, onClose, onDeleted }: { client: Client; onClose: () => void; onDeleted: () => void }) {
  const usage = useData(() => api.clientUsage(client.id), [client.id]);
  const [typed, setTyped] = useState("");
  const { error, busy, run } = useSubmit();
  const cfdis = usage.data?.cfdi ?? 0;
  const downloads = usage.data?.syncjob ?? 0;
  const needsRfc = cfdis > 0;
  const ready = usage.data !== null && (!needsRfc || typed.trim().toUpperCase() === client.rfc);

  return (
    <Modal onClose={onClose} onSubmit={run(async () => { await api.deleteClient(client.id); onDeleted(); })}>
      <h2>¿Borrar a {client.nombre}?</h2>
      <p className="sub">RFC <span className="mono">{client.rfc}</span>. No se puede deshacer.</p>
      <ErrorBox error={usage.error} />
      {usage.data && (
        <ul className="delete-list">
          {client.efirma_status !== "sin_efirma" && <li>Se borra su e.firma de esta computadora.</li>}
          {cfdis > 0
            ? <li>Se borran {cfdis.toLocaleString("es-MX")} CFDI de Contadesk y {downloads} registro(s) de descargas.</li>
            : <li>No tiene CFDI descargados.</li>}
          {cfdis > 0 && <li>Los archivos XML se quedan en su carpeta; ábrela con «Abrir carpeta» si los necesitas.</li>}
        </ul>
      )}
      {needsRfc && (
        <label>Escribe el RFC para confirmar
          <input value={typed} onChange={(e) => setTyped(e.target.value)} className="mono" autoFocus autoComplete="off" />
        </label>
      )}
      <ErrorBox error={error} />
      <div className="modal-actions">
        <button type="button" onClick={onClose}>Cancelar</button>
        <button className="danger" disabled={busy || !ready}>{busy ? "Borrando…" : "Borrar cliente"}</button>
      </div>
    </Modal>
  );
}
