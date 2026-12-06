"""Document ingestion: validate → fingerprint → extract → persist → claims → audit."""
from __future__ import annotations

import hashlib
import traceback
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import fitz
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models import (
    BOQItem, Document, DocumentRevision, EvidenceReference, ExtractedClaim, ExtractedTable, Page, Project,
    ReviewQueueItem,
)
from app.services.audit.hashchain import record_event
from app.services.extraction.content import DocumentContent
from app.services.extraction.office import extract_docx, extract_image, extract_kml, extract_pptx
from app.services.extraction.pdf import extract_pdf, serial_pdf_access
from app.services.extraction.semantic import (
    ClaimDraft, extract_schedule_sums, extract_table_claims, extract_text_claims,
)
from app.services.extraction.semantic_xlsx import extract_workbook
from app.services.extraction.xlsx import extract_csv, extract_xlsx, load_workbook_model
from app.services.ingestion.classifier import TYPES, classify, family_key, revision_label, revision_number
from app.services.ingestion.storage import store_path, store_stream

log = get_logger(__name__)

FORMAT_BY_EXT = {".pdf": "pdf", ".xlsx": "xlsx", ".xlsm": "xlsx", ".csv": "csv", ".docx": "docx", ".pptx": "pptx",
                 ".png": "image", ".jpg": "image", ".jpeg": "image", ".kmz": "kml", ".kml": "kml"}

MAGIC = {"pdf": [b"%PDF"], "xlsx": [b"PK"], "docx": [b"PK"], "pptx": [b"PK"], "kml": [b"PK", b"<?xml", b"<kml"],
         "image": [b"\x89PNG", b"\xff\xd8\xff"], "csv": None}


class IngestionError(ValueError):
    pass


def validate_upload(filename: str, head: bytes) -> str:
    ext = Path(filename).suffix.lower()
    settings = get_settings()
    if ext not in settings.allowed_extensions or ext not in FORMAT_BY_EXT:
        raise IngestionError(f"unsupported file type '{ext}'. Supported: {', '.join(settings.allowed_extensions)}")
    fmt = FORMAT_BY_EXT[ext]
    magics = MAGIC.get(fmt)
    if magics and not any(head.startswith(m) for m in magics):
        raise IngestionError(f"file content does not match its '{ext}' extension (corrupt or mislabelled file)")
    if not head:
        raise IngestionError("empty file")
    return fmt


def register_document(db: Session, project: Project, filename: str, stream=None, path: Path | None = None,
                      *, actor: str = "system", is_synthetic: bool = False) -> tuple[Document, bool]:
    """Store the original bytes and create the Document row. Returns (document, created)."""
    if path is not None:
        with open(path, "rb") as f:
            head = f.read(16)
    else:
        head = stream.read(16)
        stream.seek(0)
    fmt = validate_upload(filename, head)
    stored, digest, size = store_path(path) if path is not None else store_stream(stream, filename)
    existing = db.execute(select(Document).where(Document.project_id == project.id, Document.sha256 == digest)).scalar_one_or_none()
    if existing:
        record_event(db, "DOCUMENT_DUPLICATE_REJECTED", {"filename": filename, "sha256": digest,
                                                          "existing_document_id": existing.id},
                     actor=actor, project_id=project.id)
        return existing, False
    cls = classify(filename)
    doc = Document(project_id=project.id, filename=filename, title=Path(filename).stem, doc_type=cls.doc_type,
                   file_format=fmt, family_key=family_key(filename), revision_label=revision_label(filename),
                   sha256=digest, size_bytes=size, storage_path=str(stored), status="UPLOADED",
                   source_reliability=cls.reliability, is_synthetic=is_synthetic or project.is_synthetic)
    db.add(doc)
    db.flush()
    related = db.scalars(select(Document).where(Document.project_id == project.id, Document.family_key == doc.family_key,
                                                  Document.id != doc.id)).all()
    number = revision_number(doc.revision_label)
    numbered = [(revision_number(d.revision_label), d) for d in related]
    prior = max(((n, d) for n, d in numbered if n is not None and number is not None and n < number),
                key=lambda pair: pair[0], default=None)
    successor = min(((n, d) for n, d in numbered if n is not None and number is not None and n > number),
                    key=lambda pair: pair[0], default=None)
    db.add(DocumentRevision(document_id=doc.id, revision_label=doc.revision_label, sha256=digest,
                            supersedes_document_id=prior[1].id if prior else None,
                            note="Order inferred from explicit revision numbers" if prior else "No numbered predecessor identified"))
    if successor and not any(n == number for n, _ in numbered):
        successor_record = db.scalar(select(DocumentRevision).where(DocumentRevision.document_id == successor[1].id))
        if successor_record:
            successor_record.supersedes_document_id = doc.id
    record_event(db, "DOCUMENT_UPLOADED", {"document_id": doc.id, "filename": filename, "sha256": digest,
                                           "size_bytes": size, "doc_type": doc.doc_type}, actor=actor,
                 project_id=project.id, commit=False)
    db.commit()
    return doc, True


