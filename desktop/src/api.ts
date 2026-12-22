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
  // Complementos de pago only (their Total is always 0): amount paid and IVA of the paid invoices.
  monto_pagos: string | null; // applied to invoices
  monto_declarado: string | null; // the complement's own Monto; can be higher
  iva_pagos: string | null;
  // PPD invoices only: paid so far by the downloaded complementos de pago.
  pago_estado: "pagada" | "parcial" | "sin_pago" | null;
  pago_pagado: string | null;
  pago_saldo: string | null;
  // Complementos de pago only: earliest FechaPago in it.
  pago_fecha: string | null;
  // Complemento issued in another month, listed because its payment falls in this month.
  otro_periodo: boolean;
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
  estado: MonthState;
  estado_detalle: string | null;
  actualizado: string | null;
  errores: number; // failed requests, retryable even while others still run
}

/** Where a client's month stands: one state for its four SAT requests. */
export type MonthState = "sin_descargar" | "en_proceso" | "esperando_sat" | "error" | "listo" | "sin_cfdis" | "parcial";

export interface ClientMonth {
  month: number;
  estado: MonthState;
  estado_detalle: string | null;
  actualizado: string | null;
  errores: number;
  emitidos: number;
  recibidos: number;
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
export async function waitForBackend(timeoutMs = 120000): Promise<Health> {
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

export interface ScheduleDay { day: number; current: boolean }
export interface Schedule {
  enabled: boolean;
  hour: number;
  days: ScheduleDay[];
  weekly: { enabled: boolean; weekday: number };
}
export interface ScheduleRead extends Schedule {
  next_run_at: string | null; // local time, no zone
  recent: { id: number; slot: string | null; periods: string; created_at: string; finished_at: string | null }[];
}

export type NoticeLevel = "info" | "ok" | "warn" | "error";
export interface Notice {
  id: number;
  created_at: string;
  level: NoticeLevel;
  title: string;
  body: string;
  client_id: number | null;
  batch_id: number | null;
  read_at: string | null;
}
export interface Unread { unread: number; errors: number }

// ---------------------------------------------------------------- endpoints

export const api = {
  health: () => json<Health>("/health"),
  openLogs: () => json("/support/open-logs", { method: "POST" }),
  openData: () => json("/support/open-data", { method: "POST" }),

  clients: () => json<Client[]>("/clients"),
  client: (id: number) => json<Client>(`/clients/${id}`),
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
  clientUsage: (id: number) => json<Record<string, number>>(`/clients/${id}/usage`),
  deleteClient: async (id: number) => { await request(`/clients/${id}`, { method: "DELETE" }); },
  testEfirma: (id: number) => json<{ ok: boolean; message: string }>(`/clients/${id}/efirma/test`, { method: "POST" }),

  startSync: (year: number, month: number, clientIds?: number[]) =>
    json<{ created: number; skipped: { rfc: string; reason: string }[] }>(
      "/sync",
      post({ year, month, client_ids: clientIds ?? null }),
    ),
  clientMonths: (id: number, year: number) => json<ClientMonth[]>(`/clients/${id}/months?${qs({ year })}`),
  retryMonth: (id: number, year: number, month: number) =>
    json<{ created: number }>(`/clients/${id}/months/${year}/${month}/retry`, { method: "POST" }),
  /** Exact days (ISO dates, both inclusive) for the given clients, as one download with one notice. */
  syncDates: (desde: string, hasta: string, clientIds?: number[]) =>
    json<{ created: number; months: number; skipped: { rfc: string; nombre: string; reason: string }[] }>(
      "/sync",
      post({ desde, hasta, client_ids: clientIds ?? null }),
    ),
  /** Every month from `from` to `to` (inclusive) for the given clients, as one download with one notice. */
  syncRange: (from: { year: number; month: number }, to: { year: number; month: number }, clientIds?: number[]) =>
    json<{ created: number; months: number; skipped: { rfc: string; nombre: string; reason: string }[] }>(
      "/sync",
      post({ year: from.year, month: from.month, to_year: to.year, to_month: to.month, client_ids: clientIds ?? null }),
    ),
  jobs: (activeOnly = false, limit = 1000) =>
    json<Job[]>(`/sync/jobs?${qs({ active_only: activeOnly ? "true" : undefined, limit })}`),
  checkJobsNow: () => json<{ checked: number }>("/sync/jobs/check-now", { method: "POST" }),
  retryJob: (id: number) => json<Job>(`/sync/jobs/${id}/retry`, { method: "POST" }),
  schedule: () => json<ScheduleRead>("/schedule"),
  saveSchedule: (s: Schedule) => json<ScheduleRead>("/schedule", { ...post(s), method: "PUT" }),

  notices: () => json<Notice[]>("/notifications"),
  unread: () => json<Unread>("/notifications/unread"),
  markRead: (ids?: number[]) => json<Unread>("/notifications/read", post({ ids: ids ?? null })),

  summary: (year: number, month: number) => json<MonthSummary[]>(`/cfdis/summary?${qs({ year, month })}`),
  cfdis: (clientId: number, year: number, month: number, direction?: Direction, q?: string, sinPagosNomina = false) =>
    json<Cfdi[]>(`/cfdis?${qs({ client_id: clientId, year, month, direction, q, sin_pagos_nomina: sinPagosNomina ? "true" : undefined })}`),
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
  async exportExcel(clientId: number, year: number, month: number, sinPagosNomina = false) {
    const params = qs({ client_id: clientId, year, month, sin_pagos_nomina: sinPagosNomina ? "true" : undefined });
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

// ---------------------------------------------------------------- impuestos (pago provisional)

export interface PerfilFiscal { client_id: number; regimen_sat: string; inicio: string }

export interface LineaImpuestos {
  clave: string;
  fecha: string;
  tipo: "factura" | "nota de crédito" | "pago";
  uuid: string;
  complemento_uuid: string | null;
  rfc: string;
  nombre: string | null;
  base: string;
  iva: string;
  iva_retenido: string;
  isr_retenido: string;
  uso_cfdi: string | null;
  incluido: boolean;
  sugerido: boolean;
  motivo: string | null;
  nota: string | null;
  ajustado: boolean;
  aviso: string | null;
  revisar: string | null; // counted, but worth confirming (large amounts)
}

export interface MesImpuestos {
  month: number;
  activo: boolean;
  ingresos: string; ingresos_acumulados: string;
  deducciones: string; deducciones_acumuladas: string;
  base: string; perdida: string;
  tramo_limite_inferior: string | null; tramo_cuota_fija: string | null; tramo_tasa: string | null;
  isr_causado: string; pagos_provisionales_previos: string;
  isr_retenido: string; isr_retenido_acumulado: string;
  isr_a_cargo: string; isr_retenciones_excedentes: string;
  iva_trasladado: string; iva_retenido: string; iva_acreditable: string;
  iva_saldo_favor_previo: string; iva_a_cargo: string; iva_saldo_favor: string;
  avisos: string[];
}

export const taxApi = {
  perfil: (clientId: number) => json<PerfilFiscal | null>(`/clients/${clientId}/perfil-fiscal`),
  savePerfil: (clientId: number, p: { regimen_sat: string; inicio: string }) =>
    json<PerfilFiscal>(`/clients/${clientId}/perfil-fiscal`, { ...post(p), method: "PUT" }),
  provisional: (clientId: number, year: number, month: number) =>
    json<{ perfil: PerfilFiscal | null; meses: MesImpuestos[] }>(`/clients/${clientId}/provisional?${qs({ year, month })}`),
  detalle: (clientId: number, year: number, month: number) =>
    json<{ ingresos: LineaImpuestos[]; deducciones: LineaImpuestos[] }>(`/clients/${clientId}/provisional/${year}/${month}`),
  ajustar: (clientId: number, clave: string, incluir: boolean, nota?: string | null) =>
    json(`/clients/${clientId}/provisional/ajustes`, { ...post({ clave, incluir, nota: nota ?? null }), method: "PUT" }),
  quitarAjuste: (clientId: number, clave: string) =>
    request(`/clients/${clientId}/provisional/ajustes/${encodeURIComponent(clave)}`, { method: "DELETE" }),
};
