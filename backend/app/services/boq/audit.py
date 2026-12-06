"""BOQ & cost-estimate audit (deterministic):
* item arithmetic: Amount = Quantity × Rate
* abstract totals: 'Total' = Σ amounts, 'Say' = ROUNDUP(Total)
* unit consistency of the same item code across sub-estimates
* potential duplicates / repeated quantities across sections
* cost-identity checks driven by each document's own labels (e.g. "GST @ 18% on Civil Cost")
* broken formula references (#REF!) and sub-estimate numbering gaps
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from pathlib import Path

from rapidfuzz import fuzz

from app.models import BOQItem, Document, ExtractedClaim
from app.core.config import get_settings
from app.services.extraction.xlsx import addr, cell_ref, load_workbook_model
from app.services.normalization.numbers import fmt_inr
from app.services.normalization.units import unit_family
from app.services.validation.common import claim_evidence, doc_label
from app.services.validation.types import ANOMALY, MISSING, VERIFIED, CheckOutput, EvidenceDraft, FindingDraft, ResultDraft


def _xl_ev(doc: Document, sheet_index: int | None, ref: str, excerpt: str, role="SOURCE_A", label=None) -> EvidenceDraft:
    return EvidenceDraft(doc.id, sheet_index, ref, excerpt=excerpt[:400], role=role, label=label or doc_label(doc))


def check_boq(items: list[BOQItem], docs: dict[int, Document]) -> CheckOutput:
    out = CheckOutput()
    sheet_idx: dict[tuple[int, str], int] = {}
    by_doc: dict[int, list[BOQItem]] = defaultdict(list)
    for it in items:
        by_doc[it.document_id].append(it)
    for doc_id, its in by_doc.items():
        doc = docs[doc_id]
        wb = load_workbook_model(Path(doc.storage_path), doc.sha256)
        for name in wb.order:
            sheet_idx[(doc_id, name)] = wb.sheets[name].index
        dl = doc_label(doc)
        zero_by_sheet = defaultdict(list)
        for it in its:

            si = sheet_idx.get((doc_id, it.sheet))
            if it.quantity is None or it.rate is None:
                it.arithmetic_status = "NOT_ENOUGH_DATA"
                continue
            if it.quantity < 0 or it.rate < 0:
                it.arithmetic_status = "FAIL"
                out.findings.append(FindingDraft(
                    "BOQ_ARITHMETIC", f"boqneg:{doc_id}:{it.sheet}:{it.row}", f"Negative quantity or rate in BOQ item ({it.sheet} row {it.row})",
                    ANOMALY, "Signed BOQ line requires review", "MAJOR",
                    f"{dl} '{it.sheet}' row {it.row} ('{it.description[:80]}'): quantity {it.quantity:,.2f} {it.unit or ''} × rate "
                    f"{it.rate:,.2f} = {fmt_inr(it.quantity * it.rate)}. A negative BOQ quantity reduces the sub-estimate total; it "
                    "typically arises when a deduction (e.g. reused cut exceeding fill) is booked against a supply item instead of "
                    "being shown as surplus/disposal.",
                    "A signed quantity or rate may represent a deduction or credit and changes how the BOQ total is interpreted.",
                    "Check the measurement and pricing convention and obtain the supporting calculation and approval.",
                    evidence=[_xl_ev(doc, si, f"'{it.sheet}'!{it.cell_refs['quantity']}", it.description)], documents_examined=[dl]))
                continue
            computed = it.quantity * it.rate
            it.computed_amount = computed
            if it.quantity == 0:
                zero_by_sheet[it.sheet].append(it)
            amt = it.amount
            if amt is None:
                it.arithmetic_status = "NOT_ENOUGH_DATA"
                out.results.append(ResultDraft("BOQ_ARITHMETIC", f"boq:{doc_id}:{it.sheet}:{it.row}",
                                               f"{it.sheet} item {it.item_no or it.row}", "NOT_ENOUGH_DATA",
                                               {"quantity": it.quantity, "rate": it.rate, "computed": computed,
                                                "reason": "No stated amount or cached formula result."}))
                continue
            tol = max(get_settings().cost_tolerance_inr, abs(computed) * 1e-9)
            if abs(amt - computed) <= tol:
                it.arithmetic_status = "PASS"
                out.results.append(ResultDraft("BOQ_ARITHMETIC", f"boq:{doc_id}:{it.sheet}:{it.row}",
                                               f"{it.sheet} item {it.item_no or it.row}", "CONSISTENT",
                                               {"quantity": it.quantity, "rate": it.rate, "amount": amt, "computed": computed}))
            else:
                it.arithmetic_status = "FAIL"
                out.findings.append(FindingDraft(
                    "BOQ_ARITHMETIC", f"boq:{doc_id}:{it.sheet}:{it.row}",
                    f"BOQ amount ≠ quantity × rate: {it.description[:60]}",
                    VERIFIED, "BOQ arithmetic error", "MAJOR" if abs(amt - computed) >= 1e5 else "MINOR",
                    f"{dl} '{it.sheet}' row {it.row}: {it.quantity:,.3f} {it.unit or ''} × Rs {it.rate:,.2f} = {fmt_inr(computed)}, "
                    f"but the amount column shows {fmt_inr(amt)} (difference {fmt_inr(amt - computed)}).",
                    f"Amount must equal Quantity × Rate (tolerance Rs {tol:g}).", "Correct the amount (or the quantity/rate) and re-total the abstract.",
                    conflicting_values=[{"label": "Quantity × Rate", "display": fmt_inr(computed)}, {"label": "Stated amount", "display": fmt_inr(amt)}],
                    calculation={"method": "amount = quantity × rate", "quantity": it.quantity, "rate": it.rate, "computed": computed,
                                 "stated": amt, "formula": it.amount_formula},
                    evidence=[_xl_ev(doc, si, f"'{it.sheet}'!{it.cell_refs['amount']}", it.description)], documents_examined=[dl]))

        for sheet, zeros in zero_by_sheet.items():
            total_items = [i for i in its if i.sheet == sheet]
            if len(zeros) == len(total_items) and len(zeros) >= 3:
                out.findings.append(FindingDraft(
                    "BOQ_ARITHMETIC", f"boqzero:{doc_id}:{sheet}", f"Sub-estimate '{sheet}' has zero quantity for all {len(zeros)} items",
                    ANOMALY, "Scope change (dropped scope?)", "ADVISORY",
                    f"{dl} '{sheet}' ({zeros[0].sub_estimate or 'sub-estimate'}): every item has quantity 0, so the sub-estimate totals Rs 0.",
                    "A fully zero abstract usually indicates scope removed in a revision but the sheet retained.",
                    "Confirm the scope was intentionally removed and that no quantity moved elsewhere without trace.",
                    evidence=[_xl_ev(doc, sheet_idx.get((doc_id, sheet)), f"'{sheet}'", zeros[0].description)], documents_examined=[dl]))
        _abstract_totals(out, doc, wb, its, sheet_idx)
    _unit_consistency(out, items, docs, sheet_idx)
    _duplicates(out, items, docs, sheet_idx)
    return out


SUM_RX = re.compile(r"SUM\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)", re.I)


def _col(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def _abstract_totals(out, doc, wb, its, sheet_idx):
    """Re-sum the range named in each 'Total' cell's own SUM formula and compare; check 'Say' rounding."""
    dl = doc_label(doc)
    for sheet in sorted({i.sheet for i in its}):
        sm = wb.sheet(sheet)
        for (r, c), f in sorted(sm.formulas.items()):
            m = SUM_RX.search(f)
            if not m or not isinstance(sm.v(r, c), (int, float)):
                continue
            label = " ".join(str(sm.v(r, cc) or "") for cc in range(1, c)).strip().lower()
            if not label.startswith("total") and "total" not in label[:20]:
                continue
            c1, r1, c2, r2 = _col(m.group(1)), int(m.group(2)), _col(m.group(3)), int(m.group(4))
            vals = [sm.v(rr, cc) for rr in range(r1, r2 + 1) for cc in range(c1, c2 + 1)]
            if any(isinstance(v, str) and v.startswith("#") for v in vals):
                continue  # broken references are reported by the workbook-integrity check
            s = sum(v for v in vals if isinstance(v, (int, float)))
            stated = float(sm.v(r, c))
            k = f"abstot:{doc.id}:{sheet}:{r}"
            if abs(stated - s) <= 1.0:
                out.results.append(ResultDraft("BOQ_ARITHMETIC", k, f"{sheet} total ({addr(r, c)})", "CONSISTENT",
                                               {"stated": stated, "recomputed": s, "range": m.group(0)}))
            else:
                out.findings.append(FindingDraft(
                    "BOQ_ARITHMETIC", k, f"Abstract total ≠ re-summed range in '{sheet}'", VERIFIED, "Total reconciliation failure",
                    "MAJOR", f"{dl} '{sheet}'!{addr(r, c)}: stated {fmt_inr(stated)}; independent re-sum of {m.group(0)} = {fmt_inr(s)}.",
                    "Total must equal the sum of the range it names.", "Recalculate the workbook and re-issue the abstract.",
                    calculation={"range": m.group(0), "recomputed": s, "stated": stated}, financial_exposure_inr=abs(stated - s),
                    evidence=[_xl_ev(doc, sm.index, cell_ref(sheet, r, c), f"{label[:40]} = {stated:,.2f} ({f})")], documents_examined=[dl]))
            # 'Say' row right below
            for rr in range(r + 1, r + 4):
                sv, sf = sm.v(rr, c), sm.f(rr, c) or ""
                if isinstance(sv, (int, float)) and re.search(r"ROUND", sf, re.I):
                    exp = math.ceil(stated - 1e-9) if "ROUNDUP" in sf.upper() else round(stated)
                    k2 = f"abssay:{doc.id}:{sheet}:{rr}"
                    status = abs(sv - exp) <= 1.0
                    out.results.append(ResultDraft("BOQ_ARITHMETIC", k2, f"{sheet} 'Say' rounding", "CONSISTENT" if status else "INCONSISTENT",
                                                   {"say": sv, "total": stated}))
                    break
        parsed = sum(i.amount or 0 for i in its if i.sheet == sheet)
        out.results.append(ResultDraft("BOQ_ARITHMETIC", f"abscov:{doc.id}:{sheet}", f"{sheet} items parsed", "CONSISTENT",
                                       {"items": len([i for i in its if i.sheet == sheet]), "sum_of_parsed_amounts": parsed}))