def _extract(doc: Document, progress_cb) -> DocumentContent:
    p = Path(doc.storage_path)
    if doc.file_format in ("xlsx", "pptx", "docx") or p.suffix.lower() == ".kmz":
        with zipfile.ZipFile(p) as archive:
            entries = archive.infolist()
            if len(entries) > 50_000 or sum(entry.file_size for entry in entries) > 2 * 1024 ** 3:
                raise IngestionError("Archive exceeds the local document processing limits")
    if doc.file_format == "pdf":
        return extract_pdf(p, doc.doc_type, progress_cb=progress_cb)
    if doc.file_format == "xlsx":
        return extract_xlsx(p, doc.sha256, progress_cb=progress_cb)
    if doc.file_format == "csv":
        return extract_csv(p)
    if doc.file_format == "pptx":
        return extract_pptx(p)
    if doc.file_format == "docx":
        return extract_docx(p)
    if doc.file_format == "image":
        return extract_image(p)
    if doc.file_format == "kml":
        return extract_kml(p)
    raise IngestionError(f"no extractor for {doc.file_format}")


@serial_pdf_access
def _locate_bboxes(doc: Document, drafts: list[ClaimDraft]) -> None:
    if doc.file_format != "pdf":
        return
    need = [d for d in drafts if d.bbox is None and d.page_no and d.search_text]
    if not need:
        return
    with fitz.open(doc.storage_path) as pdf:
        for d in need:
            try:
                page = pdf[d.page_no - 1]
                hits = page.search_for(d.search_text.strip()[:60])
                if not hits and d.raw_value:
                    hits = page.search_for(str(d.raw_value))
                if len(hits) == 1:
                    r = hits[0]
                    d.bbox = [round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)]
            except Exception:
                continue


