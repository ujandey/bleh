"""Chainage parsing and formatting.

Accepted formats (all normalised to metres):
  "12+500", "km 12+500", "Ch. 12+500", "12/500" (existing-chainage style), "12.500 km", "12500 m",
  "Existing Ch 150+250", "116+670.25".
"""
from __future__ import annotations

import re

_PLUS = re.compile(r"(?<![\d.])(\d{1,4})\s*[+]\s*(\d{1,3}(?:\.\d+)?)(?![\d])")
_SLASH = re.compile(r"(?<![\d./])(\d{1,4})\s*/\s*(\d{3}(?:\.\d+)?)(?![\d/])")
_KM_DEC = re.compile(r"(?<![\d.])(\d{1,4}\.\d{1,3})\s*km\b", re.I)
_M = re.compile(r"(?<![\d.])(\d{3,7}(?:\.\d+)?)\s*m\b", re.I)

CHAINAGE_TOKEN = re.compile(r"\b\d{1,4}\s*\+\s*\d{3}(?:\.\d+)?\b")


class ChainageError(ValueError):
    pass


def parse_chainage(text: str | float | int | None, *, allow_plain_metres: bool = False) -> float | None:
    """Return chainage in metres or None if the text holds no chainage."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if allow_plain_metres else None
    s = str(text).strip()
    if not s:
        return None
    m = _PLUS.search(s)
    if m:
        km, metres = int(m.group(1)), float(m.group(2))
        if len(m.group(2).split(".")[0]) != 3:
            # "12+50" is ambiguous (could be 12+050 or a typo); refuse rather than guess
            raise ChainageError(f"ambiguous chainage metres part in {s!r}")
        return km * 1000.0 + metres
    m = _SLASH.search(s)
    if m:
        return int(m.group(1)) * 1000.0 + float(m.group(2))
    m = _KM_DEC.search(s)
    if m:
        return round(float(m.group(1)) * 1000.0, 3)
    if allow_plain_metres:
        m = _M.search(s)
        if m:
            return float(m.group(1))
    return None


def safe_parse_chainage(text, **kw) -> float | None:
    try:
        return parse_chainage(text, **kw)
    except ChainageError:
        return None


def find_chainages(text: str) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for m in _PLUS.finditer(text or ""):
        if len(m.group(2).split(".")[0]) == 3:
            out.append((m.group(0), int(m.group(1)) * 1000.0 + float(m.group(2))))
    return out


def format_chainage(metres: float | None) -> str:
    if metres is None:
        return "—"
    km = int(metres // 1000)
    rem = metres - km * 1000
    if abs(rem - round(rem)) < 1e-6:
        return f"{km}+{int(round(rem)):03d}"
    return f"{km}+{rem:07.3f}"
