"""5.14 Plain-English custom rules -> restricted JSON rule (never eval).

Offline grammar (case-insensitive):
  "<attribute> must be at least|at most|no more than|no less than|between X [and Y] <unit>"
  "<attribute> >= | <= X <unit>"
Only attributes in ATTRIBUTES and units in UNITS are accepted; the result is validated by the SpecRule model and
shown back to the user for confirmation before it runs.
"""
from __future__ import annotations

import re

from pydantic import ValidationError

from app.engine.models import SpecRule

ATTRIBUTES = {
    "carriageway width": ("carriageway_width", "m"), "carriageway": ("carriageway_width", "m"),
    "design speed": ("design_speed", "km/h"), "gradient": ("max_gradient", "%"), "max gradient": ("max_gradient", "%"),
    "maximum gradient": ("max_gradient", "%"), "row width": ("row_width", "m"), "right of way": ("row_width", "m"),
    "row": ("row_width", "m"), "radius": ("min_radius", "m"), "minimum radius": ("min_radius", "m"),
    "length": ("length", "km"), "project length": ("length", "km"), "shoulder width": ("shoulder_width", "m"),
}
UNITS = {"m": "m", "metre": "m", "metres": "m", "meter": "m", "meters": "m", "km/h": "km/h", "kmph": "km/h",
         "kmh": "km/h", "%": "%", "percent": "%", "km": "km"}
_OPS = [(r"at least|no less than|minimum of|not less than|>=|≥", ">="), (r"at most|no more than|maximum of|not more than|<=|≤", "<=")]
MAX_LEN = 200


class RuleParseError(ValueError):
    pass


def parse_rule(text: str, rule_id: str = "CUSTOM-1") -> SpecRule:
    if not isinstance(text, str) or not text.strip():
        raise RuleParseError("Empty rule.")
    if len(text) > MAX_LEN:
        raise RuleParseError(f"Rule is longer than {MAX_LEN} characters.")
    if re.search(r"[`;{}$\\]|__|import|lambda|exec|eval|os\.|system", text, re.I):
        raise RuleParseError("Rule contains characters or words that are not allowed.")
    s = text.strip().lower().rstrip(".")
    attr = None
    for phrase in sorted(ATTRIBUTES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(phrase)}\b", s):
            attr = ATTRIBUTES[phrase]
            break
    if attr is None:
        raise RuleParseError(f"Unknown attribute. Supported: {', '.join(sorted({a for a, _ in ATTRIBUTES.values()}))}.")
    num = r"(-?\d+(?:\.\d+)?)"
    unit_rx = r"\s*(km/h|kmph|kmh|metres|meters|metre|meter|percent|km|m|%)?"
    m = re.search(rf"between\s+{num}{unit_rx}\s+and\s+{num}{unit_rx}", s)
    if m:
        lo, hi = float(m.group(1)), float(m.group(3))
        unit = UNITS.get(m.group(4) or m.group(2) or attr[1], None)
        op, thr, thr_hi = "between", min(lo, hi), max(lo, hi)
    else:
        op = None
        for pat, sym in _OPS:
            mm = re.search(rf"(?:{pat})\s*{num}{unit_rx}", s)
            if mm:
                op, thr, thr_hi = sym, float(mm.group(1)), None
                unit = UNITS.get(mm.group(2) or attr[1], None)
                break
        if op is None:
            raise RuleParseError("Could not find a comparison such as 'at least 10 m', 'at most 3 %', or 'between 7 and 9 m'.")
    if unit != attr[1]:
        raise RuleParseError(f"Unit '{unit}' does not match the attribute unit '{attr[1]}'.")
    try:
        return SpecRule(id=rule_id, attribute=attr[0], operator=op, threshold=thr, threshold_high=thr_hi, unit=attr[1],
                        standard="Reviewer-defined rule", clause="custom", source_quote=text.strip(),
                        status="Reviewer-defined; confirm source before relying on it", origin="custom")
    except ValidationError as e:  # pragma: no cover - defensive; inputs above are already typed
        raise RuleParseError(str(e)) from e
