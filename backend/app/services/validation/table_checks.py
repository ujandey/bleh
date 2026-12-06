"""Deterministic checks on extracted tables:
* row arithmetic: stated length vs chainage span; Total = LHS + RHS; implausible widths
* table totals vs the sum of their rows (continuation tables across pages are merged)
* contiguous schedules: gaps / overlaps; overlapping rows inside partial-coverage tables
* structures: stated total length vs Σ(n × span)
* cross-table: rows tagged with a TCS label must lie inside that TCS's extent in the TCS schedule
"""
from __future__ import annotations

import re
from collections import defaultdict

from app.models import Document, ExtractedTable
from app.services.extraction.tables import (
    column_total_checks, group_continuations, group_rows, parse_segment_table, parse_structure_table, span_total,
    table_kind,
)
from app.services.normalization.chainage import format_chainage as fc
from app.services.validation.common import doc_label
from app.services.validation.types import ANOMALY, VERIFIED, CheckOutput, EvidenceDraft, FindingDraft, ResultDraft

TOL = 0.5


def _ev(doc: Document, t: ExtractedTable, row: int | None, col: int | None, label: str, role="SOURCE_A", excerpt=None):
    bbox = None
    if row is not None and t.cell_bboxes:
        try:
            r = t.cell_bboxes[row]
            cell = r[col] if col is not None and col < len(r) and r[col] else next((c for c in r if c), None)
            bbox = list(cell) if cell else None
        except (IndexError, TypeError):
            bbox = None
    if bbox is None and t.bbox:
        bbox = list(t.bbox)
    loc = f"Page {t.page_no}, table '{(t.heading or 'untitled')[:70]}'" + (f", row {row + 1}" if row is not None else "")
    if excerpt is None and row is not None and row < len(t.rows):
        excerpt = " | ".join(c for c in t.rows[row] if c)
    return EvidenceDraft(doc.id, t.page_no, loc, excerpt=(excerpt or "")[:400], bbox=bbox, role=role, label=label)


def _len_display(v: float) -> str:
    return f"{v:,.0f} m" if abs(v - round(v)) < 1e-6 else f"{v:,.2f} m"


def check_tables(tables_by_doc: dict[int, list[ExtractedTable]], docs: dict[int, Document]) -> CheckOutput:
    out = CheckOutput()
    schedule_segments: list[tuple[Document, ExtractedTable, object]] = []
    labelled_rows: list[tuple[Document, ExtractedTable, int, object, str]] = []

    for doc_id, tables in tables_by_doc.items():
        doc = docs[doc_id]
        if doc.file_format in ("xlsx", "csv", "kml"):
            continue
        dl = doc_label(doc)
        for grp in group_continuations(tables):
            heading = grp[0].heading or ""
            kind = table_kind(heading, grp[0].rows)
            group_rows_parsed = []
            totals = []
            for t, rows, off in group_rows(grp):
                st = parse_segment_table(rows)
                if st is None:
                    _structure_and_generic(out, doc, t, rows, dl, heading)
                    continue
                for r in st.rows:
                    group_rows_parsed.append((t, off, r, st))
                for tot in st.totals:
                    totals.append((t, off, tot, st))
            if not group_rows_parsed:
                continue
            _segment_rows(out, doc, dl, heading, kind, group_rows_parsed)
            self_consistent = all(abs(((r.slots.get("length") or 0) * (1000 if st.length_unit == "km" else 1)) - r.span_m) <= TOL
                                  for _t, _o, r, st in group_rows_parsed if r.slots.get("length") is not None)
            if kind != "unknown" or self_consistent:
                _segment_totals(out, doc, dl, heading, group_rows_parsed, totals)
            contiguous = _contiguity(group_rows_parsed)
            labelled = sum(1 for *_x, r, _st in [(a, b, c, d) for a, b, c, d in group_rows_parsed] if r.label)
            if len(group_rows_parsed) >= 10 and contiguous >= 0.9 and labelled / len(group_rows_parsed) >= 0.8:
                _schedule_continuity(out, doc, dl, heading, group_rows_parsed)
                schedule_segments.extend((doc, t, r) for t, _o, r, _s in group_rows_parsed)
            else:
                _overlaps(out, doc, dl, heading, kind, group_rows_parsed)
                for t, off, r, _s in group_rows_parsed:
                    if r.label:
                        labelled_rows.append((doc, t, off, r, heading))
    _tcs_cross_links(out, schedule_segments, labelled_rows)
    return out


