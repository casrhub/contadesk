import { invoke, isTauri } from "@tauri-apps/api/core";

// ---------------------------------------------------------------- types (mirror backend schemas)

export type EfirmaStatus = "sin_efirma" | "vigente" | "por_vencer" | "vencida";
export type Regimen = "moral" | "fisica" | "resico";
export type Direction = "emitidos" | "recibidos";
export type JobStatus = "pendiente" | "solicitado" | "descargando" | "completado" | "sin_resultados" | "error";

export interface Client {
  id: number;
  rfc: string;
  nombre: string;
  regimen: Regimen | null;
  notas: string | null;
  activo: boolean;
  efirma_status: EfirmaStatus;
  efirma_serial: string | null;
  efirma_valid_to: string | null;
}

export interface Job {
  id: number;
  client_id: number;
  client_rfc: string;
  client_nombre: string;
  direction: Direction;
  kind: "cfdi" | "metadata";
  periodo: string;
  status: JobStatus;
  message: string | null;
  sat_count: number;
  processed: number;
  new: number;
  packages_done: number;
  packages_total: number;
  next_run_at: string;
  created_at: string;
  finished_at: string | null;
}

export interface Cfdi {
  id: number;
  uuid: string;
  direction: Direction;
  tipo_comprobante: string | null;
  serie: string | null;
  folio: string | null;
  fecha: string;
  emisor_rfc: string;
  emisor_nombre: string | null;
  receptor_rfc: string;
  receptor_nombre: string | null;
  metodo_pago: string | null;
  uso_cfdi: string | null;
  moneda: string | null;
  subtotal: string | null;
  iva_trasladado: string | null;
  iva_retenido: string | null;
  isr_retenido: string | null;
  total: string | null;
  estatus: "vigente" | "cancelado" | "desconocido";
  status_checked_at: string | null;
  status_check_due: boolean;
  has_xml: boolean;
}

export interface CancellationAlert {
  id: number;
  cfdi_id: number;
  client_id: number;
  client_rfc: string;
  client_nombre: string;
  uuid: string;
  direction: Direction;
  fecha: string;
  contraparte_rfc: string;
  contraparte_nombre: string | null;
  total: string | null;
  source: "verificacion" | "descarga";
  detected_at: string;
}

export interface MonthSummary {
  client_id: number;
  rfc: string;
  nombre: string;
  efirma_status: EfirmaStatus;
  emitidos: number;
  recibidos: number;
  cancelados: number;
  sin_xml: number;
  last_sync_status: JobStatus | null;
  last_sync_at: string | null;
}

export interface Health {
  ok: boolean;
  version: string;
  sat_mode: "real" | "fake";
  port: number;
  data_dir: string;
  log_file: string;
}

// ---------------------------------------------------------------- transport

export interface BackendConfig {
  url: string;
  port: number;
  token: string | null;
  /** Known only when the desktop app started the backend itself (release builds). */
  log_dir: string | null;
  managed: boolean;
}

let configPromise: Promise<BackendConfig> | null = null;

export function backendConfig(): Promise<BackendConfig> {
  // In the desktop app, Rust knows the sidecar's port and token. In a plain browser (dev), use the default.
  configPromise ??= isTauri()
    ? invoke<BackendConfig>("backend_config")
    : Promise.resolve({
        url: import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8765",
        port: 8765,
        token: null,
        log_dir: null,
        managed: false,
      });
  return configPromise;
}

/** Opens the log folder via the desktop shell; works even when the backend is down. */
export const openLogDirNative = () => invoke("open_log_dir");

/**
 * Wait until the backend answers /health. A freshly launched backend needs a few seconds
 * (longer on the first run on Windows, while the bundled Python unpacks).
 */
