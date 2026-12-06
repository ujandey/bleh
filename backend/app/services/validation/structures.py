"""Structure-level entity matching across (and within) documents.

Entities are keyed by type + chainage. The same physical structure listed in two documents is matched
when the types agree and the chainages are within the match window (default 30 m). We then compare:
location (chainage), span arrangement and total length."""
from __future__ import annotations

import re
from collections import defaultdict

from app.models import Document, ExtractedClaim
from app.services.extraction.vocab import STRUCTURE_TYPES
from app.services.normalization.chainage import format_chainage as fc
from app.services.validation.common import claim_evidence, doc_label
from app.services.validation.types import ANOMALY, VERIFIED, CheckOutput, FindingDraft, ResultDraft


def _norm_span(s: str | None) -> str:
    if not s:
        return ""
    parts = re.findall(r"(\d+)\s*x\s*(\d+(?:\.\d+)?)", s)
    return " + ".join(f"{int(a)}x{float(b):g}" for a, b in parts)


def check_structures(claims: list[ExtractedClaim], docs: dict[int, Document], window_m: float,
                     chainage_tolerance_m: float = 0.5) -> CheckOutput:
    out = CheckOutput()
    loc: dict[str, dict[int, list[ExtractedClaim]]] = defaultdict(lambda: defaultdict(list))
    spans: dict[tuple[int, str], ExtractedClaim] = {}
    for c in claims:
        if not c.entity_key.startswith("structure:"):
            continue
        _, stype, chk = c.entity_key.split(":")
        if chk.startswith("ex"):
            continue
        if stype == "viaduct":  # viaducts are major bridges in some documents and listed apart in others
            stype = "major_bridge"
        if c.parameter == "structure.chainage":
            loc[stype][c.document_id].append(c)
        elif c.parameter == "structure.span_arrangement":
            spans[(c.document_id, c.entity_key)] = c

    for stype, per_doc in loc.items():
        tname = STRUCTURE_TYPES.get(stype, stype)
        # within-document: same type listed twice at slightly different chainages
        for d_id, cl in per_doc.items():
            vals = sorted({c.normalized_value: c for c in cl}.items())
            for (v1, c1), (v2, c2) in zip(vals, vals[1:]):
                if chainage_tolerance_m < v2 - v1 <= window_m:
                    out.findings.append(FindingDraft(
                        "STRUCTURE_MATCH", f"struct-intra:{d_id}:{stype}:{v1:.0f}:{v2:.0f}",
                        f"{tname} listed at two chainages ({fc(v1)} and {fc(v2)}) in the same document",
                        ANOMALY, "Nearby structure references", "MINOR",
                        f"{doc_label(docs[d_id])} lists what appears to be the same {tname.lower()} at {fc(v1)} "
                        f"({c1.location_ref}) and at {fc(v2)} ({c2.location_ref}) — {v2 - v1:g} m apart.",
                        f"Two {tname.lower()} entries within the {window_m:g} m match window of each other in one document.",
                        "Confirm the correct design chainage and make all tables consistent.",
                        evidence=[claim_evidence(c1, docs, "SOURCE_A"), claim_evidence(c2, docs, "SOURCE_B")],
                        documents_examined=[doc_label(docs[d_id])], affected_entities=[c1.entity_key, c2.entity_key]))
        doc_ids = sorted(per_doc)
        for i, a_id in enumerate(doc_ids):
            for b_id in doc_ids[i + 1:]:
                _compare_pair(out, stype, tname, a_id, b_id, per_doc, spans, docs, window_m, chainage_tolerance_m)
    return out


def _dedupe(cl: list[ExtractedClaim]) -> list[ExtractedClaim]:
    seen, outl = set(), []
    for c in sorted(cl, key=lambda x: x.normalized_value):
        k = round(c.normalized_value)
        if any(abs(k - s) <= 0.5 for s in seen):
            continue
        seen.add(k)
        outl.append(c)
    return outl


