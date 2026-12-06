"""Helpers shared by check modules: value formatting, document labels, evidence from claims."""
from __future__ import annotations

import re

from app.models import Document, ExtractedClaim
from app.services.normalization.chainage import format_chainage
from app.services.normalization.numbers import fmt_inr
from app.services.validation.types import EvidenceDraft


def doc_label(doc: Document) -> str:
    t = doc.title or doc.filename
    t = re.sub(r"\s*-\s*\d{8}T\d+Z.*$", "", t)
    return t[:70]


def fmt_value(parameter: str, value: float | None, unit: str | None, text: str | None = None) -> str:
    if text and value is None:
        return text
    if value is None:
        return text or "—"
    if "chainage" in parameter:
        return format_chainage(value)
    if unit == "INR":
        return f"{fmt_inr(value)} (Rs {value / 1e7:,.4f} Cr)"
    if unit == "m":
        if abs(value) >= 1000 and ("length" in parameter or "distance" in parameter):
            return f"{value / 1000:,.3f} km"
        return f"{value:,.2f} m".replace(".00 m", " m")
    if unit == "m2":
        return f"{value / 10000:,.4f} ha"
    if unit == "mm":
        return f"{value:g} mm"
    if unit == "nos":
        return f"{value:g} Nos."
    return f"{value:g} {unit or ''}".strip()


def claim_evidence(c: ExtractedClaim, docs: dict[int, Document], role: str = "SUPPORTING",
                   label: str | None = None) -> EvidenceDraft:
    d = docs.get(c.document_id)
    return EvidenceDraft(document_id=c.document_id, page_no=c.page_no,
                         location_ref=c.location_ref or (f"Page {c.page_no}" if c.page_no else None),
                         excerpt=(c.raw_text or "")[:400], bbox=c.bbox, role=role,
                         label=label or (doc_label(d) if d else None), claim_id=c.id)


def claim_row(c: ExtractedClaim, docs: dict[int, Document]) -> dict:
    d = docs.get(c.document_id)
    return {
        "claim_id": c.id, "document_id": c.document_id, "document": doc_label(d) if d else None,
        "doc_type": d.doc_type if d else None, "revision": d.revision_label if d else None,
        "page": c.page_no, "location": c.location_ref, "raw_value": c.raw_value, "raw_text": (c.raw_text or "")[:200],
        "normalized_value": c.normalized_value, "unit": c.normalized_unit,
        "display": fmt_value(c.parameter, c.normalized_value, c.normalized_unit, c.value_text),
        "confidence": c.confidence, "method": c.extraction_method,
        "reliability": d.source_reliability if d else None,
    }