def _contiguity(rows) -> float:
    if len(rows) < 2:
        return 0.0
    ok = sum(1 for (_, _, a, _), (_, _, b, _) in zip(rows, rows[1:]) if abs(a.to_m - b.from_m) < TOL)
    return ok / (len(rows) - 1)


def _segment_rows(out, doc, dl, heading, kind, rows):
    for t, off, r, st in rows:
        factor = 1000.0 if st.length_unit == "km" else 1.0
        span = r.span_m
        ri = r.row_index - off
        key_base = f"tbl:{doc.id}:p{t.page_no}:t{t.table_index}:r{ri}"
        subj = f"{dl} p.{t.page_no} row {ri + 1} ({fc(r.from_m)}–{fc(r.to_m)})"
        if span == 0:
            out.results.append(ResultDraft("TABLE_ARITHMETIC", key_base + ":point", subj, "NOT_APPLICABLE",
                                           {"note": "point feature (From = To)"}))
            continue
        if span < 0:
            out.findings.append(FindingDraft(
                "TABLE_ARITHMETIC", key_base + ":order", f"Chainage 'To' is not after 'From' ({fc(r.from_m)} → {fc(r.to_m)})",
                VERIFIED, "Chainage error", "MINOR",
                f"{subj}: the 'To' chainage {fc(r.to_m)} is not greater than the 'From' chainage {fc(r.from_m)}.",
                "Chainage ranges must increase; a non-positive span cannot be measured.",
                "Correct the chainage range in the table.", evidence=[_ev(doc, t, ri, r.from_cell.col, dl)],
                documents_examined=[dl]))
            continue
        for side in ("lhs", "rhs", "length"):
            v = r.slots.get(side)
            if v is None:
                continue
            stated = v * factor
            diff = stated - span
            if abs(diff) <= TOL + (0.005 * factor if factor > 1 else 0):
                out.results.append(ResultDraft("TABLE_ARITHMETIC", key_base + f":{side}", subj, "CONSISTENT",
                                               {"stated_m": stated, "span_m": span}))
                continue
            shorter_ok = kind in ("partial_coverage", "unknown") and diff < 0
            if shorter_ok:
                out.results.append(ResultDraft("TABLE_ARITHMETIC", key_base + f":{side}", subj, "NOT_APPLICABLE",
                                               {"stated_m": stated, "span_m": span,
                                                "note": "partial coverage allowed (walls/barriers/drains may exclude structures)"}))
                continue
            cls = VERIFIED if diff > 0 or kind == "full_coverage" else ANOMALY
            sev = "MAJOR" if abs(diff) >= 100 else "MINOR"
            out.findings.append(FindingDraft(
                "TABLE_ARITHMETIC", key_base + f":{side}",
                f"Stated {side.upper() if side != 'length' else 'length'} ({_len_display(stated)}) ≠ chainage span "
                f"({_len_display(span)}) at {fc(r.from_m)}–{fc(r.to_m)}",
                cls, "Table arithmetic inconsistency", sev,
                f"{subj} in '{heading[:80]}': chainage {fc(r.from_m)} to {fc(r.to_m)} spans {_len_display(span)}, "
                f"but the stated {side.upper() if side != 'length' else 'length'} is {_len_display(stated)} "
                f"(difference {diff:+,.0f} m)." + (f" Row label: {r.label}." if r.label else ""),
                ("A stated length longer than its chainage span is arithmetically impossible." if diff > 0 else
                 "In a full-coverage schedule the stated length must equal To − From."),
                "Correct either the chainage limits or the stated length, and propagate the correction to dependent "
                "quantities (BOQ measurement sheets).",
                conflicting_values=[{"label": "Chainage span (To − From)", "display": _len_display(span)},
                                    {"label": f"Stated {side}", "display": _len_display(stated)}],
                calculation={"method": "span = To − From", "from": fc(r.from_m), "to": fc(r.to_m), "span_m": span,
                             "stated_m": stated, "difference_m": diff},
                evidence=[_ev(doc, t, ri, r.slot_cells[side].col if side in r.slot_cells else None, dl)],
                documents_examined=[dl], affected_entities=[r.label] if r.label else []))
        lhs, rhs, tot = r.slots.get("lhs"), r.slots.get("rhs"), r.slots.get("total")
        if tot is not None and (lhs is not None or rhs is not None):
            sep = r.slots.get("separator")
            exp = (lhs or 0) + (rhs or 0)
            if abs(exp - tot) > TOL:
                out.findings.append(FindingDraft(
                    "TABLE_ARITHMETIC", key_base + ":total", f"Row total {tot:,.0f} m ≠ LHS + RHS ({exp:,.0f} m)",
                    VERIFIED, "Table arithmetic inconsistency", "MINOR",
                    f"{subj} in '{heading[:80]}': LHS {lhs if lhs is not None else '–'} + RHS {rhs if rhs is not None else '–'} "
                    f"= {exp:,.0f} m but the row total is {tot:,.0f} m.",
                    "Row total must equal the sum of both sides.", "Correct the row total or side lengths.",
                    conflicting_values=[{"label": "LHS + RHS", "display": f"{exp:,.0f} m"}, {"label": "Stated total", "display": f"{tot:,.0f} m"}],
                    calculation={"method": "total = LHS + RHS", "lhs": lhs, "rhs": rhs, "expected": exp, "stated": tot},
                    evidence=[_ev(doc, t, ri, r.slot_cells["total"].col, dl)], documents_examined=[dl]))
            _ = sep
        w = r.slots.get("width")
        if w is not None and (w > 30 or w <= 0):
            out.findings.append(FindingDraft(
                "TABLE_ARITHMETIC", key_base + ":width", f"Implausible width value {w:g} m at {fc(r.from_m)}–{fc(r.to_m)}",
                VERIFIED, "Data-entry anomaly", "MINOR",
                f"{subj} in '{heading[:80]}': the width column contains {w:g} m, which is not a plausible "
                f"carriageway/drain width (other rows: typical 1–10 m). It equals the row length, suggesting a copy error.",
                "Width outside the plausible range 0–30 m.", "Correct the width entry.",
                evidence=[_ev(doc, t, ri, r.slot_cells["width"].col, dl)], documents_examined=[dl]))


