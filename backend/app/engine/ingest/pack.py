"""Ingest a DPR pack directory (PDF / XLSX / CSV) into a normalised engine Project.

Never reads labels.json (ground truth stays out of the pipeline). Corrupt / empty / oversized files produce a
Document with ``parse_error`` instead of an exception, so one bad file never stops the audit.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from app.engine.models import BOQLine, ChangeOrder, Document, Page, Project, SourceRef, TotalRow
from app.services.normalization.chainage import parse_chainage

MAX_FILE_MB = 200
PDF_MAX_PAGES = 600


class PackError(ValueError):
    """Raised when a pack cannot be audited at all (e.g. no readable files)."""


def parse_amount(v) -> float | None:
    """Numbers as stored or printed: 1,23,456.00 · ₹ 12,345 · Rs. 1.2 · (1,234) negative · '-' -> None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s or s in {"-", "—", "–", "NA", "N/A", "Nil", "nil"}:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"(?i)(₹|rs\.?|inr)", "", s).replace("−", "-").strip(" ()")
    m = re.fullmatch(r"-?\s*(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?", s.replace(" ", ""))
    if not m:
        return None
    val = float(s.replace(",", "").replace(" ", ""))
    return -val if neg else val


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------- PDF
def read_pdf(path: Path, provenance: str) -> Document:
    sha = sha256_file(path)
    doc = Document(name=path.name, kind="dpr_pdf", sha256=sha, provenance=provenance)  # type: ignore[arg-type]
    try:
        import fitz  # PyMuPDF

        with fitz.open(path) as pdf:
            if pdf.page_count == 0:
                doc.parse_error = "PDF has no pages"
                return doc
            empty = 0
            for i, page in enumerate(pdf):
                if i >= PDF_MAX_PAGES:
                    doc.parse_error = f"truncated at {PDF_MAX_PAGES} pages"
                    break
                text = page.get_text("text") or ""
                if not text.strip():
                    empty += 1
                    text = _ocr_page(page)
                doc.pages.append(Page(document=path.name, number=i + 1, text=text))
            if empty and not any(p.text.strip() for p in doc.pages):
                doc.parse_error = ("no text layer on any page (scanned PDF). OCR: "
                                   + ("applied" if _ocr_available() else "not installed – install pytesseract or rapidocr"))
    except Exception as e:  # corrupt file -> clean error, never a crash
        doc.parse_error = f"could not read PDF: {type(e).__name__}: {str(e)[:160]}"
    return doc


def _ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
        return True
    except Exception:
        return False


def _ocr_page(page) -> str:
    if not _ocr_available():
        return ""
    try:  # pragma: no cover - optional dependency
        import pytesseract
        from PIL import Image

        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(img)
    except Exception:
        return ""


# ------------------------------------------------------------------------------------------------ tables
HEADER_KEYS = {
    "item_code": [r"^item\s*(no|code|#)?\.?$", r"^s\.?\s*no\.?$", r"^sl\.?\s*no\.?$", r"^sr\.?\s*no\.?$"],
    "sor_code": [r"^sor\s*(code|ref)"],
    "description": [r"desc", r"particular", r"item of work"],
    "unit": [r"^unit"],
    "quantity": [r"^qty|quantity"],
    "rate": [r"^rate"],
    "amount": [r"^amount|^cost"],
    "ch_from": [r"ch(ainage)?\.?\s*from|^from"],
    "ch_to": [r"ch(ainage)?\.?\s*to|^to$"],
    "work_type": [r"work\s*type"],
}


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def find_header(rows: list[list], max_scan: int = 15) -> tuple[int, dict[str, int]] | None:
    for r_i, row in enumerate(rows[:max_scan]):
        cols: dict[str, int] = {}
        for c_i, cell in enumerate(row):
            t = _norm(cell)
            if not t:
                continue
            for key, pats in HEADER_KEYS.items():
                if key not in cols and any(re.search(p, t) for p in pats):
                    cols[key] = c_i
                    break
        if {"description", "quantity", "rate", "amount"} <= cols.keys():
            return r_i, cols
    return None


FORMULA_ERRORS = {"#REF!", "#VALUE!", "#DIV/0!", "#N/A", "#NAME?", "#NUM!", "#NULL!"}


def _col(i: int) -> str:
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _is_column_numbering(row: list) -> bool:
    """Rows like 1 | 2 | 3 | 4 ... under a header (column numbers, not a BOQ line)."""
    nums = [c for c in row if isinstance(c, (int, float)) and not isinstance(c, bool)]
    if len(nums) < 4 or not all(float(n).is_integer() and 0 < n <= 30 for n in nums):
        return False
    ints = [int(n) for n in nums]
    return ints[0] == 1 and all(b > a for a, b in zip(ints, ints[1:]))  # 1 2 3 4 5 7 8 (gaps allowed)


