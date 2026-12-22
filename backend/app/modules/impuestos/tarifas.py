"""ISR tariffs for provisional payments of personas físicas (art. 106 LISR, Anexo 8 RMF).

The SAT publishes the monthly tariff; the provisional payment of month N uses it accumulated:
limits and fixed fee times N. Values checked against the firm's own 2026 worksheets
(October = monthly × 10, November = × 11).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

D = Decimal
CENT = D("0.01")

# Monthly tariff: (upper limit, fixed fee, rate over the excess of the lower limit). None = no upper limit.
MONTHLY: dict[int, list[tuple[Decimal | None, Decimal, Decimal]]] = {
    2026: [
        (D("844.59"), D("0"), D("0.0192")),
        (D("7168.51"), D("16.22"), D("0.064")),
        (D("12598.02"), D("420.95"), D("0.1088")),
        (D("14644.64"), D("1011.68"), D("0.16")),
        (D("17533.64"), D("1339.14"), D("0.1792")),
        (D("35362.83"), D("1856.84"), D("0.2136")),
        (D("55736.68"), D("5665.16"), D("0.2352")),
        (D("106410.50"), D("10457.09"), D("0.30")),
        (D("141880.66"), D("25659.23"), D("0.32")),
        (D("425641.99"), D("37009.69"), D("0.34")),
        (None, D("133488.54"), D("0.35")),
    ],
}


@dataclass(frozen=True)
class Tramo:
    limite_inferior: Decimal
    limite_superior: Decimal | None
    cuota_fija: Decimal
    tasa: Decimal


def _r(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def tarifa_acumulada(year: int, month: int) -> list[Tramo]:
    if year not in MONTHLY:
        raise KeyError(f"No hay tarifa de ISR cargada para {year}")
    tramos, previous = [], None
    for upper, fee, rate in MONTHLY[year]:
        lower = D("0.01") if previous is None else previous + CENT
        top = _r(upper * month) if upper is not None else None
        tramos.append(Tramo(lower, top, _r(fee * month), rate))
        previous = top
    return tramos


def isr_tarifa(base: Decimal, year: int, month: int) -> tuple[Decimal, Tramo | None]:
    """ISR on an accumulated base with the month's tariff, and the bracket used. 0 for no base."""
    if base <= 0:
        return D("0"), None
    for t in tarifa_acumulada(year, month):
        if t.limite_superior is None or base <= t.limite_superior:
            return _r(t.cuota_fija + (base - t.limite_inferior) * t.tasa), t
    raise AssertionError("unreachable")