export async function waitForBackend(timeoutMs = 45000): Promise<Health> {
  const deadline = Date.now() + timeoutMs;
  let lastError: unknown;
  while (Date.now() < deadline) {
    try {
      return await api.health();
    } catch (e) {
      lastError = e;
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  throw lastError instanceof Error ? lastError : new Error("El servicio local no respondió");
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const { url, token } = await backendConfig();
  const headers = new Headers(init.headers);
  if (token) headers.set("X-Api-Token", token);
  let res: Response;
  try {
    res = await fetch(url + path, { ...init, headers });
  } catch {
    throw new ApiError(0, "No hay conexión con el servicio local de Contadesk.");
  }
  if (!res.ok) {
    let message = res.statusText;
    try {
      const body = await res.json();
      message = typeof body.detail === "string" ? body.detail : body.detail?.map((d: { msg: string }) => d.msg).join("; ") ?? message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  return res;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json();
}

const post = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

const qs = (params: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  return p.toString();
};

// ---------------------------------------------------------------- endpoints

export const api = {
  health: () => json<Health>("/health"),
  openLogs: () => json("/support/open-logs", { method: "POST" }),
  openData: () => json("/support/open-data", { method: "POST" }),

  clients: () => json<Client[]>("/clients"),
  createClient: (data: { rfc: string; nombre: string; regimen: Regimen | null }) => json<Client>("/clients", post(data)),
  updateClient: (id: number, data: Partial<Pick<Client, "nombre" | "regimen" | "notas" | "activo">>) =>
    json<Client>(`/clients/${id}`, { ...post(data), method: "PATCH" }),
  uploadEfirma: (id: number, cer: File, key: File, password: string) => {
    const form = new FormData();
    form.append("cer", cer);
    form.append("key", key);
    form.append("password", password);
    return json<Client>(`/clients/${id}/efirma`, { method: "PUT", body: form });
  },
  testEfirma: (id: number) => json<{ ok: boolean; message: string }>(`/clients/${id}/efirma/test`, { method: "POST" }),

  startSync: (year: number, month: number, clientIds?: number[]) =>
    json<{ created: number; skipped: { rfc: string; reason: string }[] }>(
      "/sync",
      post({ year, month, client_ids: clientIds ?? null }),
    ),
  jobs: (activeOnly = false) => json<Job[]>(`/sync/jobs?${qs({ active_only: activeOnly ? "true" : undefined })}`),
  checkJobsNow: () => json<{ checked: number }>("/sync/jobs/check-now", { method: "POST" }),
  retryJob: (id: number) => json<Job>(`/sync/jobs/${id}/retry`, { method: "POST" }),

  summary: (year: number, month: number) => json<MonthSummary[]>(`/cfdis/summary?${qs({ year, month })}`),
  cfdis: (clientId: number, year: number, month: number, direction?: Direction, q?: string) =>
    json<Cfdi[]>(`/cfdis?${qs({ client_id: clientId, year, month, direction, q })}`),
  verifyStatus: (clientId: number, year: number, month: number) =>
    json<{ queued: number }>(`/cfdis/verify?${qs({ client_id: clientId, year, month })}`, { method: "POST" }),
  cancellationAlerts: () => json<CancellationAlert[]>("/alerts/cancellations"),
  acknowledgeAlerts: (ids?: number[]) => json("/alerts/cancellations/ack", post({ ids: ids ?? null })),
  demoCancel: () => json<{ uuid: string; client: string; fecha: string; total: string }>("/demo/cancel", { method: "POST" }),
  importFiles: (clientId: number, files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return json<{ imported: number; new: number; errors: string[] }>(`/clients/${clientId}/cfdis/import`, {
      method: "POST",
      body: form,
    });
  },

  // The desktop webview ignores browser-style downloads, so in the app the backend
  // (running on this same computer) saves the file and opens it in Excel / Finder / Explorer.

  /** Desktop: saves the workbook in the client's folder and opens it in Excel. Browser: downloads it. */
  async exportExcel(clientId: number, year: number, month: number) {
    const params = qs({ client_id: clientId, year, month });
    if (isTauri()) {
      await json(`/cfdis/export/open?${params}`, { method: "POST" });
      return;
    }
    const res = await request(`/cfdis/export?${params}`);
    const name = res.headers.get("Content-Disposition")?.match(/filename="(.+)"/)?.[1] ?? "cfdi.xlsx";
    saveBlob(await res.blob(), name);
  },

  /** Desktop: shows the XML selected in its folder. Browser: downloads it. */
  async downloadXml(cfdi: Cfdi) {
    if (isTauri()) {
      await json(`/cfdis/${cfdi.id}/xml/reveal`, { method: "POST" });
      return;
    }
    const res = await request(`/cfdis/${cfdi.id}/xml`);
    saveBlob(await res.blob(), `${cfdi.uuid}.xml`);
  },

  /** Opens the client's RFC/año/mes folder tree in Finder / Explorer. */
  openFolder: (clientId: number) => json(`/clients/${clientId}/folder/open`, { method: "POST" }),
};

function saveBlob(blob: Blob, filename: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
