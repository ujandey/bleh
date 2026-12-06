"""Audit Risk Index (ARI), exposure-at-risk and review priority.

De-duplicate first: findings sharing a line_key collapse to the one with the largest s·c (so one bad line caught
by three rules counts once). Then
    ARI = 100 · (1 − Π_i (1 − s_i·c_i))            (noisy-OR; bounded, monotone, order-independent)
    exposure-at-risk = Σ_lines max_rules exposure   (max across rules, never the sum)
    priority_i = c_i · s_i · log10(1 + exposure_i)
ARI is a relative triage score, not a probability of corruption.
"""
from __future__ import annotations

import math
from collections.abc import Iterable

from app.engine.models import Finding

ARI_NOTE = "Relative triage score, not a probability of corruption."


def _key(f: Finding) -> str:
    return f.line_key or f.finding_id


def dedupe(findings: Iterable[Finding]) -> list[Finding]:
    best: dict[str, Finding] = {}
    for f in findings:
        k = _key(f)
        if k not in best or f.severity_weight * f.confidence > best[k].severity_weight * best[k].confidence:
            best[k] = f
    return list(best.values())


def ari_from_pairs(pairs: Iterable[tuple[float, float]]) -> float:
    prod = 1.0
    for s, c in pairs:
        p = min(1.0, max(0.0, s)) * min(1.0, max(0.0, c))
        prod *= (1.0 - p)
    return 100.0 * (1.0 - prod)


def audit_risk_index(findings: Iterable[Finding]) -> float:
    return ari_from_pairs((f.severity_weight, f.confidence) for f in dedupe(findings))


def exposure_at_risk(findings: Iterable[Finding]) -> float:
    per_line: dict[str, float] = {}
    for f in findings:
        if f.exposure_inr is None:
            continue
        k = _key(f)
        per_line[k] = max(per_line.get(k, 0.0), abs(f.exposure_inr))
    return sum(per_line.values())


def priority(f: Finding) -> float:
    return f.confidence * f.severity_weight * math.log10(1.0 + abs(f.exposure_inr or 0.0))


def contributors(findings: Iterable[Finding], top: int = 8) -> list[dict]:
    rows = [{"finding_id": f.finding_id, "rule_id": f.rule_id, "title": f.title, "s": f.severity_weight,
             "c": round(f.confidence, 4), "factor": round(1 - f.severity_weight * f.confidence, 4)} for f in dedupe(findings)]
    rows.sort(key=lambda r: r["factor"])
    return rows[:top]