def parse_boq_rows(rows: list[list], doc_name: str, sheet: str, provenance: str, prefix: str, header_rows: list[list] | None = None):
    """rows: raw cell values (1-based row number = index + 1); header_rows: the same rows with merged cells
    propagated (used only to locate the header, so merged data cells are never duplicated). Returns (lines, totals, errors)."""
    hdr = find_header(header_rows or rows)
    if hdr is None:
        return [], [], [f"{sheet}: no BOQ header (needs description, quantity, rate, amount)"]
    h_i, cols = hdr
    lines: list[BOQLine] = []
    totals: list[TotalRow] = []
    section = sheet if sheet != "csv" else ""  # a sheet without SECTION rows is its own section (real abstracts)
    explicit_sections = False
    block = 1
    pending: tuple[str, str] | None = None
    get = lambda row, k: row[cols[k]] if k in cols and cols[k] < len(row) else None  # noqa: E731
    for r_i in range(h_i + 1, len(rows)):
        row = rows[r_i]
        rn = r_i + 1
        if _is_column_numbering(row):
            continue
        for c_i, cell in enumerate(row):
            if isinstance(cell, str) and cell.strip() in FORMULA_ERRORS and c_i >= min(cols.get("quantity", 0), cols.get("amount", 0)):
                label = next((str(c).strip() for c in row if isinstance(c, str) and c.strip() and c.strip() not in FORMULA_ERRORS), "")
                totals.append(TotalRow(label=f"{label[:60] or 'row'} = {cell.strip()}", kind="formula_error", stated=0.0, section=section,
                                       source=SourceRef(document=doc_name, sheet=sheet, row=rn, cell=_col(c_i) + str(rn), provenance=provenance,  # type: ignore[arg-type]
                                                        quote=" | ".join(str(c) for c in row if c is not None)[:150])))
                break
        desc = str(get(row, "description") or "").strip()
        code = str(get(row, "item_code") or "").strip()
        amt = parse_amount(get(row, "amount"))
        if not desc and not code:
            # summary rows often carry their label/amount in other columns ('Total Rs.' in B, amount in G)
            texts = [str(c).strip() for c in row if isinstance(c, str) and c.strip()]
            nums = [parse_amount(c) for c in row if parse_amount(c) is not None]
            if texts and re.match(r"(?i)^total\s*(rs\.?)?\s*:?\s*$", texts[0]) and not nums:
                desc = texts[0]
            if texts and nums and re.match(r"(?i)^(sub[\s-]*total|section total|total\s*(rs\.?)?\s*:?\s*$|grand\s*total)", texts[0]):
                desc, amt = texts[0], nums[-1]
        src = SourceRef(document=doc_name, sheet=sheet, row=rn, provenance=provenance, quote=desc[:120])  # type: ignore[arg-type]
        m_sec = re.match(r"(?i)^section\s*[:\-]\s*(.+)$", desc)
        if m_sec and not code:
            section = m_sec.group(1).strip()
            explicit_sections = True
            continue
        m_pct = re.match(r"(?i)^(.*?)@\s*([\d.]+)\s*%\s*on\s+(.+)$", desc)
        if m_pct and not code and amt is not None:
            totals.append(TotalRow(label=desc, kind="percentage", stated=amt, percent=float(m_pct.group(2)),
                                   base_label=m_pct.group(3).strip(), source=src))
            continue
        if re.match(r"(?i)^grand\s*total", desc) and not code and amt is not None:
            totals.append(TotalRow(label=desc, kind="grand_total", stated=amt, source=src))
            continue
        m_sub = re.match(r"(?i)^(sub[\s-]*total|section total)\s*[:\-]?\s*(.*)$", desc)
        bare_total = re.match(r"(?i)^total\s*(rs\.?)?\s*:?\s*$", desc)  # e.g. 'Total Rs.' closing an abstract sheet
        if (m_sub or bare_total) and not code and amt is not None:
            sec = (m_sub.group(2).strip() if m_sub else "") or section
            totals.append(TotalRow(label=desc, kind="section_total", stated=amt, section=sec, source=src))
            if not explicit_sections:  # each bare 'Total' closes a block; following lines form the next block
                block += 1
                section = f"{sheet} (part {block})"
            continue
        if (m_sub or bare_total) and not code and amt is None:
            if not explicit_sections:
                block += 1
                section = f"{sheet} (part {block})"
            continue
        q, r = parse_amount(get(row, "quantity")), parse_amount(get(row, "rate"))
        if code and desc and q is None and r is None and amt is None:
            pending = (code, desc)  # two-row layout: item text here, numbers on the next row
            continue
        if not code and not desc and pending and q is not None and r is not None and amt is not None:
            code, desc = pending
            src = src.model_copy(update={"quote": desc[:120]})
        if not code and desc and q is not None and r is not None and amt is not None and (pending or lines):
            parent = pending or (lines[-1].item_code.split("/")[0], lines[-1].description)
            code = f"{parent[0]}/r{rn}"  # priced sub-row of the current item (e.g. 'One Side')
            desc = f"{parent[1][:80]} – {desc}"
            src = src.model_copy(update={"quote": desc[:120]})
        elif code or (q is not None and not pending):
            pending = None
        if not code or not desc or parse_amount(code) is None and not re.match(r"^\(?[\w.\-/]+\)?$", code):
            continue
        ch_f = get(row, "ch_from")
        ch_t = get(row, "ch_to")
        lines.append(BOQLine(
            line_id=f"{prefix}:{code}" if prefix != "REAL" else f"{prefix}:{sheet}:{rn}", item_code=code, description=desc, unit=str(get(row, "unit") or "").strip(),
            quantity=q, rate=r, amount=amt, section=section, work_type=str(get(row, "work_type") or "").strip(),
            chainage_from=parse_chainage(str(ch_f)) if ch_f not in (None, "") else None,
            chainage_to=parse_chainage(str(ch_t)) if ch_t not in (None, "") else None,
            sor_code=(str(get(row, "sor_code")).strip() or None) if get(row, "sor_code") else None,
            source=src.model_copy(update={"cell": f"row {rn}"})))
    return lines, totals, []


