import { useState } from "react";
import { api } from "./api";
import { defaultPeriod, useData } from "./components/ui";
import ClientsHome from "./pages/ClientsHome";
import ClientPage from "./pages/ClientPage";
import Settings, { type SettingsTab } from "./pages/Settings";
import Notices, { type Target } from "./pages/Notices";
import BackendGate from "./components/BackendGate";
import Brand from "./components/Brand";

type Page = "clientes" | "avisos" | "configuracion";

const NAV: { id: Page; label: string }[] = [
  { id: "clientes", label: "Clientes" },
  { id: "avisos", label: "Avisos" },
  { id: "configuracion", label: "Configuración" },
];

export default function App() {
  return (
    <BackendGate>
      <Shell />
    </BackendGate>
  );
}

function Shell() {
  const [page, setPage] = useState<Page>("clientes");
  const [clientId, setClientId] = useState<number | null>(null); // open client page, inside Clientes
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("automaticas");
  const [period, setPeriod] = useState(defaultPeriod);
  const health = useData(api.health, [], 15000);
  const unread = useData(api.unread, [page], 15000);

  const nav = (p: Page) => {
    setPage(p);
    if (p === "clientes") setClientId(null);
  };
  const openClient = (id: number) => {
    setClientId(id);
    setPage("clientes");
  };
  const goTo = (t: Target) => {
    if (t.page === "cliente") openClient(t.clientId);
    else if (t.page === "historial") {
      setSettingsTab("historial");
      setPage("configuracion");
    } else nav("clientes");
  };

  return (
    <div className="shell">
      <aside className="sidebar">
        <Brand />
        <nav>
          {NAV.map((n) => (
            <button key={n.id} className={page === n.id ? "active" : ""} onClick={() => nav(n.id)}>
              {n.label}
              {n.id === "avisos" && !!unread.data?.unread && (
                <span className={`count ${unread.data.errors ? "bad" : ""}`} aria-label={`${unread.data.unread} sin leer`}>
                  {unread.data.unread}
                </span>
              )}
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          {health.error ? (
            <span className="dot bad">Servicio local desconectado</span>
          ) : health.data ? (
            <>
              <span className="dot ok">Conectado</span>
              {health.data.sat_mode === "fake" && <span className="demo">Modo demostración: datos de prueba, sin conexión al SAT</span>}
              <span className="version">Versión {health.data.version}</span>
            </>
          ) : null}
        </div>
      </aside>
      <main className="content">
        {page === "clientes" && (clientId == null
          ? <ClientsHome period={period} setPeriod={setPeriod} onOpenClient={openClient} />
          : <ClientPage key={clientId} clientId={clientId} period={period} setPeriod={setPeriod}
              onBack={() => setClientId(null)} onDeleted={() => setClientId(null)} />)}
        {page === "avisos" && <Notices onRead={unread.reload} goTo={goTo} />}
        {page === "configuracion" && <Settings key={settingsTab} initial={settingsTab} />}
      </main>
    </div>
  );
}
