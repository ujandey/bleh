"""In-process background job runner (thread pool) with persisted job status.

Large documents are processed off the request thread; the UI polls job/document status. After the last
ingestion job of a project finishes, a validation run is queued automatically. For multi-node deployments
this module is the seam where a queue (e.g. Redis/RQ) would be substituted — the job table already
records state."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.logging import get_logger
from app.database.session import SessionLocal
from app.models import ProcessingJob

log = get_logger(__name__)
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rakshak-job")
_validate_lock = threading.Lock()
_pending_validation: set[int] = set()
SYNC_MODE = False  # tests set this to run jobs inline


def _finish(db, job: ProcessingJob, status: str, message: str | None = None):
    job.status, job.progress, job.message = status, 1.0, message
    job.finished_at = datetime.now(timezone.utc)
    db.commit()


def _ingest_task(job_id: int, auto_validate: bool):
    from app.services.ingestion.pipeline import process_document
    db = SessionLocal()
    try:
        job = db.get(ProcessingJob, job_id)
        job.status = "RUNNING"
        db.commit()

        def hook(p):
            job.progress = p
            db.commit()
        doc = process_document(db, job.document_id, progress_hook=hook)
        _finish(db, job, "COMPLETED" if doc.status == "PROCESSED" else "FAILED", doc.status_message)
        project_id = job.project_id
        remaining = db.execute(select(ProcessingJob).where(ProcessingJob.project_id == project_id,
                                                           ProcessingJob.job_type == "INGEST",
                                                           ProcessingJob.status.in_(["QUEUED", "RUNNING"]))).scalars().all()
        if auto_validate and not remaining:
            enqueue_validation(project_id)
    except Exception as exc:  # pragma: no cover
        log.exception("ingest job %s failed", job_id)
        db.rollback()
        try:
            _finish(db, db.get(ProcessingJob, job_id), "FAILED", str(exc))
        except Exception:
            pass
    finally:
        db.close()


def _validate_task(job_id: int, actor: str):
    from app.services.validation.engine import run_validation
    db = SessionLocal()
    try:
        job = db.get(ProcessingJob, job_id)
        job.status = "RUNNING"
        db.commit()

        def hook(p):
            job.progress = p
            db.commit()
        run = run_validation(db, job.project_id, actor=actor, progress_cb=hook)
        _finish(db, job, "COMPLETED" if run.status == "COMPLETED" else "FAILED",
                f"run {run.id}: {run.stats.get('findings')} findings; {run.status}")
    except Exception as exc:
        log.exception("validation job %s failed", job_id)
        db.rollback()
        _finish(db, db.get(ProcessingJob, job_id), "FAILED", str(exc))
    finally:
        with _validate_lock:
            _pending_validation.discard(job.project_id if 'job' in locals() and job else -1)
        db.close()


def _submit(fn, *args):
    if SYNC_MODE:
        fn(*args)
    else:
        _executor.submit(fn, *args)


def enqueue_ingest(project_id: int, document_id: int, auto_validate: bool = True) -> int:
    db = SessionLocal()
    try:
        job = ProcessingJob(project_id=project_id, document_id=document_id, job_type="INGEST", status="QUEUED")
        db.add(job)
        db.commit()
        jid = job.id
    finally:
        db.close()
    _submit(_ingest_task, jid, auto_validate)
    return jid


def enqueue_validation(project_id: int, actor: str = "system") -> int | None:
    with _validate_lock:
        if project_id in _pending_validation and not SYNC_MODE:
            return None
        _pending_validation.add(project_id)
    db = SessionLocal()
    try:
        job = ProcessingJob(project_id=project_id, job_type="VALIDATE", status="QUEUED")
        db.add(job)
        db.commit()
        jid = job.id
    finally:
        db.close()
    _submit(_validate_task, jid, actor)
    return jid
