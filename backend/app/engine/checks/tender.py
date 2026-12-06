"""5.15 Tender and award integrity.

(a) ordering dpr_approval ≤ sanction ≤ tender_issue ≤ award (any violated pair flagged)
(b) deviation = (award − estimate)/estimate, flagged if |deviation| > band (configurable, illustrative)
(c) eligibility: bidder turnover ≥ k × estimate, k read from the tender document (never assumed)
(d) single bid; bid window (bid_due − tender_issue) shorter than a configurable illustrative minimum
(e) every tender must link to the project's DPR ID
"""
from __future__ import annotations

from app.engine.checks.base import inr, make_finding
from app.engine.config import thresholds
from app.engine.models import Finding, Project

ORDER = ["dpr_approval", "sanction", "tender_issue", "award"]


def order_violations(dates: dict) -> list[tuple[str, str]]:
    present = [k for k in ORDER if k in dates]
    out = []
    for i, a in enumerate(present):
        for b in present[i + 1:]:
            if dates[a] > dates[b]:
                out.append((a, b))
    return out


def award_deviation(award: float, estimate: float) -> float:
    return (award - estimate) / estimate


class TenderCheck:
    name = "tender"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        out: list[Finding] = []
        for td in project.tenders:
            out += self._one(project, td)
        return out

    def _one(self, project: Project, td) -> list[Finding]:
        out = []
        src = lambda k: [td.date_sources[k]] if k in td.date_sources else []  # noqa: E731
        if project.dpr_id and td.dpr_id != project.dpr_id:
            out.append(make_finding(
                "TENDER-UNLINKED", title=f"Tender {td.tender_id} is not linked to DPR {project.dpr_id}",
                explanation=f"The tender record cites DPR ID '{td.dpr_id or 'none'}', not the project's DPR '{project.dpr_id}'.",
                formula=f"tender.dpr_id = {td.dpr_id!r} ≠ {project.dpr_id!r}",
                evidence=list(td.value_sources.values())[:1] or src("tender_issue"), location=f"{td.tender_id}:link",
                line_key=f"tender:{td.tender_id}:link"))
        for a, b in order_violations(td.dates):
            out.append(make_finding(
                "TENDER-ORDER", title=f"{a.replace('_', ' ')} ({td.dates[a]}) is after {b.replace('_', ' ')} ({td.dates[b]})",
                explanation="Required order: DPR approval ≤ sanction ≤ tender issue ≤ award.",
                formula=f"{a} = {td.dates[a]} > {b} = {td.dates[b]}", evidence=src(a) + src(b),
                location=f"{td.tender_id}:order", line_key=f"tender:{td.tender_id}:order:{a}:{b}"))
        if td.award_inr and td.estimate_inr:
            dev = award_deviation(td.award_inr, td.estimate_inr)
            if abs(dev) > self.t["tender_deviation_band"]:
                out.append(make_finding(
                    "TENDER-DEVIATION", title=f"Award is {dev:+.1%} against the estimate",
                    explanation="Award value differs from the estimate beyond the configured (illustrative) band.",
                    formula=f"(award − estimate)/estimate = ({inr(td.award_inr)} − {inr(td.estimate_inr)})/{inr(td.estimate_inr)} = {dev:+.3f}; band ±{self.t['tender_deviation_band']}",
                    evidence=[s for s in (td.value_sources.get("award"), td.value_sources.get("estimate")) if s],
                    location=f"{td.tender_id}:deviation", exposure=max(0.0, td.award_inr - td.estimate_inr),
                    line_key=f"tender:{td.tender_id}:deviation"))
        if td.turnover_multiple and td.estimate_inr:
            need = td.turnover_multiple * td.estimate_inr
            for b in td.bidders:
                if b.turnover_inr is not None and b.turnover_inr < need:
                    out.append(make_finding(
                        "TENDER-ELIGIBILITY",
                        title=f"{'Awarded bidder' if b.awarded else 'Bidder'} '{b.name}' below turnover criterion",
                        explanation=(f"Criterion from the tender document: turnover ≥ {td.turnover_multiple:g} × estimated cost."
                                     + (" This bidder received the award." if b.awarded else "")),
                        formula=f"turnover {inr(b.turnover_inr)} < {td.turnover_multiple:g} × estimate {inr(td.estimate_inr)} = {inr(need)}",
                        evidence=[s for s in (b.source, td.criteria_source) if s], location=f"{td.tender_id}:{b.name}",
                        exposure=td.award_inr if b.awarded else None, line_key=f"tender:{td.tender_id}:bidder:{b.name}",
                        severity="HIGH" if b.awarded else "MEDIUM", weight=None if b.awarded else 0.14))
        if td.bidders and len(td.bidders) == 1:
            out.append(make_finding(
                "TENDER-SINGLE-BID", title=f"Single bid received for tender {td.tender_id}",
                explanation="Only one bid was recorded; competition could not be demonstrated.",
                formula="number of bids = 1", evidence=[td.bidders[0].source], location=f"{td.tender_id}:single",
                line_key=f"tender:{td.tender_id}:single"))
        if "tender_issue" in td.dates and "bid_due" in td.dates:
            days = (td.dates["bid_due"] - td.dates["tender_issue"]).days
            if days < self.t["tender_min_window_days"]:
                out.append(make_finding(
                    "TENDER-SHORT-WINDOW", title=f"Bid window of {days} days for tender {td.tender_id}",
                    explanation="The bid submission window is shorter than the configured (illustrative) screening minimum.",
                    formula=f"bid_due − tender_issue = {days} d < {self.t['tender_min_window_days']} d",
                    evidence=src("tender_issue") + src("bid_due"), location=f"{td.tender_id}:window",
                    line_key=f"tender:{td.tender_id}:window"))
        return out
