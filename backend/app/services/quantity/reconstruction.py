"""Independent Quantity Reconstruction Engine.

1. Earthwork: V = Σ (A_i + A_{i+1})/2 × (x_{i+1} − x_i) from cross-section area series found in the
   workbook (detected from the trapezoidal formula pattern, not from column labels, so mislabelled
   headers are caught). The reconstruction uses the ACTUAL chainage differences, independent of any
   interval hard-coded in the spreadsheet formula.
2. BOQ reconciliation: the BOQ earthwork items are decomposed into (a) the volume-sheet reference,
   (b) independently measured additions and (c) transfers between items, so the residual is explained.
3. Pavement layers under an alternative specification (e.g. contract-schedule minimum thickness).

A discrepancy is never treated as proof of over/under-billing; measurement conventions (compacted vs
loose volume, bulking/shrinkage, scope boundaries) are listed as qualifications.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.models import BOQItem, Document, ExtractedClaim
from app.services.extraction.semantic_xlsx import find_header_row
from app.services.extraction.xlsx import SheetModel, WorkbookModel, addr, cell_ref, load_workbook_model
from app.services.normalization.chainage import format_chainage as fc
from app.services.normalization.numbers import fmt_inr
from app.services.validation.common import claim_evidence, doc_label
from app.services.validation.meci import qdi
from app.services.validation.types import ANOMALY, MISSING, NONCOMPLIANCE, VERIFIED, CheckOutput, EvidenceDraft, FindingDraft, ResultDraft

TRAP_RX = re.compile(r"^=\(?\s*\+?([A-Z]{1,3})(\d+)\s*\+\s*([A-Z]{1,3})(\d+)\s*\)?\s*\*\s*([\d.]+)\s*/\s*2\s*$")
CUM_RX = re.compile(r"^=\+?([A-Z]{1,3})(\d+)\s*\+\s*([A-Z]{1,3})(\d+)$")
REF_ANY = re.compile(r"(?:'([^']+)'|([A-Za-z][\w\-\.\(\)]*))?!?\$?([A-Z]{1,3})\$?(\d+)")


class ReconstructionError(ValueError):
    pass


@dataclass
class TrapezoidResult:
    volume: float
    volume_low: float | None
    volume_high: float | None
    n_sections: int
    start: float
    end: float
    intervals: dict[float, int]
    max_interval: float


def trapezoidal_volume(stations: list[float], areas: list[float], area_uncertainty: float = 0.0) -> TrapezoidResult:
    """V = Σ (A_i + A_{i+1})/2 · (x_{i+1} − x_i). Raises on invalid input instead of guessing."""
    if len(stations) != len(areas):
        raise ReconstructionError("stations and areas must have equal length")
    if len(stations) < 2:
        raise ReconstructionError("at least two cross-sections are required")
    vol = 0.0
    intervals: dict[float, int] = {}
    for i in range(len(stations) - 1):
        dx = stations[i + 1] - stations[i]
        if dx <= 0:
            raise ReconstructionError(f"chainage not strictly increasing at section {i + 1} ({stations[i]} → {stations[i + 1]})")
        if areas[i] < 0 or areas[i + 1] < 0:
            raise ReconstructionError(f"negative cross-section area at section {i + 1}")
        vol += (areas[i] + areas[i + 1]) / 2.0 * dx
        intervals[round(dx, 3)] = intervals.get(round(dx, 3), 0) + 1
    length = stations[-1] - stations[0]
    low = high = None
    if area_uncertainty > 0:
        # each area ± δ (independent bound): volume bound = ± δ × length (trapezoid is linear in A)
        low, high = max(0.0, vol - area_uncertainty * length), vol + area_uncertainty * length
    return TrapezoidResult(vol, low, high, len(stations), stations[0], stations[-1], intervals, max(intervals) if intervals else 0)


# ---------------------------------------------------------------------------- workbook detection
@dataclass
class VolumeSeries:
    sheet: SheetModel
    station_col: int
    area_col: int
    volume_col: int
    cum_col: int | None
    k_interval: float
    first_row: int
    last_row: int
    area_header: str
    volume_header: str
    kind: str  # cut|fill|unknown
    stations: list[float] = field(default_factory=list)
    areas: list[float] = field(default_factory=list)


def _col_idx(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def detect_volume_series(wb: WorkbookModel) -> list[VolumeSeries]:
    found = []
    for name in wb.order:
        sm = wb.sheets[name]
        if sm.max_row < 20:
            continue
        hdr_row, station_col = None, None
        for r in range(1, 6):
            for c in range(1, min(sm.max_col, 15) + 1):
                t = str(sm.v(r, c) or "").lower()
                if t in ("chainage", "station") or t.startswith(("chainage", "station")):
                    hdr_row, station_col = r, c
            if hdr_row:
                break
        if not hdr_row:
            continue
        for c in range(1, min(sm.max_col, 15) + 1):
            hits = 0
            area_col = k = None
            first = None
            for r in range(hdr_row + 2, min(sm.max_row, hdr_row + 60)):
                m = TRAP_RX.match(sm.f(r, c) or "")
                if m and m.group(1) == m.group(3) and int(m.group(4)) == int(m.group(2)) + 1 == r:
                    hits += 1
                    area_col, k = _col_idx(m.group(1)), float(m.group(5))
                    first = first or r - 1
            if hits < 10:
                continue
            cum_col = None
            for cc in range(1, min(sm.max_col, 15) + 1):
                m = CUM_RX.match(sm.f(hdr_row + 3, cc) or "")
                if m and _col_idx(m.group(3)) == c:
                    cum_col = cc
            vs = VolumeSeries(sm, station_col, area_col, c, cum_col, k, first, first,
                              str(sm.v(hdr_row, area_col) or ""), str(sm.v(hdr_row, c) or ""), "unknown")
            for r in range(first, sm.max_row + 1):
                x, a = sm.v(r, station_col), sm.v(r, area_col)
                if isinstance(x, (int, float)) and isinstance(a, (int, float)):
                    vs.stations.append(float(x))
                    vs.areas.append(float(a))
                    vs.last_row = r
                elif vs.stations:
                    break
            hh = (vs.area_header + " " + vs.volume_header).lower()
            vs.kind = "fill" if "fill" in hh else ("cut" if "cut" in hh else "unknown")
            found.append(vs)
    # resolve kinds by order if headers are ambiguous: first series = cut, second = fill (documented)
    return found


def _labelled_totals(sm: SheetModel) -> list[tuple[str, float, str, str | None]]:
    out = []
    for (r, c), v in sm.values.items():
        if isinstance(v, str) and re.match(r"^total (cut|fill)", v.strip(), re.I):
            for cc in range(c + 1, c + 3):
                nv = sm.v(r, cc)
                if isinstance(nv, (int, float)):
                    out.append((v.strip(), float(nv), addr(r, cc), sm.f(r, cc)))
                    break
    return out


# ---------------------------------------------------------------------------- measurement decomposition
def _block(sm: SheetModel, say_row: int, qty_col: int) -> tuple[int, int]:
    total_row = say_row - 1
    start = total_row - 1
    while start > 6:
        label = str(sm.v(start, qty_col - 1) or "").strip().lower()
        if label in ("say",):
            start += 1
            break
        start -= 1
    return start, total_row


def _refs(formula: str, own_sheet: str) -> list[tuple[str, int, int]]:
    out = []
    for m in re.finditer(r"(?:'([^']+)'|([A-Za-z][\w\-\.\(\)]*))?(!)?\$?([A-Z]{1,3})\$?(\d+)", formula.lstrip("=")):
        sheet = (m.group(1) or m.group(2)) if m.group(3) else own_sheet
        if not m.group(3) and m.group(2):
            continue  # a function name, not a sheet
        out.append((sheet, int(m.group(5)), _col_idx(m.group(4))))
    return out


def decompose_item(wb: WorkbookModel, item: BOQItem, volume_cells: set[tuple[str, int, int]]) -> dict[str, Any] | None:
    if not item.quantity_ref:
        return None
    m = re.match(r"'([^']+)'!([A-Z]+)(\d+)", item.quantity_ref)
    if not m:
        return None
    sm = wb.sheet(m.group(1))
    if sm is None:
        return None
    qcol, say_row = _col_idx(m.group(2)), int(m.group(3))
    start, total_row = _block(sm, say_row, qcol)
    rows = []
    block_cells = {(sm.name, r, qcol) for r in range(start, total_row)}
    for r in range(start, total_row):
        v = sm.v(r, qcol)
        if not isinstance(v, (int, float)) or v == 0:
            continue
        f = sm.f(r, qcol) or ""
        refs = _refs(f, sm.name) if f else []
        # transitive (1 level) volume reference through same-row cells
        expanded = set(refs)
        frontier = [x for x in refs if x[0] == sm.name and x[2] != qcol]
        for _depth in range(4):  # follow same-sheet helper cells (e.g. H60 = H36 = 'MCW VOL'!M3)
            nxt = []
            for ref in frontier:
                inner = sm.f(ref[1], ref[2])
                if inner:
                    for x in _refs(inner, sm.name):
                        if x not in expanded:
                            expanded.add(x)
                            if x[0] == sm.name and x[2] != qcol:
                                nxt.append(x)
            frontier = nxt
        label = " ".join(str(sm.v(r, c) or "") for c in range(2, qcol - 3)).strip() or str(sm.v(r - 1, 2) or "")
        if expanded & volume_cells:
            kind = "VOLUME_REFERENCE"
        elif any(rf[0] == sm.name and rf[2] == qcol and rf not in block_cells for rf in expanded):
            kind = "TRANSFER"  # draws on another item's measured quantity
        else:
            kind = "ADDITIVE"
        rows.append({"row": r, "cell": cell_ref(sm.name, r, qcol), "label": label[:120], "value": float(v), "formula": f[:120], "kind": kind})
    tot = sm.v(total_row, qcol)
    return {"sheet": sm.name, "say_row": say_row, "total_row": total_row, "rows": rows,
            "total": float(tot) if isinstance(tot, (int, float)) else None}


# ---------------------------------------------------------------------------- main check
def check_reconstruction(docs: dict[int, Document], items: list[BOQItem], claims: list[ExtractedClaim],
                         texts: dict[int, str], qdi_threshold: float) -> CheckOutput:
    out = CheckOutput()
    start_c = _majority([c for c in claims if c.parameter == "project.design_start_chainage"])
    end_c = _majority([c for c in claims if c.parameter == "project.design_end_chainage"])
    for doc in docs.values():
        if doc.file_format != "xlsx":
            continue
        wb = load_workbook_model(Path(doc.storage_path), doc.sha256)
        series = detect_volume_series(wb)
        if not series:
            continue
        dl = doc_label(doc)
        doc_items = [i for i in items if i.document_id == doc.id]
        # map labelled totals to series
        for vs in series:
            sm = vs.sheet
            try:
                tr = trapezoidal_volume(vs.stations, vs.areas)
            except Exception as exc:
                out.results.append(ResultDraft("QUANTITY", f"recon:{doc.id}:{sm.name}:{vs.volume_col}", f"{sm.name} reconstruction",
                                               "NOT_ENOUGH_DATA", {"error": str(exc)}))
                continue
            vol_letter = addr(1, vs.volume_col)[:-1]
            cum_final = sm.v(vs.last_row, vs.cum_col) if vs.cum_col else None
            totals = _labelled_totals(sm)
            # which labelled total belongs to this series: the one referencing the cumulative column end
            linked_totals = [t for t in totals if t[3] and vs.cum_col and addr(vs.last_row, vs.cum_col) in t[3].replace("$", "")]
            kind = "cut" if any("cut" in t[0].lower() for t in linked_totals) else ("fill" if any("fill" in t[0].lower() for t in linked_totals) else vs.kind)
            calc_key = f"recon:{doc.id}:{sm.name}:{vol_letter}"
            calc = {
                "calc_key": calc_key, "calc_type": "EARTHWORK_TRAPEZOIDAL",
                "title": f"Independent {kind} volume from cross-section areas — '{sm.name}'",
                "method": "V = Σ (A_i + A_{i+1})/2 × (x_{i+1} − x_i) using the actual chainage of every section",
                "inputs": {"document": dl, "sheet": sm.name, "station_column": addr(1, vs.station_col)[:-1],
                           "area_column": addr(1, vs.area_col)[:-1], "area_column_header": vs.area_header,
                           "sections": tr.n_sections, "from": fc(tr.start), "to": fc(tr.end), "intervals_m": tr.intervals,
                           "spreadsheet_interval_constant": vs.k_interval,
                           "sample_sections": [{"chainage": fc(x), "area_m2": a} for x, a in list(zip(vs.stations, vs.areas))[:8]]},
                "result": {"reconstructed_m3": round(tr.volume, 3), "spreadsheet_cumulative_m3": cum_final,
                           "labelled_totals": [{"label": t[0], "value": t[1], "cell": f"'{sm.name}'!{t[2]}", "formula": t[3]} for t in totals
                                               if kind in t[0].lower()]},
                "assumptions": ["Cross-section areas are taken as supplied in the workbook (not re-derived from survey levels).",
                                "Volumes are geometric (compacted, in-place) volumes; no bulking/shrinkage factor is applied."],
                "missing_inputs": [], "qualifications": [
                    "Measurement conventions of the BOQ (in-situ vs compacted, inclusion of subgrade/shoulders) may differ.",
                    "Reconstruction verifies the arithmetic chain from areas to volume, not the correctness of the areas."],
                "status": "COMPUTED"}
            out.calculations.append(calc)
            ev = EvidenceDraft(doc.id, sm.index, cell_ref(sm.name, vs.first_row, vs.area_col),
                               excerpt=f"{tr.n_sections} cross-sections {fc(tr.start)}–{fc(tr.end)}", role="CALCULATION", label=dl,
                               kind="CALCULATION")
            # 1) arithmetic chain agreement
            if cum_final is not None:
                ok = abs(cum_final - tr.volume) <= max(1.0, 1e-6 * tr.volume)
                out.results.append(ResultDraft("QUANTITY", calc_key + ":cum", f"{sm.name} {kind} cumulative vs reconstruction",
                                               "CONSISTENT" if ok else "INCONSISTENT",
                                               {"reconstructed": tr.volume, "spreadsheet": cum_final}))
                if not ok:
                    out.findings.append(FindingDraft(
                        "QUANTITY", calc_key + ":cum", f"Spreadsheet cumulative {kind} volume differs from independent reconstruction",
                        VERIFIED, "Quantity reconstruction discrepancy", "MAJOR",
                        f"{dl} '{sm.name}': cumulative {kind} volume {cum_final:,.2f} m³ vs reconstructed {tr.volume:,.2f} m³.",
                        "Trapezoidal reconstruction with actual chainage spacing disagrees with the sheet's own cumulative total.",
                        "Check for hard-coded intervals or skipped stations in the volume formulas.",
                        calculation=calc["result"], evidence=[ev], documents_examined=[dl]))
            # 2) interval constant vs actual spacing
            if any(abs(dx - vs.k_interval) > 1e-6 for dx in tr.intervals):
                out.findings.append(FindingDraft(
                    "QUANTITY", calc_key + ":interval", f"Volume formula assumes a fixed {vs.k_interval:g} m interval but sections are irregular",
                    VERIFIED, "Quantity reconstruction discrepancy", "MAJOR",
                    f"{dl} '{sm.name}': formulas use ×{vs.k_interval:g}/2 while actual chainage intervals are {tr.intervals}.",
                    "Hard-coded interval ≠ actual station spacing.", "Use (x_{i+1} − x_i) in every volume formula.",
                    evidence=[ev], documents_examined=[dl]))
            else:
                out.results.append(ResultDraft("QUANTITY", calc_key + ":interval", f"{sm.name} section spacing", "CONSISTENT",
                                               {"intervals": tr.intervals, "formula_constant": vs.k_interval}))
            # 3) header semantics
            if re.search(r"vol", vs.area_header, re.I):
                out.findings.append(FindingDraft(
                    "QUANTITY", calc_key + ":header", f"Column labelled '{vs.area_header}' is used as an AREA in the volume formula",
                    VERIFIED, "Calculation labelling error", "MINOR",
                    f"{dl} '{sm.name}': column {addr(1, vs.area_col)[:-1]} is headed '{vs.area_header}' but the formulas in column "
                    f"{vol_letter} ('{vs.volume_header}') treat it as a cross-sectional area ((A_i + A_i+1) × {vs.k_interval:g} / 2). "
                    "Column headers do not describe the calculation, which misleads reviewers.",
                    "Formula semantics (trapezoidal pattern) contradict the column header.",
                    "Correct the column headers (area vs volume) of the earthwork sheet.", evidence=[ev], documents_examined=[dl]))
            # 4) conflicting labelled totals
            same = [t for t in totals if kind in t[0].lower()]
            vals = sorted({round(t[1], 2) for t in same})
            if len(vals) > 1:
                lines = [f"'{sm.name}'!{t[2]} = {t[1]:,.2f} m³" + (f" (formula {t[3]})" if t[3] else " (hard-coded value)") for t in same]
                out.findings.append(FindingDraft(
                    "QUANTITY", calc_key + ":totals", f"Two different 'Total {kind.title()}' values in '{sm.name}'",
                    VERIFIED, "Revision inconsistency", "MAJOR",
                    f"{dl} '{sm.name}' carries {len(vals)} different '{kind}' totals:\n- " + "\n- ".join(lines)
                    + f"\nIndependent reconstruction from the cross-sections gives {tr.volume:,.2f} m³. Hard-coded totals are likely from an earlier revision.",
                    "Same label, different values; only one matches the reconstructed volume.",
                    "Delete or clearly mark superseded totals so that no measurement sheet can reference them.",
                    calculation={"reconstructed": tr.volume, "totals": [{"cell": t[2], "value": t[1]} for t in same]},
                    evidence=[ev] + [EvidenceDraft(doc.id, sm.index, f"'{sm.name}'!{t[2]}", excerpt=f"{t[0]} = {t[1]:,.2f}",
                                                   role="SOURCE_B", label=dl) for t in same], documents_examined=[dl]))
            # 5) coverage vs project limits
            if start_c is not None and end_c is not None:
                gap_s, gap_e = tr.start - start_c, end_c - tr.end
                if gap_s > 0.5 or gap_e > 0.5:
                    out.findings.append(FindingDraft(
                        "QUANTITY", f"recon:{doc.id}:{sm.name}:coverage", f"Earthwork cross-sections do not cover the full project length ({fc(tr.start)}–{fc(tr.end)})",
                        MISSING, "Missing supporting calculation", "MINOR",
                        f"{dl} '{sm.name}': sections run {fc(tr.start)} to {fc(tr.end)}; project limits are {fc(start_c)} to {fc(end_c)} — "
                        f"{max(gap_s, 0):g} m at the start and {max(gap_e, 0):g} m at the end have no cross-section.",
                        "Volume sheets should span the full design length (or the exclusion should be documented).",
                        "Add the missing end sections or document why these lengths carry no earthwork.",
                        evidence=[ev], documents_examined=[dl], missing_evidence=[f"cross-sections {fc(start_c)}–{fc(tr.start)}", f"{fc(tr.end)}–{fc(end_c)}"]))
            # 6) BOQ reconciliation
            vol_cells = {(sm.name, int(re.sub(r"[A-Z]", "", t[2])), _col_idx(re.sub(r"\d", "", t[2]))) for t in same}
            pattern = r"embankment" if kind == "fill" else r"excavation"
            candidates = []
            for it in doc_items:
                if not re.search(pattern, it.description[:120], re.I) or "structure" in it.description[:60].lower():
                    continue
                dec = decompose_item(wb, it, vol_cells)
                if dec:
                    candidates.append((it, dec))
            # a sub-estimate is linked if any of its matching items draws on this volume directly
            subs = {it.sub_estimate for it, d in candidates if any(r["kind"] == "VOLUME_REFERENCE" for r in d["rows"])}
            linked = [(it, d) for it, d in candidates if it.sub_estimate in subs]
            if not linked:
                out.results.append(ResultDraft("QUANTITY", calc_key + ":boq", f"{sm.name} {kind} vs BOQ", "NOT_ENOUGH_DATA",
                                               {"reason": "no BOQ item traceably derived from this volume"}))
                continue
            q_b = sum(it.quantity or 0 for it, _ in linked)
            additive = sum(r["value"] for _, d in linked for r in d["rows"] if r["kind"] == "ADDITIVE")
            transfers = sum(r["value"] for _, d in linked for r in d["rows"] if r["kind"] == "TRANSFER")
            vol_refs = sum(r["value"] for _, d in linked for r in d["rows"] if r["kind"] == "VOLUME_REFERENCE")
            q_index = qdi(q_b, tr.volume)
            # explained part: BOQ = volume-derived share + additive rows + transfers between items (+ ROUNDUP)
            # For a fill sheet, reused cut is a transfer between the 'from cutting' and 'from borrow' items.
            residual = q_b - tr.volume - additive - (transfers if kind == "fill" else 0) - (vol_refs - tr.volume if kind == "fill" else 0)
            if kind == "cut":
                residual = q_b - vol_refs - additive - transfers
                split_ok = abs(vol_refs - tr.volume) <= max(1.0, 1e-6 * tr.volume)
            else:
                split_ok = True
            reconciled = abs(residual) <= max(1.0, 1e-6 * q_b) and split_ok
            rec = {
                "reconstructed_m3": round(tr.volume, 3), "boq_items": [
                    {"sheet": it.sheet, "row": it.row, "item_code": it.item_code, "description": it.description[:140],
                     "quantity": it.quantity, "unit": it.unit, "rate": it.rate, "amount": it.amount,
                     "measurement": d} for it, d in linked],
                "boq_total_m3": q_b, "difference_m3": q_b - tr.volume, "qdi": q_index,
                "volume_reference_m3": vol_refs, "documented_additions_m3": additive, "inter_item_transfers_m3": transfers,
                "unexplained_residual_m3": residual, "reconciled": reconciled}
            calc["result"]["boq_reconciliation"] = rec
            status = "CONSISTENT" if reconciled else "INCONSISTENT"
            out.results.append(ResultDraft("QUANTITY", calc_key + ":boq", f"{kind.title()} volume vs BOQ ({len(linked)} items)", status, rec))
            if not reconciled:
                out.findings.append(FindingDraft(
                    "QUANTITY", calc_key + ":boq", f"BOQ {kind} quantity not reconcilable with reconstructed volume",
                    ANOMALY, "Quantity reconstruction discrepancy", "MAJOR" if q_index >= qdi_threshold else "MINOR",
                    f"Reconstructed {kind} {tr.volume:,.2f} m³; BOQ items total {q_b:,.2f} m³ (QDI {q_index:.2%}); documented additions "
                    f"{additive:,.2f} m³; unexplained residual {residual:,.2f} m³.",
                    "The residual is not explained by the measurement-sheet rows that feed these BOQ items.",
                    "Obtain the measurement basis for the residual; verify compaction/bulking conventions before any conclusion.",
                    calculation=rec, evidence=[ev], documents_examined=[dl]))
            # 7) hard-coded assumption factors on the volume (e.g. soil/rock split)
            for it, d in linked:
                for r in d["rows"]:
                    if r["kind"] != "VOLUME_REFERENCE":
                        continue
                    _assumption_factor(out, doc, wb, it, r, texts, dl, tr.volume, doc_items)
    return out


def _assumption_factor(out, doc, wb, item, row, texts, dl, volume, doc_items):
    m = re.match(r"'([^']+)'!([A-Z]+)(\d+)", row["cell"])
    sm = wb.sheet(m.group(1))
    r = int(m.group(3))
    f = row["formula"]
    for sheet, rr, cc in _refs(f, sm.name):
        if sheet != sm.name:
            continue
        v = sm.v(rr, cc)
        fv = sm.f(rr, cc)
        if isinstance(v, (int, float)) and 0 < v < 1 and fv is None:
            pct = v * 100
            corpus = " ".join(texts.values()).lower()
            evidence_found = bool(re.search(rf"\b{pct:g}\s*%[^.]{{0,80}}(soil|rock|cut|excavat)", corpus) or
                                  re.search(rf"(soil|rock)[^.]{{0,80}}\b{pct:g}\s*%", corpus))
            key = f"assume:{doc.id}:{sm.name}:{addr(rr, cc)}"
            if evidence_found:
                out.results.append(ResultDraft("INTEGRITY", key, f"factor {v:g} at {sm.name}!{addr(rr, cc)}", "CONSISTENT",
                                               {"note": "supporting text found"}))
                continue
            # cost sensitivity between the soil and rock excavation items, when both exist
            rates = [i.rate for i in doc_items if i.rate and re.search(r"excavation", i.description[:60], re.I)
                     and i.sub_estimate == item.sub_estimate and "structure" not in i.description[:60].lower()]
            sens = (max(rates) - min(rates)) * 0.10 * volume if len(rates) >= 2 else None
            out.findings.append(FindingDraft(
                "INTEGRITY", key, f"Unsupported assumption: factor {v:g} applied to the total earthwork volume ({item.description[:40]}…)",
                MISSING, "Missing supporting evidence", "MAJOR",
                f"{dl} '{sm.name}'!{addr(rr, cc)} = {v:g} is a hard-coded factor multiplying the reconstructed volume "
                f"({volume:,.0f} m³) to obtain '{item.description[:80]}'. No supporting statement for a {pct:g}% share "
                f"(e.g. a geotechnical classification of cut material) was found in the submitted documents."
                + (f" Sensitivity: each 10-percentage-point shift between the excavation classes changes cost by about {fmt_inr(sens)} "
                   f"(rate difference × 10% × volume)." if sens else ""),
                "A constant multiplying a measured quantity is an engineering assumption; it must be traceable to evidence.",
                "Provide the soil/rock classification basis (bore logs / trial pits) or revise the factor.",
                financial_exposure_inr=sens, calculation={"factor_cell": f"'{sm.name}'!{addr(rr, cc)}", "factor": v,
                                                          "applied_in": row["cell"], "volume_m3": volume, "sensitivity_per_10pct_inr": sens},
                evidence=[EvidenceDraft(doc.id, sm.index, f"'{sm.name}'!{addr(rr, cc)}", excerpt=f"factor = {v:g}; used in {row['cell']} {row['formula']}",
                                        role="SOURCE_A", label=dl)],
                documents_examined=[dl], missing_evidence=[f"basis for {pct:g}% share"], affected_entities=[f"assumption:{sm.name}!{addr(rr, cc)}"]))


def _majority(cl: list[ExtractedClaim]) -> float | None:
    from collections import Counter
    vals = Counter(round(c.normalized_value, 3) for c in cl if c.normalized_value is not None)
    return vals.most_common(1)[0][0] if vals else None


# ---------------------------------------------------------------------------- pavement layers
def check_pavement_alternative(claims: list[ExtractedClaim], items: list[BOQItem], docs: dict[int, Document]) -> CheckOutput:
    """Re-compute BOQ layer volumes using the contract-schedule thickness when it differs from the BOQ basis."""
    out = CheckOutput()
    by_layer: dict[str, dict[str, ExtractedClaim]] = {}
    for c in claims:
        m = re.match(r"pavement\.mcw_flexible\.(bc|dbm|wmm|gsb)_thickness", c.parameter)
        if not m or c.normalized_value is None:
            continue
        d = docs[c.document_id]
        src = "boq" if c.extraction_method == "xlsx.measurement_depth" else ("schedule" if d.doc_type == "TECHNICAL_SCHEDULE" else
                                                                             ("design" if d.doc_type == "PAVEMENT_DESIGN_REPORT" else None))
        if src:
            by_layer.setdefault(m.group(1), {}).setdefault(src, c)
    names = {"bc": "Bituminous Concrete", "dbm": "Dense Graded Bituminous Macadam|DBM", "wmm": "Wet Mix Macadam", "gsb": "granular sub-base"}
    for layer, src in by_layer.items():
        if "boq" not in src or "schedule" not in src:
            continue
        tb, ts = src["boq"].normalized_value, src["schedule"].normalized_value
        key = f"pave-alt:{layer}"
        if abs(tb - ts) < 0.5:
            out.results.append(ResultDraft("QUANTITY", key, f"{layer.upper()} thickness BOQ vs schedule", "CONSISTENT", {"boq_mm": tb, "schedule_mm": ts}))
            continue
        item = next((i for i in items if i.sub_estimate and "main carriageway" in i.sub_estimate.lower()
                     and re.search(names[layer], i.description[:80], re.I) and (i.quantity or 0) > 0), None)
        if not item:
            continue
        q_alt = item.quantity * ts / tb
        dq = q_alt - item.quantity
        exposure = dq * (item.rate or 0)
        design = src.get("design")
        calc = {"calc_key": key, "calc_type": "PAVEMENT_LAYER_ALTERNATIVE",
                "title": f"{layer.upper()} volume at schedule thickness ({ts:g} mm) vs BOQ basis ({tb:g} mm)",
                "method": "Q_alt = Q_BOQ × t_schedule / t_BOQ (same plan area as the BOQ measurement)",
                "inputs": {"boq_item": f"'{item.sheet}' row {item.row}", "q_boq_m3": item.quantity, "t_boq_mm": tb, "t_schedule_mm": ts,
                           "t_design_report_mm": design.normalized_value if design else None, "rate": item.rate},
                "result": {"q_alt_m3": q_alt, "delta_m3": dq, "cost_effect_inr": exposure, "implied_area_m2": item.quantity / (tb / 1000)},
                "assumptions": ["Plan area of the layer is unchanged; only thickness differs."],
                "missing_inputs": [], "qualifications": ["The governing thickness is a contractual/design decision for the reviewer."],
                "status": "COMPUTED"}
        out.calculations.append(calc)
        lines = [f"Contract schedule: {ts:g} mm ({doc_label(docs[src['schedule'].document_id])}, {src['schedule'].location_ref})",
                 f"BOQ measurement: {tb:g} mm ({doc_label(docs[src['boq'].document_id])}, {src['boq'].location_ref})"]
        if design:
            lines.append(f"Pavement design report: {design.normalized_value:g} mm ({doc_label(docs[design.document_id])}, {design.location_ref})")
        out.findings.append(FindingDraft(
            "QUANTITY", key, f"{layer.upper()} layer: BOQ thickness {tb:g} mm is below the contract-schedule minimum {ts:g} mm",
            NONCOMPLIANCE, "Specification–quantity inconsistency", "CRITICAL" if abs(exposure) >= 1e7 else "MAJOR",
            "Thickness basis differs between documents:\n- " + "\n- ".join(lines) +
            f"\nIf the schedule minimum governs, the BOQ {layer.upper()} quantity would be {q_alt:,.2f} m³ instead of {item.quantity:,.2f} m³ "
            f"(Δ {dq:+,.2f} m³ ≈ {fmt_inr(exposure)} at the BOQ rate of Rs {item.rate:,.2f}/m³). This is an estimate gap, not a loss.",
            "BOQ layer thickness is lower than the minimum crust thickness specified in the contract schedule.",
            "Decide the governing crust (schedule vs design report). Either amend Schedule B's minimum or revise the pavement design, BOQ and cost.",
            conflicting_values=[{"label": "Schedule minimum", "display": f"{ts:g} mm"}, {"label": "BOQ basis", "display": f"{tb:g} mm"}]
            + ([{"label": "Design report", "display": f"{design.normalized_value:g} mm"}] if design else []),
            calculation=calc, financial_exposure_inr=exposure,
            evidence=[claim_evidence(src["schedule"], docs, "SOURCE_A"), claim_evidence(src["boq"], docs, "SOURCE_B")]
            + ([claim_evidence(design, docs, "SUPPORTING")] if design else []),
            documents_examined=sorted({doc_label(docs[c.document_id]) for c in src.values()}),
            affected_entities=[f"pavement.mcw_flexible.{layer}_thickness", f"boq:{item.sheet}:{item.row}"]))
    return out
