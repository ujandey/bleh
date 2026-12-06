"""Knowledge graph (NetworkX): documents, entities, facts, BOQ items and findings.

Contradictions are 'conflicts' edges between fact nodes (drawn red in the UI). Exported as plain JSON.
"""
from __future__ import annotations

import networkx as nx

from app.engine.models import Finding, Project


def build_graph(project: Project, findings: list[Finding], max_items: int = 60) -> dict:
    g = nx.MultiDiGraph()
    g.add_node("project", label=project.name[:60], type="project")
    for d in project.documents:
        g.add_node(f"doc:{d.name}", label=d.name, type="document", provenance=d.provenance)
        g.add_edge("project", f"doc:{d.name}", type="has_document")
    fact_ids = {}
    for i, f in enumerate(project.facts):
        nid = f"fact:{i}"
        fact_ids[(f.attribute, f.source.label())] = nid
        g.add_node(nid, label=f"{f.attribute} = {f.value:,.3f} {f.unit}", type="fact", attribute=f.attribute)
        g.add_edge(nid, f"doc:{f.source.document}", type="stated_in")
        g.add_edge("project", nid, type="has_fact")
    flagged = {f.line_key for f in findings if f.line_key}
    items = [ln for ln in project.boq if ln.line_id in flagged][:max_items]
    for ln in items:
        g.add_node(f"item:{ln.line_id}", label=f"{ln.item_code} {ln.description[:40]}", type="boq_item")
        g.add_edge(f"item:{ln.line_id}", f"doc:{ln.source.document}", type="listed_in")
    for f in findings:
        fid = f"finding:{f.finding_id}"
        g.add_node(fid, label=f.title[:70], type="finding", severity=f.severity, rule=f.rule_id)
        if f.line_key and g.has_node(f"item:{f.line_key}"):
            g.add_edge(fid, f"item:{f.line_key}", type="about")
        for ev in f.evidence:
            if g.has_node(f"doc:{ev.document}"):
                g.add_edge(fid, f"doc:{ev.document}", type="evidence", page=ev.page, row=ev.row)
        if f.rule_id == "XDOC-CONFLICT" and len(f.evidence) >= 2:
            attr = f.location
            a = fact_ids.get((attr, f.evidence[0].label()))
            b = fact_ids.get((attr, f.evidence[1].label()))
            if a and b:
                g.add_edge(a, b, type="conflicts", finding=f.finding_id)
                g.add_edge(fid, a, type="about")
    return {"nodes": [{"id": n, **a} for n, a in g.nodes(data=True)],
            "edges": [{"source": u, "target": v, **a} for u, v, a in g.edges(data=True)]}
