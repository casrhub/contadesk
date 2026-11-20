/** Logo: a blue tile with ledger lines, the stack of invoices Contadesk keeps in order. */
export default function Brand() {
  return (
    <div className="brand">
      <svg className="brand-mark" viewBox="0 0 26 26" aria-hidden>
        <rect width="26" height="26" rx="7" fill="#2150D0" />
        <rect x="7" y="7.5" width="12" height="2" rx="1" fill="#fff" />
        <rect x="7" y="12" width="12" height="2" rx="1" fill="#fff" opacity="0.75" />
        <rect x="7" y="16.5" width="7.5" height="2" rx="1" fill="#fff" opacity="0.5" />
      </svg>
      <span className="brand-name">Contadesk</span>
    </div>
  );
}
