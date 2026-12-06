"""Seeded synthetic DPR pack generator with injected, labelled anomalies.

EVERYTHING THIS SCRIPT PRODUCES IS SYNTHETIC. Coarse parameters (corridor length ≈ 50–62 km, cost per km scale,
sub-estimate naming, 'Km 12+350' chainage notation, 4-lane cross-section types) mirror the structure of the real
NH-753B pack; no confidential content is reproduced.

A pack contains:
  dpr_report.pdf          multi-page DPR (cover, summary, traffic, geotech, pavement + TCS schedule, LA, environment,
                          economic analysis, cost estimate, approvals & tender record, drawings schedule)
  boq_sanctioned.xlsx     sanctioned BOQ (sheet 'BOQ')
  revised_estimate.xlsx   reported BOQ ('Revised BOQ'), 'Change Orders', 'Summary', 'Bidders'
  labels.json             ground truth: every injected anomaly with type, rule(s), location and exposure
  manifest.json

Same seed + profile -> byte-identical files (PDF invariant mode, fixed workbook timestamps, normalised zip entries).

Usage:  python synth/generate.py --out samples --seed 11            (writes clean/moderate/heavy)
        python synth/generate.py --out /tmp/x --seed 5 --profile heavy --single
"""
from __future__ import annotations

import argparse
import copy
import io
import json
import math
import random
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
SOR = json.loads((ROOT / "backend" / "app" / "engine" / "data" / "illustrative_sor.json").read_text(encoding="utf-8"))
CPI = SOR["cpi"]
SYN_BANNER = "SYNTHETIC DEMONSTRATION DATA - NOT A REAL PROJECT"

PROFILES: dict[str, dict[str, int]] = {
    "clean": {},
    "moderate": {"arith_line": 2, "rate_padding": 3, "near_dup": 1, "overlap": 1, "xdoc_length": 1,
                 "scope_residual": 1, "unauth_scope": 1, "std_superseded": 1, "spec_violation": 1,
                 "tender_ineligible": 1, "qty_inflation": 1},
    "heavy": {"arith_line": 3, "arith_total": 1, "arith_pct": 1, "rate_padding": 5, "near_dup": 2, "overlap": 2,
              "xdoc_length": 1, "xdoc_cost": 1, "scope_residual": 2, "unauth_scope": 2, "funding_head": 1,
              "escalation": 1, "missing_bcr": 1, "std_superseded": 1, "benford_block": 1, "spec_violation": 2,
              "tender_order": 1, "tender_ineligible": 1, "tender_deviation": 1, "tender_unlinked": 1,
              "single_bid": 1, "short_window": 1,
              "qty_inflation": 1},
}

SECTION_TITLES = {
    "Site Clearance": "Sub Estimate No. 1 : Site Clearance and Dismantling",
    "Earthwork": "Sub Estimate No. 2 : Earthwork",
    "Sub-base and Base": "Sub Estimate No. 3 : Road Work - Main Carriageway (Granular Layers)",
    "Bituminous Works": "Sub Estimate No. 4 : Road Work - Main Carriageway (Bituminous Layers)",
    "Service Road": "Sub Estimate No. 5 : Road Work - Service Road",
    "Structures": "Sub Estimate No. 6 : Structures",
    "Culverts and Drains": "Sub Estimate No. 7 : Culverts and Drains",
    "Retaining Structures": "Sub Estimate No. 8 : Reinforced Earth / Retaining Walls",
    "Road Furniture": "Sub Estimate No. 9 : Traffic Signs, Markings and Road Furniture",
    "Highway Lighting": "Sub Estimate No. 10 : Highway Lighting",
    "Environmental Works": "Sub Estimate No. 11 : Environmental Mitigation",
    "Wayside Amenities": "Sub Estimate No. 12 : Bus Bay and Truck Lay-bye",
    "Utility Shifting": "Sub Estimate No. 13 : Utility Shifting",
    "Miscellaneous": "Sub Estimate No. 14 : Miscellaneous",
}
SECTION_ORDER = list(SECTION_TITLES)
PAVEMENT = {"bc": "thickness_bc", "dbm": "thickness_dbm", "wmm": "thickness_wmm", "gsb": "thickness_gsb",
            "prime_coat": None, "tack_coat": None, "edge_line": None}
SEGMENTED = {"drain", "barrier", "re_wall", "lighting", "protection"}
QTY_RANGE = {"sqm": (2e3, 2.5e5), "cum": (3e2, 6e4), "nos": (4, 400), "rm": (150, 15000), "MT": (40, 2500),
             "ha": (4, 60), "km": (1, 9), "LS": (1, 1)}


def chainage(m: float) -> str:
    km, rem = divmod(int(round(m)), 1000)
    return f"Km {km}+{rem:03d}"


def crore(v: float) -> str:
    return f"Rs {v / 1e7:,.2f} Crore"


@dataclass
class Line:
    item_code: str
    sor_code: str | None
    description: str
    unit: str
    quantity: float
    rate: float
    amount: float
    section: str
    work_type: str
    ch_from: float | None = None
    ch_to: float | None = None

    def recompute(self) -> None:
        self.amount = round(self.quantity * self.rate, 2)


