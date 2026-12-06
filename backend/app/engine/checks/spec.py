"""5.13 Numeric specification compliance (+ rules compiled by 5.14).

A rule {attribute, operator, threshold[, threshold_high], effective_from} applies at milestone date T when
effective_from ≤ T (or is undated). Violation: value < thr (>=), value > thr (<=), value ∉ [lo, hi] (between).
"""
from __future__ import annotations

from datetime import date

from app.engine.checks.base import make_finding
from app.engine.config import spec_rules_raw
from app.engine.models import Finding, Project, SourceRef, SpecRule


def load_spec_rules() -> list[SpecRule]:
    out = []
    for r in spec_rules_raw()["rules"]:
        r = dict(r)
        if r.get("effective_from"):
            r["effective_from"] = date.fromisoformat(r["effective_from"])
        out.append(SpecRule(**r))
    return out


def violates(rule: SpecRule, value: float) -> bool:
    if rule.operator == ">=":
        return value < rule.threshold
    if rule.operator == "<=":
        return value > rule.threshold
    hi = rule.threshold_high if rule.threshold_high is not None else rule.threshold
    return not (rule.threshold <= value <= hi)


def describe(rule: SpecRule) -> str:
    if rule.operator == "between":
        return f"{rule.threshold:g} ≤ {rule.attribute} ≤ {rule.threshold_high:g} {rule.unit}"
    return f"{rule.attribute} {rule.operator} {rule.threshold:g} {rule.unit}"


class SpecCheck:
    name = "spec"

    def __init__(self, include_config: bool = True):
        self.include_config = include_config

    def run(self, project: Project) -> list[Finding]:
        rules = (load_spec_rules() if self.include_config else []) + list(project.custom_rules)
        T = project.milestone_date
        out = []
        evaluated = 0
        for rule in rules:
            if rule.effective_from and T and rule.effective_from > T:
                continue
            for fact in [f for f in project.facts if f.attribute == rule.attribute]:
                if fact.unit != rule.unit:
                    continue
                evaluated += 1
                if not violates(rule, fact.value):
                    continue
                rid = "CUSTOM-RULE" if rule.origin == "custom" else "SPEC-LIMIT"
                rule_ref = SourceRef(document="custom rule" if rule.origin == "custom" else "spec_rules.json",
                                     cell=rule.id, quote=f"{rule.standard} {rule.clause}: {describe(rule)} [{rule.status}]",
                                     provenance="SYNTHETIC" if rule.origin != "custom" else fact.source.provenance)
                out.append(make_finding(
                    rid, title=f"{rule.attribute.replace('_', ' ')} = {fact.value:g} {fact.unit} breaches rule {rule.id}",
                    explanation=(f"DPR value {fact.value:g} {fact.unit} ({fact.source.label()}) does not satisfy "
                                 f"{describe(rule)}. Rule status: {rule.status}."),
                    formula=f"{fact.value:g} {rule.operator} {rule.threshold:g}" + (f"..{rule.threshold_high:g}" if rule.operator == "between" else "") + " → false",
                    evidence=[fact.source, rule_ref], location=rule.attribute, line_key=f"spec:{rule.attribute}:{rule.id}",
                    data={"rule": rule.model_dump(mode="json"), "value": fact.value}))
        project.meta["spec_rules_evaluated"] = evaluated
        return out
