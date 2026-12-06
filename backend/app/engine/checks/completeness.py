"""5.8 Mandatory-content completeness (CAG failure modes: no credible DPR / missing BCR).

Each required section is detected by (a) a heading line containing a keyword (strong), or (b) the keyword in body
text (weak). Score = Σ present / Σ required. Missing economic analysis / BCR is a HIGH finding.
"""
from __future__ import annotations

import re

from app.engine.checks.base import make_finding
from app.engine.models import Finding, Project, SourceRef

REQUIRED: dict[str, tuple[str, list[str]]] = {
    "economic_analysis": ("Economic analysis / Benefit-Cost Ratio", [r"economic analysis", r"benefit[\s-]*cost ratio", r"\bBCR\b", r"\bEIRR\b"]),
    "traffic_study": ("Traffic study", [r"traffic (study|survey|analysis)"]),
    "geotechnical": ("Geotechnical investigation", [r"geo-?technical", r"soil investigation", r"sub-?soil"]),
    "land_acquisition": ("Land acquisition status", [r"land acquisition"]),
    "environmental": ("Environmental / forest clearances", [r"environment(al)? (clearance|impact)", r"forest clearance"]),
    "cost_estimate": ("Cost estimate", [r"cost estimate", r"abstract of cost", r"project cost"]),
    "approval_record": ("Review / approval record", [r"approval", r"approved by", r"review record"]),
}


def detect_sections(pages) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for key, (_title, pats) in REQUIRED.items():
        rx = re.compile("|".join(pats), re.I)
        best = None
        for p in pages:
            for line in p.text.splitlines():
                s = line.strip()
                if not s or not rx.search(s):
                    continue
                strong = len(s) <= 80 and (s.isupper() or re.match(r"^(\d+(\.\d+)*\.?|chapter|section)\s", s, re.I) is not None)
                cand = {"page": p.number, "document": p.document, "quote": s[:160], "strength": "heading" if strong else "keyword"}
                if best is None or (strong and best["strength"] != "heading"):
                    best = cand
                if strong:
                    break
            if best and best["strength"] == "heading":
                break
        if best:
            found[key] = best
    return found


class CompletenessCheck:
    name = "completeness"

    def run(self, project: Project) -> list[Finding]:
        dpr_pages = [p for d in project.documents if d.kind in ("dpr_pdf", "dpr_text") for p in d.pages]
        if not dpr_pages:
            project.meta["completeness"] = {"score": None, "note": "no DPR report text available"}
            return []
        found = detect_sections(dpr_pages)
        score = len(found) / len(REQUIRED)
        project.meta["completeness"] = {"score": round(score, 3), "sections": {
            k: {"title": REQUIRED[k][0], "present": k in found, **(found.get(k) or {})} for k in REQUIRED}}
        doc = dpr_pages[0].document
        prov = next((d.provenance for d in project.documents if d.name == doc), "SYNTHETIC")
        out = []
        for key, (title, pats) in REQUIRED.items():
            if key in found:
                continue
            rid = "COMPLETE-BCR" if key == "economic_analysis" else "COMPLETE-MISSING"
            out.append(make_finding(
                rid, title=f"Required DPR content not found: {title}",
                explanation=(f"No heading or keyword for '{title}' was found in {len(dpr_pages)} pages of the DPR. "
                             "Absence in the submitted text is a review signal, not proof the study was never done."),
                formula=f"completeness = {len(found)}/{len(REQUIRED)} = {score:.2f}; patterns searched: {', '.join(pats)}",
                evidence=[SourceRef(document=doc, quote=f"searched pages 1–{len(dpr_pages)}", provenance=prov)],
                location=f"section:{key}", line_key=f"section:{key}"))
        return out