def _segment_totals(out, doc, dl, heading, rows, totals):
    if not totals:
        return
    sums = defaultdict(float)
    for t, off, r, st in rows:
        factor = 1000.0 if st.length_unit == "km" else 1.0
        for s in ("lhs", "rhs", "total", "length"):
            if r.slots.get(s) is not None:
                sums[s] += r.slots[s] * factor
    all_len = sums["total"] if sums["total"] else (sums["lhs"] + sums["rhs"] if (sums["lhs"] or sums["rhs"]) else sums["length"])
    for t, off, tot, st in totals:
        ri = tot.row_index - off
        factor = 1000.0 if st.length_unit == "km" else 1.0
        for key, stated in tot.values.items():
            if stated is None:
                continue
            stated = stated * factor
            is_sub = tot.label.lower().startswith("sub")
            expected = sums[key] if (is_sub or key in ("lhs", "rhs")) else all_len
            if key == "total" and not sums["total"] and is_sub:
                continue
            k = f"tbltot:{doc.id}:p{t.page_no}:t{t.table_index}:r{ri}:{key}"
            subj = f"{dl} p.{t.page_no} '{tot.label}'"
            if abs(expected - stated) <= TOL:
                out.results.append(ResultDraft("TABLE_ARITHMETIC", k, subj, "CONSISTENT",
                                               {"stated": stated, "computed": expected, "rows": len(rows)}))
                continue
            out.findings.append(FindingDraft(
                "TABLE_ARITHMETIC", k, f"Table total '{tot.label}' ({stated:,.0f}) ≠ sum of rows ({expected:,.0f})",
                VERIFIED, "Total reconciliation failure", "MAJOR" if abs(expected - stated) > 100 else "MINOR",
                f"{subj} in '{heading[:80]}': stated {stated:,.0f} m; the {len(rows)} rows sum to {expected:,.0f} m "
                f"(difference {stated - expected:+,.0f} m).",
                "Totals must equal the sum of the rows they summarise (continuation pages merged).",
                "Recompute the total; check for omitted or double-counted rows.",
                calculation={"method": "Σ rows", "rows": len(rows), "computed": expected, "stated": stated},
                evidence=[_ev(doc, t, ri, tot.cells[key].col if key in tot.cells else None, dl)], documents_examined=[dl]))


