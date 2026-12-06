"""Integrity checks over document text.

Approval evidence register: for each clearance/approval the documents themselves describe as REQUIRED,
look for an approval reference (date / letter no. / 'approved', 'granted', 'obtained'). "Not found"
means *not found in the submitted material* — it does not prove the approval does not exist.

Schedule-of-rates vintage: the SoR year cited for the estimate vs the estimate date.
"""
from __future__ import annotations

import re

from app.models import Document, Page
from app.services.validation.common import doc_label
from app.services.validation.types import ANOMALY, MISSING, CheckOutput, EvidenceDraft, FindingDraft, ResultDraft

CLEARANCES = [
    ("Forest clearance", r"forest clearance"),
    ("Eco-Sensitive Zone clearance", r"eco[- ]sensitive zone"),
    ("Wildlife clearance", r"wild-?life clearance"),
    ("Environmental clearance", r"environment(?:al)? clearance"),
    ("ROB / railway approval", r"rob approval|railway approval"),
    ("Land acquisition 3D notification", r"\b3d status|\b3d notification"),
    ("Land acquisition 3G award", r"\b3g status|\b3g award"),
]
APPROVED_RX = re.compile(r"approved (?:on|vide)|granted (?:on|vide)|obtained (?:on|vide)|letter no\.?|accorded|approval no", re.I)
PENDING_RX = re.compile(r"submitted (?:to|on)|under (?:process|approval)|in progress|applied", re.I)
NOT_REQ_RX = re.compile(r"(?:is|are|will be) not required|not required for|there is no (?:existing or proposed )?railway", re.I)
_ANY_CLEARANCE = re.compile("|".join(rx for _, rx in [
    ("", r"forest clearance"), ("", r"eco[- ]sensitive zone"), ("", r"wild-?life clearance"),
    ("", r"environment(?:al)? clearance"), ("", r"rob approval|railway approval"), ("", r"estimates for utility")]), re.I)


def _own_window(text: str, start: int, length: int = 260) -> str:
    """Text after a clearance mention, cut where the next (different) clearance topic begins."""
    w = text[start:start + length]
    nxt = _ANY_CLEARANCE.search(w, 20)
    return w[:nxt.start()] if nxt else w
REQ_RX = re.compile(r"\byes\b|will be required|is required|required\.|to be diverted|shall be obtained", re.I)
DATE_RX = re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b")


def check_approvals(pages: list[Page], docs: dict[int, Document]) -> CheckOutput:
    out = CheckOutput()
    for name, rx in CLEARANCES:
        mentions = []
        for p in pages:
            text = re.sub(r"\s+", " ", (p.text or "").replace("|", " "))
            for m in re.finditer(rx, text, re.I):
                window = _own_window(text, m.start())
                mentions.append((p, window, m.group(0)))
        if not mentions:
            continue
        not_required = [x for x in mentions if NOT_REQ_RX.search(x[1])]
        required = [x for x in mentions if REQ_RX.search(x[1]) and x not in not_required]
        approved = [x for x in mentions if APPROVED_RX.search(x[1]) and DATE_RX.search(x[1])]
        pending = [x for x in required if PENDING_RX.search(x[1])] + [x for x in mentions if re.search(r"submitted (?:to|on)", x[1], re.I)]
        key = f"approval:{name}"
        status = ("APPROVAL REFERENCE FOUND" if approved else "PENDING (submission found)" if pending
                  else "STATED NOT REQUIRED" if not_required else
                  "REQUIRED — NO APPROVAL REFERENCE FOUND" if required else "MENTIONED")
        ev = [EvidenceDraft(p.document_id, p.page_no, f"{doc_label(docs[p.document_id])} p.{p.page_no}", excerpt=w[:300],
                            role="SOURCE_A", label=doc_label(docs[p.document_id]))
              for p, w, _ in (approved or pending or required or not_required or mentions)[:3]]
        out.results.append(ResultDraft("INTEGRITY", key, name, "REVIEW_REQUIRED" if "REQUIRED" in status or "PENDING" in status else "CONSISTENT",
                                       {"status": status, "mentions": len(mentions)}))
        if status.startswith("REQUIRED") or status.startswith("PENDING"):
            out.findings.append(FindingDraft(
                "INTEGRITY", key, f"{name}: {status.lower()}",
                MISSING, "Missing approval evidence", "MAJOR" if status.startswith("REQUIRED") else "ADVISORY",
                f"The submitted documents state that {name.lower()} is required"
                + (" and that a proposal has been submitted" if pending else "")
                + ", but no approval reference (approval date / letter number) was found in the submitted material. "
                "This means the approval was not found in the submission; it does not prove the approval does not exist.",
                "Required clearance without a traceable approval reference.",
                "Attach the approval letter (or record its pending status and expected date) before technical sanction.",
                evidence=ev, documents_examined=sorted({doc_label(docs[p.document_id]) for p, _, _ in mentions}),
                missing_evidence=[f"{name} approval reference"]))
        elif status == "STATED NOT REQUIRED":
            out.results.append(ResultDraft("INTEGRITY", key + ":basis", f"{name} — 'not required' assertion", "REVIEW_REQUIRED",
                                           {"note": "the document asserts the clearance is not required; the reviewer should verify the basis"}))
    return out


