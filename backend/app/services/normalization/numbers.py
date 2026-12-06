"""Number parsing that preserves the printed precision.

Indian digit grouping ("12,52,68,32,365") and western grouping are both supported. The *precision*
(rounding step implied by the printed form) is returned so tolerances can be rounding-aware:
"2.78" -> precision 0.01; "2,78,53,706" -> precision 1.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

_NUM = re.compile(r"[-−]?\s*(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?")


@dataclass(frozen=True)
class ParsedNumber:
    value: float
    precision: float
    raw: str


def parse_number(text: str | float | int | None) -> ParsedNumber | None:
    if text is None:
        return None
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        if isinstance(text, float) and (math.isnan(text) or math.isinf(text)):
            return None
        return ParsedNumber(float(text), _precision_of_float(float(text)), str(text))
    s = str(text).strip().replace("−", "-")
    if not s or s in {"-", "—", "–", "Nil", "nil", "NA", "N/A"}:
        return None
    m = _NUM.search(s)
    if not m:
        return None
    raw = m.group(0).replace(" ", "")
    clean = raw.replace(",", "")
    try:
        value = float(clean)
    except ValueError:
        return None
    if "." in clean:
        decimals = len(clean.split(".")[1])
        precision = 10 ** (-decimals)
    else:
        precision = 1.0
    return ParsedNumber(value, precision, raw)


def _precision_of_float(v: float) -> float:
    # Spreadsheet values carry full binary precision; treat as exact to 1e-6 relative.
    return max(abs(v) * 1e-9, 1e-9)


def parse_int(text) -> int | None:
    p = parse_number(text)
    if p is None or abs(p.value - round(p.value)) > 1e-9:
        return None
    return int(round(p.value))


def fmt_inr(value: float | None) -> str:
    """Format rupees with Indian grouping, e.g. 125258103726 -> 12,52,58,10,373."""
    if value is None:
        return "—"
    neg = value < 0
    v = int(round(abs(value)))
    s = str(v)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return ("-" if neg else "") + "Rs " + s


def fmt_crore(value_inr: float | None, digits: int = 2) -> str:
    if value_inr is None:
        return "—"
    return f"Rs {value_inr / 1e7:,.{digits}f} Cr"