def _unit_consistency(out, items, docs, sheet_idx):
    groups = defaultdict(list)
    for it in items:
        if it.item_code and re.match(r"^[\d]", it.item_code):
            groups[(it.document_id, it.item_code.strip())].append(it)
    for (doc_id, code), its in groups.items():
        fams = defaultdict(list)
        for i in its:
            fams[unit_family(i.unit) or (i.unit or "?")].append(i)
        if len(fams) < 2:
            continue
        doc = docs[doc_id]
        lines = [f"'{i.sheet}' row {i.row}: unit '{i.unit}' (qty {i.quantity:,.2f})" for f in fams.values() for i in f]
        nonzero = any((i.quantity or 0) > 0 for f in fams.values() for i in f if f is not max(fams.values(), key=len))
        out.findings.append(FindingDraft(
            "BOQ_ARITHMETIC", f"unit:{doc_id}:{code}", f"Unit mismatch for item {code} across sub-estimates ({', '.join(sorted(fams))})",
            VERIFIED, "Unit mismatch", "MAJOR" if nonzero else "MINOR",
            f"{doc_label(doc)}: the same SoR item {code} ('{its[0].description[:70]}') is measured in different units:\n- " + "\n- ".join(lines)
            + ("" if nonzero else "\nThe minority-unit rows currently carry zero quantity, so there is no cost effect at present."),
            "One SoR item must be measured in one unit; the rate applies per that unit only.",
            "Correct the unit (and the measurement basis) of the inconsistent rows.",
            evidence=[_xl_ev(doc, sheet_idx.get((doc_id, i.sheet)), f"'{i.sheet}'!{i.cell_refs.get('quantity', '')}", i.description,
                             role="SOURCE_A" if n == 0 else "SOURCE_B")
                      for n, f in enumerate(fams.values()) for i in f[:2]],
            documents_examined=[doc_label(doc)]))


