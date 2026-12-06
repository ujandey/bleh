"""Deterministic document classification from filename + first-page text.

Source-reliability weights are *priors* used only to scale the contradiction index (MECI); they are
configurable and NOT calibrated probabilities (see documentation/validation_logic.md)."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DocClass:
    doc_type: str
    label: str
    reliability: float


TYPES = {
    "DPR_MAIN_REPORT": DocClass("DPR_MAIN_REPORT", "DPR main report", 0.85),
    "TECHNICAL_SCHEDULE": DocClass("TECHNICAL_SCHEDULE", "Technical schedule (contract schedule)", 0.90),
    "TCS_SCHEDULE": DocClass("TCS_SCHEDULE", "Typical cross-section schedule", 0.90),
    "TCS_DRAWING": DocClass("TCS_DRAWING", "Typical cross-section drawings", 0.80),
    "PLAN_PROFILE_DRAWING": DocClass("PLAN_PROFILE_DRAWING", "Plan & profile drawings", 0.80),
    "ROAD_FURNITURE_DRAWING": DocClass("ROAD_FURNITURE_DRAWING", "Road furniture drawings", 0.80),
    "GAD_DRAWING": DocClass("GAD_DRAWING", "General arrangement drawing", 0.80),
    "TRAFFIC_REPORT": DocClass("TRAFFIC_REPORT", "Traffic survey report", 0.85),
    "PAVEMENT_DESIGN_REPORT": DocClass("PAVEMENT_DESIGN_REPORT", "Pavement design report", 0.85),
    "COST_ESTIMATE": DocClass("COST_ESTIMATE", "Cost estimate / BOQ workbook", 0.90),
    "CURVE_REPORT": DocClass("CURVE_REPORT", "Alignment curve report", 0.85),
    "ALIGNMENT": DocClass("ALIGNMENT", "Alignment geometry (KML/KMZ)", 0.80),
    "PRESENTATION": DocClass("PRESENTATION", "Presentation (summary)", 0.60),
    "OTHER": DocClass("OTHER", "Other document", 0.70),
}

_RULES: list[tuple[str, str]] = [
    (r"cost\s*estimate|boq|bill of quantit|abstract", "COST_ESTIMATE"),
    (r"curve\s*report", "CURVE_REPORT"),
    (r"\.km[lz]$", "ALIGNMENT"),
    (r"tcs\s*schedule", "TCS_SCHEDULE"),
    (r"\btcs\b|typical cross", "TCS_DRAWING"),
    (r"plan\s*&?\s*profile", "PLAN_PROFILE_DRAWING"),
    (r"road furniture", "ROAD_FURNITURE_DRAWING"),
    (r"\bgad\b|general arrangement", "GAD_DRAWING"),
    (r"schedule\s*[-_ ]?[a-h]\b", "TECHNICAL_SCHEDULE"),
    (r"traffic", "TRAFFIC_REPORT"),
    (r"pavement design", "PAVEMENT_DESIGN_REPORT"),
    (r"\bdpr\b|detailed project report|main report|feasibility", "DPR_MAIN_REPORT"),
    (r"\.pptx$|presentation|\bppt\b", "PRESENTATION"),
]


def classify(filename: str, first_text: str = "") -> DocClass:
    name = filename.lower()
    for rx, t in _RULES:
        if re.search(rx, name):
            return TYPES[t]
    head = (first_text or "")[:3000].lower()
    if "schedule - " in head or "schedule-" in head:
        return TYPES["TECHNICAL_SCHEDULE"]
    if "detailed project report" in head:
        return TYPES["DPR_MAIN_REPORT"]
    if "pavement design" in head:
        return TYPES["PAVEMENT_DESIGN_REPORT"]
    if "traffic survey" in head:
        return TYPES["TRAFFIC_REPORT"]
    return TYPES["OTHER"]


_REV = re.compile(r"\b(R\d{1,2}|Rev\.?\s*\d+|Revision\s*\d+|R-\d+)\b", re.I)


def revision_label(filename: str) -> str | None:
    m = _REV.search(filename)
    return m.group(1).upper().replace(" ", "") if m else None


def revision_number(label: str | None) -> int | None:
    match = re.search(r"\d+", label or "")
    return int(match.group()) if match else None


def family_key(filename: str) -> str:
    """Filename stripped of revision tags/dates/extension, used to group revisions."""
    s = re.sub(r"\.[a-z0-9]+$", "", filename.lower())
    s = _REV.sub("", s)
    s = re.sub(r"\(?\d{1,2}[.-]\d{1,2}[.-]\d{2,4}\)?", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s
