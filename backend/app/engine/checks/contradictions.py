"""5.4 Cross-document contradiction detection.

Facts (entity, attribute, value, unit, source) are unit-normalised by the extractor (m, ₹). Entities are resolved
by normalised key + rapidfuzz ratio ≥ 90. For each (E, a) with values {v_i}:
    spread = (max v − min v) / max(max|v|, ε0)   flagged if spread > ε_a  (attribute-specific)
The finding shows the two most distant sources side by side.
"""
from __future__ import annotations

import re
from collections import defaultdict

from rapidfuzz import fuzz

from app.engine.checks.base import inr, make_finding
from app.engine.config import thresholds
from app.engine.models import Fact, Finding, Project

EPS0 = 1e-9
FAMILY = {"length": "length", "sanctioned_length": "length", "total_project_cost": "cost", "civil_cost": "cost",
          "sanctioned_cost": "cost", "current_cost": "cost", "carriageway_width": "width", "row_width": "width",
          "design_speed": "speed"}


def norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def resolve_entities(names: list[str], threshold: float = 90) -> dict[str, str]:
    """Map each raw entity name to a canonical representative (first seen, fuzzy ≥ threshold)."""
    canon: list[str] = []
    mapping: dict[str, str] = {}
    for n in names:
        k = norm_key(n)
        hit = next((c for c in canon if c == k or fuzz.ratio(c, k) >= threshold), None)
        if hit is None:
            canon.append(k)
            hit = k
        mapping[n] = hit
    return mapping


def relative_spread(values: list[float]) -> float:
    return (max(values) - min(values)) / max(max(abs(v) for v in values), EPS0)


def _fmt(f: Fact) -> str:
    if f.unit == "INR":
        return f"{inr(f.value)} (= ₹{f.value / 1e7:,.2f} Cr)"
    return f"{f.value:,.3f} {f.unit}"


class ContradictionCheck:
    name = "contradictions"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        facts = [f for f in project.facts if f.attribute in FAMILY]
        mapping = resolve_entities([f.entity for f in facts], self.t["entity_fuzzy"])
        groups: dict[tuple[str, str], list[Fact]] = defaultdict(list)
        for f in facts:
            groups[(mapping[f.entity], f.attribute)].append(f)
        out: list[Finding] = []
        eps = self.t["contradiction_eps"]
        for (ent, attr), fs in sorted(groups.items()):
            units = {f.unit for f in fs}
            if len(fs) < 2 or len(units) != 1:
                continue
            docs = {f.source.document for f in fs}
            vals = [f.value for f in fs]
            spread = relative_spread(vals)
            e_a = eps.get(FAMILY[attr], eps["default"])
            if spread <= e_a:
                continue
            lo = min(fs, key=lambda f: f.value)
            hi = max(fs, key=lambda f: f.value)
            exposure = (hi.value - lo.value) if hi.unit == "INR" else None
            where = "across documents" if len(docs) > 1 else "within the same document"
            out.append(make_finding(
                "XDOC-CONFLICT", title=f"Conflicting {attr.replace('_', ' ')} for {ent} {where}",
                explanation=f"{lo.source.label()} states {_fmt(lo)}; {hi.source.label()} states {_fmt(hi)}.",
                formula=(f"(max − min)/max|v| = ({hi.value:,.3f} − {lo.value:,.3f})/{max(abs(v) for v in vals):,.3f} "
                         f"= {spread:.4f} > ε_{FAMILY[attr]} = {e_a}"),
                evidence=[lo.source, hi.source], location=f"{attr}", exposure=exposure,
                line_key=f"fact:{ent}:{attr}",
                data={"values": [{"value": f.value, "unit": f.unit, "source": f.source.label()} for f in fs],
                      "spread": spread}))
        return out
