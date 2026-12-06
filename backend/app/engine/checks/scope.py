"""5.6 Scope / change-order integrity.

Q_final = Q_orig + Σ ΔQ_approved;  R = Q_reported − Q_final;  flagged if |R| > ε·max(1, |Q_final|).
Reported items with no origin (not in the sanctioned BOQ and no approved change order) are 'unauthorised scope'.
Change orders whose nature is charged to an ineligible funding head (cag_failure_modes.json) are flagged.
"""
from __future__ import annotations

from collections import defaultdict

from app.engine.checks.base import make_finding
from app.engine.config import cag, thresholds
from app.engine.models import Finding, Project


def scope_residual(q_reported: float, q_orig: float, deltas: list[float]) -> float:
    return q_reported - (q_orig + sum(deltas))


class ScopeCheck:
    name = "scope"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        if not project.original_boq:
            project.meta["scope"] = "not enough data (no sanctioned BOQ supplied)"
            return self._funding(project)
        orig = {ln.item_code: ln for ln in project.original_boq}
        approved: dict[str, list] = defaultdict(list)
        for co in project.change_orders:
            if co.status.lower() == "approved":
                approved[co.item_code].append(co)
        out: list[Finding] = []
        for ln in project.boq:
            if ln.quantity is None:
                continue
            cos = approved.get(ln.item_code, [])
            if ln.item_code not in orig:
                if cos:
                    q_final = sum(c.delta_quantity for c in cos)
                    r = ln.quantity - q_final
                    if abs(r) > self.t["scope_eps"] * max(1.0, abs(q_final)):
                        out.append(self._residual(ln, 0.0, cos, q_final, r))
                    continue
                out.append(make_finding(
                    "SCOPE-UNAUTH", title=f"Item {ln.item_code} has no sanctioned origin or approved change order",
                    explanation=(f"'{ln.description[:70]}' appears in the reported BOQ but neither in the sanctioned BOQ "
                                 "nor in any approved change order: potential unauthorised scope."),
                    formula=f"item ∉ sanctioned BOQ ∧ Σ ΔQ_approved = 0 → amount at risk = {ln.amount or 0:,.2f}",
                    evidence=[ln.source], location=ln.item_code, exposure=ln.amount, line_key=ln.line_id))
                continue
            q0 = orig[ln.item_code].quantity or 0.0
            r = scope_residual(ln.quantity, q0, [c.delta_quantity for c in cos])
            q_final = q0 + sum(c.delta_quantity for c in cos)
            if abs(r) > self.t["scope_eps"] * max(1.0, abs(q_final)):
                out.append(self._residual(ln, q0, cos, q_final, r, orig[ln.item_code].source))
        return out + self._funding(project)

    def _residual(self, ln, q0, cos, q_final, r, orig_src=None) -> Finding:
        deltas = " + ".join(f"{c.delta_quantity:,.2f} ({c.co_id})" for c in cos) or "0"
        ev = [s for s in [orig_src, ln.source, *[c.source for c in cos]] if s is not None]
        return make_finding(
            "SCOPE-RESIDUAL", title=f"Reported quantity of {ln.item_code} is not explained by approved change orders",
            explanation=(f"Reported {ln.quantity:,.2f} {ln.unit}; sanctioned {q0:,.2f} plus approved changes gives "
                         f"{q_final:,.2f}."),
            formula=f"R = Q_rep − (Q_orig + ΣΔQ) = {ln.quantity:,.2f} − ({q0:,.2f} + {deltas}) = {r:,.2f}",
            evidence=ev, location=ln.item_code, exposure=abs(r) * (ln.rate or 0), line_key=ln.line_id,
            data={"q_reported": ln.quantity, "q_orig": q0, "q_final": q_final, "residual": r})

    def _funding(self, project: Project) -> list[Finding]:
        rules = cag()["funding_head_rules"]["rules"]
        out = []
        for co in project.change_orders:
            for rl in rules:
                if rl["nature"] in co.nature.lower() and co.funding_head in rl["ineligible_heads"]:
                    out.append(make_finding(
                        "SCOPE-FUNDING", title=f"{co.co_id}: '{co.nature}' charged to '{co.funding_head}'",
                        explanation=(f"The change order books {co.nature} to the head '{co.funding_head}', which the "
                                     f"configured funding rules treat as ineligible (expected '{rl['expected_head']}'). "
                                     "Funding rules are ILLUSTRATIVE configuration – confirm against the sanction order."),
                        formula=f"nature = '{co.nature}' ∧ head ∈ ineligible({rl['nature']}) → amount = {co.amount or 0:,.2f}",
                        evidence=[co.source], location=co.co_id, exposure=co.amount, line_key=f"co:{co.co_id}"))
        return out
