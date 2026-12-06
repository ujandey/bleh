"""Validation orchestrator."""
from __future__ import annotations

import hashlib
import re
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models import (
    BOQItem, Calculation, Document, DocumentRevision, EvidenceReference, ExtractedClaim, ExtractedTable, Finding,
    FindingEvidence, GraphEdge, GraphNode, Page, Project, Quantity, ValidationResult, ValidationRun,
)
from app.services.audit.hashchain import record_event
from app.services.boq.audit import check_boq, check_cost_identities, check_workbook_integrity
from app.services.compliance.engine import check_compliance
from app.services.graph.builder import build_graph
from app.services.integrity.checks import check_approvals, check_rate_vintage
from app.services.ingestion.classifier import revision_number
from app.services.quantity.reconstruction import check_pavement_alternative, check_reconstruction
from app.services.revisions.compare import check_revisions
from app.services.risk.propagation import propagate, seeds_from_findings
from app.services.validation.cross_doc import check_cross_document
from app.services.validation.structures import check_structures
from app.services.validation.table_checks import check_tables
from app.services.validation.types import SEVERITY_ORDER, CheckOutput, FindingDraft

log = get_logger(__name__)


def fingerprint(project_id: int, check_key: str) -> str:
    return hashlib.sha256(f"{project_id}|{check_key}".encode()).hexdigest()


def _project_year(project: Project, docs: dict[int, Document]) -> int | None:
    if project.reference_date and re.match(r"\d{4}", project.reference_date):
        return int(project.reference_date[:4])
    years = [int(m) for d in docs.values() for m in re.findall(r"(20\d{2})", d.filename)]
    return max(years) if years else None


def _comparison_documents(docs):
    families = defaultdict(list)
    for document in docs.values():
        families[document.family_key].append(document)
    current = dict(docs)
    for family in families.values():
        numbers = [revision_number(d.revision_label) for d in family]
        if len(family) > 1 and None not in numbers and len(set(numbers)) == len(numbers):
            for document, number in zip(family, numbers):
                if number != max(numbers):
                    current.pop(document.id)
    return current


