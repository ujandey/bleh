"""PPTX / DOCX / image / KMZ extraction."""
from __future__ import annotations

import io
import math
import re
import zipfile
from pathlib import Path
from defusedxml import ElementTree as ET

from app.services.extraction.content import DocumentContent, PageData, TableData, TextBlock
from app.services.extraction.ocr import ocr_image_bytes

EMU_PER_PT = 12700
_WS = re.compile(r"\s+")


def _n(s: str) -> str:
    return _WS.sub(" ", s or "").strip()


def extract_pptx(path: Path) -> DocumentContent:
    from pptx import Presentation
    from pptx.util import Emu  # noqa: F401
    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise ValueError(f"corrupt or unreadable PPTX: {exc}") from exc
    content = DocumentContent(file_format="pptx")
    sw, sh = prs.slide_width / EMU_PER_PT, prs.slide_height / EMU_PER_PT

    def walk(shapes):
        for shp in shapes:
            if shp.shape_type == 6 and hasattr(shp, "shapes"):  # group
                yield from walk(shp.shapes)
            else:
                yield shp

    for s_i, slide in enumerate(prs.slides, start=1):
        blocks: list[TextBlock] = []
        tables: list[tuple] = []
        for shp in walk(slide.shapes):
            top = (shp.top or 0) / EMU_PER_PT
            left = (shp.left or 0) / EMU_PER_PT
            w = (shp.width or 0) / EMU_PER_PT
            h = (shp.height or 0) / EMU_PER_PT
            bbox = (round(left, 1), round(top, 1), round(left + w, 1), round(top + h, 1))
            if getattr(shp, "has_table", False) and shp.has_table:
                rows = [[_n(cell.text) for cell in row.cells] for row in shp.table.rows]
                tables.append((bbox, rows))
            elif getattr(shp, "has_text_frame", False) and shp.has_text_frame:
                t = "\n".join(_n(p.text) for p in shp.text_frame.paragraphs if _n(p.text))
                if t:
                    blocks.append(TextBlock(bbox, t))
        blocks.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
        title = next((b.text.split("\n")[0] for b in blocks if len(b.text) < 120), None)
        text_parts = [b.text for b in blocks]
        for _, rows in tables:
            text_parts.append("\n".join(" | ".join(r) for r in rows))
        content.pages.append(PageData(page_no=s_i, text="\n".join(text_parts), label=title, width=sw, height=sh,
                                      blocks=blocks))
        for t_i, (bbox, rows) in enumerate(tables):
            # Heading = nearest short label (above, or beside/below) that is closest to this table than to
            # any other table on the slide; falls back to the slide title.
            def dist(b, tb):
                bx = (b.bbox[0] + b.bbox[2]) / 2
                by = (b.bbox[1] + b.bbox[3]) / 2
                dx = 0 if tb[0] <= bx <= tb[2] else min(abs(bx - tb[0]), abs(bx - tb[2]))
                dy = 0 if tb[1] <= by <= tb[3] else min(abs(by - tb[1]), abs(by - tb[3]))
                return (dx ** 2 + dy ** 2) ** 0.5
            labels = [b for b in blocks if len(b.text) < 60 and b.text.strip() != (title or "").strip()]
            own = [b for b in labels if all(dist(b, bbox) <= dist(b, ob) for ob, _ in tables)]
            own.sort(key=lambda b: dist(b, bbox))
            heading = own[0].text if own and dist(own[0], bbox) < 120 else title
            content.tables.append(TableData(page_no=s_i, index=t_i, rows=rows, heading=heading, bbox=bbox,
                                            method="python-pptx.table"))
    content.warnings.append("PPTX slides are not rendered to images; evidence viewer shows slide text and tables")
    return content