def _schedule_continuity(out, doc, dl, heading, rows):
    for (t1, o1, a, _), (t2, o2, b, _) in zip(rows, rows[1:]):
        gap = b.from_m - a.to_m
        if abs(gap) <= TOL:
            continue
        kind = "gap" if gap > 0 else "overlap"
        out.findings.append(FindingDraft(
            "CHAINAGE_INTEGRITY", f"sched:{doc.id}:{a.to_m}:{b.from_m}",
            f"Chainage {kind} of {abs(gap):,.0f} m in schedule between {fc(a.to_m)} and {fc(b.from_m)}",
            VERIFIED, "Chainage overlap" if gap < 0 else "Chainage gap", "MAJOR" if abs(gap) > 50 else "MINOR",
            f"{dl}: consecutive rows of the contiguous schedule '{heading[:60]}' do not join "
            f"(row ends {fc(a.to_m)}, next row starts {fc(b.from_m)}).",
            "A cross-section schedule must cover the alignment without gaps or overlaps.",
            "Correct the schedule so every metre is assigned to exactly one cross-section.",
            evidence=[_ev(doc, t1, a.row_index - o1, a.to_cell.col, dl), _ev(doc, t2, b.row_index - o2, b.from_cell.col, dl, role="SOURCE_B")],
            documents_examined=[dl]))
    out.results.append(ResultDraft("CHAINAGE_INTEGRITY", f"sched:{doc.id}:{rows[0][0].page_no}", f"{dl} schedule continuity",
                                   "CONSISTENT" if _contiguity(rows) == 1.0 else "INCONSISTENT",
                                   {"rows": len(rows), "from": fc(rows[0][2].from_m), "to": fc(rows[-1][2].to_m)}))


def _overlaps(out, doc, dl, heading, kind, rows):
    if kind != "full_coverage" or len(rows) < 2:
        return
    ordered = sorted(rows, key=lambda x: x[2].from_m)
    pairs = []
    for (t1, o1, a, _), (t2, o2, b, _) in zip(ordered, ordered[1:]):
        ov = a.to_m - b.from_m
        sides_a = {k for k, v in a.slots.items() if v} & {"lhs", "rhs", "length"}
        sides_b = {k for k, v in b.slots.items() if v} & {"lhs", "rhs", "length"}
        if ov > TOL and (sides_a & sides_b or not sides_a or not sides_b) and (a.label == b.label or not a.label or not b.label):
            pairs.append((t1, o1, a, t2, o2, b, ov))
    if not pairs:
        return
    t1 = pairs[0][0]
    out.findings.append(FindingDraft(
        "INTEGRITY", f"overlap:{doc.id}:p{t1.page_no}:t{t1.table_index}",
        f"{len(pairs)} overlapping chainage range(s) in '{heading[:50]}'", ANOMALY, "Chainage overlap", "MINOR",
        f"{dl}: rows of the same item overlap on the same side(s):\n- " + "\n- ".join(
            f"{fc(a.from_m)}–{fc(a.to_m)} and {fc(b.from_m)}–{fc(b.to_m)} overlap by {ov:,.0f} m" for _, _, a, _, _, b, ov in pairs[:12]),
        "Overlapping ranges in a full-coverage table can double-count length in derived quantities.",
        "Confirm whether each overlap is intentional or a duplicate entry.",
        evidence=[_ev(doc, t, a.row_index - o, a.from_cell.col, dl) for t, o, a, *_ in pairs[:4]], documents_examined=[dl]))


def _structure_and_generic(out, doc, t, rows, dl, heading):
    for sr in parse_structure_table(rows):
        if sr.stated_total_m is None or not sr.span_text:
            continue
        calc = span_total(sr.span_text.split(" + 2 x 1")[0]) if sr.span_text else None
        if calc is None:
            continue
        k = f"struct:{doc.id}:p{t.page_no}:{sr.chainage_text}"
        if abs(calc - sr.stated_total_m) <= 0.05:
            out.results.append(ResultDraft("TABLE_ARITHMETIC", k, f"{dl} structure {sr.chainage_text} length", "CONSISTENT",
                                           {"span": sr.span_text, "computed": calc, "stated": sr.stated_total_m}))
        else:
            out.findings.append(FindingDraft(
                "TABLE_ARITHMETIC", k, f"Structure at {sr.chainage_text}: Σ spans {calc:g} m ≠ stated length {sr.stated_total_m:g} m",
                VERIFIED, "Bridge-dimension inconsistency", "MAJOR",
                f"{dl} p.{t.page_no}: span arrangement {sr.span_text} gives {calc:g} m but the total length column states {sr.stated_total_m:g} m.",
                "Total length should equal Σ(number of spans × span length) (tolerance 0.05 m).",
                "Check the GAD for the governing span arrangement and correct the schedule.",
                evidence=[_ev(doc, t, sr.row_index, sr.chainage_cell.col, dl)], documents_examined=[dl]))
    for chk in column_total_checks(rows):
        k = f"coltot:{doc.id}:p{t.page_no}:t{t.table_index}:r{chk['row']}:c{chk['col']}"
        if chk["ok"]:
            out.results.append(ResultDraft("TABLE_ARITHMETIC", k, f"{dl} p.{t.page_no} column total", "CONSISTENT", chk))
            continue
        out.findings.append(FindingDraft(
            "TABLE_ARITHMETIC", k, f"Column total {chk['stated']:,g} ≠ sum of {chk['n']} rows ({chk['computed']:,g})",
            VERIFIED, "Total reconciliation failure", "MINOR",
            f"{dl} p.{t.page_no} table '{(heading or '')[:60]}': the 'Total' row states {chk['stated']:,g} but the column sums to {chk['computed']:,g}.",
            "Totals must equal the sum of the rows above them.", "Recompute the total.",
            calculation=chk, evidence=[_ev(doc, t, chk["row"], chk["col"], dl)], documents_examined=[dl]))


