import { useEffect, useMemo, useState } from "react";
import { api, type Cfdi, type Direction } from "../api";
import { ErrorBox, MONTHS, fmtDate, fmtDateTime, fmtMoney, useData } from "./ui";

const TIPO: Record<string, string> = { I: "Ingreso", E: "Egreso", P: "Pago", N: "Nómina", T: "Traslado" };

interface Props {
  clientId: number;
  year: number;
  month: number;
  sinPagosNomina: boolean;
  setSinPagosNomina: (v: boolean) => void;
  reloadKey: number; // bump to reload after an import or download
}

/** One client's CFDIs of one month, issued or received, with search and status verification. */
export default function CfdiTable({ clientId, year, month, sinPagosNomina, setSinPagosNomina, reloadKey }: Props) {
  const [direction, setDirection] = useState<Direction>("emitidos");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setSearch(query), 300);
    return () => clearTimeout(t);
  }, [query]);

  const cfdis = useData(
    () => api.cfdis(clientId, year, month, direction, search, sinPagosNomina),
    [clientId, year, month, direction, search, sinPagosNomina, reloadKey],
    verifying ? 2000 : undefined,
  );
  const rows = cfdis.data ?? [];
  const pendingChecks = rows.filter((r) => r.status_check_due).length;

  useEffect(() => {
    if (verifying && cfdis.data && pendingChecks === 0) {
      setVerifying(false);
      setNotice("Verificación terminada: los estatus están actualizados con el SAT.");
    }
  }, [verifying, cfdis.data, pendingChecks]);

  const totals = useMemo(() => {
    const vig = rows.filter((r) => r.estatus !== "cancelado" && !r.otro_periodo);
    const sum = (k: "subtotal" | "iva_trasladado" | "total") => vig.reduce((a, r) => a + Number(r[k] ?? 0), 0).toFixed(2);
    return { count: vig.length, subtotal: sum("subtotal"), iva: sum("iva_trasladado"), total: sum("total") };
  }, [rows]);
  const fromOtherMonth = rows.filter((r) => r.otro_periodo).length;

  const run = async (fn: () => Promise<unknown>) => {
    setNotice(null);
    try {
      await fn();
    } catch (e) {
      setNotice((e as Error).message);
    }
  };

  const verify = () => run(async () => {
    const r = await api.verifyStatus(clientId, year, month);
    setNotice(r.queued ? `Verificando ${r.queued} CFDI con el SAT…` : "No hay CFDI por verificar este mes.");
    setVerifying(r.queued > 0);
    cfdis.reload();
  });

  return (
    <>
      <div className="toolbar">
        <div className="tabs">
          {(["emitidos", "recibidos"] as Direction[]).map((d) => (
            <button key={d} className={direction === d ? "active" : ""} onClick={() => setDirection(d)}>
              {d === "emitidos" ? "Emitidos" : "Recibidos"}
            </button>
          ))}
        </div>
        <input className="search" placeholder="Buscar UUID, RFC o nombre…" value={query} onChange={(e) => setQuery(e.target.value)} />
        <label className="check">
          <input type="checkbox" checked={sinPagosNomina} onChange={(e) => setSinPagosNomina(e.target.checked)} />
          Sin pagos ni nóminas
        </label>
        <div className="spacer" />
        <button disabled={verifying || rows.length === 0} onClick={verify}
          title="Pregunta al SAT si cada CFDI sigue vigente o ya se canceló">
          {verifying ? `Verificando… ${pendingChecks}` : "Verificar estatus"}
        </button>
      </div>

      {notice && <div className="notice">{notice}</div>}
      <ErrorBox error={cfdis.error} />

      {fromOtherMonth > 0 && (
        <p className="sub small">
          Incluye {fromOtherMonth} complemento(s) de pago emitido(s) en otro mes por pagos hechos en este mes. No suman en los totales; en el Excel aparecen debajo del total y en la hoja Pagos.
        </p>
      )}
      {cfdis.data && rows.length === 0 ? (
        <div className="empty">{sinPagosNomina
            ? `No hay CFDI ${direction} este mes, sin contar pagos y nóminas.`
            : `No hay CFDI ${direction} este mes.`}</div>
      ) : rows.length === 0 ? null : (
        <table>
          <thead>
            <tr>
              <th>Fecha</th><th>Tipo</th><th className="nowrap">Serie y folio</th>
              <th>{direction === "emitidos" ? "Receptor" : "Emisor"}</th>
              <th>Método</th><th className="num">Subtotal</th><th className="num">IVA</th><th className="num">Total</th>
              <th>Estatus</th><th>XML</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const rfc = direction === "emitidos" ? r.receptor_rfc : r.emisor_rfc;
              const name = direction === "emitidos" ? r.receptor_nombre : r.emisor_nombre;
              return (
                <tr key={r.id} className={[r.estatus === "cancelado" ? "cancelled" : "", r.otro_periodo ? "other-month" : ""].join(" ").trim() || undefined} title={r.uuid}>
                  <td className="nowrap">{fmtDate(r.fecha)}</td>
                  <td>
                    {TIPO[r.tipo_comprobante ?? ""] ?? r.tipo_comprobante}
                    {r.pago_fecha && <div className="small muted nowrap">pago del {fmtDate(r.pago_fecha)}</div>}
                    {r.otro_periodo && (
                      <div><span className="badge info" title="Se emitió en otro mes, pero el pago es de este mes: cuenta para el IVA de este mes. En el Excel está en la hoja Pagos.">
                        emitido en {MONTHS[new Date(r.fecha).getMonth()].toLowerCase()}
                      </span></div>
                    )}
                  </td>
                  <td className="mono nowrap">{[r.serie, r.folio].filter(Boolean).join("-")}</td>
                  <td>{name} <span className="mono muted">{rfc}</span></td>
                  <td className="nowrap">{r.metodo_pago} <PagoBadge r={r} /></td>
                  {r.tipo_comprobante === "P" && r.monto_pagos != null ? (
                    <>
                      {/* A complemento's Total is 0 by SAT rule: show what it pays instead. */}
                      <td className="num muted">—</td>
                      <td className="num pago-amount" title="IVA de las facturas que paga este complemento">{fmtMoney(r.iva_pagos)}</td>
                      <td className="num pago-amount" title="Monto aplicado a facturas según el complemento. No suma en el total del mes: la factura ya se contó.">
                        {fmtMoney(r.monto_pagos)}<div className="small muted">pagado</div>
                        {declaredDiffers(r) && (
                          <div className="small warn-text" title={`El complemento declara ${fmtMoney(r.monto_declarado)} en Monto, pero solo aplica ${fmtMoney(r.monto_pagos)} a facturas. Suele ser un error de quien lo emitió; el IVA corresponde a lo aplicado.`}>
                            ⚠ declara {fmtMoney(r.monto_declarado)}
                          </div>
                        )}
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="num">{fmtMoney(r.subtotal)}</td>
                      <td className="num">{fmtMoney(r.iva_trasladado)}</td>
                      <td className="num">{fmtMoney(r.total)}</td>
                    </>
                  )}
                  <td title={r.status_checked_at ? `Verificado con el SAT el ${fmtDateTime(r.status_checked_at)}` : "Sin verificar"}>
                    <span className={`badge ${r.status_check_due ? "info" : r.estatus === "vigente" ? "ok" : r.estatus === "cancelado" ? "bad" : "muted"}`}>
                      {r.status_check_due ? "verificando" : r.estatus}
                    </span>
                  </td>
                  <td>{r.has_xml ? <button className="link" onClick={() => run(() => api.downloadXml(r))}>XML</button> : <span className="muted">—</span>}</td>
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={5}>{totals.count} vigentes{rows.some((r) => r.tipo_comprobante === "P") && <span className="muted small"> (los montos pagados de complementos no suman)</span>}</td>
              <td className="num">{fmtMoney(totals.subtotal)}</td>
              <td className="num">{fmtMoney(totals.iva)}</td>
              <td className="num">{fmtMoney(totals.total)}</td>
              <td colSpan={2} />
            </tr>
          </tfoot>
        </table>
      )}
    </>
  );
}

/** The complement's declared Monto differs from what it applies to invoices. */
const declaredDiffers = (r: Cfdi) =>
  r.monto_declarado != null && r.monto_pagos != null && Math.abs(Number(r.monto_declarado) - Number(r.monto_pagos)) > 0.01;

const PAGO_BADGE = {
  pagada: { cls: "ok", label: "pagada" },
  parcial: { cls: "warn", label: "pago parcial" },
  sin_pago: { cls: "muted", label: "sin pago" },
} as const;

/** Payment status of a PPD invoice, from the complementos de pago downloaded so far. */
function PagoBadge({ r }: { r: Cfdi }) {
  if (!r.pago_estado) return null;
  const b = PAGO_BADGE[r.pago_estado];
  const title = r.pago_estado === "sin_pago"
    ? "No hay complemento de pago descargado para esta factura. Puede llegar en meses siguientes."
    : `Pagado ${fmtMoney(r.pago_pagado)}, saldo ${fmtMoney(r.pago_saldo)}`;
  return <span className={`badge ${b.cls}`} title={title}>{b.label}</span>;
}
