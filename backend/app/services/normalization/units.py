"""Unit normalisation. Every claim keeps its raw unit; comparisons happen in canonical units only."""
from __future__ import annotations

# canonical unit per dimension
CANONICAL = {
    "length": "m",
    "area": "m2",
    "volume": "m3",
    "currency": "INR",
    "count": "nos",
    "thickness": "mm",
    "traffic_msa": "msa",
    "traffic_pcu": "pcu/day",
    "speed": "km/h",
    "percent": "%",
    "angle": "deg",
    "mass": "t",
}

_ALIASES: dict[str, tuple[str, float]] = {
    # unit -> (canonical, factor to canonical)
    "m": ("m", 1.0), "metre": ("m", 1.0), "meter": ("m", 1.0), "rmt": ("m", 1.0), "mt.": ("m", 1.0),
    "km": ("m", 1000.0), "kms": ("m", 1000.0), "mm": ("mm", 1.0), "cm": ("mm", 10.0),
    "sqm": ("m2", 1.0), "sqmt": ("m2", 1.0), "sq.m": ("m2", 1.0), "sq.m.": ("m2", 1.0), "m2": ("m2", 1.0),
    "hectare": ("m2", 10000.0), "ha": ("m2", 10000.0),
    "cum": ("m3", 1.0), "cu.m": ("m3", 1.0), "cu.m.": ("m3", 1.0), "m3": ("m3", 1.0),
    "inr": ("INR", 1.0), "rs": ("INR", 1.0), "rs.": ("INR", 1.0), "rupees": ("INR", 1.0),
    "lakh": ("INR", 1e5), "lakhs": ("INR", 1e5), "lacs": ("INR", 1e5),
    "cr": ("INR", 1e7), "cr.": ("INR", 1e7), "crore": ("INR", 1e7), "crores": ("INR", 1e7),
    "nos": ("nos", 1.0), "nos.": ("nos", 1.0), "no": ("nos", 1.0), "no.": ("nos", 1.0), "each": ("nos", 1.0),
    "msa": ("msa", 1.0), "pcu/day": ("pcu/day", 1.0), "pcu": ("pcu/day", 1.0),
    "kmph": ("km/h", 1.0), "km/h": ("km/h", 1.0), "%": ("%", 1.0),
    "mt": ("t", 1.0), "tonne": ("t", 1.0), "t": ("t", 1.0),
}


class UnitError(ValueError):
    pass


def normalize_unit(unit: str | None) -> tuple[str, float]:
    if unit is None:
        raise UnitError("missing unit")
    key = unit.strip().lower().replace(" ", "")
    if key in _ALIASES:
        return _ALIASES[key]
    raise UnitError(f"unknown unit {unit!r}")


def to_canonical(value: float, unit: str) -> tuple[float, str]:
    canon, factor = normalize_unit(unit)
    return value * factor, canon


def same_dimension(unit_a: str | None, unit_b: str | None) -> bool:
    try:
        return normalize_unit(unit_a)[0] == normalize_unit(unit_b)[0]
    except UnitError:
        return False


def unit_family(unit: str | None) -> str | None:
    try:
        return normalize_unit(unit)[0]
    except UnitError:
        return None