def _sheet_rows(ws, propagate: bool = True) -> list[list]:
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    if not propagate:
        return rows
    # merged header cells: propagate the top-left value across the merge so headers are found
    for rng in getattr(ws, "merged_cells", None) and ws.merged_cells.ranges or []:
        v = ws.cell(rng.min_row, rng.min_col).value
        for rr in range(rng.min_row, min(rng.max_row, len(rows)) + 1):
            for cc in range(rng.min_col, rng.max_col + 1):
                row = rows[rr - 1]
                while len(row) < cc:
                    row.append(None)
                if row[cc - 1] is None:
                    row[cc - 1] = v
    return rows


def read_workbook(path: Path, provenance: str, project: Project) -> Document:
    from openpyxl import load_workbook

    sha = sha256_file(path)
    kind = "revised_xlsx" if "revis" in path.name.lower() else "boq_xlsx"
    doc = Document(name=path.name, kind=kind, sha256=sha, provenance=provenance)  # type: ignore[arg-type]
    try:
        wb = load_workbook(path, data_only=True, read_only=False)
    except Exception as e:
        doc.parse_error = f"could not read workbook: {type(e).__name__}: {str(e)[:160]}"
        return doc
    errors = []
    for n, ws in enumerate(wb.worksheets, start=1):
        rows = _sheet_rows(ws)
        text = "\n".join(" | ".join("" if c is None else str(c) for c in r) for r in rows)
        doc.pages.append(Page(document=path.name, number=n, text=text))
        name = ws.title.lower()
        if "change" in name and "order" in name:
            project.change_orders += _change_orders(rows, path.name, ws.title, provenance)
        elif "summary" in name:
            project.meta.setdefault("summary_rows", []).extend(
                {"label": str(r[0]), "value": r[1], "source": SourceRef(document=path.name, sheet=ws.title, row=i + 1,
                                                                        cell=f"B{i + 1}", quote=f"{r[0]} | {r[1]}", provenance=provenance).model_dump()}  # type: ignore[arg-type]
                for i, r in enumerate(rows) if len(r) >= 2 and r[0] and r[1] is not None)
        elif "bidder" in name:
            project.meta.setdefault("bidder_rows", []).extend(
                {"cells": r, "source": SourceRef(document=path.name, sheet=ws.title, row=i + 1, quote=" | ".join(str(c) for c in r if c is not None)[:150], provenance=provenance).model_dump()}  # type: ignore[arg-type]
                for i, r in enumerate(rows) if r and r[0])
        else:
            prefix = "REV" if kind == "revised_xlsx" else "BOQ"
            lines, totals, errs = parse_boq_rows(_sheet_rows(ws, propagate=False), path.name, ws.title, provenance, prefix, header_rows=rows)
            if lines:
                if kind == "revised_xlsx":
                    project.boq += lines
                    project.totals += totals
                else:
                    project.original_boq += lines
                    project.meta.setdefault("original_totals", []).extend(t.model_dump() for t in totals)
            elif errs and ws.max_row > 1:
                errors += errs
    if errors and not (project.boq or project.original_boq):
        doc.parse_error = "; ".join(errors)
    return doc


