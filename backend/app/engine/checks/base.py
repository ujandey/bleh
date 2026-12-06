"""Common check interface and the single Finding factory used by every check."""
from __future__ import annotations

import hashlib
from typing import Any, Protocol

from app.engine.config import rule
from app.engine.models import Finding, Project, SourceRef


class Check(Protocol):
    """``run(project) -> list[Finding]``; pure and deterministic."""
    name: str

    def run(self, project: Project) -> list[Finding]: ...


def make_finding(rule_id: str, *, title: str, explanation: str, formula: str, evidence: list[SourceRef],
                 location: str, exposure: float | None = None, line_key: str | None = None,
                 confidence: float | None = None, severity: str | None = None, data: dict[str, Any] | None = None,
                 weight: float | None = None) -> Finding:
    cfg = rule(rule_id)
    prov = sorted({e.provenance for e in evidence}) or ["SYNTHETIC"]
    conf = cfg["confidence"] if confidence is None else confidence
    fid = hashlib.sha256(f"{rule_id}|{location}|{line_key}".encode()).hexdigest()[:12]
    return Finding(
        finding_id=f"{rule_id}-{fid}", rule_id=rule_id, check=cfg["check"], title=title, explanation=explanation,
        formula=formula, severity=severity or cfg["severity"], severity_weight=cfg["weight"] if weight is None else weight,
        confidence=conf, base_confidence=conf, exposure_inr=None if exposure is None else round(float(exposure), 2),
        line_key=line_key, evidence=evidence, cag_failure_mode=cfg.get("cag"), provenance=prov,  # type: ignore[arg-type]
        uses_synthetic="SYNTHETIC" in prov, data=data or {}, location=location)


def inr(v: float | None) -> str:
    """Indian digit grouping, e.g. 12345678.5 -> '₹1,23,45,678.50'."""
    if v is None:
        return "—"
    neg = v < 0
    whole, frac = f"{abs(v):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + "₹" + whole + "." + frac
