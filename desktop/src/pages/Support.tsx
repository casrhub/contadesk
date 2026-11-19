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