def _duplicates(out, items, docs, sheet_idx):
    nz = [i for i in items if (i.quantity or 0) > 10]
    seen = set()
    for a_i, a in enumerate(nz):
        for b in nz[a_i + 1:]:
            if a.document_id != b.document_id or a.sheet == b.sheet and a.row == b.row:
                continue
            same_qty = abs(a.quantity - b.quantity) <= 1e-6 * max(a.quantity, b.quantity)
            if not same_qty:
                continue
            sim = fuzz.token_set_ratio(a.description.lower(), b.description.lower())
            if sim < 90 or a.unit != b.unit or (a.item_code or "") != (b.item_code or ""):
                continue
            key = f"dup:{a.document_id}:{a.sheet}:{a.row}:{b.sheet}:{b.row}"
            if key in seen:
                continue
            seen.add(key)
            doc = docs[a.document_id]
            out.findings.append(FindingDraft(
                "INTEGRITY", key, f"Potential duplicate: identical quantity {a.quantity:,.2f} {a.unit or ''} for similar items",
                ANOMALY, "Potential duplicate", "MAJOR" if a.sheet != b.sheet else "MINOR",
                f"{doc_label(doc)}: '{a.sheet}' row {a.row} and '{b.sheet}' row {b.row} carry the same quantity "
                f"{a.quantity:,.3f} {a.unit or ''} for items with {sim:.0f}% description similarity:\n- {a.description[:110]}\n- {b.description[:110]}",
                "Identical non-trivial quantity + near-identical description in two places can indicate double counting "
                "or overlapping scope. It can also be legitimate (same area, different layers).",
                "Confirm the two entries measure different physical work (location/layer/side); otherwise remove one.",
                financial_exposure_inr=min(a.amount or 0, b.amount or 0) or None,
                evidence=[_xl_ev(doc, sheet_idx.get((a.document_id, a.sheet)), f"'{a.sheet}'!{a.cell_refs['quantity']}", a.description),
                          _xl_ev(doc, sheet_idx.get((b.document_id, b.sheet)), f"'{b.sheet}'!{b.cell_refs['quantity']}", b.description, role="SOURCE_B")],
                documents_examined=[doc_label(doc)]))


