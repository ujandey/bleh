"""Engineering Provenance Graph (persisted in graph_nodes / graph_edges, processed with NetworkX).

Node types: document, claim, entity, parameter, boq_item, cost_head, calculation, assumption, rule, finding.
Edge types: EXTRACTED_FROM, DESCRIBES, SUPPORTS, CONTRADICTS, DERIVED_FROM, GOVERNED_BY, SUPERSEDES,
CONTRIBUTES_TO_COST, AFFECTS.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

import networkx as nx

from app.models import BOQItem, Calculation, Document, DocumentRevision, ExtractedClaim, Finding
from app.services.extraction.vocab import STRUCTURE_TYPES, match_cost_head, match_layer, param_meta
from app.services.normalization.chainage import format_chainage
from app.services.validation.common import doc_label, fmt_value

COST_ROLLUP = [  # (child, parent) — the cost abstract's own aggregation structure
    ("cost.total_civil_cost", "cost.civil_incl_cess_us"), ("cost.labour_cess", "cost.civil_incl_cess_us"),
    ("cost.utility_shifting", "cost.civil_incl_cess_us"), ("cost.civil_incl_cess_us", "cost.civil_with_gst"),
    ("cost.gst", "cost.civil_with_gst"), ("cost.civil_with_gst", "cost.total_estimated_project_cost"),
    ("cost.ic_preop", "cost.total_estimated_project_cost"), ("cost.financing", "cost.total_estimated_project_cost"),
    ("cost.idc", "cost.total_estimated_project_cost"), ("cost.total_estimated_project_cost", "cost.total_project_cost"),
    ("cost.contingencies", "cost.total_centages"), ("cost.price_escalation", "cost.total_centages"),
    ("cost.supervision", "cost.total_centages"), ("cost.om", "cost.total_centages"),
    ("cost.total_centages", "cost.total_project_cost"), ("cost.forest", "cost.pre_construction"),
    ("cost.land_acquisition", "cost.pre_construction"), ("cost.env_mitigation", "cost.pre_construction"),
    ("cost.pre_construction", "cost.total_project_cost"),
]
DEPENDENCY_TEMPLATE = [  # engineering dependency chain (traffic -> design -> thickness)
    ("traffic.present_pcu", "pavement.mcw_flexible.design_traffic"),
] + [("pavement.mcw_flexible.design_traffic", f"pavement.mcw_flexible.{l}_thickness") for l in ("bc", "dbm", "wmm", "gsb")]

RULE_LINKS = [(r"pavement\.mcw_flexible\.\w+_thickness", "SB-MIN-CRUST"), (r"pavement\.mcw_flexible\.design_traffic", "SB-MIN-DESIGN-TRAFFIC"),
              (r"structure:(vup|lvup|svup):", "SB-UNDERPASS-CLEARANCE"), (r"geometry\.design_speed_min", "SB-DESIGN-SPEED-80")]


class GraphAccumulator:
    def __init__(self):
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[dict[str, Any]] = []
        self._ek: set[tuple] = set()

    def node(self, key, ntype, label, **attrs):
        if key not in self.nodes:
            self.nodes[key] = {"node_key": key, "node_type": ntype, "label": label[:390], "attributes": attrs}
        else:
            self.nodes[key]["attributes"].update(attrs)
        return key

    def edge(self, s, t, etype, weight=1.0, **attrs):
        k = (s, t, etype)
        if k in self._ek or s == t:
            return
        self._ek.add(k)
        self.edges.append({"source_key": s, "target_key": t, "edge_type": etype, "weight": weight, "attributes": attrs})


def entity_label(entity: str) -> str:
    if entity.startswith("structure:"):
        _, t, ch = entity.split(":")
        sysn = "existing ch." if ch.startswith("ex") else "ch."
        v = float(re.sub(r"[a-z]", "", ch))
        return f"{STRUCTURE_TYPES.get(t, t)} @ {sysn} {format_chainage(v)}"
    if entity.startswith("tcs:"):
        return f"Typical cross-section {entity[4:]}"
    if entity.startswith("pavement:"):
        return f"Pavement – {entity[9:].replace('_', ' ')}"
    return "Project" if entity == "project" else entity


def build_graph(docs: dict[int, Document], claims: list[ExtractedClaim], items: list[BOQItem], calcs: list[Calculation],
                findings: list[Finding], revisions: list[DocumentRevision], xdoc_results: list[dict]) -> GraphAccumulator:
    g = GraphAccumulator()
    for d in docs.values():
        g.node(f"doc:{d.id}", "document", doc_label(d), document_id=d.id, doc_type=d.doc_type, revision=d.revision_label,
               sha256=d.sha256, pages=d.page_count)
    for r in revisions:
        if r.supersedes_document_id and f"doc:{r.supersedes_document_id}" in g.nodes:
            g.edge(f"doc:{r.document_id}", f"doc:{r.supersedes_document_id}", "SUPERSEDES")
    by_param = defaultdict(list)
    for c in claims:
        ent = f"entity:{c.entity_key}"
        g.node(ent, "entity", entity_label(c.entity_key), entity_key=c.entity_key)
        pk = f"param:{c.entity_key}|{c.parameter}"
        g.node(pk, "parameter", f"{param_meta(c.parameter)['name']}" + (f" — {entity_label(c.entity_key)}" if c.entity_key != "project" else ""),
               parameter=c.parameter, entity_key=c.entity_key)
        g.edge(pk, ent, "DESCRIBES")
        ck = f"claim:{c.id}"
        g.node(ck, "claim", f"{fmt_value(c.parameter, c.normalized_value, c.normalized_unit, c.value_text)} [{doc_label(docs[c.document_id])[:28]}, {c.location_ref or ''}]",
               claim_id=c.id, document_id=c.document_id, page=c.page_no, raw=c.raw_value, value=c.normalized_value,
               unit=c.normalized_unit, confidence=c.confidence, status=c.validation_status)
        g.edge(ck, f"doc:{c.document_id}", "EXTRACTED_FROM")
        g.edge(ck, pk, "DESCRIBES")
        by_param[(c.entity_key, c.parameter)].append(c)
        for rx, rule in RULE_LINKS:
            if re.search(rx, c.parameter) or re.search(rx, c.entity_key):
                g.node(f"rule:{rule}", "rule", rule)
                g.edge(pk, f"rule:{rule}", "GOVERNED_BY")
    # SUPPORTS / CONTRADICTS from cross-document results
    for res in xdoc_results:
        cl = [s["claim_id"] for s in res["sources"]]
        vals = {s["claim_id"]: s["normalized_value"] for s in res["sources"]}
        for i, a in enumerate(cl):
            for b in cl[i + 1:]:
                same = abs((vals[a] or 0) - (vals[b] or 0)) <= 1e-6 * max(abs(vals[a] or 0), abs(vals[b] or 0), 1)
                if res["status"] == "CONSISTENT" or same:
                    g.edge(f"claim:{a}", f"claim:{b}", "SUPPORTS")
                else:
                    g.edge(f"claim:{a}", f"claim:{b}", "CONTRADICTS")
    # cost structure
    for child, parent in COST_ROLLUP:
        ck, pk = f"param:project|{child}", f"param:project|{parent}"
        if ck in g.nodes and pk in g.nodes:
            g.edge(ck, pk, "CONTRIBUTES_TO_COST")
    for k in [k for k in g.nodes if k.startswith("param:project|cost.se.")]:
        if "param:project|cost.total_civil_cost" in g.nodes:
            g.edge(k, "param:project|cost.total_civil_cost", "CONTRIBUTES_TO_COST")
    for a, b in DEPENDENCY_TEMPLATE:
        if f"param:project|{a}" in g.nodes or f"param:pavement:mcw_flexible|{b}" in g.nodes:
            ak = f"param:project|{a}" if a.startswith("traffic") or a.endswith("design_traffic") else f"param:pavement:mcw_flexible|{a}"
            bk = f"param:project|{b}" if b.endswith("design_traffic") else f"param:pavement:mcw_flexible|{b}"
            if ak in g.nodes and bk in g.nodes:
                g.edge(ak, bk, "AFFECTS", template="engineering dependency")
    # BOQ items
    for it in items:
        if not it.quantity and not it.amount:
            continue
        bk = f"boq:{it.sheet}:{it.row}"
        g.node(bk, "boq_item", f"{it.item_code or ''} {it.description[:60]} ({it.sheet})", document_id=it.document_id, sheet=it.sheet,
               row=it.row, quantity=it.quantity, unit=it.unit, rate=it.rate, amount=it.amount, arithmetic=it.arithmetic_status)
        g.edge(bk, f"doc:{it.document_id}", "EXTRACTED_FROM")
        head = match_cost_head(it.sub_estimate or "")
        if head and f"param:project|{head}" in g.nodes:
            g.edge(bk, f"param:project|{head}", "CONTRIBUTES_TO_COST", amount=it.amount)
        if it.sub_estimate and "main carriageway" in it.sub_estimate.lower():
            layer = match_layer(it.description[:80])
            tk = f"param:pavement:mcw_flexible|pavement.mcw_flexible.{layer}_thickness"
            if layer in ("bc", "dbm", "wmm", "gsb") and tk in g.nodes:
                g.edge(tk, bk, "AFFECTS", template="layer thickness → layer volume")
    # calculations
    for c in calcs:
        ck = f"calc:{c.calc_key}"
        g.node(ck, "calculation", c.title, calc_type=c.calc_type)
        rec = (c.result or {}).get("boq_reconciliation") or {}
        for bi in rec.get("boq_items", []):
            bk = f"boq:{bi['sheet']}:{bi['row']}"
            if bk in g.nodes:
                g.edge(ck, bk, "AFFECTS", template="reconstructed volume → BOQ quantity")
        d_id = next((d.id for d in docs.values() if doc_label(d) == (c.inputs or {}).get("document")), None)
        if d_id:
            g.edge(ck, f"doc:{d_id}", "DERIVED_FROM")
    # findings
    for f in findings:
        if not f.is_active:
            continue
        fk = f"finding:{f.code}"
        g.node(fk, "finding", f"{f.code} {f.title}", code=f.code, severity=f.severity, finding_class=f.finding_class,
               status=f.reviewer_status, finding_id=f.id)
        for ev in f.evidence:
            cid = ev.evidence_ref.claim_id if ev.evidence_ref else None
            if cid and f"claim:{cid}" in g.nodes:
                g.edge(fk, f"claim:{cid}", "DERIVED_FROM")
            elif ev.evidence_ref and ev.evidence_ref.document_id and f"doc:{ev.evidence_ref.document_id}" in g.nodes:
                g.edge(fk, f"doc:{ev.evidence_ref.document_id}", "DERIVED_FROM")
        for a in f.affected_entities or []:
            for cand in (a, f"param:project|{a}", f"param:pavement:mcw_flexible|{a}", f"entity:{a}", a.replace("boq:", "boq:", 1)):
                if cand in g.nodes:
                    g.edge(fk, cand, "AFFECTS")
                    break
            else:
                if a.startswith("assumption:"):
                    g.node(a, "assumption", a.replace("assumption:", "Assumption "))
                    g.edge(fk, a, "AFFECTS")
                    # assumption feeds the BOQ items of its sheet's earthwork
                    for it in items:
                        if re.search(r"excavation|embankment", it.description[:60], re.I) and it.quantity:
                            bk = f"boq:{it.sheet}:{it.row}"
                            if bk in g.nodes and it.sub_estimate and "main carriageway" in it.sub_estimate.lower():
                                g.edge(a, bk, "AFFECTS", template="assumption → quantity")
    return g


def to_networkx(nodes: list[dict], edges: list[dict]) -> nx.MultiDiGraph:
    G = nx.MultiDiGraph()
    for n in nodes:
        G.add_node(n["node_key"], **n)
    for e in edges:
        G.add_edge(e["source_key"], e["target_key"], key=e["edge_type"], **e)
    return G
