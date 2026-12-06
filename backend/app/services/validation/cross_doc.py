"""Cross-document (and intra-document) consistency of the same engineering parameter."""
from __future__ import annotations

from collections import defaultdict

from app.models import Document, ExtractedClaim
from app.services.extraction.vocab import param_meta
from app.services.normalization.numbers import fmt_inr
from app.services.validation.common import claim_evidence, claim_row, doc_label, fmt_value
from app.services.validation.meci import Obs, meci
from app.services.validation.types import ANOMALY, VERIFIED, CheckOutput, FindingDraft, ResultDraft

SKIP_ENTITY_PREFIX = ("structure:", "existing:")


def _severity(param: str, unit: str | None, max_diff: float, base: str) -> str:
    if unit == "INR":
        if param in ("cost.total_project_cost", "cost.total_civil_cost"):
            return "MAJOR"
        if max_diff >= 1e7:
            return "MAJOR"
        if max_diff < 1e5:
            return "MINOR"
        return "MINOR" if base != "MAJOR" else "MAJOR"
    if "chainage" in param or param == "project.design_length":
        return "MAJOR" if max_diff > 50 else "MINOR"
    return base


def _action(param: str, unit: str | None) -> str:
    if param.startswith("cost."):
        return ("Reconcile the cost abstract across the DPR, the presentation and the estimate workbook; confirm which "
                "estimate revision is authoritative and correct the non-authoritative documents.")
    if param.startswith("structure"):
        return ("Reconcile the structure list: confirm the count against the structure-wise schedule (Schedule B) and "
                "GADs, and correct the summary tables.")
    if param.startswith("pavement"):
        return ("Confirm the governing pavement crust (design report vs contract schedule vs BOQ). If the schedule "
                "minimum governs, revise design/BOQ; otherwise amend the schedule before bid.")
    return "Verify the value against the governing source and issue a corrigendum for the inconsistent document(s)."


ROOT_COST = ("cost.se.", "cost.total_civil_cost", "cost.utility_shifting", "cost.forest", "cost.land_acquisition")


def check_cross_document(claims: list[ExtractedClaim], docs: dict[int, Document], settings) -> CheckOutput:
    out = _check_cross_document(claims, docs, settings)
    # Fold downstream cost lines (percentages / roll-ups of a conflicting base) into one consequential finding,
    # so a single root difference is not reported a dozen times.
    roots = [f for f in out.findings if f.affected_entities and f.affected_entities[1].startswith(ROOT_COST)]
    derived = [f for f in out.findings if f.affected_entities and f.affected_entities[1].startswith("cost.")
               and not f.affected_entities[1].startswith(ROOT_COST) and f.affected_entities[1] != "cost.total_project_cost"]
    if roots and len(derived) >= 2:
        out.findings = [f for f in out.findings if f not in derived]
        lines = [f"{f.title.split(':')[0]}: " + "; ".join(f"{r['document']} {r['display'].split(' (')[0]}" for r in f.conflicting_values[:3])
                 for f in derived]
        out.findings.append(FindingDraft(
            check_family="CROSS_DOC", check_key="xdoc:project:cost.consequential", category="Cross-document inconsistency",
            title=f"{len(derived)} derived cost lines differ across documents as a consequence of base-cost differences",
            finding_class=VERIFIED, severity="MINOR",
            description="These lines are percentages or roll-ups of the civil cost; they differ because the underlying sub-estimates "
                        "differ (see the root cost findings). Listed for traceability:\n- " + "\n- ".join(lines),
            why_flagged="Derived cost lines inherit the differences of their base amounts.",
            suggested_action="Resolve the root sub-estimate differences first; the derived lines will reconcile once the abstract is regenerated.",
            conflicting_values=[v for f in derived for v in f.conflicting_values[:3]],
            documents_examined=sorted({d for f in derived for d in f.documents_examined}),
            affected_entities=[f.affected_entities[1] for f in derived],
            evidence=[e for f in derived[:3] for e in f.evidence[:2]]))
    return out


