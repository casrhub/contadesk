import { useState } from "react";
import { taxApi, type LineaImpuestos, type MesImpuestos } from "../api";
import { ErrorBox, MONTHS, PeriodPicker, fmtDate, fmtMoney, monthName, useData } from "./ui";

type Period = { year: number; month: number };
const REGIMENES = { "612": "Actividades empresariales y profesionales (612)" } as const;

/** Provisional ISR and IVA of a persona física (régimen 612), month by month, as a draft to review. */
export default function TaxWorksheet({ clientId, period }: { clientId: number; period: Period }) {
  const { year, month } = period;
  const [editing, setEditing] = useState(false);
  const [reload, setReload] = useState(0);
  const data = useData(() => taxApi.provisional(clientId, year, month), [clientId, year, month, reload]);
  const perfil = data.data?.perfil;

  if (data.error) return <ErrorBox error={data.error} />;
  if (!data.data) return null;
  if (!perfil || editing) {
    return <ProfileForm clientId={clientId} current={perfil ?? null} onCancel={perfil ? () => setEditing(false) : undefined}
      onSaved={() => { setEditing(false); setReload((k) => k + 1); }} />;
  }

  const meses = data.data.meses.filter((m) => m.activo);
  const sel = meses.find((m) => m.month === month);
  const [iy, im] = perfil.inicio.split("-").map(Number);

  return (
    <div className="tax">
      <p className="sub tax-profile">
        {REGIMENES[perfil.regimen_sat as keyof typeof REGIMENES] ?? perfil.regimen_sat}, desde {monthName(im)} {iy}.{" "}
        <button className="link" onClick={() => setEditing(true)}>Cambiar</button>
        <span className="muted"> Borrador calculado con los CFDI descargados: revísalo antes de declarar.</span>
      </p>

      {!sel ? (
        <div className="empty"><p>{MONTHS[month - 1]} {year} es anterior al inicio de actividades ({monthName(im)} {iy}).</p></div>
      ) : (
        <>
          {sel.avisos.map((a) => <div key={a} className="notice warn-notice">{a}</div>)}
          <Worksheet meses={meses} selected={month} />
          <Detail clientId={clientId} year={year} month={month} onChanged={() => setReload((k) => k + 1)} reloadKey={reload} />
        </>
      )}
    </div>
  );
}

