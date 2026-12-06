"""OCR adapter. Default engine: RapidOCR (PaddleOCR detection/recognition models on ONNX runtime,
fully offline). If unavailable, OCR is skipped and the page is queued for manual verification —
we never invent text for a scanned page."""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


@lru_cache(maxsize=1)
def _engine():
    settings = get_settings()
    if settings.ocr_engine != "rapidocr":
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        return RapidOCR()
    except Exception as exc:  # pragma: no cover - environment dependent
        log.warning("OCR engine unavailable: %s", exc)
        return None


def ocr_available() -> bool:
    return _engine() is not None


def ocr_image_bytes(png_bytes: bytes) -> dict[str, Any]:
    """Returns {"available", "text", "mean_confidence", "lines": [{text, confidence, bbox_px}]}."""
    eng = _engine()
    if eng is None:
        return {"available": False, "text": "", "mean_confidence": None, "lines": []}
    import numpy as np
    import cv2
    img = cv2.imdecode(np.frombuffer(png_bytes, np.uint8), cv2.IMREAD_COLOR)
    result, _ = eng(img)
    lines = []
    for box, text, conf in result or []:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        lines.append({"text": text, "confidence": float(conf), "bbox_px": [min(xs), min(ys), max(xs), max(ys)]})
    lines.sort(key=lambda ln: (round(ln["bbox_px"][1] / 12), ln["bbox_px"][0]))
    confs = [ln["confidence"] for ln in lines]
    return {
        "available": True,
        "text": "\n".join(ln["text"] for ln in lines),
        "mean_confidence": (sum(confs) / len(confs)) if confs else None,
        "lines": lines,
    }