SOR_RX = re.compile(r"schedule of rates[^.]{0,120}?(?:for the year|year)\s*(20\d{2})\s*[–-]\s*(\d{2,4})", re.I)


def check_rate_vintage(pages: list[Page], docs: dict[int, Document], project_year: int | None) -> CheckOutput:
    out = CheckOutput()
    years = []
    for p in pages:
        text = re.sub(r"\s+", " ", p.text or "")
        for m in SOR_RX.finditer(text):
            end = m.group(2)
            end_year = int(end) if len(end) == 4 else 2000 + int(end)
            years.append((p, m.group(0), int(m.group(1)), end_year))
    if not years:
        out.results.append(ResultDraft("INTEGRITY", "sor:vintage", "Schedule of rates vintage", "NOT_ENOUGH_DATA",
                                       {"reason": "no schedule-of-rates year statement found"}))
        return out
    ref_year = project_year
    if ref_year is None:
        # estimate date from document names/metadata, e.g. "(15.09.2026)"
        cand = [int(m.group(1)) for d in docs.values() for m in [re.search(r"(20\d{2})", d.filename)] if m]
        ref_year = max(cand) if cand else None
    for p, txt, start, end in years:
        key = f"sor:{p.document_id}:{start}"
        age = (ref_year - end) if ref_year else None
        if age is None:
            continue
        if age >= 1:
            out.findings.append(FindingDraft(
                "INTEGRITY", key, f"Estimate based on schedule of rates {start}–{str(end)[-2:]} for a {ref_year} estimate",
                ANOMALY, "Rate anomaly", "MINOR" if age < 3 else "MAJOR",
                f"{doc_label(docs[p.document_id])} p.{p.page_no}: \"{txt[:160]}\". The estimate documents are dated {ref_year}; "
                f"the cited SoR year ended {end} ({age} year(s) earlier). Rates may not reflect current prices unless an escalation/"
                "updating basis is documented.",
                "SoR year cited is older than the estimate year.",
                "Confirm the latest applicable SoR, or document the escalation/indexation applied to the older rates.",
                evidence=[EvidenceDraft(p.document_id, p.page_no, f"p.{p.page_no}", excerpt=txt, role="SOURCE_A",
                                        label=doc_label(docs[p.document_id]))],
                documents_examined=[doc_label(docs[p.document_id])], missing_evidence=["SoR currency / escalation basis"]))
        else:
            out.results.append(ResultDraft("INTEGRITY", key, "SoR vintage", "CONSISTENT", {"sor": f"{start}-{end}", "estimate_year": ref_year}))
    return out
