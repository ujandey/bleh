"""PDF extraction with PyMuPDF: page text + word blocks, ruled-table extraction (row/column structure
preserved, per-cell bounding boxes), scanned-page detection with OCR fallback, rotation capture."""
from __future__ import annotations

import collections
import re
from functools import wraps
from pathlib import Path
from threading import RLock

import fitz  # PyMuPDF

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.extraction.content import DocumentContent, PageData, TableData, TextBlock
from app.services.extraction.ocr import ocr_image_bytes

log = get_logger(__name__)

DRAWING_DOC_TYPES = {"PLAN_PROFILE_DRAWING", "ROAD_FURNITURE_DRAWING", "TCS_DRAWING", "GAD_DRAWING"}
_HEADING_RX = re.compile(r"^\s*(\d+(\.\d+){0,4}\.?|[A-Z]\.|\([a-z]\)|Table\s+\d|Annex|Schedule)\s*\S", re.I)
_WS = re.compile(r"\s+")
_pdf_lock = RLock()


def serial_pdf_access(function):
    """PyMuPDF operations share one lock across API and extraction threads."""
    @wraps(function)
    def run(*args, **kwargs):
        with _pdf_lock:
            return function(*args, **kwargs)
    return run


def _norm(s: str) -> str:
    return _WS.sub(" ", s or "").strip()


def _running_blocks(doc: fitz.Document, sample: int = 60) -> set[str]:
    """Header/footer lines repeated on many pages (excluded from table-heading detection)."""
    n = min(doc.page_count, sample)
    if n < 4:
        return set()
    counter: collections.Counter[str] = collections.Counter()
    for i in range(n):
        seen = set()
        for b in doc[i].get_text("blocks"):
            t = _norm(re.sub(r"\d+", "#", b[4]))[:120]
            if t and t not in seen:
                seen.add(t)
                counter[t] += 1
    return {t for t, c in counter.items() if c >= max(3, 0.4 * n)}


@serial_pdf_access
def extract_pdf(path: Path, doc_type: str = "OTHER", *, extract_tables: bool = True,
                progress_cb=None) -> DocumentContent:
    settings = get_settings()
    content = DocumentContent(file_format="pdf")
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise ValueError(f"corrupt or unreadable PDF: {exc}") from exc
    if doc.needs_pass:
        raise ValueError("password-protected PDF is not supported")
    if doc.page_count == 0:
        raise ValueError("PDF has no pages")

    content.meta = {k: v for k, v in (doc.metadata or {}).items() if v}
    running = _running_blocks(doc)
    is_drawing = doc_type in DRAWING_DOC_TYPES
    labels = {}
    try:
        for i in range(doc.page_count):
            lbl = doc[i].get_label()
            if lbl:
                labels[i] = lbl
    except Exception:
        pass

    prev_tail = ""
    for i in range(doc.page_count):
        page = doc[i]
        text = page.get_text("text") or ""
        blocks = [TextBlock(tuple(round(v, 1) for v in b[:4]), b[4]) for b in page.get_text("blocks") if b[4].strip()]
        pd = PageData(page_no=i + 1, text=text, label=labels.get(i), width=page.rect.width,
                      height=page.rect.height, rotation=page.rotation, blocks=blocks)
        # Scanned page: (almost) no text layer but has images -> OCR.
        if len(text.strip()) < 25 and page.get_images():
            pd.is_scanned = True
            if settings.ocr_engine == "none":
                res = {"available": False}
            else:
                pix = page.get_pixmap(dpi=200)
                res = ocr_image_bytes(pix.tobytes("png"))
            if res["available"]:
                pd.text = res["text"]
                pd.ocr_confidence = res["mean_confidence"]
                scale = 72.0 / 200.0
                for ln in res["lines"]:
                    x0, y0, x1, y1 = (v * scale for v in ln["bbox_px"])
                    rect = fitz.Rect(x0, y0, x1, y1) * page.derotation_matrix
                    pd.blocks.append(TextBlock(tuple(rect), ln["text"]))
                    if ln["confidence"] < settings.ocr_min_confidence:
                        pd.low_confidence_lines.append({"text": ln["text"], "confidence": ln["confidence"],
                                                        "bbox": list(rect)})
            else:
                content.warnings.append(f"page {i + 1}: scanned page, OCR engine unavailable — manual verification required")
        content.pages.append(pd)

        if extract_tables and not is_drawing and page.cropbox.width <= 1100:
            rotation = page.rotation
            try:
                if rotation:
                    page.set_rotation(0)
                # Preserve ruled geometry for rotated vector pages. The layout model
                # can infer extra empty columns from the spacing between glyphs.
                tabs = page.find_tables(use_layout=not rotation).tables
            except Exception as exc:  # pragma: no cover
                content.warnings.append(f"page {i + 1}: table extraction failed ({exc})")
                tabs = []
            for ti, t in enumerate(tabs):
                rows = [[_norm(c) if c else "" for c in r] for r in t.extract()]
                if not rows or max(len(r) for r in rows) < 2:
                    continue
                cell_bboxes = []
                try:
                    for r in t.rows:
                        cell_bboxes.append([list(map(lambda v: round(v, 1), c)) if c else None for c in r.cells])
                except Exception:
                    cell_bboxes = None
                heading = _heading_for(blocks, t.bbox, running) or (prev_tail if t.bbox[1] < 140 else None)
                content.tables.append(TableData(page_no=i + 1, index=ti, rows=rows, heading=heading,
                                                bbox=tuple(round(v, 1) for v in t.bbox), cell_bboxes=cell_bboxes))
            if rotation:
                page.set_rotation(rotation)
        prev_tail = _tail_text(blocks, running)
        if progress_cb and (i % 5 == 0 or i == doc.page_count - 1):
            progress_cb((i + 1) / doc.page_count)
    if is_drawing:
        content.warnings.append("engineering drawing: text layer extracted only; geometry is NOT measured "
                                "from drawings — dimensional checks against drawings require manual verification")
    doc.close()
    return content


def _heading_for(blocks: list[TextBlock], tb, running: set[str]) -> str | None:
    above = [b for b in blocks if b.bbox[3] <= tb[1] + 2 and b.bbox[1] >= tb[1] - 260]
    above = [b for b in above if _norm(re.sub(r"\d+", "#", b.text))[:120] not in running]
    if not above:
        return None
    above.sort(key=lambda b: b.bbox[3])
    chosen = above[-3:]
    # prefer a block that looks like a numbered heading
    for b in reversed(chosen):
        if _HEADING_RX.match(b.text):
            return _norm(b.text)[:300]
    return _norm(" ".join(b.text for b in chosen))[:300]


def _tail_text(blocks: list[TextBlock], running: set[str]) -> str:
    keep = [b for b in blocks if _norm(re.sub(r"\d+", "#", b.text))[:120] not in running]
    for b in reversed(keep):
        if _HEADING_RX.match(b.text):
            return _norm(b.text)[:300]
    return _norm(keep[-1].text)[:300] if keep else ""


@serial_pdf_access
def page_count(path: Path) -> int:
    with fitz.open(path) as d:
        return d.page_count
