import { useState } from "react";
import { api, backendConfig, type BackendConfig, type Health } from "../api";
import { ErrorBox, useData } from "../components/ui";

export default function Support() {
  const health = useData<Health>(api.health, []);
  const config = useData<BackendConfig>(backendConfig, []);
  const [error, setError] = useState<string | null>(null);
  const h = health.data;

  const run = (fn: () => Promise<unknown>) => {
    setError(null);
    fn().catch((e: Error) => setError(e.message));
  };

  const rows: [string, string | undefined][] = [
    ["Versión", h?.version],
    ["Modo SAT", h ? (h.sat_mode === "real" ? "SAT real" : "Demostración (datos de prueba)") : undefined],
    ["Servicio local", config.data ? `${config.data.url}${config.data.managed ? "" : " (iniciado manualmente)"}` : undefined],
    ["Carpeta de datos", h?.data_dir],
    ["Archivo de registro", h?.log_file],
  ];

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Soporte</h1>
          <p className="sub">Si algo falla, abre la carpeta de registros y envía los archivos <code>contadesk.log</code> a soporte.</p>
        </div>
        <div className="actions">
          <button onClick={() => run(api.openData)}>Abrir carpeta de datos</button>
          <button className="primary" onClick={() => run(api.openLogs)}>Abrir carpeta de registros</button>
        </div>
      </header>
      <ErrorBox error={error ?? health.error} />
      {h?.sat_mode === "fake" && <DemoTools />}
      <table className="kv">
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <th>{k}</th>
              <td className="mono">{v ?? "…"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function DemoTools() {
  const [msg, setMsg] = useState<string | null>(null);
  const simulate = () =>
    api
      .demoCancel()
      .then((r) => setMsg(`El SAT de prueba ahora reporta cancelada una factura de ${r.client} (${r.uuid.slice(0, 8)}…). Contadesk la detectará sola en uno o dos minutos, o al instante con "Verificar estatus" en CFDIs.`))
      .catch((e: Error) => setMsg(e.message));
  return (
    <div className="demo-tools">
      <div>
        <h2>Demostración</h2>
        <p className="sub">Simula que un proveedor o cliente cancela una factura en el SAT después de que ya fue descargada.</p>
      </div>
      <button onClick={simulate}>Simular una cancelación</button>
      {msg && <p className="demo-msg">{msg}</p>}
    </div>
  );
}
