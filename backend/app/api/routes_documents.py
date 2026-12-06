"""Projects, documents, pages, evidence viewer."""
from __future__ import annotations

import io
import re
from pathlib import Path

import fitz
from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.api.deps import APIError, current_user, get_project, require_role
from app.core.config import get_settings
from app.database.session import get_db
from app.models import (
    BOQItem, Document, DocumentRevision, EvidenceReference, ExtractedClaim, ExtractedTable, Finding, FindingEvidence,
    Page, ProcessingJob, Project, ReviewQueueItem, User, ValidationRun,
)
from app.services.audit.hashchain import record_event
from app.services.extraction.pdf import serial_pdf_access
from app.services.extraction.xlsx import addr, load_workbook_model
from app.services.ingestion.classifier import TYPES
from app.services.ingestion.pipeline import IngestionError, register_document
from app.workers.jobs import enqueue_ingest, enqueue_validation

router = APIRouter(prefix="/api", tags=["projects & documents"])


class ProjectIn(BaseModel):
    name: str = Field(min_length=3, max_length=300)
    highway_number: str | None = Field(default=None, max_length=64)
    length_km: float | None = Field(default=None, ge=0, le=5000)
    location: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    reference_date: str | None = Field(default=None, pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$")
    is_synthetic: bool = False


def project_dict(p: Project, db: Session) -> dict:
    docs = db.execute(select(Document).where(Document.project_id == p.id)).scalars().all()
    last = db.execute(select(ValidationRun).where(ValidationRun.project_id == p.id).order_by(ValidationRun.id.desc()).limit(1)).scalar_one_or_none()
    nf = db.execute(select(func.count(Finding.id)).where(Finding.project_id == p.id, Finding.is_active == True)).scalar_one()  # noqa: E712
    return {"id": p.id, "name": p.name, "highway_number": p.highway_number, "length_km": p.length_km, "location": p.location,
            "description": p.description, "reference_date": p.reference_date, "is_synthetic": p.is_synthetic,
            "created_at": p.created_at.isoformat(), "documents": len(docs),
            "processed": sum(1 for d in docs if d.status == "PROCESSED"),
            "processing": sum(1 for d in docs if d.status in ("UPLOADED", "PROCESSING")),
            "failed": sum(1 for d in docs if d.status == "FAILED"), "findings": nf,
            "last_run": {"id": last.id, "status": last.status, "finished_at": last.finished_at.isoformat() if last.finished_at else None}
            if last else None}


def doc_dict(d: Document) -> dict:
    return {"id": d.id, "project_id": d.project_id, "filename": d.filename, "title": d.title, "doc_type": d.doc_type,
            "doc_type_label": TYPES.get(d.doc_type, TYPES["OTHER"]).label, "file_format": d.file_format,
            "revision_label": d.revision_label, "family_key": d.family_key, "sha256": d.sha256, "size_bytes": d.size_bytes,
            "page_count": d.page_count, "status": d.status, "progress": d.progress, "status_message": d.status_message,
            "source_reliability": d.source_reliability, "is_synthetic": d.is_synthetic,
            "uploaded_at": d.created_at.isoformat(), "processed_at": d.processed_at.isoformat() if d.processed_at else None,
            "summary": {k: v for k, v in (d.extraction_summary or {}).items() if k in ("pages", "tables", "claims", "boq_items", "warnings", "scanned_pages")}}


@router.get("/projects")
def list_projects(db: Session = Depends(get_db)):
    return [project_dict(p, db) for p in db.execute(select(Project).order_by(Project.id.desc())).scalars()]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, db: Session = Depends(get_db), user: User = Depends(require_role("admin", "reviewer"))):
    p = Project(**body.model_dump())
    db.add(p)
    db.commit()
    record_event(db, "PROJECT_CREATED", {"project_id": p.id, "name": p.name}, actor=user.username, project_id=p.id)
    return project_dict(p, db)