def run_validation(db: Session, project_id: int, actor: str = "system", progress_cb=None) -> ValidationRun:
    settings = get_settings()
    project = db.get(Project, project_id)
    run = ValidationRun(project_id=project_id, status="RUNNING", config={
        "meci_review_threshold": settings.meci_review_threshold, "structure_match_window_m": settings.structure_match_window_m,
        "qdi_review_threshold": settings.qdi_review_threshold, "risk_damping": settings.risk_damping})
    db.add(run)
    db.commit()
    t0 = time.time()
    docs = {d.id: d for d in db.execute(select(Document).where(Document.project_id == project_id,
                                                               Document.status == "PROCESSED")).scalars()}
    claims = list(db.execute(select(ExtractedClaim).where(ExtractedClaim.document_id.in_(docs))).scalars())
    tables = list(db.execute(select(ExtractedTable).where(ExtractedTable.document_id.in_(docs.keys()))).scalars()) if docs else []
    pages = list(db.execute(select(Page).where(Page.document_id.in_(docs.keys()))).scalars()) if docs else []
    items = list(db.execute(select(BOQItem).where(BOQItem.document_id.in_(docs))).scalars())
    comparison_docs = _comparison_documents(docs)
    comparison_claims = [c for c in claims if c.document_id in comparison_docs]
    tables_by_doc = defaultdict(list)
    for t in tables:
        tables_by_doc[t.document_id].append(t)
    texts = defaultdict(str)
    for p in pages:
        if docs[p.document_id].file_format != "xlsx":
            texts[p.document_id] += "\n" + (p.text or "")
    year = _project_year(project, docs)

    out = CheckOutput()
    module_errors = {}
    modules = [
        ("cross_document", lambda: check_cross_document(comparison_claims, comparison_docs, settings)),
        ("structures", lambda: check_structures(comparison_claims, comparison_docs, settings.structure_match_window_m,
                                                 settings.chainage_tolerance_m)),
        ("tables", lambda: check_tables(tables_by_doc, docs)),
        ("boq", lambda: check_boq(items, docs)),
        ("cost_identities", lambda: check_cost_identities(claims, docs)),
        ("workbook_integrity", lambda: check_workbook_integrity(docs)),
        ("reconstruction", lambda: check_reconstruction(docs, items, claims, texts, settings.qdi_review_threshold)),
        ("pavement_alternative", lambda: check_pavement_alternative(claims, items, docs)),
        ("revisions", lambda: check_revisions(docs, claims, items, texts)),
        ("approvals", lambda: check_approvals([p for p in pages if docs[p.document_id].file_format != "xlsx"], docs)),
        ("rate_vintage", lambda: check_rate_vintage([p for p in pages if docs[p.document_id].file_format != "xlsx"], docs, year)),
        ("compliance", lambda: check_compliance(comparison_claims, comparison_docs,
                                                 [t for t in tables if t.document_id in comparison_docs],
                                                 [p for p in pages if p.document_id in comparison_docs
                                                  and docs[p.document_id].file_format != "xlsx"], year)),
    ]
    timings = {}
    for i, (name, fn) in enumerate(modules):
        ts = time.time()
        try:
            out.extend(fn())
        except Exception as exc:  # a failing module must not hide the others' results
            module_errors[name] = f"{exc}"
            log.error("validation module %s failed: %s\n%s", name, exc, traceback.format_exc())
        timings[name] = round(time.time() - ts, 3)
        if progress_cb:
            progress_cb((i + 1) / (len(modules) + 2))
    db.flush()  # BOQ arithmetic statuses were set on ORM objects

    # ---------------- persist findings (upsert by fingerprint)
    existing = {f.fingerprint: f for f in db.execute(select(Finding).where(Finding.project_id == project_id)
                .with_for_update().options(selectinload(Finding.evidence)
                .selectinload(FindingEvidence.evidence_ref))).scalars()}
    max_code = max([int(f.code.split("-")[1]) for f in existing.values()] or [0])
    seen_fp = set()
    key_to_finding: dict[str, Finding] = {}
    drafts: list[FindingDraft] = sorted(out.findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.check_family, f.check_key))
    for fd in drafts:
        fp = fingerprint(project_id, fd.check_key)
        if fp in seen_fp:
            continue
        seen_fp.add(fp)
        f = existing.get(fp)
        if f is None:
            max_code += 1
            f = Finding(project_id=project_id, code=f"RKS-{max_code:04d}", fingerprint=fp, reviewer_status="NEW",
                        is_synthetic=project.is_synthetic)
            db.add(f)
        else:
            prior_sources = {(e.evidence_ref.document_id, e.evidence_ref.page_no, e.evidence_ref.location_ref,
                              e.evidence_ref.excerpt, e.role) for e in f.evidence}
            new_sources = {(e.document_id, e.page_no, e.location_ref, e.excerpt, e.role) for e in fd.evidence}
            if f.reviewer_status != "NEW" and (
                f.description != fd.description or prior_sources != new_sources
                or f.rule_ref != _jsonable(fd.rule_ref) or f.calculation != _jsonable(fd.calculation)
            ):
                previous = f.reviewer_status
                f.reviewer_status = "NEEDS_MORE_EVIDENCE"
                f.reviewer_comment = "Evidence or calculation changed in the latest validation. Re-review required."
                f.resolution = None
                record_event(db, "FINDING_EVIDENCE_CHANGED", {"finding_id": f.id, "run_id": run.id,
                                                             "from": previous, "to": f.reviewer_status},
                             project_id=project_id, commit=False)
            f.evidence.clear()
        f.run_id, f.check_key, f.title, f.finding_class, f.category = run.id, fd.check_key, fd.title[:395], fd.finding_class, fd.category
        if f.reviewer_status == "NEW" or not (f.resolution or "").startswith("severity set by reviewer"):
            f.severity = fd.severity
        f.description, f.why_flagged, f.suggested_action = fd.description, fd.why_flagged, fd.suggested_action
        f.conflicting_values, f.rule_ref, f.calculation = _jsonable(fd.conflicting_values), _jsonable(fd.rule_ref), _jsonable(fd.calculation)
        f.confidence, f.meci, f.financial_exposure_inr = fd.confidence, fd.meci, fd.financial_exposure_inr
        f.documents_examined, f.missing_evidence, f.affected_entities = fd.documents_examined, fd.missing_evidence, fd.affected_entities
        f.is_active = True
        db.flush()
        for ev in fd.evidence:
            er = EvidenceReference(project_id=project_id, document_id=ev.document_id, claim_id=ev.claim_id, page_no=ev.page_no,
                                   bbox=ev.bbox, location_ref=ev.location_ref, excerpt=ev.excerpt, kind=ev.kind)
            db.add(er)
            db.flush()
            f.evidence.append(FindingEvidence(evidence_id=er.id, role=ev.role, label=ev.label))
        key_to_finding[fd.check_key] = f
    for fp, f in existing.items():
        if fp not in seen_fp:
            f.is_active = False

    # ---------------- validation results
    for r in out.results:
        fid = key_to_finding[r.finding_key].id if r.finding_key and r.finding_key in key_to_finding else (
            key_to_finding[r.check_key].id if r.check_key in key_to_finding else None)
        db.add(ValidationResult(run_id=run.id, project_id=project_id, check_family=r.check_family, check_key=r.check_key[:295],
                                subject=(r.subject or "")[:395], status=r.status, details=_jsonable(r.details), finding_id=fid))

    # ---------------- claim validation statuses
    status_by_group = {}
    for r in out.results:
        if r.check_family == "CROSS_DOC":
            status_by_group[r.check_key] = {"CONSISTENT": "CORROBORATED", "INCONSISTENT": "CONFLICT",
                                            "NOT_ENOUGH_DATA": "SINGLE_SOURCE", "REVIEW_REQUIRED": "REVIEW_REQUIRED"}.get(r.status, "UNVALIDATED")
    for c in claims:
        c.validation_status = (status_by_group.get(f"xdoc:{c.entity_key}:{c.parameter}", "NOT_COMPARED")
                               if c.document_id in comparison_docs else "SUPERSEDED")

    # ---------------- calculations
    db.execute(delete(Quantity).where(Quantity.project_id == project_id))
    db.execute(delete(Calculation).where(Calculation.project_id == project_id))
    calcs = []
    for c in out.calculations:
        cal = Calculation(project_id=project_id, calc_key=c["calc_key"], calc_type=c["calc_type"], title=c["title"],
                          method=c.get("method"), inputs=_jsonable(c.get("inputs")), result=_jsonable(c.get("result")),
                          assumptions=c.get("assumptions"), missing_inputs=c.get("missing_inputs"),
                          qualifications=c.get("qualifications"), status=c.get("status", "COMPUTED"))
        db.add(cal)
        calcs.append(cal)
        db.flush()
        res = c.get("result") or {}
        if "reconstructed_m3" in res:
            db.add(Quantity(project_id=project_id, entity_key=c["calc_key"], quantity_type=c["calc_type"],
                            value=res["reconstructed_m3"], unit="m3", source="RECONSTRUCTED", calculation_id=cal.id))
    db.flush()

    # ---------------- graph + risk
    findings_all = list(db.execute(select(Finding).where(Finding.project_id == project_id)
                                   .options(selectinload(Finding.evidence).selectinload(FindingEvidence.evidence_ref))).scalars())
    revisions = list(db.execute(select(DocumentRevision).where(DocumentRevision.document_id.in_(docs.keys()))).scalars()) if docs else []
    xdoc = [{"status": r.status, "sources": r.details.get("sources", [])} for r in out.results
            if r.check_family == "CROSS_DOC" and r.status in ("CONSISTENT", "INCONSISTENT")]
    graph_stats = {}
    try:
        g = build_graph(docs, claims, items, calcs, findings_all, revisions, xdoc)

        def resolver(f):
            keys = [f"finding:{f.code}"]
            for a in f.affected_entities or []:
                keys += [a, f"param:project|{a}", f"param:pavement:mcw_flexible|{a}", f"entity:{a}"]
            for ev in f.evidence:
                if ev.evidence_ref and ev.evidence_ref.claim_id:
                    c = next((x for x in claims if x.id == ev.evidence_ref.claim_id), None)
                    if c:
                        keys.append(f"param:{c.entity_key}|{c.parameter}")
            return keys
        seeds = seeds_from_findings(findings_all, set(g.nodes), resolver)
        risk = propagate(g.nodes, g.edges, seeds, alpha=settings.risk_damping)
        for k, rv in risk.items():
            g.nodes[k]["attributes"]["risk"] = rv
        db.execute(delete(GraphEdge).where(GraphEdge.project_id == project_id))
        db.execute(delete(GraphNode).where(GraphNode.project_id == project_id))
        db.flush()
        db.bulk_insert_mappings(GraphNode, [{**n, "project_id": project_id, "attributes": _jsonable(n["attributes"])} for n in g.nodes.values()])
        db.bulk_insert_mappings(GraphEdge, [{**e, "project_id": project_id, "attributes": _jsonable(e["attributes"])} for e in g.edges])
        graph_stats = {"nodes": len(g.nodes), "edges": len(g.edges), "risk_nodes": len(risk),
                       "edge_types": dict(Counter(e["edge_type"] for e in g.edges))}
    except Exception as exc:
        module_errors["graph"] = str(exc)
        log.error("graph build failed: %s\n%s", exc, traceback.format_exc())

    active = [f for f in findings_all if f.is_active]
    stats = {
        "documents": len(docs), "claims": len(claims), "tables": len(tables), "boq_items": len(items),
        "checks_performed": len(out.results) + len(out.findings),
        "results_by_status": dict(Counter(r.status for r in out.results)),
        "results_by_family": dict(Counter(r.check_family for r in out.results)),
        "findings": len(active), "findings_by_severity": dict(Counter(f.severity for f in active)),
        "findings_by_class": dict(Counter(f.finding_class for f in active)),
        "calculations": len(calcs), "graph": graph_stats, "module_errors": module_errors, "module_timings_s": timings,
        "duration_s": round(time.time() - t0, 2),
    }
    run.stats, run.status, run.finished_at = stats, "COMPLETED" if not module_errors else "COMPLETED_WITH_ERRORS", datetime.now(timezone.utc)
    record_event(db, "VALIDATION_COMPLETED", {"run_id": run.id, "findings": len(active), "checks": stats["checks_performed"],
                                              "module_errors": list(module_errors)}, actor=actor, project_id=project_id, commit=False)
    db.commit()
    return run


def _jsonable(o):
    import math
    if o is None or isinstance(o, (str, bool, int)):
        return o
    if isinstance(o, float):
        return None if (math.isnan(o) or math.isinf(o)) else o
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [_jsonable(v) for v in o]
    return str(o)
