"""5.2 Arithmetic integrity of the BOQ.

Line:   residual = |q·r − a|, flagged if residual > max(abs_tol, rel_tol·|a|)  (defaults ₹0.5, 0.5 %)
Totals: stated section/grand totals vs the sum of their lines; percentage lines vs pct·base.
Exposure = |residual|.
"""
from __future__ import annotations

from collections import defaultdict

from app.engine.checks.base import inr, make_finding
from app.engine.config import thresholds
from app.engine.models import BOQLine, Finding, Project


def line_residual(q: float, r: float, a: float) -> float:
    """|q·r − a|."""
    return abs(q * r - a)


def tolerance(a: float, abs_tol: float = 0.5, rel_tol: float = 0.005) -> float:
    """max(abs_tol, rel_tol·|a|)."""
    return max(abs_tol, rel_tol * abs(a))


def is_arith_error(q: float, r: float, a: float, abs_tol: float = 0.5, rel_tol: float = 0.005) -> bool:
    return line_residual(q, r, a) > tolerance(a, abs_tol, rel_tol)


class ArithmeticCheck:
    name = "arithmetic"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        out: list[Finding] = []
        at, rt = self.t["arith_abs_inr"], self.t["arith_rel"]
        lines = project.boq
        for ln in lines:
            if ln.quantity and ln.quantity > 0 and ln.rate == 0:
                out.append(make_finding(
                    "ARITH-ZERO-RATE", title=f"Item {ln.item_code} has a quantity but a zero rate",
                    explanation=(f"'{ln.description[:70]}' carries {ln.quantity:,.2f} {ln.unit} priced at ₹0, so it adds nothing to the "
                                 "estimate. This may be an unpriced item (under-estimate) or an intentional nil-cost line; needs review."),
                    formula=f"q = {ln.quantity:,.3f} > 0 ∧ r = 0 → a = q·r = 0",
                    evidence=[ln.source], location=ln.item_code, line_key=ln.line_id, data={"quantity": ln.quantity}))
            if ln.quantity is None or ln.rate is None or ln.amount is None:
                continue
            res = line_residual(ln.quantity, ln.rate, ln.amount)
            tol = tolerance(ln.amount, at, rt)
            if res > tol:
                out.append(make_finding(
                    "ARITH-LINE", title=f"Amount ≠ quantity × rate for item {ln.item_code}",
                    explanation=(f"The stated amount for '{ln.description[:70]}' does not equal quantity × rate. "
                                 "This may be a transcription or formula error and needs review."),
                    formula=(f"|q·r − a| = |{ln.quantity:,.3f} × {ln.rate:,.2f} − {ln.amount:,.2f}| = {res:,.2f} "
                             f"> max({at}, {rt}·|a|) = {tol:,.2f}"),
                    evidence=[ln.source], location=ln.item_code, exposure=res, line_key=ln.line_id,
                    data={"quantity": ln.quantity, "rate": ln.rate, "amount": ln.amount, "computed": ln.quantity * ln.rate}))
        out.extend(self._totals(project, lines, at, rt))
        return out

    def _totals(self, project: Project, lines: list[BOQLine], at: float, rt: float) -> list[Finding]:
        out: list[Finding] = []
        by_section: dict[str, float] = defaultdict(float)
        for ln in lines:
            if ln.amount is not None:
                by_section[ln.section] += ln.amount
        named: dict[str, float] = {}
        for t in project.totals:
            if t.kind == "section_total" and t.section is not None:
                expected = by_section.get(t.section, 0.0)
                named[t.label] = t.stated
            elif t.kind == "grand_total":
                expected = sum(by_section.values())
                named[t.label] = t.stated
            else:
                continue
            res = abs(t.stated - expected)
            tol = tolerance(t.stated, at, rt)
            if res > tol:
                what = f"section '{t.section}'" if t.kind == "section_total" else "the grand total"
                out.append(make_finding(
                    "ARITH-TOTAL", title=f"Stated total does not match its lines: {t.label}",
                    explanation=f"The stated amount for {what} differs from the sum of the BOQ lines it covers.",
                    formula=f"|stated − Σ lines| = |{t.stated:,.2f} − {expected:,.2f}| = {res:,.2f} > {tol:,.2f}",
                    evidence=[t.source], location=f"total:{t.section or 'GRAND'}", exposure=res,
                    line_key=f"total:{t.label}", data={"stated": t.stated, "computed": expected}))
        errs: dict[str, list] = defaultdict(list)
        for t in project.totals:
            if t.kind == "formula_error":
                errs[t.source.sheet or t.source.document].append(t)
        referenced = project.meta.get("summary_referenced_sheets")  # set by adapters that can read the recap
        for sheet, ts in sorted(errs.items()):
            feeds = referenced is None or sheet in referenced
            cells = ", ".join(t.source.cell or f"row {t.source.row}" for t in ts[:12]) + (" …" if len(ts) > 12 else "")
            note = ("" if referenced is None else " This sheet IS referenced by the summary/recap sheet, so the error can reach the project cost."
                    if feeds else " This sheet is NOT referenced by the summary/recap sheet, so the error does not reach the project cost.")
            out.append(make_finding(
                "ARITH-REF", title=f"{len(ts)} formula error cell(s) in sheet '{sheet}'",
                explanation=("Cells in the estimate evaluate to spreadsheet errors (#REF!, #N/A …); the values they should "
                             "carry are undefined and anything depending on them is unreliable." + note),
                formula=f"cells with error values: {cells}", evidence=[t.source for t in ts[:4]],
                location=f"err:{sheet}", line_key=f"err:{sheet}", severity=None if feeds else "LOW",
                weight=None if feeds else 0.05, data={"cells": [t.source.cell for t in ts], "feeds_summary": feeds}))
        for t in project.totals:
            if t.kind != "percentage" or t.percent is None or t.base_label is None:
                continue
            base = named.get(t.base_label)
            if base is None:
                continue
            expected = base * t.percent / 100.0
            res = abs(t.stated - expected)
            tol = tolerance(t.stated, at, rt)
            if res > tol:
                out.append(make_finding(
                    "ARITH-PCT", title=f"Percentage line does not match its stated base: {t.label}",
                    explanation=f"'{t.label}' should be {t.percent:g}% of '{t.base_label}'.",
                    formula=f"|stated − p·base| = |{t.stated:,.2f} − {t.percent:g}% × {base:,.2f}| = {res:,.2f} > {tol:,.2f}",
                    evidence=[t.source], location=f"pct:{t.label}", exposure=res, line_key=f"pct:{t.label}",
                    data={"stated": t.stated, "expected": expected, "base": base, "percent": t.percent}))
        return out
