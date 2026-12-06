"""Analysis, findings, review workflow, graph, audit, settings."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

import networkx as nx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import APIError, current_user, get_project, require_role
from app.core.config import get_settings
from app.database.session import get_db
from app.models import (
    AuditEvent, Calculation, Document, ExtractedClaim, Finding, FindingEvidence, GraphEdge, GraphNode, Project,
    ReviewerDecision, ReviewQueueItem, TechnicalRule, User, ValidationResult, ValidationRun,
)
from app.services.audit.hashchain import record_event, verify_chain
from app.services.extraction.ocr import ocr_available
from app.services.extraction.vocab import param_meta
from app.services.graph.builder import entity_label
from app.services.ingestion.classifier import TYPES
from app.services.validation.common import fmt_value
from app.workers.jobs import enqueue_validation

router = APIRouter(prefix="/api", tags=["analysis"])

REVIEW_STATUSES = ["NEW", "UNDER_REVIEW", "CONFIRMED", "REJECTED", "NEEDS_MORE_EVIDENCE", "RESOLVED"]
CLASS_LABEL = {"VERIFIED_INCONSISTENCY": "Verified inconsistency", "POTENTIAL_NONCOMPLIANCE": "Potential non-compliance",
               "MISSING_EVIDENCE": "Missing / insufficient evidence", "ANOMALY_REQUIRES_INVESTIGATION": "Anomaly – requires investigation"}


def _last_run(db, pid):
    return db.execute(select(ValidationRun).where(ValidationRun.project_id == pid).order_by(ValidationRun.id.desc()).limit(1)).scalar_one_or_none()


@router.post("/projects/{project_id}/validate", status_code=202)
def validate(p: Project = Depends(get_project), user: User = Depends(require_role("admin", "reviewer"))):
    jid = enqueue_validation(p.id, actor=user.username)
    return {"job_id": jid, "queued": jid is not None}


@router.get("/projects/{project_id}/dashboard")
def dashboard(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    docs = db.execute(select(Document).where(Document.project_id == p.id)).scalars().all()
    run = _last_run(db, p.id)
    fs = db.execute(select(Finding).where(Finding.project_id == p.id, Finding.is_active == True)).scalars().all()  # noqa: E712
    claims = db.execute(select(func.count(ExtractedClaim.id)).where(ExtractedClaim.project_id == p.id)).scalar_one()
    queue = db.execute(select(func.count(ReviewQueueItem.id)).where(ReviewQueueItem.project_id == p.id, ReviewQueueItem.status == "PENDING")).scalar_one()
    sev = Counter(f.severity for f in fs)
    top = sorted([f for f in fs if f.reviewer_status not in ("REJECTED", "RESOLVED")],
                 key=lambda f: (["CRITICAL", "MAJOR", "MINOR", "ADVISORY"].index(f.severity), -(f.financial_exposure_inr or 0)))[:8]
    stats = run.stats if run and run.stats else {}
    return {
        "project": {"id": p.id, "name": p.name, "highway_number": p.highway_number, "length_km": p.length_km,
                    "location": p.location, "is_synthetic": p.is_synthetic, "reference_date": p.reference_date},
        "documents": {"total": len(docs), "processed": sum(d.status == "PROCESSED" for d in docs),
                      "processing": sum(d.status in ("UPLOADED", "PROCESSING") for d in docs),
                      "failed": sum(d.status == "FAILED" for d in docs),
                      "progress": round(sum(d.progress for d in docs) / len(docs), 3) if docs else 0,
                      "pages": sum(d.page_count for d in docs),
                      "by_type": dict(Counter(TYPES.get(d.doc_type, TYPES["OTHER"]).label for d in docs))},
        "claims": claims, "checks_performed": stats.get("checks_performed", 0),
        "results_by_status": stats.get("results_by_status", {}),
        "findings": {"total": len(fs), "by_severity": {k: sev.get(k, 0) for k in ("CRITICAL", "MAJOR", "MINOR", "ADVISORY")},
                     "by_class": dict(Counter(f.finding_class for f in fs)),
                     "verified_inconsistencies": sum(f.finding_class == "VERIFIED_INCONSISTENCY" for f in fs),
                     "missing_information": sum(f.finding_class == "MISSING_EVIDENCE" for f in fs),
                     "pending_review": sum(f.reviewer_status in ("NEW", "UNDER_REVIEW", "NEEDS_MORE_EVIDENCE") for f in fs),
                     "confirmed": sum(f.reviewer_status == "CONFIRMED" for f in fs),
                     "by_review_status": dict(Counter(f.reviewer_status for f in fs))},
        "extraction_review_queue": queue,
        "top_findings": [finding_brief(f) for f in top],
        "last_run": {"id": run.id, "status": run.status, "started_at": run.started_at.isoformat(),
                     "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                     "duration_s": stats.get("duration_s"), "graph": stats.get("graph"), "module_errors": stats.get("module_errors")} if run else None,
        "status_definitions": {
            "VERIFIED_INCONSISTENCY": "Two submitted sources (or a source and its own arithmetic) disagree beyond the stated tolerance. Deterministic.",
            "POTENTIAL_NONCOMPLIANCE": "A design value does not meet an applicable requirement read from the contract schedule / design file.",
            "MISSING_EVIDENCE": "Required support (approval, calculation, basis) was not found in the submitted material. It may exist elsewhere.",
            "ANOMALY_REQUIRES_INVESTIGATION": "A pattern that needs engineering judgement (e.g. unexplained revision change). Not an error by itself.",
            "CONFIRMED": "Only a reviewer can confirm a finding. Machine output is never a confirmed conclusion."},
    }


def finding_brief(f: Finding) -> dict:
    return {"id": f.id, "code": f.code, "title": f.title, "severity": f.severity, "finding_class": f.finding_class,
            "class_label": CLASS_LABEL.get(f.finding_class, f.finding_class), "category": f.category,
            "reviewer_status": f.reviewer_status, "financial_exposure_inr": f.financial_exposure_inr, "meci": f.meci,
            "confidence": f.confidence, "documents_examined": f.documents_examined, "is_synthetic": f.is_synthetic,
            "check_family": f.check_key.split(":")[0] if f.check_key else None}


@router.get("/projects/{project_id}/findings")
def list_findings(p: Project = Depends(get_project), db: Session = Depends(get_db), severity: str | None = None,
                  finding_class: str | None = None, status: str | None = None, q: str | None = None, include_inactive: bool = False):
    stmt = select(Finding).where(Finding.project_id == p.id)
    if not include_inactive:
        stmt = stmt.where(Finding.is_active == True)  # noqa: E712
    if severity:
        stmt = stmt.where(Finding.severity == severity)
    if finding_class:
        stmt = stmt.where(Finding.finding_class == finding_class)
    if status:
        stmt = stmt.where(Finding.reviewer_status == status)
    fs = db.execute(stmt).scalars().all()
    if q:
        fs = [f for f in fs if q.lower() in (f.title + " " + f.description + " " + f.code).lower()]
    order = {"CRITICAL": 0, "MAJOR": 1, "MINOR": 2, "ADVISORY": 3}
    fs.sort(key=lambda f: (order.get(f.severity, 9), f.code))
    return [finding_brief(f) for f in fs]


def finding_full(f: Finding, db: Session) -> dict:
    d = finding_brief(f)
    evs = []
    for fe in f.evidence:
        er = fe.evidence_ref
        doc = db.get(Document, er.document_id) if er.document_id else None
        sheet = cell = None
        m = re.match(r"'([^']+)'!([A-Z]+\d+)", er.location_ref or "")
        if m:
            sheet, cell = m.group(1), m.group(2)
        evs.append({"role": fe.role, "label": fe.label, "document_id": er.document_id, "document": doc.title if doc else None,
                    "file_format": doc.file_format if doc else None, "page_no": er.page_no, "bbox": er.bbox,
                    "location_ref": er.location_ref, "excerpt": er.excerpt, "claim_id": er.claim_id, "kind": er.kind,
                    "sheet": sheet, "cell": cell})
    decisions = db.execute(select(ReviewerDecision).where(ReviewerDecision.finding_id == f.id).order_by(ReviewerDecision.id)).scalars()
    d.update({"description": f.description, "why_flagged": f.why_flagged, "suggested_action": f.suggested_action,
              "conflicting_values": f.conflicting_values, "rule_ref": f.rule_ref, "calculation": f.calculation,
              "missing_evidence": f.missing_evidence, "affected_entities": f.affected_entities, "reviewer_comment": f.reviewer_comment,
              "resolution": f.resolution, "check_key": f.check_key, "evidence": evs, "project_id": f.project_id,
              "created_at": f.created_at.isoformat(), "updated_at": f.updated_at.isoformat() if f.updated_at else None,
              "decisions": [{"reviewer": x.reviewer_name, "from": x.previous_status, "to": x.new_status, "comment": x.comment,
                             "modified_fields": x.modified_fields, "at": x.created_at.isoformat()} for x in decisions]})
    return d


@router.get("/findings/{finding_id}")
def get_finding(finding_id: int, db: Session = Depends(get_db)):
    f = db.execute(select(Finding).where(Finding.id == finding_id).options(
        selectinload(Finding.evidence).selectinload(FindingEvidence.evidence_ref))).scalar_one_or_none()
    if f is None:
        raise APIError(404, "not_found", "finding not found")
    return finding_full(f, db)


class ReviewIn(BaseModel):
    status: str = Field(pattern="^(NEW|UNDER_REVIEW|CONFIRMED|REJECTED|NEEDS_MORE_EVIDENCE|RESOLVED)$")
    comment: str | None = Field(default=None, max_length=4000)
    severity: str | None = Field(default=None, pattern="^(CRITICAL|MAJOR|MINOR|ADVISORY)$")
    resolution: str | None = Field(default=None, max_length=4000)


@router.post("/findings/{finding_id}/review")
def review_finding(finding_id: int, body: ReviewIn, db: Session = Depends(get_db), user: User = Depends(require_role("admin", "reviewer"))):
    f = db.execute(select(Finding).where(Finding.id == finding_id).with_for_update()).scalar_one_or_none()
    if f is None:
        raise APIError(404, "not_found", "finding not found")
    if body.status in ("REJECTED", "RESOLVED") and not (body.comment or body.resolution):
        raise APIError(422, "comment_required", "a comment or resolution is required to reject or resolve a finding")
    modified = {}
    if body.severity and body.severity != f.severity:
        modified["severity"] = {"from": f.severity, "to": body.severity}
        f.severity = body.severity
        f.resolution = f"severity set by reviewer {user.username}" + (f"; {body.resolution}" if body.resolution else "")
    if body.resolution:
        modified["resolution"] = body.resolution
        f.resolution = body.resolution if "severity" not in modified else f.resolution
    prev = f.reviewer_status
    f.reviewer_status = body.status
    f.reviewer_comment = body.comment
    db.add(ReviewerDecision(finding_id=f.id, user_id=user.id, reviewer_name=user.display_name, previous_status=prev,
                            new_status=body.status, comment=body.comment, modified_fields=modified or None))
    record_event(db, "FINDING_REVIEWED", {"finding_id": f.id, "code": f.code, "from": prev, "to": body.status,
                                          "comment": body.comment, "modified": modified}, actor=user.username,
                 project_id=f.project_id, commit=False)
    db.commit()
    return get_finding(finding_id, db)


@router.get("/projects/{project_id}/claims")
def list_claims(p: Project = Depends(get_project), db: Session = Depends(get_db), domain: str | None = None, q: str | None = None,
                document_id: int | None = None, status: str | None = None, limit: int = Query(3000, le=10000)):
    stmt = select(ExtractedClaim).where(ExtractedClaim.project_id == p.id)
    if document_id:
        stmt = stmt.where(ExtractedClaim.document_id == document_id)
    if status:
        stmt = stmt.where(ExtractedClaim.validation_status == status)
    docs = {d.id: d for d in db.execute(select(Document).where(Document.project_id == p.id)).scalars()}
    out = []
    for c in db.execute(stmt.limit(limit)).scalars():
        meta = param_meta(c.parameter)
        dom = meta.get("domain") if not c.parameter.startswith("structure") else "structures"
        if domain and dom != domain:
            continue
        row = {"id": c.id, "document_id": c.document_id, "document": docs[c.document_id].title if c.document_id in docs else None,
               "doc_type": docs[c.document_id].doc_type if c.document_id in docs else None, "page_no": c.page_no, "bbox": c.bbox,
               "location_ref": c.location_ref, "entity_key": c.entity_key, "entity": entity_label(c.entity_key),
               "parameter": c.parameter, "parameter_name": meta["name"], "domain": dom, "raw_text": (c.raw_text or "")[:300],
               "raw_value": c.raw_value, "normalized_value": c.normalized_value, "unit": c.unit, "normalized_unit": c.normalized_unit,
               "display": fmt_value(c.parameter, c.normalized_value, c.normalized_unit, c.value_text), "precision": c.precision,
               "method": c.extraction_method, "confidence": c.confidence, "validation_status": c.validation_status,
               "is_derived": c.is_derived, "needs_review": c.needs_review, "notes": c.notes}
        if q and q.lower() not in (row["parameter_name"] + " " + row["entity"] + " " + (row["raw_text"] or "")).lower():
            continue
        out.append(row)
    return out


@router.get("/projects/{project_id}/crossdoc")
def crossdoc_matrix(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    run = _last_run(db, p.id)
    if not run:
        return {"columns": [], "rows": []}
    res = db.execute(select(ValidationResult).where(ValidationResult.run_id == run.id, ValidationResult.check_family == "CROSS_DOC",
                                                    ValidationResult.status.in_(["CONSISTENT", "INCONSISTENT", "REVIEW_REQUIRED"]))).scalars().all()
    findings = {f.id: f for f in db.execute(select(Finding).where(Finding.project_id == p.id)).scalars()}
    cols = set()
    rows = []
    for r in res:
        cells = defaultdict(list)
        for s in r.details.get("sources", []):
            col = TYPES.get(s.get("doc_type") or "OTHER", TYPES["OTHER"]).label
            cols.add(col)
            cells[col].append({**s, "page_no": s.get("page"), "location_ref": s.get("location")})
        key = r.check_key.split(":", 1)[1]
        entity, param = key.rsplit(":", 1)
        f = findings.get(r.finding_id)
        rows.append({"check_key": r.check_key, "parameter": param, "parameter_name": param_meta(param)["name"],
                     "entity": entity_label(entity), "status": r.status, "meci": r.details.get("meci"),
                     "cells": cells, "note": r.details.get("note"), "finding": finding_brief(f) if f else None})
    rows.sort(key=lambda x: (x["status"] != "INCONSISTENT", x["parameter_name"]))
    order = ["DPR main report", "Technical schedule (contract schedule)", "Typical cross-section schedule", "Cost estimate / BOQ workbook",
             "Pavement design report", "Traffic survey report", "Presentation (summary)"]
    return {"columns": sorted(cols, key=lambda c: order.index(c) if c in order else 99), "rows": rows, "run_id": run.id}


@router.get("/projects/{project_id}/results")
def list_results(p: Project = Depends(get_project), db: Session = Depends(get_db), family: str | None = None, status: str | None = None,
                 limit: int = Query(2000, le=10000)):
    run = _last_run(db, p.id)
    if not run:
        return []
    stmt = select(ValidationResult).where(ValidationResult.run_id == run.id)
    if family:
        stmt = stmt.where(ValidationResult.check_family == family)
    if status:
        stmt = stmt.where(ValidationResult.status == status)
    return [{"id": r.id, "family": r.check_family, "check_key": r.check_key, "subject": r.subject, "status": r.status,
             "details": r.details, "finding_id": r.finding_id} for r in db.execute(stmt.limit(limit)).scalars()]


@router.get("/projects/{project_id}/compliance")
def compliance(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    run = _last_run(db, p.id)
    rules = [{"rule_key": r.rule_key, "title": r.title, "standard_id": r.standard_id, "clause_id": r.clause_id, "domain": r.domain,
              "project_stage": r.project_stage, "geographic_applicability": r.geographic_applicability, "source_document": r.source_document,
              "validation_logic": r.validation_logic, "review_status": r.review_status,
              "versions": [{"edition": v.edition, "effective_from": v.effective_from, "superseded_on": v.superseded_on} for v in r.versions]}
             for r in db.execute(select(TechnicalRule).options(selectinload(TechnicalRule.versions))).scalars()]
    results = []
    if run:
        for r in db.execute(select(ValidationResult).where(ValidationResult.run_id == run.id, ValidationResult.check_family == "COMPLIANCE")).scalars():
            d = r.details or {}
            results.append({"id": r.id, "rule_key": (d.get("rule") or {}).get("rule_key"), "subject": r.subject, "status": r.status,
                            "expected": d.get("expected"), "actual": d.get("actual"), "note": d.get("note"),
                            "document_id": d.get("document_id"), "page": d.get("page"), "finding_id": r.finding_id})
    return {"rules": rules, "results": results, "status_counts": dict(Counter(r["status"] for r in results))}


@router.get("/projects/{project_id}/calculations")
def calculations(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    return [{"id": c.id, "calc_key": c.calc_key, "calc_type": c.calc_type, "title": c.title, "method": c.method, "inputs": c.inputs,
             "result": c.result, "assumptions": c.assumptions, "missing_inputs": c.missing_inputs, "qualifications": c.qualifications,
             "status": c.status} for c in db.execute(select(Calculation).where(Calculation.project_id == p.id)).scalars()]


@router.get("/projects/{project_id}/integrity")
def integrity(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    fams = ("INTEGRITY", "REVISION")
    fs = [f for f in db.execute(select(Finding).where(Finding.project_id == p.id, Finding.is_active == True)  # noqa: E712
                                .options(selectinload(Finding.evidence).selectinload(FindingEvidence.evidence_ref))).scalars()
          if f.check_key.split(":")[0] in ("approval", "sor", "assume", "dup", "overlap", "refErr", "subestgap", "rev", "tcsrev",
                                           "claimrev", "boqrev", "boqneg", "boqzero")]
    run = _last_run(db, p.id)
    results = []
    if run:
        results = [{"family": r.check_family, "subject": r.subject, "status": r.status, "details": r.details}
                   for r in db.execute(select(ValidationResult).where(ValidationResult.run_id == run.id,
                                                                      ValidationResult.check_family.in_(fams))).scalars()]
    return {"findings": [finding_full(f, db) for f in fs], "results": results}


# ------------------------------------------------------------------------------------- graph
def _graph(db, pid):
    nodes = {n.node_key: n for n in db.execute(select(GraphNode).where(GraphNode.project_id == pid)).scalars()}
    edges = db.execute(select(GraphEdge).where(GraphEdge.project_id == pid)).scalars().all()
    G = nx.MultiDiGraph()
    for k, n in nodes.items():
        G.add_node(k)
    for e in edges:
        G.add_edge(e.source_key, e.target_key, key=e.edge_type)
    return nodes, edges, G


def _node_json(n: GraphNode) -> dict:
    return {"id": n.node_key, "type": n.node_type, "label": n.label, "attributes": n.attributes or {}}


@router.get("/projects/{project_id}/graph/search")
def graph_search(p: Project = Depends(get_project), db: Session = Depends(get_db), q: str = Query(min_length=1), limit: int = 30):
    stmt = select(GraphNode).where(GraphNode.project_id == p.id, GraphNode.node_type.in_(
        ["entity", "parameter", "finding", "boq_item", "calculation", "document", "assumption", "rule"]))
    toks = q.lower().split()
    hits = [n for n in db.execute(stmt).scalars() if all(t in (n.label + " " + n.node_key).lower() for t in toks)]
    hits.sort(key=lambda n: (["finding", "entity", "parameter", "boq_item", "calculation", "assumption", "rule", "document"].index(n.node_type), n.label))
    return [_node_json(n) for n in hits[:limit]]


@router.get("/projects/{project_id}/graph")
def graph_view(p: Project = Depends(get_project), db: Session = Depends(get_db), focus: str | None = None, depth: int = Query(1, ge=1, le=3),
               edge_types: str | None = None, max_nodes: int = Query(120, le=600), include_claims: bool = True):
    nodes, edges, G = _graph(db, p.id)
    if not nodes:
        return {"nodes": [], "edges": [], "stats": {}}
    allowed = set(edge_types.split(",")) if edge_types else None
    if focus is None:
        # default overview: findings + their directly affected parameters/entities (progressive expansion from here)
        findings = [k for k, n in nodes.items() if n.node_type == "finding"]
        seeds = sorted(findings, key=lambda k: (nodes[k].attributes.get("severity") not in ("CRITICAL", "MAJOR"), k))[:min(6, max_nodes)]
        if not seeds:
            seeds = sorted(k for k, n in nodes.items() if n.node_type in ("document", "entity"))[:min(6, max_nodes)]
        depth = 1
    else:
        if focus not in nodes:
            raise APIError(404, "not_found", f"node {focus} not found")
        seeds = [focus]
    keep = set(seeds)
    frontier = set(seeds)
    for _ in range(depth):
        nxt = set()
        for v in frontier:
            for _, w, k in G.out_edges(v, keys=True):
                if (allowed is None or k in allowed) and (include_claims or nodes[w].node_type != "claim"):
                    nxt.add(w)
            for u, _, k in G.in_edges(v, keys=True):
                if (allowed is None or k in allowed) and (include_claims or nodes[u].node_type != "claim"):
                    nxt.add(u)
        nxt -= keep
        # do not explode through hub nodes (documents/project entity) on overview
        nxt = {x for x in nxt if not (nodes[x].node_type == "document" and focus is None)}
        admitted = set(sorted(sorted(nxt), key=lambda x: ["finding", "parameter", "entity", "claim", "boq_item", "calculation", "assumption",
                                                "rule", "document"].index(nodes[x].node_type) if nodes[x].node_type in
                                                ("finding", "parameter", "entity", "claim", "boq_item", "calculation", "assumption", "rule", "document") else 9)
                    [: max(0, max_nodes - len(keep))])
        keep |= admitted
        frontier = admitted
    es = [{"source": e.source_key, "target": e.target_key, "type": e.edge_type} for e in edges
          if e.source_key in keep and e.target_key in keep and (allowed is None or e.edge_type in allowed)]
    hidden = {k: G.degree(k) - sum(1 for e in es if k in (e["source"], e["target"])) for k in keep}
    return {"nodes": [{**_node_json(nodes[k]), "hidden_neighbours": max(0, hidden[k])} for k in keep], "edges": es,
            "stats": {"total_nodes": len(nodes), "total_edges": len(edges), "shown": len(keep),
                      "node_types": dict(Counter(n.node_type for n in nodes.values()))}}


@router.get("/projects/{project_id}/graph/trace")
def graph_trace(node: str, p: Project = Depends(get_project), db: Session = Depends(get_db), direction: str = Query("downstream", pattern="^(downstream|upstream)$")):
    """Follow AFFECTS / CONTRIBUTES_TO_COST / DERIVED_FROM edges to show downstream effects or upstream causes."""
    nodes, edges, G = _graph(db, p.id)
    if node not in nodes:
        raise APIError(404, "not_found", "node not found")
    flow = {"AFFECTS", "CONTRIBUTES_TO_COST"}
    H = nx.DiGraph()
    for e in edges:
        if e.edge_type in flow:
            H.add_edge(e.source_key, e.target_key, type=e.edge_type)
    if node not in H:
        return {"root": _node_json(nodes[node]), "paths": [], "nodes": []}
    reach = nx.descendants(H, node) if direction == "downstream" else nx.ancestors(H, node)
    sub = H.subgraph(reach | {node})
    return {"root": _node_json(nodes[node]), "nodes": [_node_json(nodes[k]) for k in sub.nodes if k in nodes],
            "edges": [{"source": u, "target": v, "type": d["type"]} for u, v, d in sub.edges(data=True)]}


# ------------------------------------------------------------------------------------- audit / settings
@router.get("/audit")
def audit_log(project_id: int | None = None, limit: int = Query(200, le=2000), db: Session = Depends(get_db)):
    stmt = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit)
    if project_id:
        stmt = select(AuditEvent).where(AuditEvent.project_id == project_id).order_by(AuditEvent.seq.desc()).limit(limit)
    return [{"seq": e.seq, "type": e.event_type, "actor": e.actor, "project_id": e.project_id, "payload": e.payload,
             "at": e.created_at.isoformat(), "hash": e.hash, "prev_hash": e.prev_hash} for e in db.execute(stmt).scalars()]


@router.get("/audit/verify")
def audit_verify(db: Session = Depends(get_db)):
    r = verify_chain(db)
    r["note"] = ("Hash chaining provides tamper evidence for records inside RAKSHAK's database. It does not prove "
                 "that an uploaded source document is authentic.")
    return r


@router.get("/users")
def users(db: Session = Depends(get_db)):
    return [{"username": u.username, "display_name": u.display_name, "role": u.role} for u in db.execute(select(User)).scalars()]


@router.get("/settings")
def settings_view(db: Session = Depends(get_db)):
    s = get_settings()
    from app.services.ingestion.classifier import TYPES as T
    db_ok = True
    try:
        db.execute(select(func.count(Project.id))).scalar_one()
    except Exception:
        db_ok = False
    return {
        "model": {"llm_provider": "none", "external_calls_allowed": False,
                  "policy": "This build uses deterministic extraction and checks. External model integration is pending."},
        "ocr": {"engine": s.ocr_engine, "available": ocr_available(), "min_confidence": s.ocr_min_confidence},
        "thresholds": {"meci_review_threshold": s.meci_review_threshold, "structure_match_window_m": s.structure_match_window_m,
                       "qdi_review_threshold": s.qdi_review_threshold, "risk_damping": s.risk_damping,
                       "length_tolerance_m": s.length_tolerance_m, "cost_tolerance_inr": s.cost_tolerance_inr},
        "source_hierarchy": [{"doc_type": k, "label": v.label, "reliability_prior": v.reliability} for k, v in
                             sorted(T.items(), key=lambda kv: -kv[1].reliability)],
        "roles": {"admin": "manage projects, delete data, review findings", "reviewer": "upload, run validation, review findings",
                  "viewer": "read-only"},
        "database": {"url_scheme": s.database_url.split(":")[0], "healthy": db_ok},
        "audit": verify_chain(db),
        "demo_mode": s.demo_mode,
    }


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(func.count(Project.id))).scalar_one()
    return {"status": "ok"}
