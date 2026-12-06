"""Adapter for the restricted real NH-753B Sagbara–Netrang pack (REAL provenance).

The pack is read in place (never copied into the repository) and never sent to an external service.
Selected inputs (see DATA_INVENTORY.md for the full file list and the gap table):
  * DPR main report PDF            -> dpr_pdf (fact extraction, completeness, standards citations)
  * PATSC summary deck (PPTX)      -> presentation (fact extraction for cross-document checks)
  * Cost estimate workbook (R4)    -> current BOQ from the 'Abs*' abstract sheets only
Drawings, schedules and the traffic / pavement reports are inventoried but not consumed by the engine checks.
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from app.engine.ingest.pack import _sheet_rows, parse_boq_rows, read_pdf, read_pptx, sha256_file
from app.engine.models import Document, Page, Project, SourceRef

PATTERNS = {"dpr": "Draft DPR (Main Report)", "deck": "PATSC PPT", "estimate": "Cost Estimate - Road works"}


def referenced_by_recap(path: Path) -> set[str]:
    """Sheets referenced (directly) from formulas on recap/summary sheets."""
    import re as _re

    wb = load_workbook(path, read_only=True)
    out: set[str] = set()
    for ws in wb.worksheets:
        if "recap" not in ws.title.lower():
            continue
        for row in ws.iter_rows(values_only=True):
            for c in row:
                if isinstance(c, str) and c.startswith("="):
                    out |= {m.strip("'") for m in _re.findall(r"('[^']+'|[A-Za-z][\w.\- ]*)!", c)}
    return out


def _re_mode(title: str) -> str | None:
    import re as _re

    m = _re.search(r"\(([A-Za-z]+)\)", title)  # 'RECAP (HAM)' / 'RECAP (EPC)': procurement modes have different cost build-ups
    return m.group(1).upper() if m else None


def find(root: Path, needle: str, suffix: str) -> Path | None:
    return next((p for p in sorted(root.rglob(f"*{suffix}")) if needle.lower() in p.name.lower()), None)


def load_real_pack(root: Path) -> Project:
    root = Path(root)
    project = Project(project_id="nh753b", name="NH-753B Netrang – Dediapada – Sagbara (GJ/MH border): 2-lane to 4-lane DPR",
                      provenance="REAL")
    found: dict[str, Path] = {}
    for key, suffix in (("dpr", ".pdf"), ("deck", ".pptx"), ("estimate", ".xlsx")):
        if (hit := find(root, PATTERNS[key], suffix)):
            found[hit.name] = hit
    if (p := find(root, PATTERNS["dpr"], ".pdf")):
        project.documents.append(read_pdf(p, "REAL"))
    if (p := find(root, PATTERNS["deck"], ".pptx")):
        project.documents.append(read_pptx(p, "REAL"))
    if (p := find(root, PATTERNS["estimate"], ".xlsx")):
        doc = Document(name=p.name, kind="boq_xlsx", sha256=sha256_file(p), provenance="REAL")
        try:
            wb = load_workbook(p, data_only=True)
            for n, ws in enumerate(wb.worksheets, start=1):
                if not ws.title.lower().startswith("abs"):
                    continue
                rows = _sheet_rows(ws)
                doc.pages.append(Page(document=p.name, number=n, text="\n".join(" | ".join("" if c is None else str(c) for c in r) for r in rows)))
                lines, totals, _ = parse_boq_rows(_sheet_rows(ws, propagate=False), p.name, ws.title, "REAL", "REAL", header_rows=rows)
                project.boq += lines
                project.totals += totals
            project.meta["summary_referenced_sheets"] = sorted(referenced_by_recap(p))
            for ws in wb.worksheets:  # recap rows become cell-anchored facts (e.g. Total Project Cost)
                if "recap" not in ws.title.lower():
                    continue
                for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
                    label = next((c for c in row if isinstance(c, str) and c.strip()), None)
                    val = next((c for c in row if isinstance(c, (int, float)) and not isinstance(c, bool)), None)
                    if label and val is not None and label.lower().startswith("total project cost"):
                        mode = _re_mode(ws.title)
                        project.meta.setdefault("summary_rows", []).append({"label": label, "value": val, "entity": f"project ({mode})" if mode else "project", "source": SourceRef(
                            document=p.name, sheet=ws.title, row=i, cell=f"C{i}", quote=f"{label} | {val:,.2f}", provenance="REAL").model_dump()})
        except Exception as e:
            doc.parse_error = f"could not read workbook: {type(e).__name__}: {e}"
        project.documents.append(doc)
    project.meta["real_pack_root"] = "restricted (path not recorded in outputs)"
    project.meta["_doc_paths"] = {name: str(path) for name, path in found.items()}
    return project
