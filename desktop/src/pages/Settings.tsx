import { useState } from "react";
import ScheduleCard from "../components/ScheduleCard";
import Jobs from "./Jobs";
import Support from "./Support";

export type SettingsTab = "automaticas" | "historial" | "soporte";

const TABS: { id: SettingsTab; label: string }[] = [
  { id: "automaticas", label: "Descargas automáticas" },
  { id: "historial", label: "Historial de descargas" },
  { id: "soporte", label: "Soporte" },
];

export default function Settings({ initial = "automaticas" }: { initial?: SettingsTab }) {
  const [tab, setTab] = useState<SettingsTab>(initial);
  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Configuración</h1>
        </div>
      </header>
      <div className="tabs page-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? "active" : ""} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>
      {tab === "automaticas" && (
        <>
          <p className="sub">Contadesk descarga solo a todos los clientes con e.firma vigente en los días que elijas. La computadora debe estar encendida con Contadesk abierto; si no, descarga al abrirlo.</p>
          <ScheduleCard />
        </>
      )}
      {tab === "historial" && <Jobs />}
      {tab === "soporte" && <Support />}
    </section>
  );
}
