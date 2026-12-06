"""Deterministic (offline) fact extraction from DPR text and workbook summary sheets.

Every fact carries the exact matched quote and page so it can pass the grounding gate.
Units are normalised: lengths in km (also accepted as m), costs in ₹ (Crore ×1e7, Lakh ×1e5), widths in m.
"""
from __future__ import annotations

import re
from datetime import date

from app.engine.models import Bidder, Citation, Fact, Project, SourceRef, Tender

NUM = r"([\d][\d,]*(?:\.\d+)?)"
MONEY = rf"(?:Rs\.?|INR|₹)\s*{NUM}\s*(crores?|cr\.?|lakhs?|lacs?)?"

PATTERNS: list[tuple[str, str, str]] = [  # (attribute, regex, unit)
    ("length", rf"(?:total\s+length(?:\s+of\s+the\s+project)?|project\s+length|length\s+of\s+the\s+project)\s*(?:is|of|:|=|-|–|—)?\s*(?:about\s+)?{NUM}\s*(?:km|kms|kilomet(?:re|er)s?)\b", "km"),
    ("total_project_cost", rf"total\s+project\s+cost\s*(?:\(tpc\))?\s*(?:is|of|:|=|-)?\s*{MONEY}", "INR"),
    ("sanctioned_cost", rf"sanctioned\s+cost\s*(?:is|of|:|=|-)?\s*{MONEY}", "INR"),
    ("carriageway_width", rf"carriageway\s+width\s*(?:is|of|:|=|-)?\s*{NUM}\s*m\b", "m"),
    ("design_speed", rf"design\s+speed\s*(?:is|of|:|=|-)?\s*{NUM}\s*km\s*/?\s*h", "km/h"),
    ("row_width", rf"(?:right\s+of\s+way|\bROW\b)\s*(?:width)?\s*(?:is|of|:|=|-)?\s*{NUM}\s*m\b", "m"),
    ("max_gradient", rf"max(?:imum|\.)?\s+gradient\s*(?:is|of|:|=|-)?\s*{NUM}\s*%", "%"),
    ("min_radius", rf"min(?:imum|\.)?\s+(?:horizontal\s+)?radius\s*(?:is|of|:|=|-)?\s*{NUM}\s*m\b", "m"),
    ("thickness_bc", rf"\bBC\s*{NUM}\s*mm", "mm"),
    ("thickness_dbm", rf"\bDBM\s*{NUM}\s*mm", "mm"),
    ("thickness_wmm", rf"\bWMM\s*{NUM}\s*mm", "mm"),
    ("thickness_gsb", rf"\bGSB\s*{NUM}\s*mm", "mm"),
]
CITATION = re.compile(r"\bIRC\s*[:\-]?\s*(SP\s*[:\-]?\s*)?(\d{1,3})\s*[-:–]\s*((?:19|20)\d{2})\b", re.I)
DATE = r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})"
TENDER_DATES = {"dpr_approval": rf"DPR\s+approved\s+on\s*:?\s*{DATE}", "sanction": rf"Administrative\s+sanction(?:ed)?\s+on\s*:?\s*{DATE}",
                "tender_issue": rf"Tender\s+issued\s+on\s*:?\s*{DATE}", "bid_due": rf"Bid\s+due\s+date\s*:?\s*{DATE}",
                "award": rf"Award(?:ed)?\s+(?:date|on)\s*:?\s*{DATE}"}
TCS = re.compile(rf"(TCS-[\w]+)\b.{{0,160}}?paved\s+width\s+{NUM}\s*m.{{0,60}}?granular\s+width\s+{NUM}\s*m.{{0,60}}?length\s+{NUM}\s*km", re.I | re.S)


def money_to_inr(num: str, unit: str | None) -> float:
    v = float(num.replace(",", ""))
    u = (unit or "").lower()
    if u.startswith("cr"):
        return v * 1e7
    if u.startswith("lakh") or u.startswith("lac"):
        return v * 1e5
    return v


def candidates_from_page(doc: str, page: int, text: str, provenance: str) -> list[dict]:
    out = []
    flat = re.sub(r"[ \t]+", " ", text)
    for attr, rx, unit in PATTERNS:
        for m in re.finditer(rx, flat, re.I):
            raw = m.group(1)
            value = money_to_inr(raw, m.group(2) if m.lastindex and m.lastindex >= 2 else None) if unit == "INR" else float(raw.replace(",", ""))
            out.append({"entity": "project", "attribute": attr, "value": value, "unit": unit, "raw_number": raw,
                        "quote": m.group(0).strip(), "page": page, "document": doc, "method": "rule", "provenance": provenance})
    return out


