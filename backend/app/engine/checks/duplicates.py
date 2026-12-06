"""5.5 BOQ duplicate and overlap detection.

Near-duplicate: TF-IDF char 3–5-gram cosine S > τ (0.85) AND same unit AND |q_i − q_j|/max(q_i, q_j) < δ.
Spatial overlap: same work type, chainage intervals intersect (sorted sweep, O(n log n + k)).
    exposure = overlapped length / item length × q × r  (overlapped quantity × rate)
Context filter: lines that differ by layer/lift/stage keywords ('first lift', 'widening', 'overlay', ...) are
not flagged.
"""
from __future__ import annotations

import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.engine.checks.base import make_finding
from app.engine.config import thresholds
from app.engine.models import BOQLine, Finding, Project

CONTEXT = re.compile(r"\b(first|second|third|1st|2nd|3rd|lift|layer|widening|overlay|stage|phase|lhs|rhs|"
                     r"left|right|service road|main carriageway|approach(?:es)?|repair|strengthening|"
                     # location / scope qualifiers: the same item priced at a different place is not a duplicate
                     r"junctions?|interchanges?|habitations?|cut sections?|structures?|bridges?|urban|built-up|"
                     r"bypass|realignment|portion|additional location)\b", re.I)


def context_tokens(text: str) -> frozenset[str]:
    return frozenset(m.lower() for m in CONTEXT.findall(text))


def spec_numbers(text: str) -> frozenset[str]:
    """Numbers that specify an item (0.20 kg/sqm, 5.4 per cent, 40 mm, Grade 2), ignoring chainage text."""
    t = re.sub(r"(?i)km\s*\d+\s*\+\s*\d+", " ", text)
    return frozenset(n.rstrip("0").rstrip(".") if "." in n else n for n in re.findall(r"\d+(?:\.\d+)?", t))


def qty_delta(a: float, b: float) -> float:
    m = max(abs(a), abs(b))
    return 0.0 if m == 0 else abs(a - b) / m


def overlapping_pairs(intervals: list[tuple[float, float, int]]) -> list[tuple[int, int, float]]:
    """Sweep line over (start, end, id) -> [(id_i, id_j, overlap_length)] for strictly positive overlaps."""
    ev = sorted((min(s, e), max(s, e), i) for s, e, i in intervals)
    active: list[tuple[float, float, int]] = []
    out = []
    for s, e, i in ev:
        active = [a for a in active if a[1] > s]
        for a_s, a_e, a_i in active:
            ov = min(a_e, e) - max(a_s, s)
            if ov > 0:
                out.append((min(a_i, i), max(a_i, i), ov))
        active.append((s, e, i))
    return sorted(out)


class DuplicateCheck:
    name = "duplicates"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        lines = [ln for ln in project.boq if ln.description.strip()]
        return self._near_duplicates(lines) + self._overlaps(lines)

    def _near_duplicates(self, lines: list[BOQLine]) -> list[Finding]:
        if len(lines) < 2:
            return []
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), lowercase=True)
        m = vec.fit_transform([ln.description for ln in lines])
        sim = cosine_similarity(m)
        out = []
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                a, b = lines[i], lines[j]
                s = float(sim[i, j])
                if s <= self.t["dup_cosine"] or a.unit.lower() != b.unit.lower():
                    continue
                if a.quantity is None or b.quantity is None:
                    continue
                if a.quantity == 0 or b.quantity == 0:
                    continue  # zero-quantity placeholders are not priced twice
                dq = qty_delta(a.quantity, b.quantity)
                if dq >= self.t["dup_qty_delta"]:
                    continue
                if context_tokens(a.description) != context_tokens(b.description):
                    continue
                if spec_numbers(a.description) != spec_numbers(b.description):
                    continue  # different numeric specification (spray rate, grade, thickness) -> different item
                if (a.chainage_from is not None and b.chainage_from is not None
                        and a.chainage_to is not None and b.chainage_to is not None
                        and (min(a.chainage_to, b.chainage_to) - max(a.chainage_from, b.chainage_from)) <= 0):
                    continue  # same item on disjoint stretches is legitimate
                dup = b if (b.amount or 0) <= (a.amount or 0) else a
                keep = a if dup is b else b
                out.append(make_finding(
                    "DUP-NEAR", title=f"Possible duplicate BOQ items {a.item_code} and {b.item_code}",
                    explanation=(f"'{a.description[:60]}' and '{b.description[:60]}' are near-identical, share the unit "
                                 f"'{a.unit}' and have almost the same quantity."),
                    formula=f"cos(TF-IDF) = {s:.3f} > {self.t['dup_cosine']}; |Δq|/max q = {dq:.4f} < {self.t['dup_qty_delta']}",
                    evidence=[keep.source, dup.source], location=dup.item_code, exposure=dup.amount,
                    line_key=dup.line_id, data={"pair": [a.item_code, b.item_code], "cosine": s, "qty_delta": dq}))
        return out

    def _overlaps(self, lines: list[BOQLine]) -> list[Finding]:
        out = []
        # like-for-like only: same work type, same unit and same SOR item (or, without SOR codes, the same
        # description stem with chainage text removed)
        by_type: dict[tuple, list[BOQLine]] = {}
        for ln in lines:
            if ln.chainage_from is not None and ln.chainage_to is not None and ln.work_type:
                ident = ln.sor_code or _stem(ln.description)
                by_type.setdefault((ln.work_type, ln.unit.lower(), ident), []).append(ln)
        for (wt, _u, _i), group in sorted(by_type.items()):
            ivs = [(ln.chainage_from, ln.chainage_to, k) for k, ln in enumerate(group)]  # type: ignore[misc]
            for i, j, ov in overlapping_pairs(ivs):
                a, b = group[i], group[j]
                if context_tokens(a.description) != context_tokens(b.description):
                    continue
                later = b if (b.chainage_from or 0) >= (a.chainage_from or 0) else a
                span = abs((later.chainage_to or 0) - (later.chainage_from or 0)) or 1.0
                exposure = (ov / span) * (later.quantity or 0) * (later.rate or 0)
                out.append(make_finding(
                    "DUP-OVERLAP", title=f"Chainage overlap for '{wt}' between items {a.item_code} and {b.item_code}",
                    explanation=(f"Both items price the same work type over an overlapping stretch "
                                 f"({_ch(a)} and {_ch(b)})."),
                    formula=(f"overlap = min(e₁,e₂) − max(s₁,s₂) = {ov:,.0f} m; exposure = overlap/span × q × r = "
                             f"{ov:,.0f}/{span:,.0f} × {later.quantity:,.2f} × {later.rate:,.2f}"),
                    evidence=[a.source, b.source], location=later.item_code, exposure=exposure, line_key=later.line_id,
                    data={"overlap_m": ov, "pair": [a.item_code, b.item_code]}))
        return out


def _stem(desc: str) -> str:
    s = re.sub(r"(?i)\b(from|between|to|and)\b|km\s*\d+\s*\+\s*\d+|\d+", " ", desc.lower())
    s = CONTEXT.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _ch(ln: BOQLine) -> str:
    def f(m: float | None) -> str:
        if m is None:
            return "?"
        km, rem = divmod(m, 1000)
        return f"Km {int(km)}+{rem:03.0f}"
    return f"{f(ln.chainage_from)}–{f(ln.chainage_to)}"