def _tcs_cross_links(out, schedule, labelled):
    if not schedule:
        return
    # prefer a dedicated TCS schedule document as the reference
    ref_docs = {d.id for d, _, _ in schedule if d.doc_type == "TCS_SCHEDULE"} or {d.id for d, _, _ in schedule}
    by_label: dict[str, list] = defaultdict(list)
    for d, t, r in schedule:
        if d.id in ref_docs and r.label:
            by_label[r.label].append((d, t, r))
    for doc, t, off, r, heading in labelled:
        cands = [x for lbl, segs in by_label.items() for x in segs if lbl == r.label or lbl.startswith(r.label)]
        if not cands:
            continue
        # portion of [from,to] not covered by segments with this label
        covered = 0.0
        for _, _, s in cands:
            covered += max(0.0, min(r.to_m, s.to_m) - max(r.from_m, s.from_m))
        outside = (r.to_m - r.from_m) - covered
        dl = doc_label(doc)
        k = f"tcslink:{doc.id}:p{t.page_no}:{r.from_m}:{r.to_m}:{r.label}"
        if outside <= TOL:
            out.results.append(ResultDraft("CROSS_TABLE", k, f"{dl} {r.label} {fc(r.from_m)}–{fc(r.to_m)}", "CONSISTENT",
                                           {"label": r.label}))
            continue
        near = sorted(cands, key=lambda x: abs(x[2].from_m - r.from_m))[:3]
        rd, rt, rs = near[0]
        ref_ext = ", ".join(f"{fc(s.from_m)}–{fc(s.to_m)}" for _, _, s in near)
        out.findings.append(FindingDraft(
            "CROSS_TABLE", k,
            f"{r.label} extent mismatch: {fc(r.from_m)}–{fc(r.to_m)} vs TCS schedule ({ref_ext})",
            VERIFIED, "Cross-document inconsistency", "MAJOR" if outside > 50 else "MINOR",
            f"{dl} p.{t.page_no} ('{heading[:60]}') assigns {r.label} to {fc(r.from_m)}–{fc(r.to_m)}, but "
            f"{outside:,.0f} m of that range is not designated {r.label} in {doc_label(rd)} (nearest {r.label} extents: {ref_ext}).",
            "Rows that cite a typical cross-section must fall inside that cross-section's extent in the TCS schedule.",
            "Align the chainage limits with the TCS schedule (or revise the schedule) and re-derive dependent quantities.",
            conflicting_values=[{"label": f"{dl} p.{t.page_no}", "display": f"{fc(r.from_m)}–{fc(r.to_m)}"},
                                {"label": f"{doc_label(rd)} p.{rt.page_no}", "display": ref_ext}],
            calculation={"method": "length of row range not covered by same-label schedule segments", "outside_m": outside},
            evidence=[_ev(doc, t, r.row_index - off, r.from_cell.col, dl),
                      _ev(rd, rt, _row_idx(rt, rs), rs.from_cell.col, doc_label(rd), role="SOURCE_B")],
            documents_examined=sorted({dl, doc_label(rd)}), affected_entities=[f"tcs:{r.label}"]))


def _row_idx(t, seg) -> int:
    for i, row in enumerate(t.rows):
        if any(fc(seg.from_m) == (c or "").replace(" ", "") for c in row):
            return i
    return seg.row_index
