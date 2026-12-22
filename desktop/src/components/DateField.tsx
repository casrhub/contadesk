import { useEffect, useId, useRef, useState } from "react";

/** ISO "2026-11-20" ↔ what the accountant types, "20/11/2026". */
export const toIso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const toTyped = (iso: string) => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : "");

/** Accepts 20/11/2026, 20-11-2026, 20.11.26, 2/3/2026 or 20112026. Returns ISO, or null if it isn't a real date. */
export function parseTyped(text: string): string | null {
  const t = text.trim();
  let m = t.match(/^(\d{1,2})[/.\-\s](\d{1,2})[/.\-\s](\d{2}|\d{4})$/);
  if (!m) m = t.match(/^(\d{2})(\d{2})(\d{4})$/);
  if (!m) return null;
  const day = Number(m[1]);
  const month = Number(m[2]);
  const year = m[3].length === 2 ? 2000 + Number(m[3]) : Number(m[3]);
  const d = new Date(year, month - 1, day);
  if (d.getFullYear() !== year || d.getMonth() !== month - 1 || d.getDate() !== day) return null;
  return toIso(d);
}

/** A date you can type (dd/mm/aaaa) or pick from the calendar. */
export default function DateField({ label, value, onChange, min, max }: {
  label: string; value: string; onChange: (iso: string) => void; min?: string; max?: string;
}) {
  const id = useId();
  const [text, setText] = useState(toTyped(value));
  const [invalid, setInvalid] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  // Follow changes made from outside (calendar, presets).
  useEffect(() => {
    if (value && parseTyped(text) !== value) setText(toTyped(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  const onType = (t: string) => {
    setText(t);
    const iso = parseTyped(t);
    setInvalid(t.trim() !== "" && iso === null);
    onChange(iso ?? ""); // "" while incomplete or wrong, so nothing downloads with a stale date
  };

  const openCalendar = () => {
    const el = picker.current;
    if (!el) return;
    try {
      el.showPicker();
    } catch {
      el.focus();
      el.click();
    }
  };

  return (
    <div className="date-field">
      <label htmlFor={id}>{label}</label>
      <div className={`date-input ${invalid ? "invalid" : ""}`}>
        <input id={id} inputMode="numeric" placeholder="dd/mm/aaaa" value={text} autoComplete="off"
          aria-invalid={invalid} aria-describedby={invalid ? `${id}-err` : undefined}
          onChange={(e) => onType(e.target.value)} onBlur={() => !invalid && setText(toTyped(value))} />
        <button type="button" onClick={openCalendar} aria-label={`Elegir ${label.toLowerCase()} en el calendario`} title="Calendario">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5">
            <rect x="2" y="3" width="12" height="11" rx="1.5" /><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3" />
          </svg>
        </button>
        <input ref={picker} type="date" className="date-native" tabIndex={-1} aria-hidden="true"
          value={value} min={min} max={max} onChange={(e) => e.target.value && onChange(e.target.value)} />
      </div>
      {invalid && <span id={`${id}-err`} className="error-text small">Esa fecha no existe o no está como dd/mm/aaaa (por ejemplo, 20/11/2026).</span>}
    </div>
  );
}