function ProfileForm({ clientId, current, onSaved, onCancel }: {
  clientId: number; current: { regimen_sat: string; inicio: string } | null; onSaved: () => void; onCancel?: () => void;
}) {
  const now = new Date();
  const [regimen, setRegimen] = useState(current?.regimen_sat ?? "612");
  const [inicio, setInicio] = useState<Period>(() => {
    if (!current) return { year: now.getFullYear(), month: 1 };
    const [y, m] = current.inicio.split("-").map(Number);
    return { year: y, month: m };
  });
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setError(null);
    try {
      await taxApi.savePerfil(clientId, { regimen_sat: regimen, inicio: `${inicio.year}-${String(inicio.month).padStart(2, "0")}` });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="card tax-setup">
      <h3>Cálculo del pago provisional</h3>
      <p className="sub">Contadesk calcula el ISR y el IVA del mes con lo cobrado y lo pagado según los CFDI: facturas PUE y pagos de facturas PPD (complementos). Te sugiere qué gastos no son deducibles y tú decides.</p>
      <label>Régimen
        <select value={regimen} onChange={(e) => setRegimen(e.target.value)}>
          {Object.entries(REGIMENES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </label>
      <label>Primer mes con actividad en el año<PeriodPicker year={inicio.year} month={inicio.month} onChange={setInicio} /></label>
      <p className="small muted">Por ahora solo personas físicas con actividad empresarial (612). RESICO y personas morales vendrán después.</p>
      <ErrorBox error={error} />
      <div className="modal-actions">
        {onCancel && <button onClick={onCancel}>Cancelar</button>}
        <button className="primary" onClick={save}>Guardar y calcular</button>
      </div>
    </div>
  );
}

type Row = { label: string; key?: keyof MesImpuestos; sign?: string; strong?: boolean; render?: (m: MesImpuestos) => React.ReactNode };

const ISR_ROWS: Row[] = [
  { label: "Ingresos cobrados en el mes", key: "ingresos" },
  { label: "Ingresos acumulados", key: "ingresos_acumulados" },
  { label: "Deducciones pagadas en el mes", key: "deducciones" },
  { label: "Deducciones acumuladas", key: "deducciones_acumuladas", sign: "−" },
  { label: "Base del pago provisional", key: "base", sign: "=", strong: true },
  { label: "Tarifa aplicada", render: (m) => m.tramo_limite_inferior
      ? <span className="small muted">desde {fmtMoney(m.tramo_limite_inferior)}: {fmtMoney(m.tramo_cuota_fija)} + {(Number(m.tramo_tasa) * 100).toFixed(2)}%</span>
      : <span className="muted">—</span> },
  { label: "ISR causado", key: "isr_causado" },
  { label: "Pagos provisionales anteriores", key: "pagos_provisionales_previos", sign: "−" },
  { label: "ISR retenido por clientes, acumulado", key: "isr_retenido_acumulado", sign: "−" },
  { label: "ISR a pagar", key: "isr_a_cargo", sign: "=", strong: true },
  { label: "Retenciones por encima del ISR", key: "isr_retenciones_excedentes" },
];

const IVA_ROWS: Row[] = [
  { label: "IVA cobrado", key: "iva_trasladado" },
  { label: "IVA retenido por clientes", key: "iva_retenido", sign: "−" },
  { label: "IVA acreditable (gastos pagados)", key: "iva_acreditable", sign: "−" },
  { label: "Saldo a favor de meses anteriores", key: "iva_saldo_favor_previo", sign: "−" },
  { label: "IVA a pagar", key: "iva_a_cargo", sign: "=", strong: true },
  { label: "Saldo a favor para el siguiente mes", key: "iva_saldo_favor" },
];

function Worksheet({ meses, selected }: { meses: MesImpuestos[]; selected: number }) {
  const section = (title: string, rows: Row[]) => (
    <>
      <tr className="section-row"><th colSpan={meses.length + 2}>{title}</th></tr>
      {rows.map((r) => (
        <tr key={r.label} className={r.strong ? "strong" : undefined}>
          <td className="sign">{r.sign}</td>
          <td>{r.label}</td>
          {meses.map((m) => (
            <td key={m.month} className={`num ${m.month === selected ? "sel" : ""}`}>
              {r.render ? r.render(m) : fmtMoney(String(m[r.key!]))}
            </td>
          ))}
        </tr>
      ))}
    </>
  );
  return (
    <div className="table-scroll">
      <table className="worksheet">
        <thead>
          <tr><th /><th>Concepto</th>{meses.map((m) => <th key={m.month} className={`num ${m.month === selected ? "sel" : ""}`}>{MONTHS[m.month - 1]}</th>)}</tr>
        </thead>
        <tbody>
          {section("ISR (art. 106 LISR)", ISR_ROWS)}
          {section("IVA del mes", IVA_ROWS)}
        </tbody>
      </table>
    </div>
  );
}

function Detail({ clientId, year, month, onChanged, reloadKey }: {
  clientId: number; year: number; month: number; onChanged: () => void; reloadKey: number;
}) {
  const d = useData(() => taxApi.detalle(clientId, year, month), [clientId, year, month, reloadKey]);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  if (!d.data) return <ErrorBox error={d.error} />;
  const { ingresos, deducciones } = d.data;
  const excluded = deducciones.filter((x) => !x.incluido).length;
  const toReview = deducciones.filter((x) => x.revisar).length;

  return (
    <>
      <ErrorBox error={error} />
      <h3 className="tax-h">Ingresos cobrados en {monthName(month)}</h3>
      {ingresos.length === 0 ? <p className="muted">Sin cobros en el mes según los CFDI descargados.</p> : (
        <LineTable lines={ingresos} counterpart="Cliente" />
      )}
      <h3 className="tax-h">Gastos pagados en {monthName(month)}</h3>
      <p className="sub small">
        {toReview ? <strong className="warn-text">{toReview} gasto(s) por revisar. </strong> : null}
        {excluded ? `${excluded} gasto(s) fuera del cálculo. ` : ""}
        Contadesk sugiere qué no es deducible y por qué; marca o desmarca para decidir. Tu decisión se guarda y se usa cada vez que se recalcula.
      </p>
      {deducciones.length === 0 ? <p className="muted">Sin gastos pagados en el mes según los CFDI descargados.</p> : (
        <LineTable lines={deducciones} counterpart="Proveedor"
          onToggle={(x, v) => run(() => taxApi.ajustar(clientId, x.clave, v, x.nota))}
          onNote={(x, nota) => run(() => taxApi.ajustar(clientId, x.clave, x.incluido, nota))}
          onReset={(x) => run(() => taxApi.quitarAjuste(clientId, x.clave))} />
      )}
    </>
  );
}

function LineTable({ lines, counterpart, onToggle, onNote, onReset }: {
  lines: LineaImpuestos[]; counterpart: string;
  onToggle?: (x: LineaImpuestos, v: boolean) => void;
  onNote?: (x: LineaImpuestos, nota: string) => void;
  onReset?: (x: LineaImpuestos) => void;
}) {
  const editable = !!onToggle;
  return (
    <table className="tax-lines">
      <thead>
        <tr>
          {editable && <th>Deducible</th>}
          <th>Fecha</th><th>Tipo</th><th>{counterpart}</th>
          <th className="num">Importe sin IVA</th><th className="num">IVA</th>
          {!editable && <th className="num">ISR retenido</th>}
          {editable && <th>Motivo o nota</th>}
        </tr>
      </thead>
      <tbody>
        {lines.map((x) => (
          <tr key={x.clave} className={x.incluido ? undefined : "excluded"} title={x.complemento_uuid ? `Complemento ${x.complemento_uuid}, paga la factura ${x.uuid}` : x.uuid}>
            {editable && (
              <td><input type="checkbox" checked={x.incluido} onChange={(e) => onToggle!(x, e.target.checked)}
                aria-label={`Deducir el gasto de ${x.nombre ?? x.rfc}`} /></td>
            )}
            <td className="nowrap">{fmtDate(x.fecha)}</td>
            <td className="nowrap">{x.tipo === "pago" ? "Pago de factura PPD" : x.tipo === "nota de crédito" ? "Nota de crédito" : "Factura PUE"}</td>
            <td>{x.nombre} <span className="mono muted small">{x.rfc}</span>
              {x.aviso && <div className="small warn-text">{x.aviso}</div>}</td>
            <td className="num">{fmtMoney(x.base)}</td>
            <td className="num">{fmtMoney(x.iva)}</td>
            {!editable && <td className="num">{Number(x.isr_retenido) ? fmtMoney(x.isr_retenido) : ""}</td>}
            {editable && (
              <td className="tax-note">
                {x.revisar && <div className="small warn-text"><span className="badge warn">Revisar</span> {x.revisar}</div>}
                {x.motivo && <div className={`small ${x.incluido ? "muted" : ""}`}>{x.incluido && !x.sugerido ? "Sugerencia: " : ""}{x.motivo}</div>}
                <input defaultValue={x.nota ?? ""} placeholder="Nota (opcional)" onBlur={(e) => e.target.value !== (x.nota ?? "") && onNote!(x, e.target.value)} />
                {x.ajustado && <button className="link small" onClick={() => onReset!(x)}>Volver a la sugerencia</button>}
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