def _check_cross_document(claims: list[ExtractedClaim], docs: dict[int, Document], settings) -> CheckOutput:
    out = CheckOutput()
    groups: dict[tuple[str, str], list[ExtractedClaim]] = defaultdict(list)
    for c in claims:
        if c.normalized_value is None or c.entity_key.startswith(SKIP_ENTITY_PREFIX):
            continue
        groups[(c.entity_key, c.parameter)].append(c)

    for (entity, param), cl in sorted(groups.items()):
        # collapse identical repeats from the same document (e.g. running headers)
        uniq: dict[tuple[int, float], ExtractedClaim] = {}
        for c in sorted(cl, key=lambda x: (x.document_id, x.page_no or 0)):
            uniq.setdefault((c.document_id, round(c.normalized_value, 4)), c)
        items = list(uniq.values())
        n_docs = len({c.document_id for c in items})
        if len(items) < 2:
            if n_docs == 1:
                out.results.append(ResultDraft("CROSS_DOC", f"xdoc:{entity}:{param}", f"{param_meta(param)['name']}",
                                               "NOT_ENOUGH_DATA", {"reason": "parameter found in a single source only",
                                                                   "sources": [claim_row(items[0], docs)]}))
            continue
        meta = param_meta(param)
        units = {c.normalized_unit for c in items}
        if len(units) != 1 or units == {None}:
            out.results.append(ResultDraft("CROSS_DOC", f"xdoc:{entity}:{param}", meta["name"], "REVIEW_REQUIRED",
                                           {"sources": [claim_row(c, docs) for c in items],
                                            "note": "Normalized units differ or are missing."}))
            continue
        obs = [Obs(c.normalized_value, c.confidence, docs[c.document_id].source_reliability, c.precision or 0.0, c)
               for c in items]
        tolerance = meta.get("tol", 0.0)
        if units == {"m"}:
            if "chainage" in param:
                tolerance = max(tolerance, settings.chainage_tolerance_m)
            elif "length" in param or "distance" in param:
                tolerance = max(tolerance, settings.length_tolerance_m)
        score, pairs = meci(obs, abs_tol=tolerance)
        rows = [claim_row(c, docs) for c in items]
        key = f"xdoc:{entity}:{param}"
        all_within = all(p.within_tolerance for p in pairs)
        if all_within or score < settings.meci_review_threshold:
            out.results.append(ResultDraft("CROSS_DOC", key, meta["name"], "CONSISTENT" if all_within else "REVIEW_REQUIRED",
                                           {"sources": rows, "meci": round(score, 4),
                                            "note": "Values agree within rounding-aware tolerance." if all_within else
                                            "At least one pair is outside tolerance, but the weighted score is below the review threshold."}))
            continue
        # value clusters (values equal within tolerance belong together)
        clusters: list[list[int]] = []
        within = {frozenset((p.i, p.j)): p.within_tolerance for p in pairs}
        for idx in sorted(range(len(items)), key=lambda k: ((items[k].precision or 0) > 1e-6, items[k].normalized_value)):
            for cl_ in clusters:
                if all(within[frozenset((idx, m))] for m in cl_):
                    cl_.append(idx)
                    break
            else:
                clusters.append([idx])
        clusters.sort(key=lambda g: -sum(docs[items[k].document_id].source_reliability for k in g))
        top = pairs[0]
        a, b = items[top.i], items[top.j]
        unit = a.normalized_unit
        max_diff = max(p.abs_diff for p in pairs)
        intra = n_docs == 1
        verified = all(items[k].confidence >= 0.85 for k in (top.i, top.j)) and not (a.is_derived and b.is_derived)
        severity = _severity(param, unit, max_diff, meta.get("severity", "MINOR"))
        value_lines = []
        for g in clusters:
            srcs = "; ".join(f"{doc_label(docs[items[k].document_id])} ({items[k].location_ref}; printed '{items[k].raw_value}')" for k in g)
            value_lines.append(f"{fmt_value(param, items[g[0]].normalized_value, unit, items[g[0]].value_text)} — {srcs}")
        title = (f"{meta['name']}: {len(clusters)} different values "
                 f"{'within one document' if intra else f'across {n_docs} documents'}")
        exposure = max_diff if unit == "INR" else None
        desc = (f"The same parameter is stated with {len(clusters)} different values:\n- " + "\n- ".join(value_lines))
        if unit == "INR":
            desc += f"\nLargest unreconciled difference: {fmt_inr(max_diff)}. This is a documentation inconsistency, not a measured loss."
        why = (f"Normalised values differ by {fmt_value(param, max_diff, unit) if 'chainage' not in param else f'{max_diff:g} m'} "
               f"(relative {top.d:.4%}); allowed tolerance for this pair is {top.abs_tol:g} {unit or ''} "
               f"(rounding of printed values + engineering tolerance {tolerance:g}). MECI = {score:,.2f} "
               f"≥ review threshold {settings.meci_review_threshold}.")
        f = FindingDraft(
            check_family="CROSS_DOC", check_key=key, title=title,
            finding_class=VERIFIED if verified else ANOMALY,
            category="Cross-document inconsistency" if not intra else "Internal inconsistency",
            severity=severity, description=desc, why_flagged=why, suggested_action=_action(param, unit),
            conflicting_values=rows, meci=round(min(score, 1e6), 3),
            confidence=round(min(a.confidence, b.confidence), 3), financial_exposure_inr=exposure,
            calculation={"method": "MECI pairwise comparison", "pairs": [
                {"a": rows[p.i]["display"], "a_source": f"{rows[p.i]['document']} {rows[p.i]['location']}",
                 "b": rows[p.j]["display"], "b_source": f"{rows[p.j]['document']} {rows[p.j]['location']}",
                 "abs_diff": p.abs_diff, "relative_diff": p.d, "tolerance_abs": p.abs_tol, "weight": round(p.weight, 3),
                 "score": round(min(p.score, 1e6), 3), "within_tolerance": p.within_tolerance} for p in pairs[:12]]},
            documents_examined=sorted({doc_label(docs[c.document_id]) for c in items}),
            affected_entities=[entity, param],
            evidence=[claim_evidence(items[k], docs, role="SOURCE_A" if gi == 0 else "SOURCE_B")
                      for gi, g in enumerate(clusters) for k in g[:3]][:10],
        )
        if param == "structure.major_bridge.count":
            _major_bridge_note(f, claims, docs)
        out.findings.append(f)
        out.results.append(ResultDraft("CROSS_DOC", key, meta["name"], "INCONSISTENT",
                                       {"sources": rows, "meci": round(min(score, 1e6), 3)}, finding_key=key))
    return out


def _major_bridge_note(f: FindingDraft, claims: list[ExtractedClaim], docs: dict[int, Document]) -> None:
    """Definitional reconciliation: some documents count viaducts as major bridges, others list them apart."""
    by_doc = defaultdict(dict)
    for c in claims:
        if c.parameter in ("structure.major_bridge.count", "structure.viaduct.count") and c.entity_key == "project":
            by_doc[c.document_id].setdefault(c.parameter, c.normalized_value)
    notes = []
    for d_id, vals in by_doc.items():
        if "structure.viaduct.count" in vals and "structure.major_bridge.count" in vals:
            notes.append(f"{doc_label(docs[d_id])}: {vals['structure.major_bridge.count']:g} major bridges + "
                         f"{vals['structure.viaduct.count']:g} viaducts = "
                         f"{vals['structure.major_bridge.count'] + vals['structure.viaduct.count']:g}")
    if notes:
        f.description += ("\nPossible definitional difference (viaducts counted separately in some documents): "
                          + "; ".join(notes) + ". Reviewer should confirm the classification basis.")
        f.finding_class = ANOMALY
        f.severity = "MINOR"
        f.category = "Definition / classification difference"