# ---------------------------------------------------------------------------- cost identities
# Each identity is applied ONLY if the document's own label states the basis (regex on the claim text).
IDENTITIES = [
    ("cost.labour_cess", r"labour cess @ ?1 ?%", lambda v: 0.01 * v["cost.total_civil_cost"], "1% × Total Civil Cost"),
    ("cost.civil_incl_cess_us", r".", lambda v: v["cost.total_civil_cost"] + v["cost.labour_cess"] + v["cost.utility_shifting"], "Total civil + labour cess + utility shifting"),
    ("cost.gst", r"18 ?%", lambda v: 0.18 * v["cost.civil_incl_cess_us"], "18% × (A)"),
    ("cost.civil_with_gst", r".", lambda v: v["cost.civil_incl_cess_us"] + v["cost.gst"], "(A) + GST"),
    ("cost.ic_preop", r"1 ?% on \(a\)", lambda v: 0.01 * v["cost.civil_incl_cess_us"], "1% × (A)"),
    ("cost.financing", r"1\.5 ?% on debt \(70 ?% of \(a\)\)", lambda v: 0.015 * 0.70 * v["cost.civil_incl_cess_us"], "1.5% × 70% × (A) (as labelled)"),
    ("cost.total_estimated_project_cost", r".", lambda v: v["cost.civil_with_gst"] + v["cost.ic_preop"] + v["cost.financing"] + v["cost.idc"], "(B) + ii + iii + iv"),
    ("cost.contingencies", r"1 ?% on \(a\)", lambda v: 0.01 * v["cost.civil_incl_cess_us"], "1% × (A)"),
    ("cost.supervision", r"1 ?% on \(a\)", lambda v: 0.01 * v["cost.civil_incl_cess_us"], "1% × (A)"),
    ("cost.om", r"2\.5 ?% of \(a\) with gst", lambda v: 0.025 * 1.18 * v["cost.civil_incl_cess_us"], "2.5% × (A) × 1.18"),
    ("cost.total_centages", r".", lambda v: v["cost.contingencies"] + v["cost.price_escalation"] + v["cost.supervision"] + v["cost.om"], "v + vi + vii + viii"),
    ("cost.pre_construction", r".", lambda v: v["cost.forest"] + v["cost.land_acquisition"] + v["cost.env_mitigation"], "ix + x + xi"),
    ("cost.total_project_cost", r".", lambda v: v["cost.total_estimated_project_cost"] + v["cost.total_centages"] + v["cost.pre_construction"], "(C) + (D) + (E)"),
]


