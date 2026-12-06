"""Builds backend/app/engine/data/illustrative_sor.json (deterministic).

ILLUSTRATIVE – replace with official SOR. The base rates below are round-number placeholders chosen by the
RAKSHAK team to be of a plausible order of magnitude; they are NOT taken from any official schedule of rates.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

# (code, description, unit, base rate INR, work_type, section)
ITEMS = [
    ("SOR-101", "Clearing and grubbing road land including uprooting of vegetation", "ha", 42000, "site_clearance", "Site Clearance"),
    ("SOR-102", "Dismantling of existing bituminous pavement", "cum", 450, "dismantling", "Site Clearance"),
    ("SOR-103", "Dismantling of existing cement concrete structures", "cum", 1650, "dismantling", "Site Clearance"),
    ("SOR-104", "Felling of trees girth above 300 mm including removal of roots", "nos", 1900, "site_clearance", "Site Clearance"),
    ("SOR-201", "Excavation for roadwork in soil including disposal up to 1000 m", "cum", 210, "earthwork", "Earthwork"),
    ("SOR-202", "Excavation in ordinary rock for roadwork", "cum", 520, "earthwork", "Earthwork"),
    ("SOR-203", "Construction of embankment with approved borrow material", "cum", 360, "embankment", "Earthwork"),
    ("SOR-204", "Construction of subgrade and earthen shoulders", "cum", 410, "subgrade", "Earthwork"),
    ("SOR-205", "Compacting original ground supporting embankment", "sqm", 18, "earthwork", "Earthwork"),
    ("SOR-206", "Scarifying existing granular base", "sqm", 22, "earthwork", "Earthwork"),
    ("SOR-301", "Granular sub-base with coarse graded material", "cum", 1850, "gsb", "Sub-base and Base"),
    ("SOR-302", "Wet mix macadam base course", "cum", 2250, "wmm", "Sub-base and Base"),
    ("SOR-303", "Cement treated sub-base", "cum", 2650, "ctsb", "Sub-base and Base"),
    ("SOR-304", "Aggregate interlayer crack relief layer", "cum", 2400, "airl", "Sub-base and Base"),
    ("SOR-401", "Prime coat over granular base", "sqm", 46, "prime_coat", "Bituminous Works"),
    ("SOR-402", "Tack coat over bituminous surface", "sqm", 19, "tack_coat", "Bituminous Works"),
    ("SOR-403", "Dense bituminous macadam grading II", "cum", 9600, "dbm", "Bituminous Works"),
    ("SOR-404", "Bituminous concrete grading II", "cum", 11400, "bc", "Bituminous Works"),
    ("SOR-405", "Profile corrective course with bituminous macadam", "cum", 8200, "pcc_bm", "Bituminous Works"),
    ("SOR-406", "Mastic asphalt wearing course on bridge deck", "sqm", 760, "mastic", "Bituminous Works"),
    ("SOR-501", "Plain cement concrete M15 levelling course", "cum", 5600, "concrete", "Structures"),
    ("SOR-502", "Reinforced cement concrete M30 in substructure", "cum", 8300, "concrete", "Structures"),
    ("SOR-503", "Reinforced cement concrete M35 in superstructure", "cum", 9100, "concrete", "Structures"),
    ("SOR-504", "Prestressed concrete M40 in girders", "cum", 11200, "concrete", "Structures"),
    ("SOR-505", "HYSD steel reinforcement Fe500D", "MT", 78000, "steel", "Structures"),
    ("SOR-506", "High tensile prestressing strand", "MT", 135000, "steel", "Structures"),
    ("SOR-507", "Elastomeric bearing complete", "nos", 18500, "bearing", "Structures"),
    ("SOR-508", "Strip seal expansion joint", "rm", 24500, "joint", "Structures"),
    ("SOR-509", "Bored cast-in-situ pile 1200 mm dia", "rm", 21500, "pile", "Structures"),
    ("SOR-510", "Crash barrier RCC on bridge", "rm", 6900, "barrier", "Structures"),
    ("SOR-511", "Filter media behind abutment", "cum", 1500, "filter", "Structures"),
    ("SOR-512", "Approach slab M30 concrete", "cum", 8100, "concrete", "Structures"),
    ("SOR-601", "RCC pipe culvert NP4 1200 mm dia", "rm", 9800, "culvert", "Culverts and Drains"),
    ("SOR-602", "RCC box culvert single cell 2 m x 2 m", "rm", 52000, "culvert", "Culverts and Drains"),
    ("SOR-603", "Lined trapezoidal drain in cement concrete", "rm", 2300, "drain", "Culverts and Drains"),
    ("SOR-604", "Covered RCC drain in urban stretches", "rm", 6400, "drain", "Culverts and Drains"),
    ("SOR-605", "Stone pitching on slopes", "cum", 2100, "protection", "Culverts and Drains"),
    ("SOR-606", "Chute drain on embankment slopes", "rm", 1700, "drain", "Culverts and Drains"),
    ("SOR-701", "Reinforced earth wall with precast panels", "sqm", 9400, "re_wall", "Retaining Structures"),
    ("SOR-702", "RCC retaining wall M30", "cum", 8600, "retaining", "Retaining Structures"),
    ("SOR-703", "Toe wall in PCC M15", "cum", 5900, "toe_wall", "Retaining Structures"),
    ("SOR-704", "Breast wall in stone masonry", "cum", 4300, "breast_wall", "Retaining Structures"),
    ("SOR-801", "Thermoplastic road marking 2.5 mm", "sqm", 720, "marking", "Road Furniture"),
    ("SOR-802", "Retro-reflective cautionary sign board 900 mm", "nos", 8200, "signage", "Road Furniture"),
    ("SOR-803", "Overhead gantry sign structure", "nos", 820000, "signage", "Road Furniture"),
    ("SOR-804", "Metal beam crash barrier W-beam", "rm", 3100, "barrier", "Road Furniture"),
    ("SOR-805", "Road studs with reflectors", "nos", 340, "marking", "Road Furniture"),
    ("SOR-806", "Kilometre stone precast", "nos", 4200, "signage", "Road Furniture"),
    ("SOR-807", "Hectometre stone precast", "nos", 1500, "signage", "Road Furniture"),
    ("SOR-808", "Boundary pillar precast", "nos", 1100, "signage", "Road Furniture"),
    ("SOR-809", "Edge line marking 150 mm wide in thermoplastic paint", "rm", 95, "edge_line", "Road Furniture"),
    ("SOR-901", "Highway lighting pole 12 m with LED luminaire", "nos", 98000, "lighting", "Highway Lighting"),
    ("SOR-902", "High mast lighting 20 m", "nos", 1250000, "lighting", "Highway Lighting"),
    ("SOR-903", "Underground armoured cable laying", "rm", 640, "lighting", "Highway Lighting"),
    ("SOR-951", "Avenue plantation including tree guard", "nos", 2300, "plantation", "Environmental Works"),
    ("SOR-952", "Turfing on embankment slopes", "sqm", 95, "turfing", "Environmental Works"),
    ("SOR-953", "Rain water harvesting structure", "nos", 68000, "rwh", "Environmental Works"),
    ("SOR-961", "Bus bay with shelter complete", "nos", 1450000, "bus_bay", "Wayside Amenities"),
    ("SOR-962", "Truck lay-bye complete", "nos", 3900000, "lay_bye", "Wayside Amenities"),
    ("SOR-971", "Shifting of HT electrical line", "km", 1850000, "utility", "Utility Shifting"),
    ("SOR-972", "Shifting of water supply pipeline", "rm", 2600, "utility", "Utility Shifting"),
]


def build(seed: int = 7) -> dict:
    rng = random.Random(seed)
    items = []
    for code, desc, unit, rate, work_type, section in ITEMS:
        # twelve comparable rates from other (illustrative) packages, within roughly +/-12 %
        comparables = [round(rate * (1 + rng.uniform(-0.12, 0.12)), 2) for _ in range(12)]
        items.append({"code": code, "description": desc, "unit": unit, "rate": rate, "base_year": 2024,
                      "work_type": work_type, "section": section, "comparable_rates": comparables})
    return {
        "_label": "ILLUSTRATIVE – replace with official SOR",
        "_note": "Placeholder rates of plausible magnitude written by the RAKSHAK team. Not an official Schedule of "
                 "Rates. Comparable rates are generated (seeded) to exercise the robust z-score path.",
        "cpi": {"_label": "ILLUSTRATIVE index – replace with the official WPI/CPI series",
                "base_year": 2024, "index": {"2023": 96.0, "2024": 100.0, "2025": 103.5, "2026": 107.0}},
        "items": items,
    }


if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "backend" / "app" / "engine" / "data" / "illustrative_sor.json"
    out.write_text(json.dumps(build(), indent=1), encoding="utf-8")
    print(f"wrote {out} ({len(ITEMS)} items)")
