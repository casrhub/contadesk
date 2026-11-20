import { useState } from "react";
import { api } from "./api";
import { defaultPeriod, useData } from "./components/ui";
import Dashboard from "./pages/Dashboard";
import Clients from "./pages/Clients";
import Jobs from "./pages/Jobs";
import Cfdis from "./pages/Cfdis";
import Support from "./pages/Support";
import BackendGate from "./components/BackendGate";
import Brand from "./components/Brand";

type Page = "resumen" | "clientes" | "descargas" | "cfdis" | "soporte";

const NAV: { id: Page; label: string }[] = [
  { id: "resumen", label: "Resumen del mes" },
  { id: "clientes", label: "Clientes" },
  { id: "descargas", label: "Descargas SAT" },
  { id: "cfdis", label: "CFDIs" },
  { id: "soporte", label: "Soporte" },
];

export default function App() {
  return (
    <BackendGate>
      <Shell />
    </BackendGate>
  );
}

function Shell() {
  const [page, setPage] = useState<Page>("resumen");
  const [period, setPeriod] = useState(defaultPeriod);
  const [cfdiClient, setCfdiClient] = useState<number | null>(null);
  const health = useData(api.health, [], 15000);

  const openCfdis = (clientId: number) => {
    setCfdiClient(clientId);
    setPage("cfdis");
  };

  return (
    <div className="shell">
      <aside className="sidebar">
        <Brand />
        <nav>
          {NAV.map((n) => (
            <button key={n.id} className={page === n.id ? "active" : ""} onClick={() => setPage(n.id)}>
              {n.label}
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
        {page === "resumen" && <Dashboard period={period} setPeriod={setPeriod} onOpenClient={openCfdis} />}
        {page === "clientes" && <Clients onOpenClient={openCfdis} />}
        {page === "descargas" && <Jobs />}
        {page === "cfdis" && <Cfdis period={period} setPeriod={setPeriod} clientId={cfdiClient} setClientId={setCfdiClient} />}
        {page === "soporte" && <Support />}
      </main>
    </div>
  );
}