def _change_orders(rows, doc_name, sheet, provenance) -> list[ChangeOrder]:
    hdr_i = next((i for i, r in enumerate(rows[:10]) if any(_norm(c).startswith("co") for c in r if c)), None)
    if hdr_i is None:
        return []
    head = [_norm(c) for c in rows[hdr_i]]
    idx = lambda *keys: next((i for i, h in enumerate(head) if any(k in h for k in keys)), None)  # noqa: E731
    ci, ii, di, si, fi, ni, ai = idx("co"), idx("item"), idx("delta", "quantity"), idx("status"), idx("fund"), idx("nature"), idx("amount")
    out = []
    for r_i in range(hdr_i + 1, len(rows)):
        r = rows[r_i]
        if not r or not r[ci]:
            continue
        dq = parse_amount(r[di]) if di is not None else None
        if dq is None:
            continue
        out.append(ChangeOrder(co_id=str(r[ci]), item_code=str(r[ii]), delta_quantity=dq, status=str(r[si] or ""),
                               funding_head=str(r[fi] or "") if fi is not None else "", nature=str(r[ni] or "") if ni is not None else "",
                               amount=parse_amount(r[ai]) if ai is not None else None,
                               source=SourceRef(document=doc_name, sheet=sheet, row=r_i + 1, provenance=provenance,  # type: ignore[arg-type]
                                                quote=" | ".join(str(c) for c in r if c is not None)[:150])))
    return out


def read_csv(path: Path, provenance: str, project: Project) -> Document:
    sha = sha256_file(path)
    doc = Document(name=path.name, kind="csv", sha256=sha, provenance=provenance)  # type: ignore[arg-type]
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig") if raw[:3] == b"\xef\xbb\xbf" else raw.decode("utf-8", errors="replace")
        rows = [list(r) for r in csv.reader(io.StringIO(text))]
    except Exception as e:
        doc.parse_error = f"could not read CSV: {e}"
        return doc
    doc.pages.append(Page(document=path.name, number=1, text=text[:200000]))
    lines, totals, errs = parse_boq_rows(rows, path.name, "csv", provenance, "REV" if "revis" in path.name.lower() else "BOQ")
    if "revis" in path.name.lower() or not project.boq:
        project.boq += lines
        project.totals += totals
    else:
        project.original_boq += lines
    if errs and not lines:
        doc.parse_error = "; ".join(errs)
    return doc


SUPPORTED = {".pdf", ".xlsx", ".xlsm", ".csv"}


def load_pack(pack_dir: Path, provenance: str | None = None) -> Project:
    pack_dir = Path(pack_dir)
    if not pack_dir.is_dir():
        raise PackError(f"pack directory not found: {pack_dir.name}")
    manifest = {}
    mf = pack_dir / "manifest.json"
    if mf.is_file():
        try:
            manifest = json.loads(mf.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = {}
    prov = provenance or manifest.get("provenance", "SYNTHETIC")
    project = Project(project_id=pack_dir.name, name=manifest.get("name", pack_dir.name), provenance=prov,
                      dpr_id=manifest.get("dpr_id"))
    files = sorted(f for f in pack_dir.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED)
    if not files:
        raise PackError("no PDF, XLSX or CSV files in the pack")
    for f in files:
        if f.stat().st_size == 0:
            project.documents.append(Document(name=f.name, kind="other", sha256=sha256_file(f), provenance=prov,
                                              parse_error="empty file (0 bytes)"))
            continue
        if f.stat().st_size > MAX_FILE_MB * 1024 * 1024:
            project.documents.append(Document(name=f.name, kind="other", sha256=sha256_file(f), provenance=prov,
                                              parse_error=f"file larger than {MAX_FILE_MB} MB – skipped"))
            continue
        ext = f.suffix.lower()
        if ext == ".pdf":
            project.documents.append(read_pdf(f, prov))
        elif ext in (".xlsx", ".xlsm"):
            project.documents.append(read_workbook(f, prov, project))
        elif ext == ".csv":
            project.documents.append(read_csv(f, prov, project))
    if not project.boq and project.original_boq:
        # only one BOQ supplied: audit it as the current BOQ; change-order integrity is then not applicable
        project.boq, project.original_boq = project.original_boq, []
        project.totals = [TotalRow(**t) for t in project.meta.pop("original_totals", [])]
    return project


def read_pptx(path: Path, provenance: str) -> Document:
    """Presentation decks: one page per slide (text frames and table cells), used for fact extraction only."""
    doc = Document(name=path.name, kind="presentation", sha256=sha256_file(path), provenance=provenance)  # type: ignore[arg-type]
    try:
        from pptx import Presentation

        for i, slide in enumerate(Presentation(str(path)).slides, start=1):
            parts = []
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    parts.append(shape.text_frame.text)
                if getattr(shape, "has_table", False) and shape.has_table:
                    for row in shape.table.rows:
                        parts.append(" | ".join(c.text for c in row.cells))
            doc.pages.append(Page(document=path.name, number=i, text="\n".join(parts)))
    except Exception as e:
        doc.parse_error = f"could not read presentation: {type(e).__name__}: {str(e)[:160]}"
    return doc