def check_cost_identities(claims: list[ExtractedClaim], docs: dict[int, Document]) -> CheckOutput:
    out = CheckOutput()
    per_doc: dict[tuple[int, str], dict[str, ExtractedClaim]] = defaultdict(dict)
    for c in claims:
        if c.parameter.startswith("cost.") and c.normalized_value is not None and c.entity_key in ("project", "project:epc"):
            cur = per_doc[(c.document_id, c.entity_key)].get(c.parameter)
            if cur is None or (c.precision or 0) < (cur.precision or 0):
                per_doc[(c.document_id, c.entity_key)][c.parameter] = c
    for (doc_id, ent), cl in per_doc.items():
        doc = docs[doc_id]
        dl = doc_label(doc) + (" (EPC recap)" if ent == "project:epc" else "")
        vals = {k: c.normalized_value for k, c in cl.items()}
        # Σ sub-estimates = Total Civil Cost
        subs = {k: c for k, c in cl.items() if k.startswith("cost.se.")}
        if "cost.total_civil_cost" in cl and len(subs) >= 5:
            s = sum(c.normalized_value for c in subs.values())
            tc = cl["cost.total_civil_cost"]
            prec = sum((c.precision or 1) for c in subs.values()) / 2 + (tc.precision or 1)
            k = f"costsum:{doc_id}:{ent}"
            if abs(s - tc.normalized_value) <= prec:
                out.results.append(ResultDraft("COST_IDENTITY", k, f"{dl}: Σ sub-estimates = Total Civil Cost", "CONSISTENT",
                                               {"sum": s, "stated": tc.normalized_value, "n": len(subs)}))
            else:
                out.findings.append(FindingDraft(
                    "COST_IDENTITY", k, f"Σ sub-estimates ≠ Total Civil Cost in {dl}", VERIFIED, "Cost arithmetic error", "MAJOR",
                    f"{dl}: the {len(subs)} sub-estimates sum to {fmt_inr(s)} but Total Civil Cost is stated as {fmt_inr(tc.normalized_value)} "
                    f"(difference {fmt_inr(tc.normalized_value - s)}).",
                    "Total Civil Cost must equal the sum of the listed sub-estimates.", "Re-total the cost abstract.",
                    calculation={"method": "Σ sub-estimates", "sum": s, "stated": tc.normalized_value, "components": {k: c.normalized_value for k, c in subs.items()}},
                    financial_exposure_inr=abs(tc.normalized_value - s),
                    evidence=[claim_evidence(tc, docs, "SOURCE_A")] + [claim_evidence(c, docs, "SUPPORTING") for c in list(subs.values())[:4]],
                    documents_examined=[dl]))
        for target, label_rx, fn, basis in IDENTITIES:
            if target not in cl:
                continue
            tc = cl[target]
            if not re.search(label_rx, (tc.raw_text or "").lower()):
                out.results.append(ResultDraft("COST_IDENTITY", f"costid:{doc_id}:{ent}:{target}", f"{dl}: {target}", "NOT_APPLICABLE",
                                               {"reason": "label does not state this basis"}))
                continue
            try:
                expected = fn(vals)
            except KeyError as e:
                out.results.append(ResultDraft("COST_IDENTITY", f"costid:{doc_id}:{ent}:{target}", f"{dl}: {target}", "NOT_ENOUGH_DATA",
                                               {"missing": str(e)}))
                continue
            tol = max(2.0, (tc.precision or 1.0) * 0.5 + 0.5 * sum((cl[k].precision or 1) for k in cl if k != target) / max(len(cl), 1) * 2)
            if doc.file_format == "pptx":
                tol = max(tol, 0.011e7)  # values printed to 0.01 Cr
            diff = tc.normalized_value - expected
            k = f"costid:{doc_id}:{ent}:{target}"
            if abs(diff) <= tol:
                out.results.append(ResultDraft("COST_IDENTITY", k, f"{dl}: {target} = {basis}", "CONSISTENT",
                                               {"stated": tc.normalized_value, "expected": expected}))
                continue
            label_basis = label_rx != "."
            out.findings.append(FindingDraft(
                "COST_IDENTITY", k,
                (f"{tc.raw_text.split('=')[0].split('|')[0].strip()[:70]}: computed basis differs from its label"
                 if label_basis else f"Cost roll-up mismatch for {target.replace('cost.', '')} in {dl}"),
                VERIFIED if not label_basis else ANOMALY, "Calculation-basis inconsistency" if label_basis else "Cost arithmetic error",
                "MAJOR" if abs(diff) >= 1e6 else "MINOR",
                f"{dl}: '{(tc.raw_text or '')[:120]}' is stated as {fmt_inr(tc.normalized_value)}; applying the basis written in its "
                f"own label ({basis}) gives {fmt_inr(expected)} — difference {fmt_inr(diff)}.",
                f"Recomputed using the document's own stated basis ({basis}); tolerance {fmt_inr(tol)} for printed rounding.",
                "Either correct the formula to match the label or correct the label to describe the basis actually used.",
                conflicting_values=[{"label": "Stated", "display": fmt_inr(tc.normalized_value)}, {"label": f"Expected ({basis})", "display": fmt_inr(expected)}],
                calculation={"method": basis, "stated": tc.normalized_value, "expected": expected, "difference": diff,
                             "inputs": {k2: vals.get(k2) for k2 in vals if k2 in ("cost.total_civil_cost", "cost.civil_incl_cess_us", "cost.civil_with_gst")}},
                financial_exposure_inr=abs(diff),
                evidence=[claim_evidence(tc, docs, "SOURCE_A")], documents_examined=[dl], affected_entities=[target]))
        # escalation basis: "2.5% p.a." with an unstated number of years
        if "cost.price_escalation" in cl and "cost.civil_incl_cess_us" in cl and "p.a" in (cl["cost.price_escalation"].raw_text or "").lower():
            ratio = cl["cost.price_escalation"].normalized_value / (0.025 * cl["cost.civil_incl_cess_us"].normalized_value)
            out.results.append(ResultDraft("COST_IDENTITY", f"escal:{doc_id}:{ent}", f"{dl}: escalation years implied",
                                           "REVIEW_REQUIRED", {"implied_years": round(ratio, 3),
                                                               "note": "label states 2.5% p.a. but not the number of years"}))
    return out


