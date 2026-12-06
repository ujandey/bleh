"""Local single-operator review server and compiled browser client."""
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.deps import get_project
from app.api.routes_analysis import router as analysis
from app.api.routes_documents import router as documents
from app.api.routes_engine import router as engine_routes
from app.core.config import get_settings
from app.database.session import SessionLocal, get_db, init_db
from app.models import Document, ProcessingJob, Project, RuleVersion, TechnicalRule, User, ValidationRun
from app.services.compliance.engine import load_rules
from app.services.reporting.pdf_report import build_report

settings = get_settings()


def initialize():
    if not settings.demo_mode:
        raise RuntimeError("This prototype requires local demo mode. No production identity provider is configured.")
    init_db()
    with SessionLocal() as db:
        for username, label in [("admin", "Local administrator"), ("reviewer", "Local reviewer"), ("viewer", "Local viewer")]:
            if db.scalar(select(User).where(User.username == username)) is None:
                db.add(User(username=username, display_name=label, role=username))

        for key, entry in load_rules().items():
            rule = db.scalar(select(TechnicalRule).where(TechnicalRule.rule_key == key))
            if rule is None:
                values = {k: v for k, v in entry.items() if k in TechnicalRule.__table__.columns.keys()}
                rule = TechnicalRule(**values)
                db.add(rule)
                db.flush()
                for version in entry.get("versions", [entry]):
                    values = {k: v for k, v in version.items() if k in RuleVersion.__table__.columns.keys()}
                    db.add(RuleVersion(rule_id=rule.id, **values))

        db.execute(update(ProcessingJob).where(ProcessingJob.status.in_(["QUEUED", "RUNNING"]))
                   .values(status="FAILED", message="Interrupted by server restart. Retry from the workspace."))
        db.execute(update(Document).where(Document.status.in_(["UPLOADED", "PROCESSING"]))
                   .values(status="FAILED", status_message="Interrupted by server restart. Retry extraction."))
        db.execute(update(ValidationRun).where(ValidationRun.status == "RUNNING").values(status="FAILED"))
        db.commit()


@asynccontextmanager
async def lifespan(_app):
    initialize()
    yield


app = FastAPI(title="RAKSHAK", version="0.1.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])


@app.middleware("http")
async def local_browser_boundary(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and (urlsplit(origin).netloc != request.headers.get("host") or urlsplit(origin).scheme != request.url.scheme):
        return JSONResponse({"detail": {"code": "origin_denied", "message": "Open RAKSHAK on its local origin."}}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(documents)
app.include_router(analysis)
app.include_router(engine_routes)


@app.get("/api/projects/{project_id}/report.pdf")
def report(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    return Response(build_report(db, project.id), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="RAKSHAK-audit-{project.id}.pdf"'})


if (settings.frontend_dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=settings.frontend_dist / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    index = settings.frontend_dist / "index.html"
    if index.is_file():
        return FileResponse(index)
    return JSONResponse({"message": "Build the browser client with npm run build in frontend.", "api": "/docs"}, 503)
