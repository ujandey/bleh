"""Revision comparison and scope-drift exposure.

    E_Q  = Σ p_i · max(0, q_i1 − q_i0)          (positive quantity exposure, existing items)
    E_N  = Σ p_j · q_j                            (new items not in the original)
    SDFE = (E_Q + E_N) / (C_0 + ε)

When only amounts are available (cost-head columns 'Old Amount' vs current), the amount change is
used as p·Δq and the report says so explicitly: amount changes mix quantity and rate effects.
Exposure is NOT a loss; it is the value of change that needs traceable justification.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path


from app.models import BOQItem, Document, ExtractedClaim, Page
from app.services.extraction.xlsx import load_workbook_model
from app.services.ingestion.classifier import revision_number
from app.services.normalization.numbers import fmt_inr
from app.services.normalization.units import unit_family
from app.services.validation.common import claim_evidence, doc_label, fmt_value
from app.services.validation.types import ANOMALY, CheckOutput, EvidenceDraft, FindingDraft, ResultDraft

JUSTIFICATION_RX = re.compile(r"change of scope|revised due to|revision note|justification|modified as per|as per (?:the )?(?:approval|comments)", re.I)


def scope_drift(old: dict[str, tuple[float, float]], new: dict[str, tuple[float, float]], c0: float) -> dict:
    """old/new: key -> (quantity, rate). Returns E_Q, E_N, SDFE and per-item lines."""
    lines, e_q, e_n = [], 0.0, 0.0
    for k, (q1, p1) in new.items():
        if k in old:
            q0, p0 = old[k]
            inc = max(0.0, q1 - q0)
            e_q += p1 * inc
            lines.append({"key": k, "q0": q0, "q1": q1, "rate": p1, "rate_old": p0, "positive_exposure": p1 * inc,
                          "status": "CHANGED" if abs(q1 - q0) > 1e-9 or abs(p1 - p0) > 1e-9 else "UNCHANGED",
                          "rate_changed": abs(p1 - p0) > 1e-9})
        else:
            e_n += p1 * q1
            lines.append({"key": k, "q0": None, "q1": q1, "rate": p1, "positive_exposure": p1 * q1, "status": "NEW"})
    for k in old:
        if k not in new:
            lines.append({"key": k, "q0": old[k][0], "q1": None, "rate": old[k][1], "positive_exposure": 0.0, "status": "DELETED"})
    return {"E_Q": e_q, "E_N": e_n, "C0": c0, "SDFE": (e_q + e_n) / c0 if c0 > 0 else None, "lines": lines}


def check_revisions(docs: dict[int, Document], claims: list[ExtractedClaim], items: list[BOQItem],
                    pages_text: dict[int, str]) -> CheckOutput:
    out = CheckOutput()
    for doc in docs.values():
        summ = (doc.extraction_summary or {}).get("xlsx") or {}
        rcs = summ.get("revision_columns", [])
        has_ham = any("ham" in rc["sheet"].lower() for rc in rcs)
        for rc in rcs:
            if has_ham and "epc" in rc["sheet"].lower():
                continue  # EPC recap repeats the same sub-estimates; reported once under HAM
            _recap_revisions(out, doc, rc)
        tcs = summ.get("tcs_sheets", [])
        old = [t for t in tcs if t["old"]]
        new = [t for t in tcs if not t["old"]]
        if old and new:
            _tcs_revision(out, doc, old[0], new[0])
    # document families with several uploaded revisions
    fam: dict[str, list[Document]] = defaultdict(list)
    for d in docs.values():
        fam[d.family_key].append(d)
    for key, ds in fam.items():
        if len(ds) < 2:
            continue
        ds = [d for d in ds if revision_number(d.revision_label) is not None]
        ds.sort(key=lambda d: (revision_number(d.revision_label), d.id))
        for d0, d1 in zip(ds, ds[1:]):
            if revision_number(d0.revision_label) == revision_number(d1.revision_label):
                continue
            _claim_revision(out, d0, d1, claims, docs, pages_text)
            _boq_revision(out, d0, d1, items, pages_text)
    return out


def _recap_revisions(out, doc, rc):
    dl = doc_label(doc)
    for col in rc["columns"]:
        rows = [r for r in rc["rows"] if r["head"].startswith("cost.se.")]
        old_tot = sum((r["old"].get(col) or 0) for r in rows)
        if old_tot <= 0:
            continue
        lines, e_q, e_n = [], 0.0, 0.0
        for r in rows:
            o, n = r["old"].get(col), r["current"]
            if o is None or o == 0:
                if n:
                    e_n += n
                    lines.append({"head": r["description"], "old": o, "new": n, "change": n, "status": "NO PRIOR AMOUNT"})
                continue
            ch = n - o
            e_q += max(0.0, ch)
            lines.append({"head": r["description"], "old": o, "new": n, "change": ch, "pct": ch / o,
                          "status": "INCREASE" if ch > 0 else "DECREASE" if ch < 0 else "UNCHANGED"})
        sdfe = (e_q + e_n) / old_tot
        key = f"rev:{doc.id}:{rc['sheet']}:{col}"
        out.results.append(ResultDraft("REVISION", key, f"{rc['sheet']} current vs '{col}'", "REVIEW_REQUIRED",
                                       {"E_Q": e_q, "E_N": e_n, "C0": old_tot, "SDFE": sdfe, "lines": lines}))
        big = [l for l in lines if l["status"] in ("INCREASE", "DECREASE") and abs(l["change"]) >= 1e7 and abs(l.get("pct", 1)) >= 0.2]
        newh = [l for l in lines if l["status"] == "NO PRIOR AMOUNT"]
        if not big and not newh:
            continue
        txt = [f"{l['head'][:60]}: {fmt_inr(l['old'])} → {fmt_inr(l['new'])} ({l['pct']:+.0%})" for l in big]
        txt += [f"{l['head'][:60]}: no '{col}' value; current {fmt_inr(l['new'])}" for l in newh]
        out.findings.append(FindingDraft(
            "REVISION", key, f"Unexplained cost-head changes between '{col}' and the current estimate ({len(big) + len(newh)} heads)",
            ANOMALY, "Unexplained deviation", "MAJOR",
            f"{dl} '{rc['sheet']}' keeps a '{col}' column. Changes ≥ Rs 1 Cr and ≥ 20%:\n- " + "\n- ".join(txt) +
            f"\nPositive exposure E_Q = {fmt_inr(e_q)}; heads without a prior amount E_N = {fmt_inr(e_n)}; "
            f"C₀ (Σ old sub-estimates) = {fmt_inr(old_tot)}; SDFE = {sdfe:.2%}. Amount changes combine quantity, rate and "
            "re-classification effects; no change note explaining them was found in the workbook.",
            "Large revision-to-revision movements in cost heads without a traceable change record.",
            "Request the revision change register (what changed, why, approval reference) for each listed head.",
            calculation={"method": "SDFE on cost-head amounts (amount change used as p·Δq)", "E_Q": e_q, "E_N": e_n, "C0": old_tot,
                         "SDFE": sdfe, "lines": lines},
            financial_exposure_inr=e_q + e_n,
            evidence=[EvidenceDraft(doc.id, None, r["old_refs"][col], excerpt=f"{r['description'][:80]} old={r['old'].get(col)} new={r['current']}",
                                    role="SOURCE_A", label=dl) for r in rc["rows"]
                      if r["head"].startswith("cost.se.") and any(r["description"] == l["head"] for l in big + newh)][:8],
            documents_examined=[dl], missing_evidence=["revision change register / justification"]))


def _tcs_revision(out, doc, old, new):
    dl = doc_label(doc)
    o = {r["label"]: r["length_m"] for r in old["rows"]}
    n = {r["label"]: r["length_m"] for r in new["rows"]}
    to, tn = sum(o.values()), sum(n.values())
    renamed = sorted(set(o) ^ set(n))
    key = f"tcsrev:{doc.id}"
    out.results.append(ResultDraft("REVISION", key, f"TCS lengths '{old['sheet']}' vs '{new['sheet']}'", "REVIEW_REQUIRED",
                                   {"old_total": to, "new_total": tn, "labels_changed": renamed}))
    out.findings.append(FindingDraft(
        "REVISION", key, f"Cross-section configuration revised: total {to:,.1f} m → {tn:,.1f} m; TCS set changed",
        ANOMALY, "Revision inconsistency", "MINOR",
        f"{dl}: '{old['sheet']}' lists {len(o)} TCS types totalling {to:,.1f} m; '{new['sheet']}' lists {len(n)} types totalling {tn:,.1f} m "
        f"(Δ {tn - to:+,.1f} m). Labels present in only one version: {', '.join(renamed) or 'none'}. "
        "The superseded sheet is retained without a mapping between old and new TCS types.",
        "Old and current cross-section summaries coexist with different totals and different TCS numbering.",
        "Record the old→new TCS mapping and confirm no measurement sheet still references the superseded sheet.",
        calculation={"old": o, "new": n, "old_total": to, "new_total": tn},
        evidence=[EvidenceDraft(doc.id, None, old["rows"][0]["ref"], excerpt=f"old total {to:,.1f} m", role="SOURCE_A", label=dl),
                  EvidenceDraft(doc.id, None, new["rows"][0]["ref"], excerpt=f"new total {tn:,.1f} m", role="SOURCE_B", label=dl)],
        documents_examined=[dl]))


def _claim_revision(out, d0, d1, claims, docs, pages_text):
    c0 = {(c.entity_key, c.parameter): c for c in claims if c.document_id == d0.id and c.normalized_value is not None}
    c1 = {(c.entity_key, c.parameter): c for c in claims if c.document_id == d1.id and c.normalized_value is not None}
    justified = bool(JUSTIFICATION_RX.search(pages_text.get(d1.id, "")))
    changes = []
    for k in sorted(set(c0) & set(c1)):
        a, b = c0[k], c1[k]
        if abs(a.normalized_value - b.normalized_value) > max(a.precision or 0, b.precision or 0, 1e-9):
            changes.append((a, b))
    key = f"claimrev:{d0.id}:{d1.id}"
    out.results.append(ResultDraft("REVISION", key, f"{doc_label(d0)} → {doc_label(d1)}", "REVIEW_REQUIRED" if changes else "CONSISTENT",
                                   {"changed": len(changes), "justification_text_found": justified}))
    if changes and not justified:
        out.findings.append(FindingDraft(
            "REVISION", key, f"{len(changes)} value(s) changed between revisions without a recorded justification",
            ANOMALY, "Unexplained deviation", "MAJOR",
            f"{doc_label(d0)} ({d0.revision_label or 'earlier'}) → {doc_label(d1)} ({d1.revision_label or 'later'}):\n- "
            + "\n- ".join(f"{a.parameter} [{a.entity_key}]: {fmt_value(a.parameter, a.normalized_value, a.normalized_unit)} → "
                          f"{fmt_value(b.parameter, b.normalized_value, b.normalized_unit)}" for a, b in changes[:15]),
            "Field-level revision comparison found changed values and the newer revision contains no change justification text.",
            "Obtain the revision note/approval for each change.",
            evidence=[x for a, b in changes[:4] for x in (claim_evidence(a, docs, "SOURCE_A"), claim_evidence(b, docs, "SOURCE_B"))],
            documents_examined=[doc_label(d0), doc_label(d1)], missing_evidence=["revision justification"]))


def _key(it: BOQItem) -> str:
    return "|".join((it.item_code or "", re.sub(r"\s+", " ", it.description.lower())[:80], it.sheet.lower()))


def _boq_revision(out, d0, d1, items, pages_text):
    i0 = [i for i in items if i.document_id == d0.id and i.quantity is not None]
    i1 = [i for i in items if i.document_id == d1.id and i.quantity is not None]
    if not i0 or not i1:
        return
    old_items, new_items = ({_key(i): i for i in group} for group in (i0, i1))
    ambiguous = len(old_items) != len(i0) or len(new_items) != len(i1)
    invalid_price = any(i.rate is None or i.rate < 0 or i.quantity < 0 or not unit_family(i.unit) for i in i0 + i1)
    mismatched_units = any(old_items[k].unit.strip().lower() != new_items[k].unit.strip().lower()
                           for k in old_items.keys() & new_items.keys()
                           if old_items[k].unit and new_items[k].unit)
    key = f"boqrev:{d0.id}:{d1.id}"
    if ambiguous or invalid_price or mismatched_units:
        out.results.append(ResultDraft("REVISION", key, "Comparable BOQ revision exposure", "NOT_ENOUGH_DATA",
                                       {"ambiguous_items": ambiguous, "incomplete_or_signed_lines": invalid_price,
                                        "mismatched_units": mismatched_units}))
        return
    old = {k: (i.quantity, i.rate) for k, i in old_items.items()}
    new = {k: (i.quantity, i.rate) for k, i in new_items.items()}
    c0 = sum(q * p for q, p in old.values())
    res = scope_drift(old, new, c0)
    justified = bool(JUSTIFICATION_RX.search(pages_text.get(d1.id, "")))
    out.calculations.append({"calc_key": key, "calc_type": "SCOPE_DRIFT", "title": f"Scope drift {doc_label(d0)} → {doc_label(d1)}",
                             "method": "E_Q = Σ p·max(0, q1−q0); E_N = Σ p·q (new items); SDFE = (E_Q+E_N)/C0",
                             "inputs": {"old_items": len(old), "new_items": len(new)}, "result": res,
                             "assumptions": ["Candidates are matched by sheet, item code and normalized description."],
                             "missing_inputs": [] if justified else ["change justification"], "qualifications": [
                                 "Exposure is the value of change requiring justification, not a financial loss."], "status": "COMPUTED"})
    news = [l for l in res["lines"] if l["status"] == "NEW"]
    incs = [l for l in res["lines"] if l["status"] == "CHANGED" and (l["q1"] or 0) > (l["q0"] or 0)]
    rates = [l for l in res["lines"] if l.get("rate_changed")]
    if news:
        out.findings.append(FindingDraft(
            "REVISION", key + ":new", f"{len(news)} new BOQ item(s) in {doc_label(d1)} not present in {doc_label(d0)}",
            ANOMALY, "Scope-extension exception", "MAJOR",
            "Items added in the later revision:\n- " + "\n- ".join(f"{l['key'].split('|')[1][:80]} — {l['q1']:,.2f} × Rs {l['rate']:,.2f} = {fmt_inr(l['q1'] * l['rate'])}" for l in news)
            + f"\nE_N = {fmt_inr(res['E_N'])}. "
            + (f"SDFE = {res['SDFE']:.2%} of the original BOQ value {fmt_inr(c0)}." if c0 > 0 else
               "Exposure ratio unavailable without a positive original BOQ value.")
            + ("" if justified else " No change-of-scope justification or approval reference was found in the submitted revision."),
            "Items have no exact sheet, item code and description match in the earlier revision.",
            "Obtain the change-of-scope justification and approval reference for each new item; confirm it is not already covered by an existing item.",
            calculation=res, financial_exposure_inr=res["E_N"], documents_examined=[doc_label(d0), doc_label(d1)],
            missing_evidence=[] if justified else ["change-of-scope approval reference"],
            evidence=[EvidenceDraft(d1.id, None, f"'{i.sheet}'!{i.cell_refs.get('description')}", excerpt=i.description[:200], role="SOURCE_B",
                                    label=doc_label(d1)) for i in i1 if _key(i) in {l['key'] for l in news}][:5]))
    if incs:
        out.findings.append(FindingDraft(
            "REVISION", key + ":inc", f"Quantity increases between BOQ revisions (E_Q = {fmt_inr(res['E_Q'])})",
            ANOMALY, "Unexplained deviation", "MAJOR" if not justified else "MINOR",
            "Quantity increases:\n- " + "\n- ".join(f"{l['key'].split('|')[1][:70]}: {l['q0']:,.2f} → {l['q1']:,.2f} (+{fmt_inr(l['positive_exposure'])})" for l in incs),
            "Quantities increased between revisions.", "Verify the design change behind each increase.",
            calculation=res, financial_exposure_inr=res["E_Q"], documents_examined=[doc_label(d0), doc_label(d1)]))
    if rates:
        out.findings.append(FindingDraft(
            "REVISION", key + ":rate", f"{len(rates)} rate change(s) between BOQ revisions",
            ANOMALY, "Rate anomaly", "MINOR",
            "Rates changed:\n- " + "\n- ".join(f"{l['key'].split('|')[1][:70]}: Rs {l['rate_old']:,.2f} → Rs {l['rate']:,.2f}" for l in rates),
            "Unit rates differ between revisions of the same estimate.", "Confirm the SoR edition / rate analysis behind each change.",
            calculation={"lines": rates}, documents_examined=[doc_label(d0), doc_label(d1)]))
