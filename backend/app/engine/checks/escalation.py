"""5.7 Cost-per-km escalation.

escalation = (C_cur/L − C_sanc/L_sanc)/(C_sanc/L_sanc); flagged above 25 % with a severity ladder.
"""
from __future__ import annotations

from app.engine.checks.base import make_finding
from app.engine.config import thresholds
from app.engine.models import Finding, Project, SourceRef


def escalation(cost_current_per_km: float, cost_sanctioned_per_km: float) -> float:
    return (cost_current_per_km - cost_sanctioned_per_km) / cost_sanctioned_per_km


def ladder_severity(esc: float, ladder: list[list]) -> str | None:
    sev = None
    for bound, level in ladder:
        if esc > bound:
            sev = level
    return sev


def escalation_finding(cur_pkm: float, sanc_pkm: float, evidence: list[SourceRef], location: str,
                       length_km: float | None = None, overrides: dict | None = None) -> Finding | None:
    t = thresholds(overrides)
    esc = escalation(cur_pkm, sanc_pkm)
    sev = ladder_severity(esc, t["escalation_ladder"])
    if sev is None:
        return None
    exposure = (cur_pkm - sanc_pkm) * 1e7 * length_km if length_km else None
    return make_finding(
        "COST-ESC", title=f"Cost per km is {esc:+.1%} against the sanctioned cost",
        explanation="Current cost per km exceeds the sanctioned cost per km beyond the review threshold.",
        formula=f"escalation = ({cur_pkm:.2f} − {sanc_pkm:.2f})/{sanc_pkm:.2f} = {esc:+.3f} > {t['escalation']:.2f}  (₹ Cr/km)",
        evidence=evidence, location=location, exposure=exposure, line_key="cost-per-km", severity=sev,
        data={"current_cr_per_km": cur_pkm, "sanctioned_cr_per_km": sanc_pkm, "escalation": esc})


class EscalationCheck:
    name = "escalation"

    def __init__(self, overrides: dict | None = None):
        self.overrides = overrides

    def run(self, project: Project) -> list[Finding]:
        sanc = project.fact("sanctioned_cost", "project")
        cur = project.fact("current_cost", "project")
        length = project.fact("length", "project")
        if not (sanc and cur and length) or length.value <= 0:
            project.meta["escalation"] = "not enough data (needs sanctioned cost, current cost and length)"
            return []
        sanc_len = project.fact("sanctioned_length", "project") or length
        sanc_pkm = sanc.value / 1e7 / sanc_len.value
        cur_pkm = cur.value / 1e7 / length.value
        project.meta["escalation"] = {"sanctioned_cr_per_km": round(sanc_pkm, 3), "current_cr_per_km": round(cur_pkm, 3),
                                      "escalation": round(escalation(cur_pkm, sanc_pkm), 4)}
        f = escalation_finding(cur_pkm, sanc_pkm, [sanc.source, cur.source, length.source], "project:cost_per_km",
                               length.value, self.overrides)
        return [f] if f else []
