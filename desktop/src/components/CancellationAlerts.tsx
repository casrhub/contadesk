import { useState } from "react";
import { api } from "../api";
import { fmtDate, fmtDateTime, fmtMoney, useData } from "./ui";

/** Invoices cancelled at SAT after the firm already had them as vigente. Stays until reviewed. */
export default function CancellationAlerts({ onOpenClient }: { onOpenClient: (id: number) => void }) {
  const alerts = useData(api.cancellationAlerts, [], 10000);
  const [busy, setBusy] = useState(false);
  const rows = alerts.data ?? [];
  if (rows.length === 0) return null;

  const acknowledge = async () => {
    setBusy(true);
    try {
      await api.acknowledgeAlerts(rows.map((r) => r.id));
      alerts.reload();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="alert-panel" role="alert">
      <div className="alert-head">
        <div>
          <h2>{rows.length === 1 ? "1 factura se canceló" : `${rows.length} facturas se cancelaron`} desde tu última revisión</h2>
          <p className="sub">
            Ya estaban registradas como vigentes. Revisa si afectan pólizas capturadas o declaraciones de meses ya cerrados.
          </p>
        </div>
        <button onClick={acknowledge} disabled={busy}>Marcar como revisadas</button>
      </div>
      <table>
        <thead>
          <tr><th>Cliente</th><th>Tipo</th><th>Contraparte</th><th>Fecha factura</th><th className="num">Total</th><th>Detectada</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="clickable" onClick={() => onOpenClient(r.client_id)} title={r.uuid}>
              <td>{r.client_nombre}</td>
              <td>{r.direction === "emitidos" ? "Emitida" : "Recibida"}</td>
              <td>{r.contraparte_nombre} <span className="mono muted">{r.contraparte_rfc}</span></td>
              <td className="nowrap">{fmtDate(r.fecha)}</td>
              <td className="num">{fmtMoney(r.total)}</td>
              <td className="muted nowrap">{fmtDateTime(r.detected_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
