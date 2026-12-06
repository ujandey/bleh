"""Rule-based technical validation with temporal applicability.

Statuses: PASS | FAIL | REVIEW_REQUIRED | NOT_ENOUGH_DATA | NOT_APPLICABLE.
PASS is only issued when (a) the requirement value was read from an applicable, verified source
(the project's own contract schedule or the design file's declared standard table) and (b) the design
value satisfies it. Code-edition currency never returns PASS (the registry is unverified)."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.models import Document, ExtractedClaim, ExtractedTable, Page
from app.services.extraction.xlsx import addr, cell_ref, load_workbook_model
from app.services.normalization.chainage import format_chainage as fc
from app.services.normalization.numbers import parse_number
from app.services.validation.common import claim_evidence, doc_label
from app.services.validation.types import ANOMALY, NONCOMPLIANCE, CheckOutput, EvidenceDraft, FindingDraft, ResultDraft


@lru_cache
def load_rules() -> dict:
    p = get_settings().knowledge_base_dir / "rules" / "rules.json"
    return {r["rule_key"]: r for r in json.loads(p.read_text(encoding="utf-8"))["rules"]}


@lru_cache
def load_standards() -> dict:
    p = get_settings().knowledge_base_dir / "reference_metadata" / "standards.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _rule_ref(key: str, **extra) -> dict:
    r = dict(load_rules().get(key, {"rule_key": key}))
    r.update(extra)
    return r


def check_compliance(claims, docs: dict[int, Document], tables: list[ExtractedTable], pages: list[Page],
                     project_year: int | None) -> CheckOutput:
    out = CheckOutput()
    _underpass(out, claims, docs, tables)
    _min_crust(out, claims, docs)
    _design_traffic(out, claims, docs)
    _curves(out, docs, claims)
    _editions(out, pages, docs, project_year)
    _toll(out, claims, docs)
    return out


def _underpass(out, claims, docs, tables):
    req = {}
    req_ev = None
    for t in tables:
        head = " ".join(" ".join(r) for r in t.rows[:1]).lower()
        if "type of underpass" in head and "vertical" in head:
            for r in t.rows[1:]:
                name = (r[0] or "").lower()
                v, h = (parse_number(r[1]) if len(r) > 1 else None), (parse_number(r[2]) if len(r) > 2 else None)
                key = "lvup" if "light" in name else "svup" if "small" in name else "vup" if "vehicular" in name else None
                if key and v and h:
                    req[key] = (v.value, h.value)
            req_ev = EvidenceDraft(t.document_id, t.page_no, f"Page {t.page_no}, clearance table", excerpt=" / ".join(" | ".join(r) for r in t.rows)[:300],
                                   bbox=t.bbox, role="SUPPORTING", label=doc_label(docs[t.document_id]))
            break
    by_ent = defaultdict(dict)
    for c in claims:
        if c.entity_key.startswith("structure:") and c.parameter in ("structure.vertical_clearance", "structure.span_arrangement", "structure.chainage"):
            by_ent[(c.document_id, c.entity_key)][c.parameter] = c
    for (doc_id, ent), ps in by_ent.items():
        stype = ent.split(":")[1]
        if stype not in ("vup", "lvup", "svup"):
            continue
        key = f"rule:SB-UNDERPASS-CLEARANCE:{doc_id}:{ent}"
        subj = f"{stype.upper()} at {fc(ps['structure.chainage'].normalized_value)} ({doc_label(docs[doc_id])})" if "structure.chainage" in ps else ent
        if stype not in req:
            out.results.append(ResultDraft("COMPLIANCE", key, subj, "NOT_ENOUGH_DATA", {"rule": _rule_ref("SB-UNDERPASS-CLEARANCE"),
                                                                                         "reason": "requirement table not found"}))
            continue
        vreq, hreq = req[stype]
        vc = ps.get("structure.vertical_clearance")
        sp = ps.get("structure.span_arrangement")
        span = None
        if sp and sp.value_text:
            m = re.search(r"\d+\s*x\s*(\d+(?:\.\d+)?)", sp.value_text)
            span = float(m.group(1)) if m else None
        if vc is None or span is None:
            out.results.append(ResultDraft("COMPLIANCE", key, subj, "NOT_ENOUGH_DATA", {"rule": _rule_ref("SB-UNDERPASS-CLEARANCE")}))
            continue
        ok = vc.normalized_value >= vreq - 1e-9 and span >= hreq - 1e-9
        out.results.append(ResultDraft("COMPLIANCE", key, subj, "PASS" if ok else "FAIL", {
            "rule": _rule_ref("SB-UNDERPASS-CLEARANCE"), "expected": f"vertical ≥ {vreq:g} m, clear span ≥ {hreq:g} m",
            "actual": f"vertical {vc.normalized_value:g} m, span {span:g} m", "evidence": vc.location_ref,
            "document_id": doc_id, "page": vc.page_no,
            "note": "PASS is against the contract schedule's own requirement; the cited IRC clause text is not independently verified."}))
        if not ok:
            out.findings.append(FindingDraft(
                "COMPLIANCE", key, f"{subj}: clearance below the schedule requirement", NONCOMPLIANCE, "Potential non-compliance", "MAJOR",
                f"Required (Schedule B clearance table): vertical ≥ {vreq:g} m and horizontal ≥ {hreq:g} m; listed: vertical "
                f"{vc.normalized_value:g} m, clear span {span:g} m.", "Design value below the contract requirement.",
                "Revise the structure or record an approved deviation.",
                rule_ref=_rule_ref("SB-UNDERPASS-CLEARANCE"),
                evidence=[claim_evidence(vc, docs, "SOURCE_A")] + ([req_ev] if req_ev else []), documents_examined=[doc_label(docs[doc_id])]))


def _min_crust(out, claims, docs):
    sched, others = {}, defaultdict(list)
    for c in claims:
        m = re.match(r"pavement\.mcw_flexible\.(\w+)_thickness", c.parameter)
        if not m or c.normalized_value is None:
            continue
        if docs[c.document_id].doc_type == "TECHNICAL_SCHEDULE":
            sched.setdefault(m.group(1), c)
        else:
            others[m.group(1)].append(c)
    for layer, sc in sched.items():
        for c in others.get(layer, []):
            key = f"rule:SB-MIN-CRUST:{layer}:{c.document_id}:{c.id}"
            ok = c.normalized_value >= sc.normalized_value - 1e-9
            src = "BOQ measurement" if c.extraction_method.startswith("xlsx") else doc_label(docs[c.document_id])
            out.results.append(ResultDraft("COMPLIANCE", key, f"{layer.upper()} thickness — {src}", "PASS" if ok else "FAIL", {
                "rule": _rule_ref("SB-MIN-CRUST"), "expected": f"≥ {sc.normalized_value:g} mm (Schedule B, {sc.location_ref})",
                "actual": f"{c.normalized_value:g} mm ({c.location_ref})", "document_id": c.document_id, "page": c.page_no},
                finding_key=None if ok else f"pave-alt:{layer}"))


def _design_traffic(out, claims, docs):
    sched = [c for c in claims if c.parameter == "pavement.mcw_flexible.design_traffic" and docs[c.document_id].doc_type == "TECHNICAL_SCHEDULE"]
    design = [c for c in claims if c.parameter == "pavement.mcw_flexible.design_traffic" and docs[c.document_id].doc_type == "PAVEMENT_DESIGN_REPORT"]
    if not sched or not design:
        out.results.append(ResultDraft("COMPLIANCE", "rule:SB-MIN-DESIGN-TRAFFIC", "Design traffic vs schedule minimum", "NOT_ENOUGH_DATA",
                                       {"rule": _rule_ref("SB-MIN-DESIGN-TRAFFIC")}))
        return
    s, d = sched[0], max(design, key=lambda c: c.normalized_value)
    ok = d.normalized_value >= s.normalized_value
    out.results.append(ResultDraft("COMPLIANCE", "rule:SB-MIN-DESIGN-TRAFFIC", "Main carriageway design traffic", "PASS" if ok else "FAIL", {
        "rule": _rule_ref("SB-MIN-DESIGN-TRAFFIC"), "expected": f"≥ {s.normalized_value:g} MSA ({doc_label(docs[s.document_id])} {s.location_ref})",
        "actual": f"{d.normalized_value:g} MSA ({doc_label(docs[d.document_id])} {d.location_ref})", "document_id": d.document_id, "page": d.page_no}))


def _curves(out, docs, claims):
    min_speed = None
    for c in claims:
        if c.parameter == "geometry.design_speed_min" and docs[c.document_id].doc_type == "TECHNICAL_SCHEDULE":
            min_speed = c
    for doc in docs.values():
        if doc.doc_type != "CURVE_REPORT" or doc.file_format != "xlsx":
            continue
        wb = load_workbook_model(Path(doc.storage_path), doc.sha256)
        for name in wb.order:
            sm = wb.sheets[name]
            hdr = {str(sm.v(1, c) or "").strip().lower(): c for c in range(1, sm.max_col + 1)}
            if not {"radius", "minimum radius", "design speed"} <= set(hdr):
                continue
            n_pass = n_fail = n_nd = 0
            fails, speed_fails = [], []
            for r in range(2, sm.max_row + 1):
                typ = str(sm.v(r, hdr.get("type", 3)) or "")
                rad = parse_number(str(sm.v(r, hdr["radius"]) or "").replace("m", ""))
                mn = parse_number(str(sm.v(r, hdr["minimum radius"]) or "").replace("m", ""))
                sp = parse_number(str(sm.v(r, hdr["design speed"]) or ""))
                st = str(sm.v(r, hdr.get("start station", 16)) or "")
                if sp and min_speed and "curve" in typ.lower() and sp.value < min_speed.normalized_value:
                    speed_fails.append((r, st, sp.value))
                if not rad or "curve" not in typ.lower():
                    continue
                if not mn:
                    n_nd += 1
                    continue
                if rad.value + 1e-6 >= mn.value:
                    n_pass += 1
                else:
                    n_fail += 1
                    fails.append((r, st, rad.value, mn.value))
            key = f"rule:CURVE-DECLARED-MIN-RADIUS:{doc.id}:{name}"
            status = "FAIL" if n_fail else ("PASS" if n_pass else "NOT_ENOUGH_DATA")
            out.results.append(ResultDraft("COMPLIANCE", key, f"Horizontal curve radii ({name.strip()})", status, {
                "rule": _rule_ref("CURVE-DECLARED-MIN-RADIUS"), "expected": "radius ≥ declared minimum radius",
                "actual": f"{n_pass} curves pass, {n_fail} fail, {n_nd} without a declared minimum", "document_id": doc.id, "page": sm.index}))
            if fails:
                out.findings.append(FindingDraft(
                    "COMPLIANCE", key, f"{n_fail} horizontal curve(s) below the declared minimum radius", NONCOMPLIANCE,
                    "Potential non-compliance", "MAJOR",
                    "Curves with radius below the minimum declared in the design file:\n- "
                    + "\n- ".join(f"row {r} (start {st}): R = {a:g} m < {b:g} m" for r, st, a, b in fails[:15]),
                    "Radius less than the design file's own minimum radius for the design speed.",
                    "Review the curve design or document the approved relaxation.", rule_ref=_rule_ref("CURVE-DECLARED-MIN-RADIUS"),
                    evidence=[EvidenceDraft(doc.id, sm.index, cell_ref(name, fails[0][0], hdr["radius"]), excerpt=str(fails[0]),
                                            role="SOURCE_A", label=doc_label(doc))], documents_examined=[doc_label(doc)]))
            if min_speed is not None:
                key2 = f"rule:SB-DESIGN-SPEED-80:{doc.id}:{name}"
                out.results.append(ResultDraft("COMPLIANCE", key2, f"Curve design speeds ({name.strip()})",
                                               "FAIL" if speed_fails else "PASS", {
                    "rule": _rule_ref("SB-DESIGN-SPEED-80"), "expected": f"≥ {min_speed.normalized_value:g} km/h ({min_speed.location_ref})",
                    "actual": f"{len(speed_fails)} curve rows below" if speed_fails else "all curve rows meet the minimum",
                    "document_id": doc.id, "page": sm.index}))
                if speed_fails:
                    out.findings.append(FindingDraft(
                        "COMPLIANCE", key2, f"{len(speed_fails)} curve(s) designed below {min_speed.normalized_value:g} km/h", NONCOMPLIANCE,
                        "Potential non-compliance", "MAJOR",
                        "Curve report rows with design speed below the schedule minimum:\n- "
                        + "\n- ".join(f"row {r} (start {st}): {v:g} km/h" for r, st, v in speed_fails[:15]),
                        "Design speed below the contract-schedule minimum.", "Confirm whether a speed relaxation was approved.",
                        rule_ref=_rule_ref("SB-DESIGN-SPEED-80"),
                        evidence=[claim_evidence(min_speed, docs, "SUPPORTING")], documents_examined=[doc_label(doc)]))


CIT_RX = re.compile(r"IRC\s*:?\s*(SP\s*:?\s*)?(\d{1,3})\s*[-:]?\s*\(?((?:19|20)\d{2})\)?")


def _editions(out, pages, docs, project_year):
    reg = load_standards()["standards"]
    seen = defaultdict(list)
    for p in pages:
        for m in CIT_RX.finditer(p.text or ""):
            std = f"IRC:{'SP:' if m.group(1) else ''}{int(m.group(2))}"
            seen[(std, int(m.group(3)))].append(p)
    for (std, year), ps in sorted(seen.items()):
        key = f"rule:STD-EDITION-CURRENCY:{std}:{year}"
        info = reg.get(std)
        p0 = ps[0]
        base = {"rule": _rule_ref("STD-EDITION-CURRENCY"), "citations": len(ps), "document_id": p0.document_id, "page": p0.page_no,
                "actual": f"{std}-{year} cited {len(ps)}× (first: {doc_label(docs[p0.document_id])} p.{p0.page_no})"}
        if project_year and year > project_year:
            out.results.append(ResultDraft("COMPLIANCE", key, f"{std}-{year}", "REVIEW_REQUIRED", {**base, "note": "edition later than project reference year"}))
        elif info is None:
            out.results.append(ResultDraft("COMPLIANCE", key, f"{std}-{year}", "NOT_ENOUGH_DATA", {**base, "note": "standard not in the curated registry"}))
        elif year < max(info["editions"]):
            out.results.append(ResultDraft("COMPLIANCE", key, f"{std}-{year}", "REVIEW_REQUIRED", {
                **base, "expected": f"latest edition in registry: {max(info['editions'])} (registry unverified)",
                "note": "an older edition is cited — confirm which edition governs this project's approval date"}))
            out.findings.append(FindingDraft(
                "COMPLIANCE", key, f"Older edition cited: {std}-{year} (registry lists {max(info['editions'])})", ANOMALY,
                "Requires independent verification", "ADVISORY",
                f"{std}-{year} is cited {len(ps)} time(s). RAKSHAK's curated registry lists a {max(info['editions'])} edition. "
                "The latest edition does not automatically govern a project; confirm which edition applies at the project's approval date.",
                "Cited edition older than the newest edition known to the (unverified) registry.",
                "Confirm the governing edition with the project's terms of reference/approval date.",
                rule_ref=_rule_ref("STD-EDITION-CURRENCY"),
                evidence=[EvidenceDraft(p0.document_id, p0.page_no, f"p.{p0.page_no}", excerpt=f"{std}-{year}", role="SOURCE_A",
                                        label=doc_label(docs[p0.document_id]))], documents_examined=sorted({doc_label(docs[p.document_id]) for p in ps})))
        else:
            out.results.append(ResultDraft("COMPLIANCE", key, f"{std}-{year}", "REVIEW_REQUIRED", {
                **base, "expected": f"latest edition in registry: {max(info['editions'])}",
                "note": "matches the newest edition in RAKSHAK's registry; registry itself requires verification, so no PASS is issued"}))


def _toll(out, claims, docs):
    cl = [c for c in claims if c.parameter == "toll.distance_from_preceding"]
    if not cl:
        return
    out.results.append(ResultDraft("COMPLIANCE", "rule:TOLL-PLAZA-SPACING", "Toll plaza spacing", "REVIEW_REQUIRED", {
        "rule": _rule_ref("TOLL-PLAZA-SPACING"), "actual": "; ".join(f"{c.normalized_value / 1000:g} km ({doc_label(docs[c.document_id])} {c.location_ref})" for c in cl),
        "expected": "governing statutory spacing rule (not loaded) — reviewer to verify applicability/exceptions",
        "document_id": cl[0].document_id, "page": cl[0].page_no}))