def _compare_pair(out, stype, tname, a_id, b_id, per_doc, spans, docs, window_m, chainage_tolerance_m):
    A, B = _dedupe(per_doc[a_id]), _dedupe(per_doc[b_id])
    da, db = doc_label(docs[a_id]), doc_label(docs[b_id])
    used_b = set()
    matches, loc_diffs = [], []
    for ca in A:
        best = None
        for j, cb in enumerate(B):
            if j in used_b:
                continue
            dist = abs(ca.normalized_value - cb.normalized_value)
            if dist <= window_m and (best is None or dist < best[0]):
                best = (dist, j, cb)
        if best:
            used_b.add(best[1])
            matches.append((ca, best[2]))
            if best[0] > chainage_tolerance_m:
                loc_diffs.append((ca, best[2], best[0]))
    un_a = [c for c in A if all(c is not m[0] for m in matches)]
    un_b = [c for j, c in enumerate(B) if j not in used_b]
    key_pair = f"{stype}:{min(a_id, b_id)}:{max(a_id, b_id)}"
    out.results.append(ResultDraft("STRUCTURE_MATCH", f"structpair:{key_pair}", f"{tname}: {da} vs {db}",
                                   "CONSISTENT" if not (loc_diffs or un_a or un_b) else "INCONSISTENT",
                                   {"matched": len(matches), "location_differences": len(loc_diffs),
                                    "only_in_a": len(un_a), "only_in_b": len(un_b)}))
    if loc_diffs:
        lines = [f"{fc(a.normalized_value)} ({da}) ↔ {fc(b.normalized_value)} ({db}) — {d:g} m" for a, b, d in loc_diffs]
        out.findings.append(FindingDraft(
            "STRUCTURE_MATCH", f"structloc:{key_pair}",
            f"{tname}: {len(loc_diffs)} location reference(s) differ between {da} and {db}",
            ANOMALY, "Potential location reference inconsistency", "MINOR",
            "Candidate counterparts (matched by type within a {:g} m window) carry different design chainages:\n- ".format(window_m)
            + "\n- ".join(lines),
            "Matched structures should carry identical design chainages in every document.",
            "Confirm each structure's design chainage from the GAD / plan & profile and correct the summary tables.",
            conflicting_values=[{"a": fc(a.normalized_value), "b": fc(b.normalized_value), "difference_m": d} for a, b, d in loc_diffs],
            evidence=[x for a, b, _ in loc_diffs[:4] for x in (claim_evidence(a, docs, "SOURCE_A"), claim_evidence(b, docs, "SOURCE_B"))],
            documents_examined=[da, db], affected_entities=[a.entity_key for a, _, _ in loc_diffs]))
    for ca, cb in matches:
        sa, sb = spans.get((ca.document_id, ca.entity_key)), spans.get((cb.document_id, cb.entity_key))
        if not sa or not sb:
            continue
        na, nb = _norm_span(sa.value_text), _norm_span(sb.value_text)
        if na and nb and na != nb:
            out.findings.append(FindingDraft(
                "STRUCTURE_MATCH", f"structspan:{key_pair}:{ca.normalized_value:.0f}",
                f"{tname} at {fc(ca.normalized_value)}: span arrangement {sa.value_text} vs {sb.value_text}",
                VERIFIED if ca.entity_key == cb.entity_key else ANOMALY, "Bridge-dimension inconsistency", "MAJOR",
                f"{da} gives {sa.value_text} (= {sa.normalized_value:g} m) while {db} gives {sb.value_text} "
                f"(= {sb.normalized_value:g} m) for the {tname.lower()} at {fc(ca.normalized_value)}.",
                "Span arrangements of the same structure differ between documents.",
                "Confirm the span arrangement from the GAD; correct the schedule, BOQ and cost estimate.",
                conflicting_values=[{"label": da, "display": sa.value_text}, {"label": db, "display": sb.value_text}],
                evidence=[claim_evidence(sa, docs, "SOURCE_A"), claim_evidence(sb, docs, "SOURCE_B")],
                documents_examined=[da, db], affected_entities=[ca.entity_key]))
    if (un_a or un_b) and A and B:
        lines = [f"only in {da}: " + ", ".join(fc(c.normalized_value) for c in un_a)] if un_a else []
        lines += [f"only in {db}: " + ", ".join(fc(c.normalized_value) for c in un_b)] if un_b else []
        out.findings.append(FindingDraft(
            "STRUCTURE_MATCH", f"structunmatched:{key_pair}",
            f"{tname}: {len(un_a) + len(un_b)} structure(s) without a counterpart between {da} and {db}",
            ANOMALY, "Missing or unmatched item", "MAJOR" if len(un_a) + len(un_b) > 1 else "MINOR",
            "No structure of the same type was found within the match window in the other document:\n- " + "\n- ".join(lines),
            f"Structures listed in one document have no {tname.lower()} within {window_m:g} m in the other.",
            "Check whether the structure was added/deleted in a revision or listed under a different type.",
            evidence=[claim_evidence(c, docs, "SOURCE_A") for c in un_a[:4]] + [claim_evidence(c, docs, "SOURCE_B") for c in un_b[:4]],
            documents_examined=[da, db]))