def check_workbook_integrity(docs: dict[int, Document]) -> CheckOutput:
    out = CheckOutput()
    for doc in docs.values():
        summ = (doc.extraction_summary or {}).get("xlsx") or {}
        errs = summ.get("error_cells") or {}
        if not errs:
            continue
        wb = load_workbook_model(Path(doc.storage_path), doc.sha256)
        key_sheets = set(summ.get("recap_sheets", [])) | set(summ.get("abstract_sheets", []))
        referenced_by_key = set()
        for name in key_sheets:
            sm = wb.sheet(name)
            for f in sm.formulas.values():
                for m in re.finditer(r"'([^']+)'!|([A-Za-z][\w\-\.\(\)]*)!", f):
                    referenced_by_key.add(m.group(1) or m.group(2))
        dl = doc_label(doc)
        groups = {True: [], False: []}
        for sheet, cells in errs.items():
            groups[sheet in referenced_by_key].append((sheet, cells))
        for feeds, lst in groups.items():
            if not lst:
                continue
            lst.sort(key=lambda x: -len(x[1]))
            total = sum(len(c) for _, c in lst)
            out.findings.append(FindingDraft(
                "INTEGRITY", f"refErr:{doc.id}:{'linked' if feeds else 'orphan'}",
                f"{total} broken formula/error cells in {len(lst)} "
                + ("sheets referenced by the abstract/recap" if feeds else "supporting sheets not referenced by the abstract/recap"),
                VERIFIED, "Broken calculation chain" if feeds else "Missing supporting calculation", "MAJOR" if feeds else "MINOR",
                f"{dl}: error values / #REF! references found in:\n- "
                + "\n- ".join(f"'{sh}': {len(c)} cell(s), e.g. {', '.join(c[:6])}" for sh, c in lst[:15])
                + (" …" if len(lst) > 15 else "")
                + ("\nThese sheets are referenced by abstract/recap formulas, so broken cells can affect reported quantities."
                   if feeds else "\nThese sheets are not referenced by the abstract/recap, so reported totals do not depend on them; "
                   "they appear to be stale or orphaned supporting calculations that cannot be used to verify quantities."),
                "Spreadsheet error values (#REF!, #VALUE!, #N/A …) indicate references to deleted cells or sheets.",
                "Repair or remove broken calculations; where a sheet supports a BOQ quantity, re-establish and recheck it.",
                calculation={"sheets": {sh: c[:50] for sh, c in lst}},
                evidence=[EvidenceDraft(doc.id, wb.sheet(sh).index if wb.sheet(sh) else None, f"'{sh}'!{c[0]}",
                                        excerpt=f"error cells: {', '.join(c[:10])}", role="SOURCE_A", label=dl) for sh, c in lst[:5]],
                documents_examined=[dl]))
        # sub-estimate numbering gaps in the recap
        for name in summ.get("recap_sheets", []):
            sm = wb.sheet(name)
            nums = []
            for (r, c), v in sm.values.items():
                m = re.match(r"sub estimate no\.?\s*(\d+)", str(v).lower())
                if m:
                    nums.append(int(m.group(1)))
            if nums:
                missing = sorted(set(range(1, max(nums) + 1)) - set(nums))
                if missing:
                    out.findings.append(FindingDraft(
                        "INTEGRITY", f"subestgap:{doc.id}:{name}", f"Sub-estimate numbering gap in '{name}': No. {', '.join(map(str, missing))} not listed",
                        MISSING, "Missing supporting evidence", "ADVISORY",
                        f"{dl} '{name}' lists Sub Estimates {sorted(set(nums))}; No. {', '.join(map(str, missing))} does not appear.",
                        "A numbering gap may indicate a sub-estimate removed in revision or omitted from the total.",
                        "Confirm the missing sub-estimate was intentionally deleted (and record why) or restore it.",
                        evidence=[EvidenceDraft(doc.id, sm.index, f"'{name}'", excerpt="Sub-estimate list", role="ABSENCE", label=dl)],
                        documents_examined=[dl], missing_evidence=[f"Sub Estimate No. {m}" for m in missing]))
    return out
