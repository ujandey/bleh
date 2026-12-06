"""Audit-engine API: one-click sample audits, uploads, review decisions, tamper test, exports, benchmark."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.engine import store
from app.engine.checks.custom_rules import RuleParseError, parse_rule
from app.engine.ingest.pack import PackError
from app.engine.ingest.real import load_real_pack
from app.engine.pipeline import llm_requested, run_audit, run_project
from app.engine.provenance.ledger import Ledger
from app.engine.reports.export import to_csv, to_json, to_pdf
from app.engine.tamper import tamper_test, version_diff

router = APIRouter(prefix="/api/engine", tags=["audit engine"])
ROOT = store.ROOT
SAMPLES = ROOT / "samples"
UPLOADS = store.VAR / "engine_uploads"
LEDGER = Ledger(store.VAR / "engine_ledger.jsonl")
MAX_UPLOAD_MB = 50
ALLOWED = {".pdf", ".xlsx", ".xlsm", ".csv"}
_RUNS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
SAMPLE_INFO = {
    "moderate": "Synthetic DPR pack with 14 injected anomalies (recommended demo)",
    "heavy": "Synthetic DPR pack with 34 injected anomalies across every check",
    "clean": "Synthetic DPR pack with no injected anomalies (shows the false-positive rate)",
}


def _real_dir() -> Path | None:
    p = os.environ.get("RAKSHAK_REAL_PACK_DIR")
    return Path(p) if p and Path(p).is_dir() else None


def _packs() -> dict[str, tuple[Path, str]]:
    out = {k: (SAMPLES / k, "SYNTHETIC") for k in ("moderate", "heavy", "clean") if (SAMPLES / k).is_dir()}
    if (r := _real_dir()) is not None:
        out["nh753b"] = (r, "REAL")
    return out


def _actor(user: str | None) -> str:
    u = (user or "reviewer").strip().lower()
    return u if u in ("reviewer", "admin", "viewer") else "reviewer"


def _public(run_id: str, pack_key: str, res: dict) -> dict:
    out = {k: v for k, v in res.items() if not k.startswith("_")}
    out["run_id"] = run_id
    out["pack_key"] = pack_key
    out["decisions"] = store.for_pack(pack_key)
    stats = store.rule_stats()
    for f in out["findings"]:
        s = stats.get(f["rule_id"], {"confirmed": 0, "reviewed": 0})
        f["data"]["rule_history"] = {**f["data"].get("rule_history", {}), **s}
    return out


def _execute(pack_dir: Path, pack_key: str, provenance: str | None, use_llm: bool, custom_rules=None) -> dict:
    try:
        kw = dict(use_llm=use_llm, decisions=store.rule_stats(), custom_rules=custom_rules, cache_dir=store.VAR / "cache" / "llm")
        if provenance == "REAL":
            t0 = time.perf_counter()
            project = load_real_pack(pack_dir)  # read in place; LLM extraction is refused for REAL data
            ingest_ms = round((time.perf_counter() - t0) * 1000, 1)
            res = run_project(project, **kw)
            res["timings"].update(ingest_ms=ingest_ms, total_ms=round((time.perf_counter() - t0) * 1000, 1))
            res["_project"] = project
        else:
            res = run_audit(pack_dir, provenance=provenance, **kw)
    except PackError as e:
        raise HTTPException(422, {"code": "bad_pack", "message": str(e)}) from e
    existing = {(e["label"], e["root"]) for e in LEDGER.entries()}
    for doc, info in res["merkle"].items():
        label = f"{pack_key}/{doc}"
        if (label, info["root"]) not in existing:
            LEDGER.append(info["root"], "rakshak-engine", label)
    run_id = uuid.uuid4().hex[:12]
    with _LOCK:
        _RUNS[run_id] = {"res": res, "pack_key": pack_key, "pack_dir": pack_dir, "provenance": provenance,
                         "custom_rules": list(custom_rules or [])}
        while len(_RUNS) > 40:
            _RUNS.pop(next(iter(_RUNS)))
    return _public(run_id, pack_key, res)


def _run(run_id: str) -> dict:
    r = _RUNS.get(run_id)
    if r is None:
        raise HTTPException(404, {"code": "run_not_found", "message": "Audit run not found (runs are kept in memory). Start a new run."})
    return r


@router.get("/packs")
def packs():
    out = []
    for key, (path, prov) in _packs().items():
        manifest = {}
        if (path / "manifest.json").is_file():
            manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        out.append({"key": key, "provenance": prov, "name": manifest.get("name", "NH-753B Sagbara–Netrang (restricted real pack)"),
                    "description": SAMPLE_INFO.get(key, "Real NHAI pack – restricted to the hackathon; never sent to external services")})
    return {"packs": out, "llm_mode_available": llm_requested()}


class RunRequest(BaseModel):
    pack: str = Field(default="moderate", max_length=40)
    use_llm: bool = False


@router.post("/runs")
def start_run(body: RunRequest):
    packs_ = _packs()
    if body.pack not in packs_:
        raise HTTPException(404, {"code": "unknown_pack", "message": f"Unknown pack '{body.pack}'."})
    path, prov = packs_[body.pack]
    return _execute(path, body.pack, prov, body.use_llm)


@router.post("/upload")
async def upload(files: list[UploadFile] = File(...), use_llm: bool = False):
    if not files or len(files) > 20:
        raise HTTPException(422, {"code": "bad_upload", "message": "Upload between 1 and 20 files."})
    key = "upload-" + uuid.uuid4().hex[:10]
    dest = UPLOADS / key
    dest.mkdir(parents=True, exist_ok=True)
    try:
        for f in files:
            name = Path(f.filename or "").name  # strips any directory components -> no path traversal
            name = re.sub(r"[^A-Za-z0-9._ ()-]", "_", name)[:120]
            if not name or Path(name).suffix.lower() not in ALLOWED:
                raise HTTPException(415, {"code": "unsupported_type", "message": f"'{f.filename}': only PDF, XLSX, XLSM and CSV are accepted."})
            data = await f.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
            if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
                raise HTTPException(413, {"code": "too_large", "message": f"'{name}' is larger than {MAX_UPLOAD_MB} MB."})
            head = data[:8]
            if name.lower().endswith(".pdf") and not head.startswith(b"%PDF"):
                raise HTTPException(415, {"code": "bad_signature", "message": f"'{name}' is not a PDF file."})
            if name.lower().endswith((".xlsx", ".xlsm")) and not head.startswith(b"PK"):
                raise HTTPException(415, {"code": "bad_signature", "message": f"'{name}' is not an Excel workbook."})
            (dest / name).write_bytes(data)
        (dest / "manifest.json").write_text(json.dumps({"name": f"Uploaded pack ({len(files)} files)", "provenance": "SYNTHETIC"}), encoding="utf-8")
        return _execute(dest, key, None, use_llm)
    except HTTPException:
        shutil.rmtree(dest, ignore_errors=True)
        raise


@router.get("/runs/{run_id}")
def get_run(run_id: str):
    r = _run(run_id)
    return _public(run_id, r["pack_key"], r["res"])


class DecisionRequest(BaseModel):
    decision: Literal["confirm", "dismiss", "escalate"]
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/runs/{run_id}/findings/{finding_id}/decision")
def decide(run_id: str, finding_id: str, body: DecisionRequest, x_rakshak_user: str | None = Header(default=None)):
    r = _run(run_id)
    actor = _actor(x_rakshak_user)
    if actor == "viewer":
        raise HTTPException(403, {"code": "forbidden", "message": "Viewers cannot record decisions."})
    f = next((f for f in r["res"]["findings"] if f["finding_id"] == finding_id), None)
    if f is None:
        raise HTTPException(404, {"code": "finding_not_found", "message": "Finding not found in this run."})
    rec = store.record(r["pack_key"], finding_id, f["rule_id"], body.decision, body.reason.strip(), actor)
    digest = hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()
    LEDGER.append(digest, actor, f"decision/{r['pack_key']}/{finding_id}")
    stats = store.rule_stats().get(f["rule_id"], {"confirmed": 0, "reviewed": 0})
    return {"decision": rec, "rule_history": stats}


@router.post("/runs/{run_id}/tamper")
def tamper(run_id: str):
    return tamper_test(_run(run_id)["res"]["_project"])


@router.get("/runs/{run_id}/diff")
def diff(run_id: str):
    return version_diff(_run(run_id)["res"]["_project"])


@router.get("/ledger")
def ledger():
    ok, bad = LEDGER.verify()
    return {"valid": ok, "first_invalid_seq": bad, "entries": LEDGER.entries()[-50:]}


class RuleText(BaseModel):
    text: str = Field(max_length=200)


@router.post("/rules/parse")
def parse(body: RuleText):
    try:
        return {"rule": parse_rule(body.text).model_dump(mode="json")}
    except RuleParseError as e:
        raise HTTPException(422, {"code": "rule_parse_error", "message": str(e)}) from e


@router.post("/runs/{run_id}/rules")
def apply_rule(run_id: str, body: RuleText):
    r = _run(run_id)
    try:
        rule = parse_rule(body.text, rule_id=f"CUSTOM-{len(r['custom_rules']) + 1}")
    except RuleParseError as e:
        raise HTTPException(422, {"code": "rule_parse_error", "message": str(e)}) from e
    return _execute(r["pack_dir"], r["pack_key"], r["provenance"], False, r["custom_rules"] + [rule])


@router.get("/runs/{run_id}/export.{fmt}")
def export(run_id: str, fmt: Literal["json", "csv", "pdf"]):
    r = _run(run_id)
    dec = store.for_pack(r["pack_key"])
    data, mt = {"json": (to_json, "application/json"), "csv": (to_csv, "text/csv"), "pdf": (to_pdf, "application/pdf")}[fmt]
    return Response(data(r["res"], dec), media_type=mt,
                    headers={"Content-Disposition": f'attachment; filename="rakshak-audit-{r["pack_key"]}.{fmt}"'})


@router.get("/runs/{run_id}/source")
def source(run_id: str, document: str, page: int | None = None, sheet: str | None = None, row: int | None = None):
    """Evidence viewer: a rendered PDF page (PNG) or the workbook rows around the cited row."""
    r = _run(run_id)
    proj = r["res"]["_project"]
    doc = next((d for d in proj.documents if d.name == document), None)
    if doc is None:
        raise HTTPException(404, {"code": "document_not_found", "message": "Document is not part of this run."})
    # resolved from our own listing (never from the client); real-pack files live in sub-folders
    path = Path(proj.meta.get("_doc_paths", {}).get(doc.name) or Path(r["pack_dir"]) / doc.name)
    if doc.kind == "dpr_pdf" and page:
        import fitz

        with fitz.open(path) as pdf:
            if not 1 <= page <= pdf.page_count:
                raise HTTPException(404, {"code": "page_not_found", "message": "Page out of range."})
            png = pdf[page - 1].get_pixmap(dpi=110).tobytes("png")
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})
    if sheet is not None and row is not None:
        names = _sheet_names(path)
        pg = next((p for p in doc.pages if p.number - 1 < len(names) and names[p.number - 1] == sheet), None)
        lines = pg.text.splitlines() if pg else []
        lo, hi = max(0, row - 4), min(len(lines), row + 3)
        return JSONResponse({"sheet": sheet, "rows": [{"row": i + 1, "text": lines[i], "cited": i + 1 == row} for i in range(lo, hi)]})
    raise HTTPException(422, {"code": "bad_request", "message": "Give a page (PDF) or sheet and row (workbook)."})


def _sheet_names(path: Path) -> list[str]:
    from openpyxl import load_workbook

    try:
        return load_workbook(path, read_only=True).sheetnames
    except Exception:
        return []


@router.get("/benchmark")
def benchmark():
    p = ROOT / "evaluation" / "RESULTS.json"
    if not p.is_file():
        raise HTTPException(404, {"code": "no_benchmark", "message": "Run `python tasks.py eval` to produce the benchmark."})
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("failures", None)
    return data


@router.get("/escalation-case")
def escalation_case():
    """Replayable research-report scenario: ₹23.89 vs ₹13.98 Cr/km."""
    from app.engine.checks.escalation import escalation, escalation_finding
    from app.engine.config import cag
    from app.engine.models import SourceRef

    case = cag()["escalation_case"]
    ref = SourceRef(document="research report (as cited)", quote=case["label"], provenance="PUBLIC")
    f = escalation_finding(case["current_cr_per_km"], case["sanctioned_cr_per_km"], [ref], "case:cag-19-2023")
    return {"case": case, "escalation": escalation(case["current_cr_per_km"], case["sanctioned_cr_per_km"]),
            "finding": f.model_dump(mode="json") if f else None}
