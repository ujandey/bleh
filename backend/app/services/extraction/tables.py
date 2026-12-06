"""Typed parsing of extracted tables (pure functions, unit-tested).

PDF table extraction frequently produces spacer columns and header/data misalignment, so data rows are
interpreted by *token order* against the ordered semantic slots found in the header (e.g. From, To,
LHS, RHS, Width, Total). Every parsed value keeps its (row, col) so evidence can highlight the cell."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.services.normalization.chainage import CHAINAGE_TOKEN, safe_parse_chainage
from app.services.normalization.numbers import parse_number

TCS_LABEL = re.compile(r"\bTCS[- ]?(\d{1,2}[A-Z]?)\b", re.I)
SPAN_RX = re.compile(r"(\d+)\s*[x×X]\s*(\d+(?:\.\d+)?)")
DASH = {"-", "–", "—", ""}


@dataclass
class Cell:
    row: int
    col: int
    text: str


@dataclass
class SegmentRow:
    row_index: int
    sr: str | None
    from_m: float
    to_m: float
    from_cell: Cell
    to_cell: Cell
    existing_from_m: float | None = None
    existing_to_m: float | None = None
    slots: dict[str, float | None] = field(default_factory=dict)
    slot_cells: dict[str, Cell] = field(default_factory=dict)
    label: str | None = None  # e.g. TCS-8A
    description: str | None = None
    raw: list[str] = field(default_factory=list)

    @property
    def span_m(self) -> float:
        return self.to_m - self.from_m


@dataclass
class TotalRow:
    row_index: int
    label: str
    values: dict[str, float | None]
    cells: dict[str, Cell]
    raw: list[str]


@dataclass
class SegmentTable:
    header_slots: list[str]
    length_unit: str  # "m" or "km"
    rows: list[SegmentRow]
    totals: list[TotalRow]
    has_existing_pair: bool = False
    unit_inferred: bool = False


SLOT_KEYWORDS = [
    ("separator", r"separator"), ("lhs", r"\blhs\b"), ("rhs", r"\brhs\b"),
    ("width", r"width|shyness"), ("total", r"total"), ("length", r"length"),
]


def _is_dash(s: str) -> bool:
    return s.strip() in DASH


def header_rows_count(rows: list[list[str]]) -> int:
    for i, r in enumerate(rows):
        joined = " ".join(r)
        if CHAINAGE_TOKEN.search(joined) or (r and re.fullmatch(r"\d{1,3}\.?", (r[0] or "").strip()) and
                                             any(parse_number(c) for c in r[1:])):
            return i
    return len(rows)


def _ordered_slots(header: list[list[str]]) -> list[str]:
    """Collect semantic slots in column order from the header rows."""
    ncols = max((len(r) for r in header), default=0)
    found: list[tuple[int, int, str]] = []
    for c in range(ncols):
        col_text = " ".join((r[c] if c < len(r) else "") for r in header).lower()
        for prio, (slot, rx) in enumerate(SLOT_KEYWORDS):
            if re.search(rx, col_text):
                found.append((c, prio, slot))
                break  # one semantic slot per column (e.g. "Separator Width" is the separator column only)
    found.sort()
    slots: list[str] = []
    for _, _, s in found:
        if s not in slots:
            slots.append(s)
    # a bare "length" slot is redundant when LHS/RHS exist (it is the group header)
    if "length" in slots and ("lhs" in slots or "rhs" in slots):
        slots.remove("length")
    return slots


def parse_segment_table(rows: list[list[str]]) -> SegmentTable | None:
    """Tables with From/To chainage columns (TCS schedule, service roads, drains, lane config...)."""
    if not rows:
        return None
    h = header_rows_count(rows)
    header = rows[:h]
    head_text = " ".join(" ".join(r) for r in header).lower()
    if not (re.search(r"\bfrom\b", head_text) and re.search(r"\bto\b", head_text)):
        return None
    slots = _ordered_slots(header)
    length_unit = "m"
    ncols_h = max((len(r) for r in header), default=0)
    for c in range(ncols_h):
        col_text = " ".join((r[c] if c < len(r) else "") for r in header).lower()
        if "length" in col_text and re.search(r"\(\s*km\s*\)|(?<![a-z])km(?![a-z])", col_text):
            length_unit = "km"
    if re.search(r"length\s*\(\s*km", head_text):
        length_unit = "km"
    has_existing = "existing" in head_text and "design" in head_text
    out = SegmentTable(header_slots=slots, length_unit=length_unit, rows=[], totals=[], has_existing_pair=has_existing)
    for ri in range(h, len(rows)):
        r = rows[ri]
        cells = [Cell(ri, ci, (t or "").strip()) for ci, t in enumerate(r)]
        nonempty = [c for c in cells if c.text]
        if not nonempty:
            continue
        first = nonempty[0].text
        chain_cells = [c for c in nonempty if CHAINAGE_TOKEN.fullmatch(c.text.replace(" ", "")) or
                       (CHAINAGE_TOKEN.search(c.text) and len(c.text) < 40)]
        if re.match(r"^(sub\s*)?total", first, re.I) and len(chain_cells) < 2:
            vals: dict[str, float | None] = {}
            vcells: dict[str, Cell] = {}
            nums = [c for c in nonempty[1:] if parse_number(c.text) is not None]
            if len(nums) == 1:
                vals["total"] = parse_number(nums[0].text).value
                vcells["total"] = nums[0]
            else:
                tail_slots = [s for s in slots if s != "width"]
                for s, c in zip(tail_slots, nums):
                    vals[s] = parse_number(c.text).value
                    vcells[s] = c
            out.totals.append(TotalRow(ri, first, vals, vcells, [c.text for c in cells]))
            continue
        if len(chain_cells) < 2:
            continue
        sr = first if re.fullmatch(r"\d{1,4}\.?", first) else None
        pairs = chain_cells[:4] if has_existing and len(chain_cells) >= 4 else chain_cells[:2]
        try:
            if len(pairs) == 4:
                ex_f, ex_t = safe_parse_chainage(pairs[0].text), safe_parse_chainage(pairs[1].text)
                f_m, t_m = safe_parse_chainage(pairs[2].text), safe_parse_chainage(pairs[3].text)
                fcell, tcell = pairs[2], pairs[3]
            else:
                ex_f = ex_t = None
                f_m, t_m = safe_parse_chainage(pairs[0].text), safe_parse_chainage(pairs[1].text)
                fcell, tcell = pairs[0], pairs[1]
        except Exception:
            continue
        if f_m is None or t_m is None:
            continue
        seg = SegmentRow(ri, sr, f_m, t_m, fcell, tcell, ex_f, ex_t, raw=[c.text for c in cells])
        after = [c for c in cells if c.col > pairs[-1].col and c.text]
        tokens: list[Cell] = []
        for c in after:
            m = TCS_LABEL.search(c.text)
            if m and seg.label is None:
                seg.label = f"TCS-{m.group(1).upper()}"
                continue
            if _is_dash(c.text) or parse_number(c.text) is not None and not re.search(r"[a-z]{4,}", c.text, re.I):
                tokens.append(c)
            elif len(c.text) > 6 and seg.description is None:
                seg.description = c.text
        for s, c in zip(slots, tokens):
            seg.slots[s] = None if _is_dash(c.text) else parse_number(c.text).value
            seg.slot_cells[s] = c
        out.rows.append(seg)
    if not out.rows:
        return None
    if out.length_unit == "m":  # data-driven unit inference: lengths printed in km under an ambiguous header
        lens = [(r.slots.get("length"), r.span_m) for r in out.rows if r.slots.get("length") is not None and r.span_m > 0]
        if lens and sum(1 for v, sp in lens if abs(v * 1000 - sp) <= 1.0) >= max(2, 0.6 * len(lens)) and \
                sum(1 for v, sp in lens if abs(v - sp) <= 0.5) == 0:
            out.length_unit = "km"
            out.unit_inferred = True
    return out


@dataclass
class StructureRow:
    row_index: int
    chainage_m: float
    chainage_text: str
    chainage_system: str  # design|existing
    chainage_cell: Cell
    span_text: str | None
    n_spans: int | None
    span_m: float | None
    stated_total_m: float | None
    vertical_clearance_m: float | None
    type_hint: str | None
    raw: list[str]
    keyword_hint: str | None = None


def parse_structure_table(rows: list[list[str]]) -> list[StructureRow]:
    h = header_rows_count(rows)
    header_text = " ".join(" ".join(r) for r in rows[:h]).lower()
    out: list[StructureRow] = []
    # find column indices by header keyword (best effort; tokens used as fallback)
    ncols = max(len(r) for r in rows) if rows else 0
    col_text = [" ".join((r[c] if c < len(r) else "") for r in rows[:h]).lower() for c in range(ncols)]
    vc_cols = [i for i, t in enumerate(col_text) if "vertical" in t]
    total_cols = [i for i, t in enumerate(col_text) if "total" in t and "length" in t or "total proposed length" in t]
    type_cols = [i for i, t in enumerate(col_text) if "structure type" in t or t.strip() == "structure" or
                 re.search(r"\bstructure\b", t) and "super" not in t]
    for ri in range(h, len(rows)):
        r = [(c or "").strip() for c in rows[ri]]
        joined = " | ".join(r)
        toks = CHAINAGE_TOKEN.findall(joined)
        if len(toks) != 1:
            continue
        ch = safe_parse_chainage(toks[0])
        if ch is None:
            continue
        ci = next(i for i, c in enumerate(r) if CHAINAGE_TOKEN.search(c))
        system = "existing" if re.search(r"existing", r[ci], re.I) else "design"
        # span arrangement: "3 x 35.35", or split across cells "3 | x | 35.35"
        span_text = None
        n_sp = sp = None
        span_cols = [i for i, t in enumerate(col_text) if re.search(r"span|nos\.?|opening", t) and "width" not in t
                     and "vertical" not in t]
        if span_cols:
            stop = next((i for i, t in enumerate(col_text) if i > span_cols[0] and re.search(
                r"total|vent|width|vertical|type|skew|clearance|crossing", t) and i not in span_cols), len(r))
            region = r[span_cols[0]:stop]
        else:
            region = r[ci + 1:]
        compact = " ".join(c for c in region if c)
        compact = re.sub(r"\s*\|\s*", " ", compact)
        m = SPAN_RX.search(re.sub(r"(\d+)\s+x\s+(\d)", r"\1 x \2", compact))
        multi = re.findall(r"(\d+)\s*[x×X]\s*(\d+(?:\.\d+)?)", compact)
        if multi:
            span_text = " + ".join(f"{a} x {b}" for a, b in multi)
            n_sp, sp = int(multi[0][0]), float(multi[0][1])
        elif m:
            span_text = f"{m.group(1)} x {m.group(2)}"
            n_sp, sp = int(m.group(1)), float(m.group(2))
        stated_total = None
        for tc in total_cols:
            if tc < len(r) and parse_number(r[tc]) is not None and not SPAN_RX.search(r[tc]):
                stated_total = parse_number(r[tc]).value
        vc = None
        for vcol in vc_cols:
            if vcol < len(r) and parse_number(r[vcol]) is not None:
                vc = parse_number(r[vcol]).value
        type_hint = None
        for tcol in type_cols:
            if tcol < len(r) and r[tcol] and not CHAINAGE_TOKEN.search(r[tcol]):
                type_hint = r[tcol]
        keyword_hint = None
        for c in r:
            if re.search(r"bridge|vup|lvup|pup|flyover|viaduct|culvert", c, re.I) and not CHAINAGE_TOKEN.search(c):
                keyword_hint = c
                break
        out.append(StructureRow(ri, ch, toks[0], system, Cell(ri, ci, r[ci]), span_text, n_sp, sp, stated_total, vc,
                                type_hint, r, keyword_hint))
    _ = header_text
    return out


def span_total(span_text: str | None) -> float | None:
    if not span_text:
        return None
    parts = re.findall(r"(\d+)\s*[x×X]\s*(\d+(?:\.\d+)?)", span_text)
    if not parts:
        return None
    return sum(int(a) * float(b) for a, b in parts)


def column_total_checks(rows: list[list[str]]) -> list[dict[str, Any]]:
    """Generic: rows whose first non-empty cell starts with 'Total' are compared with the column sums of
    the numeric rows above them (until the previous total). Returns mismatches and matches."""
    results = []
    h = header_rows_count(rows)
    start = h
    for ri in range(h, len(rows)):
        r = [(c or "").strip() for c in rows[ri]]
        first = next((c for c in r if c), "")
        if not re.match(r"^total\b", first, re.I):
            continue
        for ci in range(len(r)):
            tv = parse_number(r[ci]) if r[ci] and not r[ci].lower().startswith("total") else None
            if tv is None:
                continue
            col_vals = []
            for rj in range(start, ri):
                rr = rows[rj]
                if ci < len(rr) and rr[ci] and parse_number(rr[ci]) is not None and not CHAINAGE_TOKEN.search(rr[ci]):
                    col_vals.append(parse_number(rr[ci]).value)
            head_txt = " ".join((rows[x][ci] if ci < len(rows[x]) else "") for x in range(h)).lower()
            if re.search(r"ch\.|chainage|km|%|year|cbr|no\.|sr", head_txt) or tv.value == 0:
                continue
            data_rows = [rows[rj] for rj in range(start, ri) if any((x or "").strip() for x in rows[rj])]
            if len(col_vals) < len(data_rows) or len(data_rows) < 3:
                continue  # only fully populated columns: partially filled columns are usually mis-aligned extraction
            if len(col_vals) >= 2:
                s = sum(col_vals)
                if s == 0 or not (0.2 <= tv.value / s <= 5):
                    continue  # magnitude guard: a total 5x off is almost always a column mis-alignment in extraction
                results.append({"row": ri, "col": ci, "stated": tv.value, "computed": s, "n": len(col_vals),
                                "precision": tv.precision, "ok": abs(s - tv.value) <= max(tv.precision, 1e-6) * len(col_vals) / 2 + 1e-6})
        start = ri + 1
    return results


# ---------------------------------------------------------------------------------------------
PARTIAL_COVERAGE_RX = re.compile(r"wall|barrier|guard ?rail|drain|crash|fence|kerb|lighting|plantation|footpath|"
                                 r"traffic management|work zone|overlay|crust|bituminous mix", re.I)
FULL_COVERAGE_RX = re.compile(r"tcs|cross[- ]section|service road|slip road|connecting road|separator|bypass|"
                              r"realign|lane configuration|land use|existing (lane|carriageway)|curve", re.I)


def table_kind(heading: str | None, rows: list[list[str]]) -> str:
    head = " ".join(" ".join(r) for r in rows[:header_rows_count(rows)])
    text = f"{heading or ''} {head}"
    if re.search(r"junction|intersection", text, re.I):
        return "junction"
    if PARTIAL_COVERAGE_RX.search(heading or ""):
        return "partial_coverage"
    if FULL_COVERAGE_RX.search(text):
        return "full_coverage"
    return "unknown"


def header_signature(rows: list[list[str]]) -> str:
    h = header_rows_count(rows)
    sig = " ".join(" ".join(r) for r in rows[:h]).lower()
    return re.sub(r"[^a-z]+", "", sig)[:200]


def first_sr(rows: list[list[str]]) -> int | None:
    h = header_rows_count(rows)
    for r in rows[h:]:
        for c in r:
            c = (c or "").strip()
            if c:
                return int(c.rstrip(".")) if re.fullmatch(r"\d{1,4}\.?", c) else None
    return None


def last_sr(rows: list[list[str]]) -> int | None:
    h = header_rows_count(rows)
    for r in reversed(rows[h:]):
        c = next(((x or "").strip() for x in r if (x or "").strip()), "")
        if re.fullmatch(r"\d{1,4}\.?", c):
            return int(c.rstrip("."))
    return None


def group_continuations(tables: list[Any]) -> list[list[Any]]:
    """Group ExtractedTable-like objects (attrs: page_no, rows, heading) that continue across pages.
    A table continues the previous one if it is on the same/next page, its header signature matches
    (or it has no header) and its serial numbers continue."""
    groups: list[list[Any]] = []
    for t in sorted(tables, key=lambda x: (x.page_no, getattr(x, "table_index", getattr(x, "index", 0)))):
        if groups:
            prev = groups[-1][-1]
            fs, ls = first_sr(t.rows), last_sr(prev.rows)
            h_t, h_p = header_rows_count(t.rows), header_rows_count(prev.rows)
            same_head = (h_t == 0 or header_signature(t.rows) == header_signature(prev.rows)
                         or _ordered_slots(t.rows[:h_t]) == _ordered_slots(prev.rows[:h_p]))
            if (t.page_no - prev.page_no) in (0, 1) and fs is not None and ls is not None and fs == ls + 1 and same_head:
                groups[-1].append(t)
                continue
        groups.append([t])
    return groups


def group_rows(grp: list[Any]) -> list[tuple[Any, list[list[str]], int]]:
    """For a continuation group, return (table, rows_with_header, header_offset) so tables on following
    pages without a repeated header are parsed with the first table's header. header_offset is the number
    of prepended header rows (subtract it from parsed row indices to address the original table)."""
    out = []
    head = grp[0].rows[:header_rows_count(grp[0].rows)]
    for i, t in enumerate(grp):
        if i > 0 and header_rows_count(t.rows) == 0:
            out.append((t, head + t.rows, len(head)))
        else:
            out.append((t, t.rows, 0))
    return out
