import { ReactNode, useCallback, useEffect, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { backendConfig, openLogDirNative, waitForBackend, type BackendConfig } from "../api";

type State = { phase: "starting" } | { phase: "ready" } | { phase: "failed"; error: string; config: BackendConfig | null };

/** Holds the UI until the local backend answers, and explains what to do if it never does. */
export default function BackendGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ phase: "starting" });

  const start = useCallback(async () => {
    setState({ phase: "starting" });
    try {
      await waitForBackend();
      setState({ phase: "ready" });
    } catch (e) {
      const config = await backendConfig().catch(() => null);
      setState({ phase: "failed", error: (e as Error).message, config });
    }
  }, []);

  useEffect(() => {
    start();
  }, [start]);

  if (state.phase === "ready") return <>{children}</>;

  return (
    <div className="gate">
      <div className="gate-card">
        <div className="brand-dark">Contadesk</div>
        {state.phase === "starting" ? (
          <>
            <div className="spinner" aria-hidden />
            <p>Iniciando el servicio local…</p>
          </>
        ) : (
          <>
            <h2>No se pudo iniciar el servicio local</h2>
            <p className="sub">{state.error}</p>
            {state.config?.managed ? (
              <p className="sub">
                Cierre y vuelva a abrir Contadesk. Si el problema continúa, envíe a soporte los archivos de la carpeta de registros:
                <br />
                <code>{state.config.log_dir}</code>
              </p>
            ) : (
              <p className="sub">
                Modo desarrollo: inicie el backend con <code>cd backend && uv run python -m app</code> (puerto {state.config?.port ?? 8765}).
              </p>
            )}
            <div className="modal-actions">
              {isTauri() && state.config?.managed && (
                <button onClick={() => openLogDirNative().catch((e) => alert(String(e)))}>Abrir carpeta de registros</button>
              )}
              <button className="primary" onClick={start}>Reintentar</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
