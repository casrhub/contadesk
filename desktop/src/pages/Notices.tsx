import { useEffect, useRef } from "react";
import { api, type Notice, type NoticeLevel } from "../api";
import { ErrorBox, fmtDateTime, useData } from "../components/ui";

const LEVEL: Record<NoticeLevel, { cls: string; label: string }> = {
  error: { cls: "bad", label: "Error" },
  warn: { cls: "warn", label: "Atención" },
  ok: { cls: "ok", label: "Listo" },
  info: { cls: "info", label: "Información" },
};

export type Target = { page: "cliente"; clientId: number } | { page: "historial" } | { page: "clientes" };

/** Where a notice's button takes the accountant. */
function target(n: Notice): { to: Target; label: string } | null {
  if (n.client_id) return { to: { page: "cliente", clientId: n.client_id }, label: "Ver cliente" };
  if (n.level === "error" && n.batch_id) return { to: { page: "historial" }, label: "Ver historial" };
  if (n.batch_id || n.body.includes("Clientes")) return { to: { page: "clientes" }, label: "Ver clientes" };
  return null;
}

export default function Notices({ onRead, goTo }: {
  onRead: () => void;
  goTo: (to: Target) => void;
}) {
  const notices = useData(api.notices, [], 15000);
  // Unread when the page opened: they stay highlighted while the accountant reads them.
  const fresh = useRef<Set<number> | null>(null);

  useEffect(() => {
    if (!notices.data || fresh.current) return;
    fresh.current = new Set(notices.data.filter((n) => !n.read_at).map((n) => n.id));
    if (fresh.current.size) api.markRead().then(onRead).catch(() => undefined);
  }, [notices.data, onRead]);

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Avisos</h1>
          <p className="sub">Lo que pasó con las descargas, las cancelaciones y las e.firmas, sin revisar cliente por cliente.</p>
        </div>
      </header>
      <ErrorBox error={notices.error} />
      {notices.data?.length === 0 ? (
        <div className="empty">Sin avisos todavía. Aparecerán aquí cuando termine una descarga o el SAT reporte algo.</div>
      ) : (
        <ul className="notices">
          {notices.data?.map((n) => {
            const l = LEVEL[n.level];
            const t = target(n);
            return (
              <li key={n.id} className={`notice-item ${fresh.current?.has(n.id) ? "fresh" : ""}`}>
                <span className={`badge ${l.cls}`}>{l.label}</span>
                <div className="notice-text">
                  <h3>{n.title}</h3>
                  {n.body && <p>{n.body}</p>}
                </div>
                <div className="notice-side">
                  <time className="muted">{fmtDateTime(n.created_at)}</time>
                  {t && <button onClick={() => goTo(t.to)}>{t.label}</button>}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