@dataclass
class Pack:
    seed: int
    profile: str
    rng: random.Random
    protected: set = field(default_factory=set)  # item codes already used by an anomaly (never mutated again)
    name: str = ""
    dpr_id: str = ""
    length_km: float = 0.0
    dpr_date: date = date(2025, 1, 1)
    types: list[dict] = field(default_factory=list)
    thickness: dict[str, float] = field(default_factory=dict)
    base: list[Line] = field(default_factory=list)
    revised: list[Line] = field(default_factory=list)
    original: list[Line] = field(default_factory=list)
    change_orders: list[dict] = field(default_factory=list)
    labels: list[dict] = field(default_factory=list)
    text: dict = field(default_factory=dict)
    tender: dict = field(default_factory=dict)
    totals_override: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)

    def label(self, kind: str, matches: list[tuple[str, str]], exposure: float | None, note: str) -> None:
        self.labels.append({"id": f"A{len(self.labels) + 1:02d}", "type": kind,
                            "matches": [{"rule_id": r, "location": loc} for r, loc in matches],
                            "exposure_inr": None if exposure is None else round(exposure, 2), "note": note})


# ----------------------------------------------------------------------------------------------- base project
def build_base(p: Pack, n_target: int) -> None:
    r = p.rng
    p.length_km = round(r.uniform(50.0, 62.0), 3)
    p.dpr_id = f"DPR-SYN-{p.seed:04d}"
    p.name = f"Synthetic Corridor SYN-{p.seed}: 4-laning from {chainage(0)} to {chainage(p.length_km * 1000)}"
    p.dpr_date = date(2025, 1, 15) + timedelta(days=r.randint(0, 200))
    la = round(p.length_km * r.uniform(0.62, 0.78), 3)
    p.types = [
        {"name": "TCS-A", "desc": "4-lane divided with paved shoulders", "paved_width": 18.0, "granular_width": 20.0,
         "from": 0.0, "to": la * 1000, "length_km": la},
        {"name": "TCS-B", "desc": "4-lane divided in built-up stretch", "paved_width": 15.0, "granular_width": 16.5,
         "from": la * 1000, "to": p.length_km * 1000, "length_km": round(p.length_km - la, 3)},
    ]
    p.thickness = {"thickness_bc": 40.0, "thickness_dbm": float(r.choice([90, 100, 110])), "thickness_wmm": 250.0,
                   "thickness_gsb": 200.0}
    cpi_f = CPI["index"][str(p.dpr_date.year)] / CPI["index"][str(CPI["base_year"])]
    by_type = {it["work_type"]: it for it in SOR["items"]}
    counters: dict[str, int] = {}

    def code(section: str) -> str:
        counters[section] = counters.get(section, 0) + 1
        return f"{SECTION_ORDER.index(section) + 1}.{counters[section]:02d}"

    def rate_for(it: dict) -> float:
        # an honest rate is another draw from the same (illustrative) market as the comparable rates
        return round(r.choice(it["comparable_rates"]) * cpi_f * (1 + r.uniform(-0.02, 0.02)), 2)

    lines: list[Line] = []
    # pavement (main carriageway) from geometry ± 3 %
    for wt, tkey in PAVEMENT.items():
        it = by_type[wt]
        expected = 0.0
        for ty in p.types:
            if wt == "edge_line":
                expected += 4000 * ty["length_km"]  # 2 carriageways x 2 edges per km
            elif tkey is None:
                expected += 1000 * ty["paved_width"] * ty["length_km"]
            elif wt in ("bc", "dbm"):
                expected += 1000 * ty["paved_width"] * p.thickness[tkey] / 1000 * ty["length_km"]
            else:
                expected += 1000 * ty["granular_width"] * p.thickness[tkey] / 1000 * ty["length_km"]
        q = round(expected * (1 + r.uniform(-0.03, 0.03)), 3)
        lines.append(Line(code(it["section"]), it["code"], it["description"] + " (main carriageway)", it["unit"], q,
                          rate_for(it), 0, it["section"], wt, 0.0, p.length_km * 1000))
    # service-road pavement (excluded from the main-carriageway geometry model)
    for wt in ("gsb", "wmm", "dbm", "bc"):
        it = by_type[wt]
        q = round(r.uniform(800, 4000), 3)
        lines.append(Line(code("Service Road"), it["code"], it["description"] + " for service road", it["unit"], q,
                          rate_for(it), 0, "Service Road", f"sr_{wt}"))
    # segmented items on disjoint chainage stretches, both sides
    seg_items = [it for it in SOR["items"] if it["work_type"] in SEGMENTED]
    for it in seg_items:
        n_seg = r.randint(2, 4)
        cuts = sorted(r.sample(range(1, int(p.length_km)), n_seg - 1)) if n_seg > 1 else []
        bounds = [0] + [c * 1000 for c in cuts] + [int(p.length_km * 1000)]
        sides = ["LHS", "RHS"] if it["work_type"] in ("drain", "barrier") else [""]
        for k in range(n_seg):
            if r.random() < 0.35:
                continue
            for side in sides:
                s, e = bounds[k], bounds[k + 1]
                span = (e - s)
                q = {"rm": span * r.uniform(0.3, 0.9), "sqm": span * r.uniform(1.0, 3.0), "cum": span * r.uniform(0.05, 0.3),
                     "nos": max(2, span / r.uniform(40, 120))}.get(it["unit"], span * 0.5)
                q = round(q, 3) if it["unit"] != "nos" else float(round(q))
                desc = f"{it['description']} {side} from {chainage(s)} to {chainage(e)}".replace("  ", " ")
                lines.append(Line(code(it["section"]), it["code"], desc, it["unit"], q, rate_for(it), 0,
                                  it["section"], it["work_type"], float(s), float(e)))
    # remaining catalogue items: 1-3 lines each with varied qualifiers
    qualifiers = ["", "at major junctions", "in cut sections", "at structures", "in approaches", "near habitations",
                  "at interchanges", "for realignment portion", "for bypass portion"]
    pool = [it for it in SOR["items"] if it["work_type"] not in SEGMENTED and it["work_type"] not in PAVEMENT]
    while len(lines) < n_target - 8:
        it = r.choice(pool)
        lo, hi = QTY_RANGE[it["unit"]]
        q = math.exp(r.uniform(math.log(lo), math.log(hi)))
        q = float(round(q)) if it["unit"] == "nos" else round(q, 3)
        qual = r.choice(qualifiers)
        used = {l.description for l in lines}
        desc = f"{it['description']} {qual}".strip()
        if desc in used:
            continue
        lines.append(Line(code(it["section"]), it["code"], desc, it["unit"], q, rate_for(it), 0, it["section"], it["work_type"]))
    # unbenchmarked lump-sum provisions
    for txt in ["Provision for shifting of telecom cables", "Provision for quality control laboratory",
                "Provision for project signage during construction", "Provision for traffic management in work zones",
                "Provision for joint inspections and surveys", "Provision for tree transplantation",
                "Provision for slope stabilisation trials", "Provision for public information campaign"]:
        amt = round(math.exp(r.uniform(math.log(2e5), math.log(9e7))), 2)
        lines.append(Line(code("Miscellaneous"), None, txt, "LS", 1.0, amt, 0, "Miscellaneous", "provision"))
    for ln in lines:
        ln.recompute()
    p.base = lines