def extract_docx(path: Path) -> DocumentContent:
    import docx
    try:
        d = docx.Document(str(path))
    except Exception as exc:
        raise ValueError(f"corrupt or unreadable DOCX: {exc}") from exc
    content = DocumentContent(file_format="docx")
    paras = [_n(p.text) for p in d.paragraphs if _n(p.text)]
    # DOCX has no fixed pagination; we chunk ~60 paragraphs per logical page and say so.
    chunk = 60
    for i in range(0, max(len(paras), 1), chunk):
        content.pages.append(PageData(page_no=i // chunk + 1, text="\n".join(paras[i:i + chunk]),
                                      label=f"paragraphs {i + 1}-{min(i + chunk, len(paras))}"))
    for t_i, tbl in enumerate(d.tables):
        rows = [[_n(c.text) for c in r.cells] for r in tbl.rows]
        content.tables.append(TableData(page_no=1, index=t_i, rows=rows, heading=None, method="python-docx.table"))
    content.warnings.append("DOCX pagination is logical (paragraph chunks), not printed page numbers")
    return content


def extract_image(path: Path) -> DocumentContent:
    content = DocumentContent(file_format="image")
    data = path.read_bytes()
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            if im.format not in ("PNG", "JPEG"):
                buf = io.BytesIO()
                im.convert("RGB").save(buf, format="PNG")
                data = buf.getvalue()
    except Exception as exc:
        raise ValueError(f"unreadable image: {exc}") from exc
    res = ocr_image_bytes(data)
    pd = PageData(page_no=1, text=res["text"], width=w, height=h, is_scanned=True,
                  ocr_confidence=res["mean_confidence"])
    if not res["available"]:
        content.warnings.append("OCR engine unavailable — image requires manual transcription")
    for ln in res["lines"]:
        pd.blocks.append(TextBlock(tuple(ln["bbox_px"]), ln["text"]))
        if ln["confidence"] < 0.8:
            pd.low_confidence_lines.append({"text": ln["text"], "confidence": ln["confidence"], "bbox": ln["bbox_px"]})
    content.pages.append(pd)
    content.warnings.append("image/drawing OCR yields text only; engineering geometry requires manual verification")
    return content


def _haversine(a, b) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def extract_kml(path: Path) -> DocumentContent:
    data = path.read_bytes()
    if path.suffix.lower() == ".kmz":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                name = next(n for n in z.namelist() if n.lower().endswith(".kml"))
                data = z.read(name)
        except Exception as exc:
            raise ValueError(f"unreadable KMZ: {exc}") from exc
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"unreadable KML: {exc}") from exc
    ns = {"k": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {"k": ""}
    lines = []
    content = DocumentContent(file_format="kml")
    rows = [["Placemark", "Geometry", "Vertices", "Polyline length (m, haversine)"]]
    for pm in root.iter(f"{{{ns['k']}}}Placemark" if ns["k"] else "Placemark"):
        name_el = pm.find("k:name", ns) if ns["k"] else pm.find("name")
        name = name_el.text if name_el is not None else "(unnamed)"
        for geom in ("LineString", "Point", "Polygon"):
            for g in pm.iter(f"{{{ns['k']}}}{geom}" if ns["k"] else geom):
                coords_el = g.find(".//k:coordinates", ns) if ns["k"] else g.find(".//coordinates")
                if coords_el is None or not coords_el.text:
                    continue
                pts = []
                for tok in coords_el.text.split():
                    parts = tok.split(",")
                    if len(parts) >= 2:
                        pts.append((float(parts[0]), float(parts[1])))
                length = sum(_haversine(pts[i], pts[i + 1]) for i in range(len(pts) - 1)) if geom == "LineString" else 0.0
                rows.append([name, geom, str(len(pts)), f"{length:.1f}"])
                lines.append(f"{name}: {geom} with {len(pts)} vertices, length {length:.1f} m")
    content.pages.append(PageData(page_no=1, text="\n".join(lines), label="KML placemarks"))
    content.tables.append(TableData(page_no=1, index=0, rows=rows, heading="Alignment placemarks", method="kml"))
    content.warnings.append("KML lengths are geodesic polyline lengths of the supplied vertices (no chainage equations)")
    return content
