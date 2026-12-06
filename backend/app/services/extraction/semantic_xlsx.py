"""Semantic extraction from cost-estimate / BOQ workbooks.

Recognised structures (by header text, not by sheet name):
* cost recapitulation sheets ("Description" + "Amount" + 'Total Civil Cost' / 'Total Project Cost' labels)
* BOQ abstract sheets (Quantity + Rate + Amount + Description columns)
* measurement sheets (Nos / Length / Width / Depth / Quantity) — followed through the abstract's formula
* typical-cross-section length summaries (TCS + Total length)
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.services.extraction.semantic import ClaimDraft
from app.services.extraction.vocab import match_cost_head, match_layer
from app.services.extraction.xlsx import WorkbookModel, addr, cell_ref
from app.services.normalization.numbers import parse_number

REF_RX = re.compile(r"(?:'([^']+)'|([A-Za-z0-9_\-\.\(\)]+))!\$?([A-Z]{1,3})\$?(\d+)")
TCS_RX = re.compile(r"^TCS[- ]?\d{1,2}[A-Z]?$", re.I)


def _s(v) -> str:
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    p = parse_number(v) if isinstance(v, str) and re.fullmatch(r"[\s\d,.\-]+", v or "") else None
    return p.value if p else None


@dataclass
class BOQDraft:
    sheet: str
    row: int
    sub_estimate: str | None
    item_no: str | None
    item_code: str | None
    description: str
    unit: str | None
    quantity: float | None
    rate: float | None
    amount: float | None
    quantity_ref: str | None
    amount_formula: str | None
    cell_refs: dict[str, str]


def find_header_row(sm, required: list[str], max_scan: int = 12) -> tuple[int, dict[str, int]] | None:
    for r in range(1, min(sm.max_row, max_scan) + 1):
        cols: dict[str, int] = {}
        for c in range(1, min(sm.max_col, 30) + 1):
            t = _s(sm.v(r, c)).lower()
            if not t:
                continue
            for key in ("quantity", "unit", "reference", "description", "rate", "amount", "per", "nos", "length",
                        "width", "depth", "tcs", "total length"):
                if key == "unit" and not t.startswith("unit"):
                    continue
                if key in t and key not in cols:
                    cols[key] = c
        if all(k in cols for k in required):
            return r, cols
    return None


def extract_workbook(wb: WorkbookModel, document_label: str) -> tuple[list[ClaimDraft], list[BOQDraft], dict[str, Any]]:
    claims: list[ClaimDraft] = []
    boq: list[BOQDraft] = []
    summary: dict[str, Any] = {"recap_sheets": [], "abstract_sheets": [], "tcs_sheets": [], "revision_columns": [],
                               "error_cells": {}}
    recap_names = [n for n in wb.order if _is_recap(wb.sheets[n])]
    for name in wb.order:
        sm = wb.sheets[name]
        errs = sm.errors()
        if errs:
            summary["error_cells"][name] = [addr(r, c) for r, c, _ in errs[:200]]
        if name in recap_names:
            entity = "project:epc" if "epc" in name.lower() and len(recap_names) > 1 else "project"
            c, rev = _recap(sm, entity)
            claims.extend(c)
            summary["recap_sheets"].append(name)
            if rev:
                summary["revision_columns"].append({"sheet": name, **rev})
            continue
        hdr = find_header_row(sm, ["quantity", "rate", "amount", "description"])
        if hdr:
            items = _abstract(sm, hdr)
            if items:
                boq.extend(items)
                summary["abstract_sheets"].append(name)
            continue
        hdr = find_header_row(sm, ["tcs"])
        if hdr and any(k in hdr[1] for k in ("total length", "length")):
            c, rows = _tcs_lengths(sm, hdr)
            summary["tcs_sheets"].append({"sheet": name, "old": "old" in name.lower(), "rows": rows})
            if "old" not in name.lower():
                claims.extend(c)
    claims.extend(_layer_thickness_from_measurements(wb, boq))
    return claims, boq, summary


def _is_recap(sm) -> bool:
    labels = " ".join(_s(sm.v(r, c)).lower() for r in range(1, min(sm.max_row, 80) + 1) for c in range(1, 4))
    return "total civil cost" in labels and "total project cost" in labels


def _recap(sm, entity: str) -> tuple[list[ClaimDraft], dict[str, Any] | None]:
    hdr = find_header_row(sm, ["description", "amount"])
    if not hdr:
        return [], None
    hr, cols = hdr
    amount_col = None
    old_cols: dict[str, int] = {}
    for c in range(1, sm.max_col + 1):
        t = _s(sm.v(hr, c)).lower()
        if t.startswith("amount") and "cr" not in t and amount_col is None:
            amount_col = c
        if t.startswith("old amount"):
            old_cols[_s(sm.v(hr, c))] = c
    if amount_col is None:
        amount_col = cols["amount"]
    desc_col = cols["description"]
    out = []
    rev_rows = []
    for r in range(hr + 1, sm.max_row + 1):
        desc = _s(sm.v(r, desc_col))
        val = _num(sm.v(r, amount_col))
        head = match_cost_head(desc)
        if not head or val is None:
            continue
        ref = cell_ref(sm.name, r, amount_col)
        out.append(ClaimDraft(entity, head, f"{desc} = {val:,.2f}", str(sm.v(r, amount_col)), val, "Rs", "INR",
                              sm.index, "xlsx.cell", 0.98, location_ref=ref, precision=1.0,
                              notes=f"formula: {sm.f(r, amount_col)}" if sm.f(r, amount_col) else None,
                              attrs={"sheet": sm.name, "row": r, "col": amount_col}))
        rev_rows.append({"row": r, "head": head, "description": desc, "current": val, "current_ref": ref,
                         "old": {lbl: _num(sm.v(r, c)) for lbl, c in old_cols.items()},
                         "old_refs": {lbl: cell_ref(sm.name, r, c) for lbl, c in old_cols.items()}})
    rev = {"columns": list(old_cols), "rows": rev_rows} if old_cols else None
    return out, rev


def _abstract(sm, hdr) -> list[BOQDraft]:
    hr, cols = hdr
    sub_est = None
    for r in range(1, hr):
        for c in range(1, 6):
            t = _s(sm.v(r, c))
            if "sub estimate" in t.lower():
                sub_est = t
    items = []
    for r in range(hr + 1, sm.max_row + 1):
        desc = _s(sm.v(r, cols["description"]))
        qty = _num(sm.v(r, cols["quantity"]))
        rate = _num(sm.v(r, cols["rate"]))
        amt = _num(sm.v(r, cols["amount"]))
        if not desc or len(desc) < 8 or (rate is None and amt is None):
            continue
        if re.match(r"^(total|say)", desc, re.I):
            continue
        unit = _s(sm.v(r, cols["unit"])) if "unit" in cols else None
        code = _s(sm.v(r, cols["reference"])) if "reference" in cols else None
        qf = sm.f(r, cols["quantity"])
        qref = None
        if qf:
            m = REF_RX.search(qf)
            if m:
                qref = f"'{m.group(1) or m.group(2)}'!{m.group(3)}{m.group(4)}"
        items.append(BOQDraft(
            sheet=sm.name, row=r, sub_estimate=sub_est, item_no=_s(sm.v(r, 1)) or None, item_code=code or None,
            description=desc, unit=unit or None, quantity=qty, rate=rate, amount=amt, quantity_ref=qref,
            amount_formula=sm.f(r, cols["amount"]),
            cell_refs={"quantity": addr(r, cols["quantity"]), "rate": addr(r, cols["rate"]),
                       "amount": addr(r, cols["amount"]), "description": addr(r, cols["description"])}))
    return items


def _tcs_lengths(sm, hdr) -> tuple[list[ClaimDraft], list[dict[str, Any]]]:
    hr, cols = hdr
    tcs_col = cols["tcs"]
    len_col = None
    for c in range(1, sm.max_col + 1):
        t = _s(sm.v(hr, c)).lower()
        if t in ("total length", "length (m)", "length"):
            len_col = c
            break
    if len_col is None:
        return [], []
    out, rows = [], []
    for r in range(hr + 1, sm.max_row + 1):
        lbl = _s(sm.v(r, tcs_col)).upper().replace(" ", "")
        val = _num(sm.v(r, len_col))
        if not TCS_RX.match(lbl) or val is None:
            continue
        rows.append({"label": lbl, "length_m": val, "ref": cell_ref(sm.name, r, len_col), "row": r})
        out.append(ClaimDraft(f"tcs:{lbl}", "tcs.total_length", f"{lbl} total length {val}", str(val), val, "m", "m",
                              sm.index, "xlsx.cell", 0.97, location_ref=cell_ref(sm.name, r, len_col), precision=1.0,
                              attrs={"sheet": sm.name, "row": r, "col": len_col}))
    labels = [r["label"] for r in rows]
    if len(rows) < 5 or len(set(labels)) != len(labels):
        return [], []  # not a one-row-per-TCS summary (e.g. per-location measurement sheets)
    return out, rows


def _layer_thickness_from_measurements(wb: WorkbookModel, boq: list[BOQDraft]) -> list[ClaimDraft]:
    out = []
    best: dict[str, BOQDraft] = {}
    for item in boq:
        if item.sub_estimate and "main carriageway" in item.sub_estimate.lower() and item.quantity:
            layer = match_layer(item.description[:80])
            if layer and (layer not in best or item.quantity > (best[layer].quantity or 0)):
                best[layer] = item
    for item in best.values():
        if not item.quantity_ref or not item.sub_estimate or "main carriageway" not in item.sub_estimate.lower():
            continue
        layer = match_layer(item.description[:80])
        if layer not in ("bc", "dbm", "wmm", "gsb"):
            continue
        m = REF_RX.search(item.quantity_ref)
        sheet = wb.sheet(m.group(1) or m.group(2)) if m else None
        if sheet is None:
            continue
        ref_row = int(m.group(4))
        hdr = find_header_row(sheet, ["depth"], max_scan=10)
        if not hdr:
            continue
        depth_col = hdr[1]["depth"]
        qty_col = hdr[1].get("quantity", depth_col + 1)
        start = ref_row - 1
        while start > hdr[0] and _s(sheet.v(start, qty_col - 1)).lower() not in ("say",) and not (
                isinstance(sheet.v(start, 1), (int, float)) and start < ref_row - 1):
            start -= 1
        depths = []
        for r in range(start, ref_row + 1):
            d = sheet.v(r, depth_col)
            if isinstance(d, (int, float)) and 0 < d < 1.5:
                depths.append((round(float(d), 4), r))
        if not depths:
            continue
        cnt = Counter(d for d, _ in depths)
        mode, n = cnt.most_common(1)[0]
        rows = [r for d, r in depths if d == mode]
        out.append(ClaimDraft("pavement:mcw_flexible", f"pavement.mcw_flexible.{layer}_thickness",
                              f"{item.description[:80]} — depth {mode} m used in {n} of {len(depths)} measurement rows",
                              str(mode), mode * 1000.0, "m", "mm", sheet.index, "xlsx.measurement_depth", 0.9,
                              location_ref=cell_ref(sheet.name, rows[0], depth_col), precision=0.1,
                              notes=f"distinct depths: {sorted(cnt)}; BOQ item {item.sheet}!{item.cell_refs['quantity']}",
                              attrs={"sheet": sheet.name, "row": rows[0], "col": depth_col}))
    return out