def process_document(db: Session, document_id: int, *, progress_hook=None) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise IngestionError(f"document {document_id} not found")
    doc.status, doc.progress, doc.status_message = "PROCESSING", 0.02, "extracting"
    db.commit()

    def progress(frac: float) -> None:
        doc.progress = round(0.05 + 0.75 * frac, 3)
        db.commit()
        if progress_hook:
            progress_hook(doc.progress)

    try:
        # first page text can refine classification of unknown filenames
        content = _extract(doc, progress)
        if doc.doc_type == "OTHER" and content.pages:
            cls = classify(doc.filename, content.pages[0].text)
            doc.doc_type, doc.source_reliability = cls.doc_type, cls.reliability
        # idempotent re-processing
        for model in (ExtractedClaim, ExtractedTable, Page, BOQItem, ReviewQueueItem):
            db.execute(delete(model).where(model.document_id == doc.id))
        db.flush()
        for p in content.pages:
            db.add(Page(document_id=doc.id, page_no=p.page_no, label=p.label, width=p.width, height=p.height,
                        rotation=p.rotation, text=p.text, text_sha256=hashlib.sha256((p.text or "").encode()).hexdigest(),
                        is_scanned=p.is_scanned, ocr_confidence=p.ocr_confidence))
            for ln in p.low_confidence_lines:
                db.add(ReviewQueueItem(project_id=doc.project_id, document_id=doc.id, page_no=p.page_no,
                                       bbox=ln.get("bbox"), reason="OCR confidence below threshold",
                                       raw_text=ln["text"], confidence=ln["confidence"]))
            if p.is_scanned and not p.text.strip():
                db.add(ReviewQueueItem(project_id=doc.project_id, document_id=doc.id, page_no=p.page_no,
                                       reason="scanned page without OCR text — manual transcription required"))
        for t in content.tables:
            db.add(ExtractedTable(document_id=doc.id, page_no=t.page_no, table_index=t.index, heading=t.heading,
                                  bbox=list(t.bbox) if t.bbox else None, n_rows=len(t.rows),
                                  n_cols=max((len(r) for r in t.rows), default=0), rows=t.rows,
                                  cell_bboxes=t.cell_bboxes, method=t.method))
        doc.page_count = content.page_count
        db.flush()

        drafts: list[ClaimDraft] = []
        xlsx_summary = None
        boq_drafts = []
        table_stats = {}
        if doc.file_format in ("pdf", "pptx", "docx", "image"):
            drafts.extend(extract_text_claims(content, doc.doc_type))
            tc, table_stats = extract_table_claims(content, doc.doc_type)
            drafts.extend(tc)
            drafts.extend(extract_schedule_sums(content))
        elif doc.file_format == "xlsx":
            wb = load_workbook_model(Path(doc.storage_path), doc.sha256)
            xc, boq_drafts, xlsx_summary = extract_workbook(wb, doc.filename)
            drafts.extend(xc)
        _locate_bboxes(doc, drafts)
        for d in drafts:
            claim = ExtractedClaim(
                project_id=doc.project_id, document_id=doc.id, page_no=d.page_no, bbox=d.bbox,
                location_ref=d.location_ref, entity_key=d.entity_key, parameter=d.parameter, raw_text=d.raw_text,
                raw_value=d.raw_value, normalized_value=d.normalized_value, value_text=d.value_text, unit=d.unit,
                normalized_unit=d.normalized_unit,
                precision=0.0 if d.normalized_unit in ("nos", "pcu/day") else d.precision, extraction_method=d.method,
                confidence=round(d.confidence, 3), is_derived=d.is_derived, needs_review=d.needs_review,
                notes=_notes(d))
            db.add(claim)
            db.flush()
            db.add(EvidenceReference(project_id=doc.project_id, document_id=doc.id, claim_id=claim.id,
                                     page_no=d.page_no, bbox=d.bbox, location_ref=d.location_ref,
                                     excerpt=(d.raw_text or "")[:500], kind="SOURCE"))
            if d.needs_review:
                db.add(ReviewQueueItem(project_id=doc.project_id, document_id=doc.id, page_no=d.page_no, bbox=d.bbox,
                                       reason=f"uncertain extraction of {d.parameter}", raw_text=d.raw_text,
                                       confidence=d.confidence))
        for b in boq_drafts:
            db.add(BOQItem(project_id=doc.project_id, document_id=doc.id, sheet=b.sheet, row=b.row,
                           sub_estimate=b.sub_estimate, item_no=b.item_no, item_code=b.item_code,
                           description=b.description, unit=b.unit, quantity=b.quantity, rate=b.rate, amount=b.amount,
                           quantity_ref=b.quantity_ref, amount_formula=b.amount_formula, cell_refs=b.cell_refs))
        doc.extraction_summary = {
            "pages": content.page_count, "tables": len(content.tables), "claims": len(drafts),
            "boq_items": len(boq_drafts), "warnings": content.warnings[:100], "meta": _safe_meta(content.meta),
            "table_stats": table_stats, "xlsx": xlsx_summary,
            "scanned_pages": sum(1 for p in content.pages if p.is_scanned),
        }
        doc.status, doc.progress, doc.status_message = "PROCESSED", 1.0, None
        doc.processed_at = datetime.now(timezone.utc)
        record_event(db, "DOCUMENT_PROCESSED", {"document_id": doc.id, "pages": content.page_count,
                                                "tables": len(content.tables), "claims": len(drafts),
                                                "boq_items": len(boq_drafts)}, project_id=doc.project_id, commit=False)
        db.commit()
    except Exception as exc:
        db.rollback()
        doc = db.get(Document, document_id)
        doc.status, doc.status_message = "FAILED", str(exc)[:1000]
        record_event(db, "DOCUMENT_FAILED", {"document_id": doc.id, "error": str(exc)[:500]}, project_id=doc.project_id,
                     commit=False)
        db.commit()
        log.error("processing failed for document %s: %s\n%s", document_id, exc, traceback.format_exc())
    return doc


def _notes(d: ClaimDraft) -> str | None:
    parts = [d.notes] if d.notes else []
    if d.attrs:
        parts.append("attrs=" + ", ".join(f"{k}={v}" for k, v in d.attrs.items() if k not in ("chainages",)))
    return " | ".join(parts) or None


def _safe_meta(meta: dict) -> dict:
    return {str(k): (v if isinstance(v, (str, int, float, list)) else str(v)) for k, v in (meta or {}).items()}


def doc_type_label(doc_type: str) -> str:
    return TYPES.get(doc_type, TYPES["OTHER"]).label