@router.get("/projects/{project_id}")
def get_project_detail(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    return project_dict(p, db)


@router.delete("/projects/{project_id}")
def delete_project(p: Project = Depends(get_project), db: Session = Depends(get_db), user: User = Depends(require_role("admin"))):
    """Data deletion control: removes the project, its extracted data and its stored files (if not shared)."""
    _require_idle(db, p.id)
    paths = {Path(d.storage_path): d.sha256 for d in p.documents}
    pid, name = p.id, p.name
    db.delete(p)
    db.commit()
    removed = 0
    for path, digest in paths.items():
        still_used = db.execute(select(func.count(Document.id)).where(Document.storage_path == str(path))).scalar_one()
        if not still_used and path.exists():
            path.unlink()
            _remove_cache(digest)
            removed += 1
    record_event(db, "PROJECT_DELETED", {"project_id": pid, "name": name, "files_removed": removed}, actor=user.username, project_id=pid)
    return {"deleted": pid, "files_removed": removed}


def _require_idle(db: Session, project_id: int):
    active = db.scalar(select(ProcessingJob.id).where(
        ProcessingJob.project_id == project_id,
        ProcessingJob.status.in_(["QUEUED", "RUNNING"]),
    ).limit(1))
    if active:
        raise APIError(409, "processing_active", "Wait for background processing before deleting audit data.")


def _remove_cache(digest: str):
    root = get_settings().cache_dir
    for path in root.rglob(f"{digest}*"):
        if path.is_file():
            path.unlink(missing_ok=True)


@router.post("/projects/{project_id}/documents", status_code=202)
async def upload_documents(files: list[UploadFile] = File(...), auto_validate: bool = True, p: Project = Depends(get_project),
                           db: Session = Depends(get_db), user: User = Depends(require_role("admin", "reviewer"))):
    results = []
    for uf in files:
        try:
            doc, created = register_document(db, p, uf.filename or "upload", stream=uf.file, actor=user.username)
        except (IngestionError, ValueError) as exc:
            results.append({"filename": uf.filename, "accepted": False, "error": str(exc)})
            continue
        if not created:
            results.append({"filename": uf.filename, "accepted": False, "duplicate_of": doc.id,
                            "error": "identical file (same SHA-256) already uploaded to this project"})
            continue
        job = enqueue_ingest(p.id, doc.id, auto_validate=auto_validate)
        results.append({"filename": uf.filename, "accepted": True, "document": doc_dict(doc), "job_id": job})
    return {"results": results}


@router.get("/projects/{project_id}/documents")
def list_documents(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    return [doc_dict(d) for d in db.execute(select(Document).where(Document.project_id == p.id).order_by(Document.id)).scalars()]


@router.get("/projects/{project_id}/jobs")
def list_jobs(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    jobs = db.execute(select(ProcessingJob).where(ProcessingJob.project_id == p.id).order_by(ProcessingJob.id.desc()).limit(50)).scalars()
    return [{"id": j.id, "type": j.job_type, "document_id": j.document_id, "status": j.status, "progress": j.progress,
             "message": j.message, "created_at": j.created_at.isoformat()} for j in jobs]


def _doc(db: Session, document_id: int) -> Document:
    d = db.get(Document, document_id)
    if d is None:
        raise APIError(404, "not_found", f"document {document_id} not found")
    return d


@router.get("/documents/{document_id}")
def get_document(document_id: int, db: Session = Depends(get_db)):
    d = _doc(db, document_id)
    out = doc_dict(d)
    out["revisions"] = [{"revision_label": r.revision_label, "sha256": r.sha256, "supersedes_document_id": r.supersedes_document_id,
                         "note": r.note, "created_at": r.created_at.isoformat()}
                        for r in db.execute(select(DocumentRevision).where(DocumentRevision.document_id == d.id)).scalars()]
    out["pages"] = [{"page_no": pg.page_no, "label": pg.label, "is_scanned": pg.is_scanned, "ocr_confidence": pg.ocr_confidence,
                     "text_sha256": pg.text_sha256} for pg in db.execute(select(Page).where(Page.document_id == d.id).order_by(Page.page_no)).scalars()]
    out["extraction_summary"] = d.extraction_summary
    return out


@router.get("/documents/{document_id}/file")
def download_original(document_id: int, db: Session = Depends(get_db)):
    d = _doc(db, document_id)
    return FileResponse(d.storage_path, filename=d.filename)


@router.post("/documents/{document_id}/reprocess", status_code=202)
def reprocess(document_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin", "reviewer"))):
    d = _doc(db, document_id)
    return {"job_id": enqueue_ingest(d.project_id, d.id)}


@router.delete("/documents/{document_id}")
def delete_document(document_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))):
    d = _doc(db, document_id)
    pid, digest, file_path = d.project_id, d.sha256, d.storage_path
    _require_idle(db, pid)
    affected = select(FindingEvidence.finding_id).join(
        EvidenceReference, FindingEvidence.evidence_id == EvidenceReference.id
    ).where(EvidenceReference.document_id == document_id)
    db.execute(update(Finding).where(Finding.id.in_(affected)).values(is_active=False))
    db.delete(d)
    record_event(db, "DOCUMENT_DELETED", {"document_id": document_id}, actor=user.username, project_id=pid, commit=False)
    db.commit()
    if not db.scalar(select(func.count(Document.id)).where(Document.storage_path == file_path)):
        Path(file_path).unlink(missing_ok=True)
        _remove_cache(digest)
    return {"deleted": document_id, "job_id": enqueue_validation(pid, actor=user.username)}


@router.get("/documents/{document_id}/pages/{page_no}")
def page_detail(document_id: int, page_no: int, db: Session = Depends(get_db)):
    d = _doc(db, document_id)
    pg = db.execute(select(Page).where(Page.document_id == d.id, Page.page_no == page_no)).scalar_one_or_none()
    if pg is None:
        raise APIError(404, "not_found", f"page {page_no} not found")
    claims = db.execute(select(ExtractedClaim).where(ExtractedClaim.document_id == d.id, ExtractedClaim.page_no == page_no)).scalars().all()
    tables = db.execute(select(ExtractedTable).where(ExtractedTable.document_id == d.id, ExtractedTable.page_no == page_no)).scalars().all()
    ev = db.execute(select(FindingEvidence, Finding).join(EvidenceReference, FindingEvidence.evidence_id == EvidenceReference.id)
                    .join(Finding, FindingEvidence.finding_id == Finding.id)
                    .where(EvidenceReference.document_id == d.id, EvidenceReference.page_no == page_no, Finding.is_active == True)).all()  # noqa: E712
    findings = {}
    for fe, f in ev:
        findings[f.id] = {"id": f.id, "code": f.code, "title": f.title, "severity": f.severity, "bbox": fe.evidence_ref.bbox,
                          "role": fe.role, "location_ref": fe.evidence_ref.location_ref}
    return {"document_id": d.id, "page_no": page_no, "label": pg.label, "width": pg.width, "height": pg.height,
            "rotation": pg.rotation, "is_scanned": pg.is_scanned, "ocr_confidence": pg.ocr_confidence,
            "text": (pg.text or "")[:60000], "renderable": d.file_format == "pdf",
            "claims": [{"id": c.id, "parameter": c.parameter, "entity_key": c.entity_key, "raw_value": c.raw_value,
                        "normalized_value": c.normalized_value, "unit": c.normalized_unit, "bbox": c.bbox, "confidence": c.confidence,
                        "location_ref": c.location_ref, "validation_status": c.validation_status} for c in claims],
            "tables": [{"id": t.id, "index": t.table_index, "heading": t.heading, "bbox": t.bbox, "rows": t.rows[:300]} for t in tables],
            "findings": list(findings.values())}


@router.get("/documents/{document_id}/pages/{page_no}/image")
@serial_pdf_access
def page_image(document_id: int, page_no: int, zoom: float = Query(1.5, ge=0.3, le=4.0),
               highlight: str | None = Query(None, description="x0,y0,x1,y1 in PDF points; ';' separated for several"),
               db: Session = Depends(get_db)):
    d = _doc(db, document_id)
    if d.file_format != "pdf":
        raise APIError(415, "not_renderable", "only PDF pages are rendered as images; use the page text/table view")
    if highlight and len(highlight) > 4096:
        raise APIError(422, "invalid_highlight", "Highlight coordinates exceed the allowed size.")
    zoom = round(zoom, 2)
    with fitz.open(d.storage_path) as pdf:
        if not 1 <= page_no <= pdf.page_count:
            raise APIError(404, "not_found", f"page {page_no} out of range")
        page = pdf[page_no - 1]
        max_pixels = 18_000_000
        zoom = min(zoom, (max_pixels / (page.rect.width * page.rect.height)) ** .5)
        cache = get_settings().cache_dir / "pages" / f"{d.sha256}_{page_no}_{zoom:.5f}.png"
        if not cache.exists():
            cache.parent.mkdir(parents=True, exist_ok=True)
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(str(cache))
        mat = page.rotation_matrix * fitz.Matrix(zoom, zoom)
        boxes = []
        for part in (highlight or "").split(";"):
            nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", part)]
            if len(nums) == 4:
                r = fitz.Rect(*nums) * mat
                boxes.append((r.x0, r.y0, r.x1, r.y1))
    if not boxes:
        return FileResponse(cache, media_type="image/png")
    from PIL import Image, ImageDraw
    im = Image.open(cache).convert("RGBA")
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(overlay)
    for x0, y0, x1, y1 in boxes:
        dr.rectangle([x0 - 3, y0 - 3, x1 + 3, y1 + 3], fill=(245, 158, 11, 70), outline=(220, 38, 38, 255), width=3)
    buf = io.BytesIO()
    Image.alpha_composite(im, overlay).convert("RGB").save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png")


@router.get("/documents/{document_id}/search")
@serial_pdf_access
def search_document(document_id: int, q: str = Query(min_length=2, max_length=200), db: Session = Depends(get_db)):
    d = _doc(db, document_id)
    hits = []
    for pg in db.execute(select(Page).where(Page.document_id == d.id).order_by(Page.page_no)).scalars():
        text = pg.text or ""
        for m in re.finditer(re.escape(q), text, re.I):
            hits.append({"page_no": pg.page_no, "label": pg.label, "snippet": text[max(0, m.start() - 60): m.end() + 60].replace("\n", " ")})
            if len(hits) >= 200:
                break
        if len(hits) >= 200:
            break
    boxes = {}
    if d.file_format == "pdf" and hits:
        with fitz.open(d.storage_path) as pdf:
            for pno in sorted({h["page_no"] for h in hits})[:40]:
                boxes[pno] = [[round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)] for r in pdf[pno - 1].search_for(q)][:20]
    for h in hits:
        h["bboxes"] = boxes.get(h["page_no"], [])
    return {"query": q, "hits": hits}


@router.get("/documents/{document_id}/sheet")
def sheet_window(document_id: int, name: str, cell: str | None = None, rows: int = Query(40, le=200), cols: int = Query(14, le=40),
                 db: Session = Depends(get_db)):
    """Spreadsheet evidence: a window of values and formulas around the referenced cell."""
    d = _doc(db, document_id)
    if d.file_format != "xlsx":
        raise APIError(415, "not_spreadsheet", "document is not a spreadsheet")
    wb = load_workbook_model(Path(d.storage_path), d.sha256)
    sm = wb.sheet(name)
    if sm is None:
        raise APIError(404, "not_found", f"sheet '{name}' not found")
    r0, c0 = 1, 1
    tr = tc = None
    if cell:
        m = re.match(r"\$?([A-Z]{1,3})\$?(\d+)", cell.upper())
        if m:
            col = 0
            for ch in m.group(1):
                col = col * 26 + ord(ch) - 64
            tr, tc = int(m.group(2)), col
            r0, c0 = max(1, tr - rows // 3), max(1, tc - cols // 2)
    grid = []
    for r in range(r0, min(r0 + rows, sm.max_row + 1)):
        grid.append({"row": r, "cells": [{"ref": addr(r, c), "value": sm.v(r, c) if not isinstance(sm.v(r, c), float) else round(sm.v(r, c), 6),
                                          "formula": sm.f(r, c)} for c in range(c0, min(c0 + cols, max(sm.max_col, c0) + 1))]})
    return {"document_id": d.id, "sheet": sm.name, "sheet_index": sm.index, "target": {"row": tr, "col": tc, "ref": cell},
            "columns": [addr(1, c)[:-1] for c in range(c0, min(c0 + cols, max(sm.max_col, c0) + 1))], "grid": grid,
            "sheets": wb.order}


@router.get("/projects/{project_id}/review-queue")
def review_queue(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    items = db.execute(select(ReviewQueueItem).where(ReviewQueueItem.project_id == p.id).order_by(ReviewQueueItem.id)).scalars()
    return [{"id": i.id, "document_id": i.document_id, "page_no": i.page_no, "bbox": i.bbox, "reason": i.reason,
             "raw_text": i.raw_text, "confidence": i.confidence, "status": i.status} for i in items]


class QueueDecision(BaseModel):
    status: str = Field(pattern="^(VERIFIED|CORRECTED|DISMISSED)$")
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/review-queue/{item_id}")
def resolve_queue_item(item_id: int, body: QueueDecision, db: Session = Depends(get_db),
                       user: User = Depends(require_role("admin", "reviewer"))):
    it = db.get(ReviewQueueItem, item_id)
    if it is None:
        raise APIError(404, "not_found", "queue item not found")
    it.status = body.status
    record_event(db, "EXTRACTION_REVIEWED", {"queue_item_id": item_id, "status": body.status, "comment": body.comment},
                 actor=user.username, project_id=it.project_id)
    return {"id": it.id, "status": it.status}


@router.get("/projects/{project_id}/boq-items")
def boq_items(p: Project = Depends(get_project), db: Session = Depends(get_db)):
    items = db.execute(select(BOQItem).where(BOQItem.project_id == p.id).order_by(BOQItem.sheet, BOQItem.row)).scalars()
    return [{"id": i.id, "document_id": i.document_id, "sheet": i.sheet, "row": i.row, "sub_estimate": i.sub_estimate,
             "item_no": i.item_no, "item_code": i.item_code, "description": i.description, "unit": i.unit, "quantity": i.quantity,
             "rate": i.rate, "amount": i.amount, "computed_amount": i.computed_amount, "arithmetic_status": i.arithmetic_status,
             "quantity_ref": i.quantity_ref, "amount_formula": i.amount_formula, "cell_refs": i.cell_refs} for i in items]


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"username": user.username, "display_name": user.display_name, "role": user.role}
