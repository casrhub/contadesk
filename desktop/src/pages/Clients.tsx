import { FormEvent, useState } from "react";
import { api, type Client, type Regimen } from "../api";
import { EfirmaBadge, ErrorBox, fmtDate, useData } from "../components/ui";

const REGIMEN_LABEL: Record<Regimen, string> = { moral: "Persona moral", fisica: "Persona física", resico: "RESICO" };

export default function Clients({ onOpenClient }: { onOpenClient: (id: number) => void }) {
  const clients = useData(api.clients, []);
  const [adding, setAdding] = useState(false);
  const [efirmaFor, setEfirmaFor] = useState<Client | null>(null);
  const [testing, setTesting] = useState<number | null>(null);
  const [test, setTest] = useState<{ ok: boolean; message: string } | null>(null);

  const testEfirma = (c: Client) => {
    setTesting(c.id);
    setTest(null);
    api
      .testEfirma(c.id)
      .then(setTest)
      .catch((e: Error) => setTest({ ok: false, message: e.message }))
      .finally(() => setTesting(null));
  };

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Clientes</h1>
          <p className="sub">Cada cliente usa su propia e.firma (FIEL) para descargar del SAT. Se guarda cifrada en esta computadora.</p>
        </div>
        <div className="actions">
          <button className="primary" onClick={() => setAdding(true)}>Agregar cliente</button>
        </div>
      </header>
      <ErrorBox error={clients.error} />
      {test && <div className={test.ok ? "notice" : "error-box"}>{test.message}</div>}

      {clients.data?.length === 0 ? (
        <div className="empty">Agrega tu primer cliente con su RFC y razón social; después carga su e.firma.</div>
      ) : (
        <table>
          <thead>
            <tr><th>Cliente</th><th>RFC</th><th>Régimen</th><th>e.firma</th><th>Vence</th><th /></tr>
          </thead>
          <tbody>
            {clients.data?.map((c) => (
              <tr key={c.id}>
                <td>{c.nombre}</td>
                <td className="mono">{c.rfc}</td>
                <td>{c.regimen ? REGIMEN_LABEL[c.regimen] : <span className="muted">—</span>}</td>
                <td><EfirmaBadge status={c.efirma_status} /></td>
                <td className="muted">{fmtDate(c.efirma_valid_to)}</td>
                <td className="row-actions">
                  <button onClick={() => setEfirmaFor(c)}>{c.efirma_status === "sin_efirma" ? "Cargar e.firma" : "Actualizar e.firma"}</button>
                  {c.efirma_status !== "sin_efirma" && (
                    <button disabled={testing !== null} onClick={() => testEfirma(c)}>
                      {testing === c.id ? "Conectando…" : "Probar con el SAT"}
                    </button>
                  )}
                  <button onClick={() => onOpenClient(c.id)}>Ver CFDIs</button>
                  <button onClick={() => api.openFolder(c.id).catch((e: Error) => alert(e.message))}>Carpeta</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {adding && <AddClientDialog onClose={() => setAdding(false)} onSaved={(c) => { setAdding(false); clients.reload(); setEfirmaFor(c); }} />}
      {efirmaFor && <EfirmaDialog client={efirmaFor} onClose={() => setEfirmaFor(null)} onSaved={() => { setEfirmaFor(null); clients.reload(); }} />}
    </section>
  );
}

function AddClientDialog({ onClose, onSaved }: { onClose: () => void; onSaved: (c: Client) => void }) {
  const [rfc, setRfc] = useState("");
  const [nombre, setNombre] = useState("");
  const [regimen, setRegimen] = useState<Regimen | "">("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      onSaved(await api.createClient({ rfc, nombre, regimen: regimen || null }));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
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
      </form>
    </div>
  );
}

function EfirmaDialog({ client, onClose, onSaved }: { client: Client; onClose: () => void; onSaved: () => void }) {
  const [cer, setCer] = useState<File | null>(null);
  const [key, setKey] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!cer || !key) return;
    setBusy(true);
    setError(null);
    try {
      await api.uploadEfirma(client.id, cer, key, password);
      onSaved();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h2>e.firma de {client.nombre}</h2>
        <p className="sub">RFC {client.rfc}. Usa la e.firma (FIEL), no el sello digital (CSD) de facturación.</p>
        <label>Certificado (.cer)<input type="file" accept=".cer" onChange={(e) => setCer(e.target.files?.[0] ?? null)} required /></label>
        <label>Llave privada (.key)<input type="file" accept=".key" onChange={(e) => setKey(e.target.files?.[0] ?? null)} required /></label>
        <label>Contraseña de la llave<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="off" /></label>
        <ErrorBox error={error} />
        <div className="modal-actions">
          <button type="button" onClick={onClose}>Cancelar</button>
          <button className="primary" disabled={busy || !cer || !key}>{busy ? "Validando…" : "Validar y guardar"}</button>
        </div>
      </form>
    </div>
  );
}
