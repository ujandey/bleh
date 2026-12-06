"""Deterministic semantic extraction: turns page text and tables into typed, source-referenced claims.

Every claim records: document, page, location reference, raw text, raw value, normalised value,
unit, method and a *heuristic* confidence (method prior, not a calibrated probability).
If a pattern is ambiguous the claim is still stored with needs_review=True — never silently dropped."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.services.extraction.content import DocumentContent, PageData, TableData
from app.services.extraction.tables import (
    group_continuations, group_rows, header_rows_count, parse_segment_table, parse_structure_table, span_total, table_kind,
)
from app.services.extraction.vocab import match_cost_head, match_layer, match_structure_type
from app.services.normalization.chainage import safe_parse_chainage
from app.services.normalization.numbers import parse_number

_WS = re.compile(r"\s+")


@dataclass
class ClaimDraft:
    entity_key: str
    parameter: str
    raw_text: str
    raw_value: str | None
    normalized_value: float | None
    unit: str | None
    normalized_unit: str | None
    page_no: int | None
    method: str
    confidence: float
    location_ref: str | None = None
    bbox: list[float] | None = None
    precision: float | None = None
    value_text: str | None = None
    needs_review: bool = False
    is_derived: bool = False
    notes: str | None = None
    search_text: str | None = None  # string to locate on the page for highlighting
    attrs: dict[str, Any] = field(default_factory=dict)


def _flat(text: str) -> str:
    return _WS.sub(" ", (text or "").replace(" | ", " ").replace("|", " ")).strip()


def _ctx(flat: str, start: int, before: int = 160) -> str:
    return flat[max(0, start - before):start].lower()


# ------------------------------------------------------------------------------- text patterns
@dataclass
class TextPattern:
    parameter: str
    regex: str
    unit: str  # raw unit of captured number
    to_canonical: float  # factor to canonical unit
    canonical_unit: str
    entity: str = "project"
    confidence: float = 0.9
    group: int = 1
    reject_context: str | None = None  # regex on preceding context that invalidates the match
    require_page: str | None = None


TEXT_PATTERNS: list[TextPattern] = [
    TextPattern("project.design_length", r"design length (?:of the proposed highway alignment )?(?:of road\s*)?(?:is\s*|=\s*)?(\d{1,3}\.\d{2,3})\s*km", "km", 1000, "m"),
    TextPattern("project.design_length", r"\bRoad Length\s+(\d{1,3}\.\d{2,3})\s*km", "km", 1000, "m", confidence=0.85),
    TextPattern("project.design_length", r"Total Length\s*[–-]\s*(\d{1,3}\.\d{2,3})\s*Km", "km", 1000, "m", confidence=0.8),
    TextPattern("project.existing_length", r"(?:over a length of|total length of the project corridor is approximately|total project length is approximately|Existing Length of (?:project Stretch|Road)\s*,?\s*(?:Km)?\s*=?)\s*(\d{1,3}\.\d{2,3})\s*km", "km", 1000, "m"),
    TextPattern("project.existing_length", r"\(length:\s*(\d{1,3}\.\d{2,3})\s*km\)", "km", 1000, "m", confidence=0.8),
    TextPattern("pavement.mcw_flexible.design_traffic", r"design traffic (?:of (?:minimum )?|is considered as )(\d{1,3}(?:\.\d+)?)\s*MSA", "msa", 1, "msa", reject_context=r"service road[^.]{0,60}$"),
    TextPattern("pavement.mcw_flexible.design_traffic", r"safe for (\d{1,3}(?:\.\d+)?)\s*MSA Design Traffic", "msa", 1, "msa", confidence=0.85),
    TextPattern("pavement.service_road.design_traffic", r"Service Road the Design Traffic is considered as (\d{1,3}(?:\.\d+)?)\s*MSA", "msa", 1, "msa"),
    TextPattern("traffic.present_pcu", r"present traffic volume[^.]{0,40}?(?<!above )(?<!below )(?<!than )(?<![\d,])(\d{1,3}(?:,\d{3})+|\d{4,6})\s*PCU", "pcu/day", 1, "pcu/day"),
    TextPattern("geometry.design_speed_min", r"design(?:ed)? (?:for )?(?:design )?speed of (?:at least|minimum)\s*(\d{2,3})\s*kmph", "km/h", 1, "km/h", confidence=0.85),
    TextPattern("geometry.design_speed_min", r"Design Speed\s+(\d{2,3})\s*[-–]\s*\d{2,3}\s*kmph", "km/h", 1, "km/h", confidence=0.85),
    TextPattern("toll.distance_from_preceding", r"(\d{1,3}\.\d{1,3})\s*km from preceding toll", "km", 1000, "m"),
    TextPattern("toll.distance_from_preceding", r"distance between this toll plaza and[^.]{0,90}?(?:will be|is)\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("road.service_road.total_length", r"Service Road\s*=\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("road.slip_road.total_length", r"Slip Road\s*=\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("alignment.realignment.length", r"Realignment\s*[–-]\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("alignment.bypass.length", r"Bypass\s*[–-]\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("alignment.curve_improvement.length", r"Curve Improvement\s*[–-]\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("alignment.reconstruction.length", r"Reconstruction\s*[–-]\s*(\d{1,3}\.\d{1,3})\s*km", "km", 1000, "m"),
    TextPattern("alignment.realignment_bypass.total_length", r"Total Length of Realignment/\s*Greenfield Bypass \(km\)\s*(\d{1,3}\.\d{1,3})", "km", 1000, "m"),
]

_COUNT_TYPES = {
    "major bridges": "major_bridge", "minor bridges": "minor_bridge", "vup": "vup", "lvup": "lvup", "pup": "pup",
    "svup": "svup", "box culverts": "box_culvert", "box culvert": "box_culvert", "pipe culverts": "pipe_culvert",
    "pipe culvert": "pipe_culvert", "flyovers": "flyover", "flyover": "flyover", "toll plaza": "toll_plaza",
    "viaduct": "viaduct", "viaducts": "viaduct", "foot over bridges": "fob", "curve improvements": "curve_improvement",
}
_COUNT_RX = [
    re.compile(r"No\. of (Major Bridges|Minor Bridges|Box Culverts?|Pipe Culverts?)\s+(\d{1,3})"),
    re.compile(r"(Major Bridges|Minor Bridges|Box Culvert|Pipe Culvert)\s*=\s*(\d{1,3})\s*Nos"),
    re.compile(r"\b(Major Bridges|Minor Bridges|LVUP|SVUP|VUP|PUP|Box Culverts|Pipe Culverts|Flyovers?|Toll Plaza|Viaducts?|Foot Over Bridges|Curve Improvements)\s+(\d{1,3})\s*(?:Nos\.?|Locations|No\.|\()"),
    re.compile(r"\b(Major Bridges|Minor Bridges|Box Culvert|Pipe Culvert)\s*Total\s*=\s*(\d{1,3})"),
    re.compile(r"\b(LVUP|SVUP|VUP|PUP)\s*[–-]\s*(\d{1,3})\s*Nos"),
]
# word-boundary written as lookarounds (robust to tooling that mangles backslash-b escapes)
_COUNT_RX[0] = re.compile(r"No\. of (Major Bridges|Minor Bridges|Box Culverts?|Pipe Culverts?)\s+(\d{1,3})(?![0-9])")
_COUNT_RX[1] = re.compile(r"(?<![A-Za-z])(Major Bridges|Minor Bridges|Box Culvert|Pipe Culvert)\s*=\s*(\d{1,3})\s*Nos")


_SCOPE_RX = re.compile(r"service roads?|slip roads?|main carriageway", re.I)


def pavement_scope_states(content: DocumentContent) -> dict[int, str]:
    """Section state at the START of each page: the most recently mentioned of 'service road' vs
    'main carriageway' in document order (reports describe MCW then service-road designs)."""
    state, out = "mcw_flexible", {}
    for p in content.pages:
        out[p.page_no] = state
        hits = _SCOPE_RX.findall(p.text or "")
        if hits:
            state = "mcw_flexible" if hits[-1].lower().startswith("main") else "service_road"
    return out


def _scope_at(state_at_start: str, text_before: str) -> str:
    hits = _SCOPE_RX.findall(text_before or "")
    if hits:
        return "mcw_flexible" if hits[-1].lower().startswith("main") else "service_road"
    return state_at_start


def extract_text_claims(content: DocumentContent, doc_type: str | None = None) -> list[ClaimDraft]:
    out: list[ClaimDraft] = []
    seen: set[tuple] = set()
    scope_states = pavement_scope_states(content)
    for page in content.pages:
        flat = _flat(page.text)
        if not flat:
            continue
        for pat in TEXT_PATTERNS:
            for m in re.finditer(pat.regex, flat, re.I):
                ctx = _ctx(flat, m.start())
                if pat.reject_context and re.search(pat.reject_context, ctx, re.I):
                    continue
                raw = m.group(pat.group)
                num = parse_number(raw)
                if num is None:
                    continue
                param = pat.parameter
                if param.startswith("pavement.mcw_flexible"):
                    if doc_type == "PAVEMENT_DESIGN_REPORT":
                        scope = _scope_at(scope_states[page.page_no], flat[:m.start()])
                    else:  # only the local sentence decides outside section-structured design reports
                        scope = _scope_at("mcw_flexible", flat[max(0, m.start() - 120):m.start()].split(". ")[-1])
                    param = param.replace("mcw_flexible", scope)
                key = (param, round(num.value, 6), page.page_no)
                if key in seen:
                    continue
                seen.add(key)
                out.append(ClaimDraft(
                    entity_key=pat.entity, parameter=param, raw_text=m.group(0)[:300], raw_value=raw,
                    normalized_value=num.value * pat.to_canonical, unit=pat.unit, normalized_unit=pat.canonical_unit,
                    precision=num.precision * pat.to_canonical, page_no=page.page_no, method="text.regex",
                    confidence=pat.confidence * (page.ocr_confidence or 1.0), search_text=m.group(0)[:60],
                    location_ref=_loc(content, page), needs_review=bool(page.is_scanned)))
        # design chainage range "Design Ch. 116+670 to Design Ch. 172+900" (repeated headers: once per doc)
        for m in re.finditer(r"Design\s*Ch(?:ainage)?\.?\s*(?:km\s*)?(\d{2,4}\+\d{3})\s*to\s*(?:Design\s*Ch(?:ainage)?\.?\s*)?(?:km\s*)?(\d{2,4}\+\d{3})", flat, re.I):
            if re.search(r"(between|from|stretch|location)\s*$", _ctx(flat, m.start(), 20)):
                continue
            a, b = safe_parse_chainage(m.group(1)), safe_parse_chainage(m.group(2))
            if a is None or b is None:
                continue
            for param, raw, val in (("project.design_start_chainage", m.group(1), a), ("project.design_end_chainage", m.group(2), b)):
                key = (param, val)
                if key in seen:
                    continue
                seen.add(key)
                out.append(ClaimDraft("project", param, m.group(0)[:200], raw, val, "chainage", "m", page.page_no,
                                      "text.regex", 0.9, location_ref=_loc(content, page), precision=1.0,
                                      search_text=raw))
        # Proposed-configuration rows can include location descriptions between the chainages.
        for m in re.finditer(r"(\d{3}\+\d{3})\s*\([^)]{2,40}\)\s*(\d{3}\+\d{3})\s*\([^)]{2,40}\)\s*(\d{1,3}\.\d{3})", flat):
            a, b = safe_parse_chainage(m.group(1)), safe_parse_chainage(m.group(2))
            ln = parse_number(m.group(3))
            if a is None or b is None or ln is None:
                continue
            for param, raw, val, prec in (("project.design_start_chainage", m.group(1), a, 1.0),
                                          ("project.design_end_chainage", m.group(2), b, 1.0),
                                          ("project.design_length", m.group(3), ln.value * 1000, ln.precision * 1000)):
                key = (param, val, page.page_no)
                if key in seen:
                    continue
                seen.add(key)
                out.append(ClaimDraft("project", param, m.group(0)[:200], raw, val, "chainage" if "chainage" in param else "km",
                                      "m", page.page_no, "text.regex", 0.85, location_ref=_loc(content, page),
                                      precision=prec, search_text=raw))
        # existing chainage limits "from km 118/745 to km 175/100" / "Ch. 118+745 ... Ch. 175+100"
        for m in re.finditer(r"from km (\d{3}/\d{3}) to km (\d{3}/\d{3})", flat, re.I):
            for param, raw in (("project.existing_start_chainage", m.group(1)), ("project.existing_end_chainage", m.group(2))):
                val = safe_parse_chainage(raw)
                if val is not None and (param, val) not in seen:
                    seen.add((param, val))
                    out.append(ClaimDraft("project", param, m.group(0), raw, val, "chainage", "m", page.page_no,
                                          "text.regex", 0.85, location_ref=_loc(content, page), precision=1.0, search_text=raw))
        # structure counts
        for rx in _COUNT_RX:
            for m in rx.finditer(flat):
                ctx = _ctx(flat, m.start(), 400)
                existing = bool(re.search(r"\(existing\)|existing features|existing structures|the site includes|on the site", ctx))
                stype = _COUNT_TYPES.get(m.group(1).lower().rstrip("s") + "s") or _COUNT_TYPES.get(m.group(1).lower())
                if not stype:
                    continue
                n = int(m.group(2))
                prefix = "structure_existing" if existing else "structure"
                key = (f"{prefix}.{stype}.count", n, page.page_no)
                if key in seen:
                    continue
                seen.add(key)
                out.append(ClaimDraft("project", f"{prefix}.{stype}.count", m.group(0)[:200], m.group(2), float(n),
                                      "nos", "nos", page.page_no, "text.regex", 0.85, location_ref=_loc(content, page),
                                      precision=1.0, search_text=m.group(0)[:50]))
        # Traffic HS summary "HS-1 (32.4 km) 13794 ADT 18110 PCU/Day"
        for m in re.finditer(r"HS-(\d)\s*\(([\d.]+)\s*km\)\s*(\d{3,6})\s*ADT\s*(\d{3,6})\s*PCU/Day", flat, re.I):
            for param, raw in ((f"traffic.hs{m.group(1)}.adt", m.group(3)), (f"traffic.hs{m.group(1)}.pcu", m.group(4))):
                val = float(raw)
                if (param, val, page.page_no) in seen:
                    continue
                seen.add((param, val, page.page_no))
                out.append(ClaimDraft("project", param, m.group(0), raw, val, "nos", "nos" if "adt" in param else "pcu/day",
                                      page.page_no, "text.regex", 0.85, location_ref=_loc(content, page), precision=1.0,
                                      search_text=raw))
        # Forest diversion "35.3848 Ha of protected forest and 45.2631 Ha of reserved forest"
        for m in re.finditer(r"(\d+\.\d+)\s*Ha of protected forest and (\d+\.\d+)\s*Ha of reserved forest", flat, re.I):
            a, b = parse_number(m.group(1)), parse_number(m.group(2))
            out.append(ClaimDraft("project", "land.forest_area", m.group(0), f"{m.group(1)} + {m.group(2)}",
                                  (a.value + b.value) * 10000, "ha", "m2", page.page_no, "text.regex+sum", 0.75,
                                  location_ref=_loc(content, page), precision=1.0, is_derived=True,
                                  notes="sum of protected + reserved forest land to be diverted", search_text=m.group(1)))
        # Headline costs on summary pages: "Total Project Cost Rs. 1252.58 Cr."
        for m in re.finditer(r"(Total Project Cost|Civil Construction Cost \(excl\. taxes\)|Land Acquisition|Utilities Shifting)\s*(?:\([^)]*\))?\s*:?\s*(?:Rs\.?\s*)?(\d[\d,]*\.\d{1,2})\s*Cr", flat, re.I):
            head = match_cost_head(m.group(1))
            num = parse_number(m.group(2))
            if head and num:
                key = (head, num.value, page.page_no)
                if key not in seen:
                    seen.add(key)
                    out.append(ClaimDraft("project", head, m.group(0), m.group(2), num.value * 1e7, "Cr", "INR",
                                          page.page_no, "text.regex", 0.85, location_ref=_loc(content, page),
                                          precision=num.precision * 1e7, search_text=m.group(2)))
    return out


def _loc(content: DocumentContent, page: PageData, extra: str | None = None) -> str:
    if content.file_format == "pptx":
        base = f"Slide {page.page_no}"
    elif content.file_format in ("xlsx", "csv"):
        base = f"Sheet '{page.label}'"
    else:
        base = f"Page {page.page_no}" + (f" (printed {page.label})" if page.label and page.label != str(page.page_no) else "")
    return f"{base}{' · ' + extra if extra else ''}"


# ------------------------------------------------------------------------------- tables
def _structure_type_for(heading: str | None, rows: list[list[str]], type_hint: str | None,
                        keyword_hint: str | None = None) -> str | None:
    """Priority: explicit 'Structure type' column > table heading > keyword in row > generic culvert rule."""
    if type_hint:
        t = match_structure_type(type_hint)
        if t:
            return t
    t = match_structure_type(heading)
    if t:
        return t
    if keyword_hint and match_structure_type(keyword_hint):
        return match_structure_type(keyword_hint)
    head = " ".join(" ".join(r) for r in rows[:header_rows_count(rows)]).lower()
    if re.search(r"culvert", f"{heading or ''} {head}", re.I):
        return "box_culvert" if "vertical" in head or "clearance" in head else None
    return None


SEGMENT_TOTAL_PARAMS = [
    (r"service road", "road.service_road.total_length"),
    (r"slip road", "road.slip_road.total_length"),
]
SEGMENT_SUM_PARAMS = [
    (r"realignment", "alignment.realignment.length"),
    (r"bypass", "alignment.bypass.length"),
    (r"geometrics shall be improved|sharp curve|curve improvement", "alignment.curve_improvement.length"),
]


def extract_table_claims(content: DocumentContent, doc_type: str) -> tuple[list[ClaimDraft], dict[str, Any]]:
    out: list[ClaimDraft] = []
    stats: dict[str, Any] = {"structure_tables": 0, "segment_tables": 0, "unclassified_structure_tables": []}
    by_type: dict[tuple[str, str], dict[float, ClaimDraft]] = defaultdict(dict)
    groups = group_continuations(content.tables) if content.file_format not in ("xlsx", "csv") else [[t] for t in content.tables]
    for grp in groups:
        heading = grp[0].heading
        seg_rows, seg_totals = [], []
        for t, rows, off in group_rows(grp):
            kind = table_kind(heading, rows)
            st = parse_segment_table(rows)
            if st is not None:
                stats["segment_tables"] += 1
                seg_rows.extend((t, off, r, st.length_unit) for r in st.rows)
                seg_totals.extend((t, off, x) for x in st.totals)
                continue
            if kind == "junction":
                continue
            srows = parse_structure_table(rows)
            if srows and any(r.span_text for r in srows):
                stats["structure_tables"] += 1
                head_txt = " ".join(" ".join(r) for r in rows[:header_rows_count(rows)]).lower()
                page_txt = _flat(_page(content, t.page_no).text).lower()
                inventory = ("existing chainage" in head_txt and "design" not in head_txt) or "site includes" in page_txt
                for sr in srows:
                    stype = _structure_type_for(heading, rows, sr.type_hint, sr.keyword_hint)
                    if stype is None:
                        stats["unclassified_structure_tables"].append({"page": t.page_no, "heading": heading, "rows": len(srows)})
                        break
                    prefix = "structure_existing" if inventory else "structure"
                    system = "existing" if (inventory or sr.chainage_system == "existing") else "design"
                    ent = f"{'existing' if inventory else 'structure'}:{stype}:{'ex' if system == 'existing' else 'd'}{int(round(sr.chainage_m))}"
                    ri = sr.row_index - off
                    loc = _loc(content, _page(content, t.page_no), f"table '{(heading or '')[:60]}' row {ri + 1}")
                    bbox = _cell_bbox(t, ri, sr.chainage_cell.col)
                    attrs = {"structure_type": stype, "chainage_system": system, "span_text": sr.span_text}
                    c = ClaimDraft(ent, "structure.chainage", " | ".join(x for x in sr.raw if x)[:300], sr.chainage_text,
                                   sr.chainage_m, "chainage", "m", t.page_no, "table.row", 0.95, location_ref=loc,
                                   bbox=bbox, precision=1.0, search_text=sr.chainage_text, attrs=attrs)
                    by_type[(prefix, stype)][round(sr.chainage_m) + (0.5 if system == "existing" else 0)] = c
                    if inventory:
                        continue  # existing inventory rows: counted, not compared as proposed structures
                    out.append(c)
                    if sr.span_text:
                        out.append(ClaimDraft(ent, "structure.span_arrangement", c.raw_text, sr.span_text, span_total(sr.span_text),
                                              None, "m", t.page_no, "table.row", 0.9, location_ref=loc, bbox=bbox,
                                              value_text=sr.span_text, attrs=attrs, notes="normalized value = Σ n×span"))
                    if sr.stated_total_m is not None:
                        out.append(ClaimDraft(ent, "structure.total_length", c.raw_text, str(sr.stated_total_m), sr.stated_total_m,
                                              "m", "m", t.page_no, "table.row", 0.9, location_ref=loc, bbox=bbox,
                                              precision=0.01, attrs=attrs))
                    if sr.vertical_clearance_m is not None:
                        out.append(ClaimDraft(ent, "structure.vertical_clearance", c.raw_text, str(sr.vertical_clearance_m),
                                              sr.vertical_clearance_m, "m", "m", t.page_no, "table.row", 0.9,
                                              location_ref=loc, bbox=bbox, precision=0.1, attrs=attrs))
                continue
            out.extend(_cost_rows(content, t))
            out.extend(_pavement_rows(content, t))
            out.extend(_traffic_rows(content, t))
            out.extend(_land_rows(content, t))
        if doc_type in ("TECHNICAL_SCHEDULE", "DPR_MAIN_REPORT", "TCS_SCHEDULE", "OTHER"):
            out.extend(_segment_group_claims(content, heading, seg_rows, seg_totals))
    # derived counts per structure type (deduplicate locations within 30 m inside this document)
    for (prefix, stype), items in by_type.items():
        locs = sorted(items)
        clusters: list[list[float]] = []
        for ch in locs:
            if clusters and abs(ch - clusters[-1][-1]) <= 30 and (ch % 1) == (clusters[-1][-1] % 1):
                clusters[-1].append(ch)
            else:
                clusters.append([ch])
        first = items[locs[0]]
        out.append(ClaimDraft("project", f"{prefix}.{stype}.count", f"{len(clusters)} distinct locations listed",
                              str(len(clusters)), float(len(clusters)), "nos", "nos", first.page_no, "table.count", 0.9,
                              location_ref=f"{len(items)} table rows (first on {_loc(content, _page(content, first.page_no))})",
                              precision=1.0, is_derived=True, bbox=first.bbox,
                              notes="count of distinct chainages listed in structure tables (rows within 30 m merged)",
                              attrs={"chainages": locs}))
    return out, stats


def _segment_group_claims(content: DocumentContent, heading: str | None, seg_rows, seg_totals) -> list[ClaimDraft]:
    out: list[ClaimDraft] = []
    if not seg_rows or not heading:
        return out
    h = heading.lower()
    t0 = seg_rows[0][0]
    for rx, param in SEGMENT_TOTAL_PARAMS:
        if re.search(rx, h) and not re.search(r"drain|wall|barrier|separator|guard", h):
            for t, off, tot in seg_totals:
                v = tot.values.get("total")
                if v is not None:
                    cell = tot.cells["total"]
                    out.append(ClaimDraft("project", param, " | ".join(x for x in tot.raw if x)[:200], cell.text, v, "m", "m",
                                          t.page_no, "table.total_row", 0.9,
                                          location_ref=_loc(content, _page(content, t.page_no), f"'{heading[:60]}' total row"),
                                          bbox=_cell_bbox(t, tot.row_index - off, cell.col), precision=1.0, search_text=cell.text))
            break
    for rx, param in SEGMENT_SUM_PARAMS:
        if re.search(rx, h) and not re.search(r"nall?a|canal|drain|stream|wall", h):
            total = 0.0
            for t, off, r, unit in seg_rows:
                stated = r.slots.get("length")
                total += (stated * (1000 if unit == "km" else 1)) if stated is not None else r.span_m
            out.append(ClaimDraft("project", param, f"Σ lengths of {len(seg_rows)} rows in '{heading[:60]}'", f"{total:.0f}",
                                  total, "m", "m", t0.page_no, "table.segment_sum", 0.85, is_derived=True,
                                  location_ref=_loc(content, _page(content, t0.page_no), f"table '{heading[:60]}'"),
                                  bbox=list(t0.bbox) if t0.bbox else None, precision=1.0,
                                  notes="sum of stated lengths (or chainage spans where no length column)"))
            if param == "alignment.curve_improvement.length":
                out.append(ClaimDraft("project", "structure.curve_improvement.count", f"{len(seg_rows)} curve improvement rows",
                                      str(len(seg_rows)), float(len(seg_rows)), "nos", "nos", t0.page_no, "table.count", 0.9,
                                      is_derived=True, location_ref=_loc(content, _page(content, t0.page_no), f"table '{heading[:60]}'"),
                                      bbox=list(t0.bbox) if t0.bbox else None, precision=1.0))
            break
    return out


def _page(content: DocumentContent, page_no: int) -> PageData:
    for p in content.pages:
        if p.page_no == page_no:
            return p
    return PageData(page_no=page_no, text="")


def _cell_bbox(t: TableData, r: int, c: int) -> list[float] | None:
    try:
        cb = t.cell_bboxes[r][c] if t.cell_bboxes else None
        if cb:
            return list(cb)
    except (IndexError, TypeError):
        pass
    return list(t.bbox) if t.bbox else None


def _cost_unit(content: DocumentContent, t: TableData, cell: str) -> tuple[float, str] | None:
    head = " ".join(" ".join(r) for r in t.rows[:3]).lower() + " " + (t.heading or "").lower()
    page_text = _page(content, t.page_no).text.lower()
    if re.search(r"rs\.?\s*\d{1,3}(,\d{2}){2,}", cell.lower()):
        return 1.0, "Rs"
    if "(cr" in head or "in cr" in head or "amount (cr" in page_text or "(amount in crore)" in page_text:
        return 1e7, "Cr"
    if "amount (rs" in head:
        return 1.0, "Rs"
    return None


def _cost_rows(content: DocumentContent, t: TableData) -> list[ClaimDraft]:
    out = []
    head = " ".join(" ".join(r) for r in t.rows[:2]).lower()
    if "amount" not in head and not any(re.search(r"rs\.?\s*\d{1,3}(,\d{2}){2,}", " ".join(r).lower()) for r in t.rows[:4]):
        return out
    if re.search(r"normative|estimated|difference", head):
        return out
    for ri, r in enumerate(t.rows):
        cells = [(c or "").strip() for c in r]
        desc_idx = max(range(len(cells)), key=lambda i: len(re.sub(r"[^A-Za-z]", "", cells[i])), default=None)
        if desc_idx is None:
            continue
        desc = cells[desc_idx]
        head = match_cost_head(desc)
        if not head:
            continue
        amt_cells = [(i, c) for i, c in enumerate(cells) if i > desc_idx and parse_number(c) is not None
                     and not re.fullmatch(r"\d{1,2}", c)]
        if not amt_cells:
            continue
        i, cell = amt_cells[-1]
        unit = _cost_unit(content, t, cell)
        if unit is None:
            continue
        num = parse_number(cell)
        out.append(ClaimDraft("project", head, f"{desc} | {cell}"[:300], cell, num.value * unit[0], unit[1], "INR",
                              t.page_no, "table.cost_row", 0.9, location_ref=_loc(content, _page(content, t.page_no),
                                                                                  f"cost table row {ri + 1}"),
                              bbox=_cell_bbox(t, ri, i), precision=num.precision * unit[0], search_text=cell))
    return out


def _pavement_rows(content: DocumentContent, t: TableData) -> list[ClaimDraft]:
    head = " ".join(" ".join(r) for r in t.rows[:2]).lower()
    if not ("thickness" in head and ("pavement composition" in head or "layer" in head)):
        return []
    ctx = f"{t.heading or ''}".lower()
    page_text = _page(content, t.page_no).text.lower()
    if "toll" in ctx:
        scope = "toll_rigid" if "rigid" in ctx or "rigid" in head else "toll_flexible"
    elif "service road" in ctx or "slip road" in ctx or "crossroad" in ctx:
        scope = "service_road"
    elif "rigid" in head or "rigid" in ctx or "tcs-13" in ctx:
        scope = "mcw_rigid"
    elif content.file_format == "pdf" and _table_scope(content, t) == "service_road":
        scope = "service_road"
    else:
        scope = "mcw_flexible"
    out = []
    for ri, r in enumerate(t.rows):
        cells = [(c or "").strip() for c in r if (c or "").strip()]
        if not cells:
            continue
        layer = match_layer(cells[0])
        if not layer:
            continue
        nums = [(c, parse_number(c)) for c in cells[1:] if parse_number(c) is not None]
        if not nums:
            continue
        raw, num = nums[-1] if len(nums) > 1 and "particular" in head else nums[0]
        out.append(ClaimDraft(f"pavement:{scope}", f"pavement.{scope}.{layer}_thickness", " | ".join(cells)[:200], raw,
                              num.value, "mm", "mm", t.page_no, "table.pavement_row",
                              0.85 if scope == "mcw_flexible" else 0.75,
                              location_ref=_loc(content, _page(content, t.page_no), f"crust table '{(t.heading or '')[:50]}'"),
                              bbox=_cell_bbox(t, ri, 0), precision=num.precision, search_text=raw,
                              notes=f"scope inferred from heading/page context: {scope}"))
    return out


def _traffic_rows(content: DocumentContent, t: TableData) -> list[ClaimDraft]:
    head = " ".join(" ".join(r) for r in t.rows[:3]).lower()
    if head.count("homogeneous section") < 2:
        return []
    out = []
    for ri, r in enumerate(t.rows):
        cells = [(c or "").strip() for c in r if (c or "").strip()]
        if cells and re.match(r"total adt", cells[0], re.I):
            nums = [c for c in cells[1:] if not c.endswith("%") and parse_number(c) is not None]
            if len(nums) >= 4:
                for param, raw in (("traffic.hs1.adt", nums[0]), ("traffic.hs1.pcu", nums[1]),
                                   ("traffic.hs2.adt", nums[2]), ("traffic.hs2.pcu", nums[3])):
                    out.append(ClaimDraft("project", param, " | ".join(cells), raw, parse_number(raw).value, "nos",
                                          "pcu/day" if "pcu" in param else "nos", t.page_no, "table.traffic_total", 0.9,
                                          location_ref=_loc(content, _page(content, t.page_no), "traffic count table, 'Total ADT' row"),
                                          bbox=_cell_bbox(t, ri, 0), precision=1.0, search_text=raw))
    return out


def _land_rows(content: DocumentContent, t: TableData) -> list[ClaimDraft]:
    out = []
    for ri, r in enumerate(t.rows):
        cells = [(c or "").strip() for c in r]
        label = next((c for c in cells if re.search(r"[a-z]{4,}", c, re.I)), "")
        if re.fullmatch(r"forest land \(ha\)", label.strip(), re.I):
            nums = [c for c in cells if parse_number(c) is not None and c != label and not re.fullmatch(r"\d{1,2}", c)]
            if nums:
                raw = nums[-1]
                out.append(ClaimDraft("project", "land.forest_area", " | ".join(x for x in cells if x), raw,
                                      parse_number(raw).value * 10000, "ha", "m2", t.page_no, "table.row", 0.85,
                                      location_ref=_loc(content, _page(content, t.page_no), "land requirement table"),
                                      bbox=_cell_bbox(t, ri, 0), precision=parse_number(raw).precision * 10000,
                                      notes="'Total' column of forest land row", search_text=raw))
    return out


def extract_schedule_sums(content: DocumentContent) -> list[ClaimDraft]:
    """For contiguous, fully-labelled chainage schedules (e.g. a TCS schedule), derive the total length
    per cross-section label. A schedule qualifies only if >=10 rows, >=80% rows labelled and >=90% of
    consecutive rows contiguous (to_i == from_{i+1}) — drains/walls with gaps never qualify."""
    out: list[ClaimDraft] = []
    if content.file_format in ("xlsx", "csv"):
        return out
    for grp in group_continuations(content.tables):
        rows = []
        for t, trows, _off in group_rows(grp):
            st = parse_segment_table(trows)
            if st:
                rows.extend((t, r) for r in st.rows)
        if len(rows) < 10:
            continue
        labelled = sum(1 for _, r in rows if r.label)
        contiguous = sum(1 for (_, a), (_, b) in zip(rows, rows[1:]) if abs(a.to_m - b.from_m) < 0.5)
        if labelled / len(rows) < 0.8 or contiguous / max(len(rows) - 1, 1) < 0.9:
            continue
        sums: dict[str, float] = defaultdict(float)
        counts: dict[str, int] = defaultdict(int)
        for _, r in rows:
            if r.label:
                stated = r.slots.get("length")
                sums[r.label] += stated if stated is not None else r.span_m
                counts[r.label] += 1
        t0 = grp[0]
        for lbl, total in sorted(sums.items()):
            out.append(ClaimDraft(f"tcs:{lbl}", "tcs.total_length", f"Σ stated lengths of {counts[lbl]} rows labelled {lbl}",
                                  f"{total:.0f}", total, "m", "m", t0.page_no, "table.schedule_sum", 0.9,
                                  location_ref=_loc(content, _page(content, t0.page_no),
                                                    f"chainage schedule (pp. {grp[0].page_no}-{grp[-1].page_no})"),
                                  precision=1.0, is_derived=True, notes=f"derived from {counts[lbl]} schedule rows",
                                  bbox=list(t0.bbox) if t0.bbox else None))
        first, last = rows[0][1], rows[-1][1]
        out.append(ClaimDraft("project", "project.design_length", f"schedule covers {first.from_m:.0f} m to {last.to_m:.0f} m",
                              f"{last.to_m - first.from_m:.0f}", last.to_m - first.from_m, "m", "m", t0.page_no,
                              "table.schedule_extent", 0.85, location_ref=_loc(content, _page(content, t0.page_no),
                                                                              "chainage schedule extent"),
                              precision=1.0, is_derived=True, notes="last 'To' minus first 'From' of the schedule"))
    return out


def _table_scope(content: DocumentContent, t: TableData) -> str:
    states = pavement_scope_states(content)
    page = _page(content, t.page_no)
    top = t.bbox[1] if t.bbox else 1e9
    before = " ".join(b.text for b in page.blocks if b.bbox[3] <= top + 2)
    return _scope_at(states.get(t.page_no, "mcw_flexible"), before)