# --------------------------------------------------------------------------------------------- anomalies (base)
def anomalies_base(p: Pack, counts: dict[str, int]) -> None:
    r = p.rng
    plain = [l for l in p.base if l.sor_code and l.work_type not in PAVEMENT and not l.section == "Service Road"
             and l.ch_from is None]
    for _ in range(counts.get("near_dup", 0)):
        src = r.choice(plain)
        dup = copy.deepcopy(src)
        dup.item_code = _next_code(p.base, src.section)
        dup.description = src.description.replace("including", "incl.").replace(" of ", " of the ") + " complete"
        dup.quantity = round(src.quantity * (1 + r.uniform(-0.02, 0.02)), 3)
        dup.recompute()
        p.base.append(dup)
        plain.remove(src)
        p.protected |= {src.item_code, dup.item_code}
        p.label("near_duplicate", [("DUP-NEAR", dup.item_code if dup.amount <= src.amount else src.item_code)],
                min(dup.amount, src.amount), f"{dup.item_code} duplicates {src.item_code}")
    segs = [l for l in p.base if l.ch_from is not None and l.work_type in SEGMENTED]
    for _ in range(counts.get("overlap", 0)):
        src = r.choice(segs)
        segs.remove(src)
        span = src.ch_to - src.ch_from
        o = copy.deepcopy(src)
        o.item_code = _next_code(p.base, src.section)
        start = src.ch_from + round(span * r.uniform(0.3, 0.6) / 10) * 10
        o.ch_from, o.ch_to = float(start), float(src.ch_to)  # stays inside the source segment
        o.quantity = round(src.quantity * r.uniform(0.80, 0.92), 3)
        side = next((s for s in ("LHS", "RHS") if s in src.description), "")
        o.description = f"{src.description.split(' from ')[0].replace(' ' + side, '')} {side} between {chainage(o.ch_from)} and {chainage(o.ch_to)}".replace("  ", " ")
        o.recompute()
        p.base.append(o)
        p.protected |= {src.item_code, o.item_code}
        later = o
        ov = min(src.ch_to, o.ch_to) - max(src.ch_from, o.ch_from)
        p.label("chainage_overlap", [("DUP-OVERLAP", later.item_code)], ov / (o.ch_to - o.ch_from) * o.amount,
                f"{o.item_code} overlaps {src.item_code} by {ov:.0f} m")
    if counts.get("benford_block"):
        cands = [l for l in p.base if l.sor_code and l.work_type not in PAVEMENT and l.section != "Service Road"
                 and l.unit not in ("LS",) and l.item_code not in p.protected]
        block = r.sample(cands, min(len(cands), max(60, len(p.base) // 2)))
        for l in block:
            target = r.choice([5, 6, 7, 8, 9]) * 10 ** r.randint(5, 7)  # round amounts led by 5-9
            l.quantity = round(target / l.rate, 4)
            l.amount = float(target)
        p.label("benford_block", [("BENFORD", "pack:benford"), ("ROUND-SPIKE", "pack:round")], None,
                f"{len(block)} fabricated round amounts with leading digits 5-9")


def _next_code(lines: list[Line], section: str) -> str:
    sec_no = SECTION_ORDER.index(section) + 1
    n = max(int(l.item_code.split(".")[1]) for l in lines if l.item_code.startswith(f"{sec_no}."))
    return f"{sec_no}.{n + 1:02d}"


# ---------------------------------------------------------------------------- change orders + revised anomalies
def build_revised(p: Pack, counts: dict[str, int]) -> None:
    r = p.rng
    p.original = copy.deepcopy(p.base)
    rev = copy.deepcopy(p.base)
    by_code = {l.item_code: l for l in rev}
    eligible = [l for l in rev if l.sor_code and l.work_type not in PAVEMENT and l.section != "Service Road"
                and l.item_code not in p.protected]
    n = 0

    def co(item: str, dq: float, status: str, head: str, nature: str, amount: float) -> None:
        nonlocal n
        n += 1
        p.change_orders.append({"co_id": f"CO-{n:02d}", "item_code": item, "delta_quantity": round(dq, 3),
                                "status": status, "funding_head": head, "nature": nature, "amount": round(amount, 2)})

    for l in r.sample(eligible, 5):
        dq = round(l.quantity * r.uniform(0.05, 0.2), 3)
        co(l.item_code, dq, "Approved", "Civil Works (Central)", "quantity variation", dq * l.rate)
        l.quantity = round(l.quantity + dq, 3)
        l.recompute()
    for l in r.sample(eligible, 2):
        dq = round(l.quantity * r.uniform(0.05, 0.15), 3)
        co(l.item_code, dq, "Pending", "Civil Works (Central)", "quantity variation", dq * l.rate)
    # an approved new item (legitimate scope addition)
    it = next(i for i in SOR["items"] if i["code"] == "SOR-972")
    new = Line(_next_code(rev, "Utility Shifting"), it["code"], it["description"] + " at new interchange", it["unit"],
               round(r.uniform(300, 900), 3), round(it["rate"] * 1.03, 2), 0, "Utility Shifting", it["work_type"])
    new.recompute()
    rev.append(new)
    co(new.item_code, new.quantity, "Approved", "Utility Shifting (Pre-construction)", "utility shifting", new.amount)
    # utility shifting item funded from the right head (or the wrong one: anomaly)
    util = next((l for l in rev if l.sor_code == "SOR-971"), None)
    if util is None:
        it = next(i for i in SOR["items"] if i["code"] == "SOR-971")
        util = Line(_next_code(rev, "Utility Shifting"), it["code"], it["description"], it["unit"], 4.0,
                    round(it["rate"] * 1.03, 2), 0, "Utility Shifting", it["work_type"])
        util.recompute()
        rev.append(util)
        p.original.append(copy.deepcopy(util))
    dq = round(r.uniform(0.5, 2.0), 3)
    head = "Civil Works (Central)" if counts.get("funding_head") else "Utility Shifting (Pre-construction)"
    co(util.item_code, dq, "Approved", head, "utility shifting", dq * util.rate)
    util.quantity = round(util.quantity + dq, 3)
    util.recompute()
    if counts.get("funding_head"):
        p.label("funding_head", [("SCOPE-FUNDING", f"CO-{n:02d}")], dq * util.rate,
                "utility shifting charged to Civil Works (Central)")

    touched = {c["item_code"] for c in p.change_orders}
    free = [l for l in rev if l.sor_code and l.item_code not in touched and l.work_type not in PAVEMENT
            and l.section != "Service Road" and l.unit != "LS" and l.item_code not in p.protected]
    r.shuffle(free)
    for _ in range(counts.get("scope_residual", 0)):
        l = free.pop()
        extra = round(l.quantity * r.uniform(0.12, 0.3), 3)
        l.quantity = round(l.quantity + extra, 3)
        l.recompute()
        p.label("scope_residual", [("SCOPE-RESIDUAL", l.item_code)], extra * l.rate,
                f"reported quantity exceeds sanctioned by {extra} with no approved change order")
    for _ in range(counts.get("unauth_scope", 0)):
        it = r.choice([i for i in SOR["items"] if i["unit"] in ("nos", "rm", "sqm")])
        lo, hi = QTY_RANGE[it["unit"]]
        u = Line(_next_code(rev, it["section"]), it["code"], it["description"] + " (additional location)", it["unit"],
                 round(math.exp(r.uniform(math.log(lo), math.log(hi))), 3), round(it["rate"] * 1.03, 2), 0,
                 it["section"], it["work_type"] + "_extra")
        u.recompute()
        rev.append(u)
        p.label("unauthorised_scope", [("SCOPE-UNAUTH", u.item_code)], u.amount, "new item with no change order")
    for _ in range(counts.get("rate_padding", 0)):
        l = free.pop()
        pad = r.uniform(0.35, 0.65)
        old = l.rate
        l.rate = round(l.rate * (1 + pad), 2)
        l.recompute()
        p.label("rate_padding", [("RATE-DEV", l.item_code)], (l.rate - old) * l.quantity, f"rate padded by {pad:.0%}")
    for _ in range(counts.get("arith_line", 0)):
        l = free.pop()
        err = l.amount * r.choice([0.1, 0.25, -0.15, 1.0])
        l.amount = round(l.amount + err, 2)
        p.label("arithmetic_line", [("ARITH-LINE", l.item_code)], abs(err), "amount != quantity x rate")
    if counts.get("qty_inflation"):
        wt = r.choice(["bc", "dbm", "wmm", "gsb"])
        l = next(x for x in rev if x.work_type == wt and x.section != "Service Road")
        k = r.uniform(0.22, 0.4)
        extra = l.quantity * k
        l.quantity = round(l.quantity + extra, 3)
        l.recompute()
        p.original = [x if x.item_code != l.item_code else copy.deepcopy(l) for x in p.original]  # sanctioned already inflated
        p.label("quantity_inflation", [("QTY-PLAUS", l.item_code)], extra * l.rate, f"{wt} quantity inflated by {k:.0%}")
    rev.sort(key=lambda l: (SECTION_ORDER.index(l.section), int(l.item_code.split(".")[1])))
    p.original.sort(key=lambda l: (SECTION_ORDER.index(l.section), int(l.item_code.split(".")[1])))
    p.revised = rev
    # totals anomalies
    if counts.get("arith_total"):
        sec = r.choice(sorted({l.section for l in rev}))
        delta = sum(l.amount for l in rev if l.section == sec) * r.uniform(0.04, 0.09)
        p.totals_override["section"] = (sec, delta)
        p.label("arithmetic_total", [("ARITH-TOTAL", f"total:{sec}")], delta, "section subtotal overstated")
    if counts.get("arith_pct"):
        p.totals_override["gst_pct_used"] = 19.5
        p.label("arithmetic_percentage", [("ARITH-PCT", "pct:GST @ 18% on Grand Total")], None, "GST computed at 19.5%")


# ------------------------------------------------------------------------------------------- facts / text / tender
def build_text(p: Pack, counts: dict[str, int]) -> None:
    r = p.rng
    orig_total = sum(l.amount for l in p.original)
    rev_total = sum(l.amount for l in p.revised)
    factor = 1.18 * 1.32  # GST + centages / pre-construction (synthetic convention)
    tpc = round(orig_total * factor / 1e5) * 1e5
    current = rev_total * factor * (1 + r.uniform(0.02, 0.10))
    if counts.get("escalation"):
        k = r.uniform(0.45, 0.8)
        current = tpc * (1 + k)
        p.label("cost_escalation", [("COST-ESC", "project:cost_per_km")], current - tpc, f"current cost {k:.0%} above sanction")
    current = round(current / 1e5) * 1e5
    t = {"length_cover": p.length_km, "length_summary": p.length_km, "length_revised": p.length_km,
         "tpc_summary": tpc, "tpc_cost": tpc, "sanctioned": tpc, "current": current,
         "carriageway_width": 7.5, "design_speed": 100, "row_width": 60, "max_gradient": 2.5, "min_radius": 400,
         "citations": ["IRC:37-2018", "IRC:SP:84-2019", "IRC:SP:30-2019", "IRC:SP:19-2020"], "has_bcr": True}
    if counts.get("xdoc_length"):
        t["length_revised"] = round(p.length_km * (1 + r.choice([1, -1]) * r.uniform(0.015, 0.05)), 3)
        p.label("cross_doc_length", [("XDOC-CONFLICT", "length")], None, "length differs between DPR and revised estimate")
    if counts.get("xdoc_cost"):
        t["tpc_cost"] = round(tpc * (1 + r.uniform(0.03, 0.08)) / 1e5) * 1e5
        p.label("cross_doc_cost", [("XDOC-CONFLICT", "total_project_cost")], abs(t["tpc_cost"] - tpc),
                "TPC in executive summary differs from cost chapter")
    spec_pool = [("design_speed", 60, "SPEC-LIMIT"), ("max_gradient", 4.2, "SPEC-LIMIT"), ("row_width", 38, "SPEC-LIMIT"),
                 ("min_radius", 180, "SPEC-LIMIT")]
    for attr, val, rid in r.sample(spec_pool, counts.get("spec_violation", 0)):
        t[attr] = val
        p.label("spec_violation", [(rid, attr)], None, f"{attr} = {val}")
    if counts.get("std_superseded"):
        old = r.choice([("IRC:37-2012", "IRC:37-2018"), ("IRC:SP:84-2014", "IRC:SP:84-2019")])
        t["citations"] = [old[0] if c == old[1] else c for c in t["citations"]]
        p.label("superseded_standard", [("STD-VERSION", old[0])], None, f"cites {old[0]} instead of {old[1]}")
    if counts.get("missing_bcr"):
        t["has_bcr"] = False
        p.label("missing_bcr", [("COMPLETE-BCR", "section:economic_analysis")], None, "economic analysis chapter removed")
    p.text = t
    # tender
    d0 = p.dpr_date + timedelta(days=r.randint(20, 45))
    sanction = d0 + timedelta(days=r.randint(20, 60))
    issue = sanction + timedelta(days=r.randint(15, 40))
    due = issue + timedelta(days=r.randint(28, 45))
    award = due + timedelta(days=r.randint(30, 75))
    estimate = round(orig_total * 1.18 / 1e5) * 1e5
    k = 1.5
    award_v = round(estimate * r.uniform(0.9, 1.08) / 1e5) * 1e5
    n_bid = r.randint(3, 5)
    bidders = []
    for i in range(n_bid):
        bidders.append({"name": f"Bidder {chr(65 + i)} Infra (synthetic)", "turnover": round(k * estimate * r.uniform(1.15, 3.0) / 1e5) * 1e5,
                        "bid": round(estimate * r.uniform(0.92, 1.12) / 1e5) * 1e5, "awarded": False})
    winner = r.randrange(n_bid)
    bidders[winner]["awarded"] = True
    bidders[winner]["bid"] = award_v
    tid = f"NH-SYN-T-{p.seed:04d}"
    dpr_link = p.dpr_id
    if counts.get("tender_order"):
        award = issue - timedelta(days=r.randint(5, 20))
        p.label("tender_order", [("TENDER-ORDER", f"{tid}:order")], None, "award date precedes tender issue")
    if counts.get("tender_ineligible"):
        bidders[winner]["turnover"] = round(k * estimate * r.uniform(0.55, 0.9) / 1e5) * 1e5
        p.label("ineligible_awardee", [("TENDER-ELIGIBILITY", f"{tid}:{bidders[winner]['name']}")], award_v,
                "awarded bidder below turnover criterion")
    if counts.get("tender_deviation"):
        award_v = round(estimate * r.uniform(1.22, 1.35) / 1e5) * 1e5
        bidders[winner]["bid"] = award_v
        p.label("award_deviation", [("TENDER-DEVIATION", f"{tid}:deviation")], award_v - estimate, "award far above estimate")
    if counts.get("short_window"):
        due = issue + timedelta(days=r.randint(7, 14))
        p.label("short_bid_window", [("TENDER-SHORT-WINDOW", f"{tid}:window")], None, "bid window under 15 days")
    if counts.get("single_bid"):
        bidders = [bidders[winner]]
        p.label("single_bid", [("TENDER-SINGLE-BID", f"{tid}:single")], None, "only one bid received")
    if counts.get("tender_unlinked"):
        dpr_link = f"DPR-SYN-{(p.seed + 1) % 10000:04d}"
        p.label("tender_unlinked", [("TENDER-UNLINKED", f"{tid}:link")], None, "tender cites another DPR")
    p.tender = {"id": tid, "dpr_link": dpr_link, "dpr_approval": d0, "sanction": sanction, "issue": issue, "due": due,
                "award": award, "estimate": estimate, "award_value": award_v, "k": k, "bidders": bidders}


# --------------------------------------------------------------------------------------------------- writers
def _d(x: date) -> str:
    return x.strftime("%d.%m.%Y")


def write_pdf(p: Pack, path: Path) -> None:
    t, td = p.text, p.tender
    pages: list[tuple[str, list[str]]] = []
    pages.append(("DETAILED PROJECT REPORT", [
        SYN_BANNER, "", p.name, f"DPR ID: {p.dpr_id}", f"Date of DPR: {_d(p.dpr_date)}",
        f"Total length of the project: {t['length_cover']:.3f} km", "Prepared for: Synthetic Highways Authority (fictional)",
        "Prepared by: Synthetic Consultants Pvt Ltd (fictional)"]))
    pages.append(("1. EXECUTIVE SUMMARY", [
        f"The project length is {t['length_summary']:.3f} km from {chainage(0)} to {chainage(p.length_km * 1000)}.",
        f"Total Project Cost: {crore(t['tpc_summary'])}",
        f"Carriageway width: {t['carriageway_width']} m per direction", f"Design speed: {t['design_speed']} km/h",
        f"Right of Way: {t['row_width']} m", f"Maximum gradient: {t['max_gradient']} %",
        f"Minimum horizontal radius: {t['min_radius']} m",
        "The proposal upgrades the existing 2-lane road to a 4-lane divided carriageway."]))
    aadt = p.rng.randint(9000, 16000)
    pages.append(("2. TRAFFIC STUDY", [
        "Classified traffic volume counts were carried out for 7 days at two locations.",
        f"Homogeneous section HS-1: AADT {aadt:,} vehicles, {int(aadt * 1.4):,} PCU/day.",
        f"Homogeneous section HS-2: AADT {int(aadt * 0.7):,} vehicles, {int(aadt * 0.98):,} PCU/day.",
        "Traffic growth rates were derived from vehicle registration data and elasticity of transport demand."]))
    pages.append(("3. GEOTECHNICAL INVESTIGATION", [
        "Soil investigation comprised trial pits at every 500 m and boreholes at structure locations.",
        "Subgrade CBR adopted for pavement design: 8 %."]))
    pav = [f"Pavement designed as per {t['citations'][0]} for a design traffic of 50 MSA.",
           f"Layer thickness: BC {p.thickness['thickness_bc']:.0f} mm; DBM {p.thickness['thickness_dbm']:.0f} mm; "
           f"WMM {p.thickness['thickness_wmm']:.0f} mm; GSB {p.thickness['thickness_gsb']:.0f} mm.",
           "Typical cross-section (TCS) schedule:"]
    for ty in p.types:
        pav.append(f"{ty['name']} ({ty['desc']}) {chainage(ty['from'])} to {chainage(ty['to'])}:")
        pav.append(f"    paved width {ty['paved_width']} m, granular width {ty['granular_width']} m, length {ty['length_km']:.3f} km")
    pav.append(f"Geometric design follows {t['citations'][1]}.")
    pages.append(("4. PAVEMENT DESIGN AND CROSS-SECTIONS", pav))
    pages.append(("5. LAND ACQUISITION", [
        "Land acquisition status: 92 % of the required land is available; notification for the balance is in progress."]))
    pages.append(("6. ENVIRONMENTAL CLEARANCES", [
        "Environmental clearance is not required as per the applicable notification; forest clearance (Stage-I) obtained."]))
    if t["has_bcr"]:
        pages.append(("7. ECONOMIC ANALYSIS", [
            f"Economic analysis carried out as per {t['citations'][2]}.",
            f"EIRR: {p.rng.uniform(13, 19):.1f} %; Benefit-Cost Ratio (BCR): {p.rng.uniform(1.4, 2.1):.2f}"]))
    else:
        pages.append(("7. PROJECT IMPLEMENTATION", ["Implementation through EPC mode in one package."]))
    sec_tot = {}
    for l in p.original:
        sec_tot[l.section] = sec_tot.get(l.section, 0) + l.amount
    cost = [f"Total Project Cost: {crore(t['tpc_cost'])}",
            f"Sanctioned cost: {crore(t['sanctioned'])} for {p.length_km:.3f} km (administrative sanction dated {_d(td['sanction'])})",
            f"Survey and investigation as per {t['citations'][3]}.", "Abstract of cost (sanctioned BOQ):"]
    for sec in SECTION_ORDER:
        if sec in sec_tot:
            cost.append(f"  {SECTION_TITLES[sec]}: {crore(sec_tot[sec])}")
    pages.append(("8. COST ESTIMATE", cost))
    names = ", ".join(b["name"] for b in td["bidders"])
    pages.append(("9. APPROVAL AND TENDER RECORD", [
        f"DPR approved on: {_d(td['dpr_approval'])}", f"Administrative sanction on: {_d(td['sanction'])}",
        f"Tender ID: {td['id']} (linked DPR ID: {td['dpr_link']})", f"Tender issued on: {_d(td['issue'])}",
        f"Bid due date: {_d(td['due'])}", f"Award date: {_d(td['award'])}",
        f"Estimated cost put to tender: {crore(td['estimate'])}", f"Award value: {crore(td['award_value'])}",
        f"Eligibility: minimum average annual turnover of {td['k']} times the estimated cost.",
        f"Bids received from: {names}."]))
    pages.append(("10. DRAWINGS SCHEDULE", [
        "Plan and profile drawings: 58 sheets", "Typical cross-section drawings: 12 sheets",
        "Structure general arrangement drawings: 34 sheets", "Road furniture drawings: 21 sheets"]))

    c = canvas.Canvas(str(path), pagesize=A4, invariant=1, pageCompression=1)
    c.setTitle(f"DPR {p.dpr_id} (synthetic)")
    c.setAuthor("RAKSHAK synthetic generator")
    w, h = A4
    for title, body in pages:
        c.setFont("Helvetica", 7)
        c.drawString(40, h - 25, SYN_BANNER)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(40, h - 60, title)
        c.setFont("Helvetica", 9)
        y = h - 90
        for line in body:
            for chunk in _wrap(line, 105):
                c.drawString(40, y, chunk)
                y -= 14
        c.showPage()
    c.save()


def _wrap(s: str, n: int) -> list[str]:
    if len(s) <= n:
        return [s]
    out, cur = [], ""
    for word in s.split(" "):
        if len(cur) + len(word) + 1 > n:
            out.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    return out + [cur]


def _boq_sheet(ws, lines: list[Line], overrides: dict) -> None:
    ws.append([SYN_BANNER])
    ws.append(["Item No", "SOR Code", "Description", "Unit", "Quantity", "Rate (Rs)", "Amount (Rs)", "Ch From", "Ch To", "Work Type"])
    grand = 0.0
    for sec in SECTION_ORDER:
        sl = [l for l in lines if l.section == sec]
        if not sl:
            continue
        ws.append(["", "", f"SECTION: {sec}"])
        for l in sl:
            ws.append([l.item_code, l.sor_code or "", l.description, l.unit, l.quantity, l.rate, l.amount,
                       chainage(l.ch_from) if l.ch_from is not None else "", chainage(l.ch_to) if l.ch_to is not None else "",
                       l.work_type])
        st = round(sum(l.amount for l in sl), 2)
        if overrides.get("section") and overrides["section"][0] == sec:
            st = round(st + overrides["section"][1], 2)
        ws.append(["", "", f"Sub-total: {sec}", "", "", "", st])
        grand += round(sum(l.amount for l in sl), 2)
    ws.append(["", "", "Grand Total", "", "", "", round(grand, 2)])
    pct = overrides.get("gst_pct_used", 18.0)
    ws.append(["", "", "GST @ 18% on Grand Total", "", "", "", round(grand * pct / 100, 2)])


FIXED_TS = datetime(2025, 1, 1, 0, 0, 0)


def _save_wb(wb: Workbook, path: Path) -> None:
    wb.properties.created = FIXED_TS
    wb.properties.modified = FIXED_TS
    wb.properties.creator = "RAKSHAK synthetic generator"
    buf = io.BytesIO()
    wb.save(buf)
    zin = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for name in sorted(zin.namelist()):
            data = zin.read(name)
            if name == "docProps/core.xml":
                import re as _re
                data = _re.sub(rb"(<dcterms:(?:modified|created)[^>]*>)[^<]*(</dcterms:)",
                               rb"\g<1>2025-01-01T00:00:00Z\g<2>", data)
            zi = zipfile.ZipInfo(name, date_time=(2025, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(zi, data)
    path.write_bytes(out.getvalue())


def write_workbooks(p: Pack, out: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "BOQ"
    _boq_sheet(ws, p.original, {})
    _save_wb(wb, out / "boq_sanctioned.xlsx")

    wb = Workbook()
    ws = wb.active
    ws.title = "Revised BOQ"
    _boq_sheet(ws, p.revised, p.totals_override)
    co = wb.create_sheet("Change Orders")
    co.append([SYN_BANNER])
    co.append(["CO No", "Item No", "Delta Quantity", "Status", "Funding Head", "Nature", "Amount (Rs)"])
    for c in p.change_orders:
        co.append([c["co_id"], c["item_code"], c["delta_quantity"], c["status"], c["funding_head"], c["nature"], c["amount"]])
    sm = wb.create_sheet("Summary")
    sm.append([SYN_BANNER])
    sm.append(["Parameter", "Value"])
    sm.append(["Project length (km)", p.text["length_revised"]])
    sm.append(["Revised Total Project Cost (Rs)", p.text["current"]])
    sm.append(["DPR ID", p.dpr_id])
    bd = wb.create_sheet("Bidders")
    bd.append([SYN_BANNER])
    bd.append(["Tender ID", "Bidder", "Average Annual Turnover (Rs)", "Bid Value (Rs)", "Awarded"])
    for b in p.tender["bidders"]:
        bd.append([p.tender["id"], b["name"], b["turnover"], b["bid"], "Yes" if b["awarded"] else "No"])
    _save_wb(wb, out / "revised_estimate.xlsx")


def generate(out: Path, seed: int, profile: str = "moderate", n_lines: int = 170, anomaly_scale: float = 1.0) -> dict:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    counts = {k: max(0, round(v * anomaly_scale)) if v > 1 else v for k, v in PROFILES[profile].items()}
    p = Pack(seed=seed, profile=profile, rng=random.Random(f"{seed}:{profile}"))
    build_base(p, n_lines)
    anomalies_base(p, counts)
    build_revised(p, counts)
    build_text(p, counts)
    out.mkdir(parents=True, exist_ok=True)
    write_pdf(p, out / "dpr_report.pdf")
    write_workbooks(p, out)
    labels = {"synthetic": True, "seed": seed, "profile": profile, "dpr_id": p.dpr_id, "anomalies": p.labels}
    (out / "labels.json").write_text(json.dumps(labels, indent=1), encoding="utf-8")
    manifest = {"name": p.name, "provenance": "SYNTHETIC", "label": SYN_BANNER, "seed": seed, "profile": profile,
                "dpr_id": p.dpr_id, "files": ["dpr_report.pdf", "boq_sanctioned.xlsx", "revised_estimate.xlsx"],
                "geometry_truth": {"types": [{k: ty[k] for k in ("name", "length_km")} for ty in p.types]}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return labels


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "samples")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--profile", default="moderate", choices=list(PROFILES))
    ap.add_argument("--single", action="store_true", help="write one pack to --out instead of clean/moderate/heavy")
    ap.add_argument("--lines", type=int, default=170)
    args = ap.parse_args()
    if args.single:
        lab = generate(args.out, args.seed, args.profile, args.lines)
        print(f"{args.out}: {len(lab['anomalies'])} anomalies")
        return
    for prof in ("clean", "moderate", "heavy"):
        lab = generate(args.out / prof, args.seed, prof, args.lines)
        print(f"{args.out / prof}: {len(lab['anomalies'])} anomalies")


if __name__ == "__main__":
    main()
