"""Domain vocabulary: parameter dictionary, cost-head taxonomy, structure and pavement-layer synonyms.

This is configuration, not inference: every mapping is a transparent keyword rule that a reviewer
can read and change (exported to knowledge_base/schemas/*.json by scripts/export_vocab.py)."""
from __future__ import annotations

import re

# parameter key -> (name, canonical unit, absolute engineering tolerance, domain, severity if conflicting)
PARAMETERS: dict[str, dict] = {
    "project.design_start_chainage": {"name": "Design start chainage", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MAJOR"},
    "project.design_end_chainage": {"name": "Design end chainage", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MAJOR"},
    "project.design_length": {"name": "Design length of project highway", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MAJOR"},
    "project.existing_length": {"name": "Existing length of project stretch", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MINOR"},
    "project.existing_start_chainage": {"name": "Existing start chainage", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MINOR"},
    "project.existing_end_chainage": {"name": "Existing end chainage", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MINOR"},
    "geometry.design_speed_min": {"name": "Minimum design speed", "unit": "km/h", "tol": 0.0, "domain": "geometry", "severity": "MAJOR"},
    "toll.distance_from_preceding": {"name": "Distance to preceding toll plaza", "unit": "m", "tol": 0.0, "domain": "tolling", "severity": "MINOR"},
    "road.service_road.total_length": {"name": "Total service road length", "unit": "m", "tol": 0.0, "domain": "cross-section", "severity": "MAJOR"},
    "road.slip_road.total_length": {"name": "Total slip road length", "unit": "m", "tol": 0.0, "domain": "cross-section", "severity": "MAJOR"},
    "alignment.realignment.length": {"name": "Realignment length", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MAJOR"},
    "alignment.bypass.length": {"name": "Bypass length", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MAJOR"},
    "alignment.curve_improvement.length": {"name": "Curve improvement length", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MINOR"},
    "alignment.reconstruction.length": {"name": "Reconstruction length", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MINOR"},
    "alignment.realignment_bypass.total_length": {"name": "Total realignment + greenfield bypass length", "unit": "m", "tol": 0.0, "domain": "alignment", "severity": "MAJOR"},
    "traffic.present_pcu": {"name": "Present traffic (PCU/day)", "unit": "pcu/day", "tol": 0.0, "domain": "traffic", "severity": "MAJOR"},
    "traffic.hs1.adt": {"name": "Homogeneous section 1 ADT", "unit": "nos", "tol": 0.0, "domain": "traffic", "severity": "MINOR"},
    "traffic.hs1.pcu": {"name": "Homogeneous section 1 PCU/day", "unit": "pcu/day", "tol": 0.0, "domain": "traffic", "severity": "MINOR"},
    "traffic.hs2.adt": {"name": "Homogeneous section 2 ADT", "unit": "nos", "tol": 0.0, "domain": "traffic", "severity": "MINOR"},
    "traffic.hs2.pcu": {"name": "Homogeneous section 2 PCU/day", "unit": "pcu/day", "tol": 0.0, "domain": "traffic", "severity": "MINOR"},
    "land.forest_area": {"name": "Forest land area", "unit": "m2", "tol": 0.0, "domain": "land", "severity": "MAJOR"},
    "tcs.total_length": {"name": "Total length under typical cross-section", "unit": "m", "tol": 0.0, "domain": "cross-section", "severity": "MAJOR"},
    "structure.chainage": {"name": "Structure location (design chainage)", "unit": "m", "tol": 0.0, "domain": "structures", "severity": "MINOR"},
    "structure.total_length": {"name": "Structure total length", "unit": "m", "tol": 0.0, "domain": "structures", "severity": "MAJOR"},
    "structure.span_arrangement": {"name": "Span arrangement", "unit": None, "tol": 0.0, "domain": "structures", "severity": "MAJOR"},
    "structure.vertical_clearance": {"name": "Vertical clearance", "unit": "m", "tol": 0.0, "domain": "structures", "severity": "MAJOR"},
}

STRUCTURE_TYPES = {
    "major_bridge": "Major bridge", "minor_bridge": "Minor bridge", "viaduct": "Viaduct", "flyover": "Flyover",
    "vup": "Vehicular underpass (VUP)", "lvup": "Light vehicular underpass (LVUP)",
    "svup": "Small vehicular underpass (SVUP)", "pup": "Pedestrian/cattle underpass (PUP)",
    "vop": "Vehicular overpass (VOP)", "box_culvert": "Box culvert", "pipe_culvert": "Pipe culvert",
    "fob": "Foot over bridge", "toll_plaza": "Toll plaza", "curve_improvement": "Curve improvement location",
    "rob": "Road over bridge",
}
STRUCTURE_PLURALS = {"major_bridge": "major bridges", "minor_bridge": "minor bridges", "viaduct": "viaducts",
                     "flyover": "flyovers", "vup": "VUPs", "lvup": "LVUPs", "svup": "SVUPs", "pup": "PUPs (pedestrian/cattle)",
                     "vop": "VOPs", "box_culvert": "box culverts", "pipe_culvert": "pipe culverts", "fob": "foot over bridges",
                     "toll_plaza": "toll plazas", "curve_improvement": "curve improvement locations", "rob": "ROBs"}
for _t, _n in STRUCTURE_TYPES.items():
    PARAMETERS[f"structure.{_t}.count"] = {"name": f"Number of {STRUCTURE_PLURALS.get(_t, _n)}", "unit": "nos", "tol": 0.0,
                                           "domain": "structures", "severity": "MAJOR"}
    PARAMETERS[f"structure_existing.{_t}.count"] = {"name": f"Existing {STRUCTURE_PLURALS.get(_t, _n)} (site inventory)",
                                                    "unit": "nos", "tol": 0.0, "domain": "structures", "severity": "MINOR"}

PAVEMENT_SCOPES = {"mcw_flexible": "Main carriageway (flexible)", "mcw_rigid": "Main carriageway (rigid)",
                   "toll_flexible": "Toll plaza (flexible)", "toll_rigid": "Toll plaza (rigid)",
                   "service_road": "Service/slip roads"}
PAVEMENT_LAYERS = {"bc": "Bituminous concrete (BC)", "dbm": "Dense bituminous macadam (DBM)",
                   "wmm": "Wet mix macadam (WMM)", "gsb": "Granular sub-base (GSB)", "subgrade": "Subgrade",
                   "dlc": "Dry lean concrete (DLC)", "pqc": "Pavement quality concrete (PQC)"}
for _s, _sn in PAVEMENT_SCOPES.items():
    PARAMETERS[f"pavement.{_s}.design_traffic"] = {"name": f"Design traffic – {_sn}", "unit": "msa", "tol": 0.0,
                                                   "domain": "pavement", "severity": "CRITICAL"}
    for _l, _ln in PAVEMENT_LAYERS.items():
        PARAMETERS[f"pavement.{_s}.{_l}_thickness"] = {"name": f"{_ln} thickness – {_sn}", "unit": "mm",
                                                       "tol": 0.0, "domain": "pavement", "severity": "CRITICAL"}

# Cost-head taxonomy (ordered: more specific patterns first)
COST_HEADS: list[tuple[str, str, str]] = [
    ("cost.total_project_cost", "Total Project Cost", r"total project cost"),
    ("cost.total_estimated_project_cost", "Total Estimated Project Cost (A+ii+iii+iv)", r"total estimated project cost\s*\(a\s*\+\s*ii"),
    ("cost.civil_with_gst", "Total Estimated Civil Construction Cost with GST (B)", r"civil construction cost with gst|civil cost \+ utility shifting \+"),
    ("cost.civil_incl_cess_us", "Total Civil Cost incl. labour cess & utility shifting (A)", r"total civil cost incl\.? labour cess"),
    ("cost.total_centages", "Total Centages (D)", r"total centages"),
    ("cost.pre_construction", "Pre-Construction Activities Cost (E)", r"pre-?construction activities cost"),
    ("cost.total_civil_cost", "Total Civil Cost", r"^\s*total civil (?:works|cost)\s*:?\s*$|^total civil cost:|civil construction cost \(excl|^total civil cost\b(?!.*incl)"),
    ("cost.labour_cess", "Labour Cess @ 1%", r"labour cess"),
    ("cost.utility_shifting", "Utility Shifting (excl. GST)", r"utility shifting excl|utilities shifting"),
    ("cost.gst", "GST @ 18% on Civil Cost", r"gst @"),
    ("cost.ic_preop", "IC & Pre-operative expenses", r"pre-operative"),
    ("cost.financing", "Financing Cost", r"financing cost"),
    ("cost.idc", "Interest during Construction", r"interest during construction"),
    ("cost.contingencies", "Contingencies", r"contingenc"),
    ("cost.price_escalation", "Price Escalation", r"price escalation"),
    ("cost.supervision", "Supervision Charges", r"supervision charges"),
    ("cost.om", "O&M", r"o\s*&\s*m @|o&amp;m"),
    ("cost.forest", "Forest Clearance & Compensatory Afforestation", r"forest clearance"),
    ("cost.land_acquisition", "Land Acquisition", r"land acquisition"),
    ("cost.env_mitigation", "Environmental Mitigation Measures", r"environmental mitigation"),
    ("cost.se.main_carriageway", "Sub-estimate: Road Work – Main Carriageway", r"main carriageway"),
    ("cost.se.service_road", "Sub-estimate: Service Road at Structures & Approaches", r"service road"),
    ("cost.se.drain", "Sub-estimate: Drain", r"^(sub estimate no\.? ?\w+ ?: ?)?drains?$|: drain\b"),
    ("cost.se.misc", "Sub-estimate: Miscellaneous Items", r"miscellaneous"),
    ("cost.se.signs_markings", "Sub-estimate: Traffic Signs & Markings", r"signs\s*&\s*markings|signs &amp; markings"),
    ("cost.se.re_wall", "Sub-estimate: Reinforced Earth Wall", r"reinforced earth wall"),
    ("cost.se.grade_separated", "Sub-estimate: Grade Separated Structure", r"grade separated"),
    ("cost.se.major_bridges", "Sub-estimate: Major Bridges", r"major bridges"),
    ("cost.se.minor_bridges", "Sub-estimate: Minor Bridges", r"minor bridges"),
    ("cost.se.culverts", "Sub-estimate: Culverts", r"culverts"),
    ("cost.se.toe_wall", "Sub-estimate: Toe Wall", r"toe wall"),
    ("cost.se.breast_wall", "Sub-estimate: Breast Wall", r"breast wall"),
    ("cost.se.retaining_wall", "Sub-estimate: Retaining Wall", r"retaining wall"),
    ("cost.se.junction", "Sub-estimate: Junction Development", r"junction development"),
    ("cost.se.lighting", "Sub-estimate: Highway Lighting", r"highway lighting"),
    ("cost.se.mlff", "Sub-estimate: Multi-Lane Free Flow Tolling", r"free flow"),
    ("cost.se.bus_bay", "Sub-estimate: Bus Bays", r"bus bays?$|: bus bay"),
]
for _k, _n, _ in COST_HEADS:
    PARAMETERS[_k] = {"name": _n, "unit": "INR", "tol": 0.0, "domain": "cost",
                      "severity": "MAJOR" if _k in ("cost.total_project_cost", "cost.total_civil_cost") else "MINOR"}

_COST_RX = [(k, n, re.compile(rx, re.I)) for k, n, rx in COST_HEADS]


def match_cost_head(description: str) -> str | None:
    d = re.sub(r"\s+", " ", (description or "")).strip().lower()
    if not d or len(d) < 3:
        return None
    for key, _, rx in _COST_RX:
        if rx.search(d):
            return key
    return None


_STRUCT_RX = [
    ("lvup", r"light vehic|\blvup\b"), ("svup", r"small vehic|\bsvup\b"),
    ("pup", r"pedestrian|cattle|\bpup\b"), ("vop", r"overpass|\bvop\b"),
    ("vup", r"vehic\w* underpass|\bvup\b"), ("flyover", r"flyover"), ("viaduct", r"viaduct"),
    ("fob", r"foot over bridge|\bfob\b"), ("rob", r"\brob\b|road over bridge|railway"),
    ("major_bridge", r"major bridge|\bmjb\b"), ("minor_bridge", r"minor bridge|\bmnb\b"),
    ("pipe_culvert", r"pipe culvert|hume pipe"), ("box_culvert", r"box culvert|box type culvert"),
]


def match_structure_type(text: str | None) -> str | None:
    t = (text or "").lower()
    for key, rx in _STRUCT_RX:
        if re.search(rx, t):
            return key
    return None


_LAYER_RX = [("bc", r"^bc$|bituminous concrete|^bc\b"), ("dbm", r"\bdbm\b|dense (graded )?bituminous macadam"),
             ("wmm", r"\bwmm\b|wet mix macadam"), ("gsb", r"\bgsb\b|granular sub-?base"),
             ("subgrade", r"sub-?grade"), ("dlc", r"\bdlc\b|dry lean"), ("pqc", r"\bpqc\b|pavement quality|cement concrete pavement")]


def match_layer(text: str | None) -> str | None:
    t = (text or "").strip().lower()
    for key, rx in _LAYER_RX:
        if re.search(rx, t):
            return key
    return None


def param_meta(key: str) -> dict:
    if key in PARAMETERS:
        return PARAMETERS[key]
    return {"name": key, "unit": None, "tol": 0.0, "domain": "general", "severity": "MINOR"}