def _date(m) -> date | None:
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def extract_structured(project: Project) -> None:
    """Non-numeric-fact extraction: DPR id, milestone date, citations, TCS schedule, tender record."""
    tender: Tender | None = None
    for d in project.documents:
        if d.kind not in ("dpr_pdf", "dpr_text"):
            continue
        for p in d.pages:
            src = lambda q: SourceRef(document=d.name, page=p.number, quote=q[:200], provenance=d.provenance)  # noqa: E731
            if project.dpr_id is None and (m := re.search(r"DPR\s+ID\s*:\s*([\w-]+)", p.text)):
                project.dpr_id = m.group(1)
            if project.milestone_date is None and (m := re.search(rf"Date\s+of\s+DPR\s*:?\s*{DATE}", p.text, re.I)):
                project.milestone_date = _date(m)
            for m in CITATION.finditer(p.text):
                std = f"IRC:SP:{int(m.group(2))}" if m.group(1) else f"IRC:{int(m.group(2))}"
                project.citations.append(Citation(standard=std, year=int(m.group(3)), raw=m.group(0), source=src(m.group(0))))
            for m in TCS.finditer(p.text):
                project.meta.setdefault("tcs_types", []).append({
                    "name": m.group(1), "paved_width": float(m.group(2)), "granular_width": float(m.group(3)),
                    "length_km": float(m.group(4)), "source": src(re.sub(r"\s+", " ", m.group(0))).model_dump()})
            if (m := re.search(r"Tender\s+ID\s*:\s*([\w-]+)(?:\s*\(linked\s+DPR\s+ID\s*:\s*([\w-]+)\))?", p.text, re.I)):
                tender = tender or Tender(tender_id=m.group(1), dpr_id=m.group(2))
                tender.value_sources["link"] = src(m.group(0))
            if tender is None and not any(re.search(rx, p.text, re.I) for rx in TENDER_DATES.values()):
                continue
            tender = tender or Tender(tender_id="UNSPECIFIED", dpr_id=None)
            for key, rx in TENDER_DATES.items():
                if key not in tender.dates and (m := re.search(rx, p.text, re.I)) and (dt := _date(m)):
                    tender.dates[key] = dt
                    tender.date_sources[key] = src(m.group(0))
            for key, rx in (("estimate", rf"Estimated\s+cost\s+put\s+to\s+tender\s*:?\s*{MONEY}"), ("award", rf"Award\s+value\s*:?\s*{MONEY}")):
                if (m := re.search(rx, p.text, re.I)):
                    v = money_to_inr(m.group(1), m.group(2))
                    setattr(tender, "estimate_inr" if key == "estimate" else "award_inr", v)
                    tender.value_sources[key] = src(m.group(0))
            if (m := re.search(r"turnover\s+of\s+([\d.]+)\s+times\s+the\s+estimated\s+cost", p.text, re.I)):
                tender.turnover_multiple = float(m.group(1))
                tender.criteria_source = src(m.group(0))
    if tender is not None:
        for row in project.meta.get("bidder_rows", []):
            cells = row["cells"]
            if len(cells) >= 5 and str(cells[0]) == tender.tender_id:
                from app.engine.ingest.pack import parse_amount

                tender.bidders.append(Bidder(name=str(cells[1]), turnover_inr=parse_amount(cells[2]), bid_value_inr=parse_amount(cells[3]),
                                             awarded=str(cells[4]).strip().lower() in ("yes", "y", "true", "1"),
                                             source=SourceRef(**row["source"])))
        project.tenders.append(tender)


SUMMARY_LABELS = [(r"project\s+length", "length", "km"), (r"revised\s+total\s+project\s+cost|current\s+cost", "current_cost", "INR"),
                  (r"^\s*total\s+project\s+cost", "total_project_cost", "INR")]


def candidates_from_summary(project: Project) -> list[dict]:
    from app.engine.ingest.pack import parse_amount

    out = []
    for row in project.meta.get("summary_rows", []):
        for rx, attr, unit in SUMMARY_LABELS:
            if re.search(rx, row["label"], re.I):
                v = parse_amount(row["value"])
                if v is None:
                    continue
                src = row["source"]
                if unit == "km" and re.search(r"\(m\)|metre", row["label"], re.I):
                    v /= 1000.0
                out.append({"entity": row.get("entity", "project"), "attribute": attr, "value": v, "unit": unit, "raw_number": row["value"],
                            "quote": src["quote"], "page": None, "document": src["document"], "sheet": src["sheet"],
                            "row": src["row"], "cell": src.get("cell"), "method": "table", "provenance": src["provenance"]})
    return out


def to_fact(c: dict) -> Fact:
    return Fact(entity=c["entity"], attribute=c["attribute"], value=float(c["value"]), unit=c["unit"], method=c.get("method", "rule"),
                source=SourceRef(document=c["document"], page=c.get("page"), sheet=c.get("sheet"), row=c.get("row"),
                                 cell=c.get("cell"), quote=c.get("quote"), provenance=c.get("provenance", "SYNTHETIC")))


ATTRS_UNITS = {attr: unit for attr, _rx, unit in PATTERNS}
