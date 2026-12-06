"""Create a reproducible local demo or ingest the supplied restricted folder."""
import argparse
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import fitz
from openpyxl import Workbook
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.database.session import SessionLocal
from app.main import initialize
from app.models import Document, Project
from app.services.ingestion.pipeline import FORMAT_BY_EXT, process_document, register_document
from app.services.validation.engine import run_validation


def fixtures(folder: Path) -> list[Path]:
    files = []
    for filename, length, traffic in [
        ("Draft DPR Main Report R1.pdf", "12.500", 35),
        ("Schedule B R1.pdf", "12.550", 50),
        ("Schedule A R1.pdf", "12.550", 50),
    ]:
        p = folder / filename
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((55, 65), f"SYNTHETIC TEST FIXTURE | {p.stem}", fontsize=14)
            page.insert_text((55, 100), f"Design length is {length} km\nDesign traffic of {traffic} MSA\nService Road = 1.500 km")
            pdf.save(p, no_new_id=True)
        files.append(p)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Abstract"
    sheet.append(["Item", "Description", "Unit", "Quantity", "Rate", "Amount"])
    sheet.append([1, "Compacted embankment fill", "m3", 3500, 50, 176000])
    sheet.append([2, "Granular subbase", "m3", 500, 120, 60000])
    sheet.append([3, "Drainage protection", "m3", 0, 120, None])
    sheet.append(["", "Total", None, None, None, 236000])
    fill = workbook.create_sheet("Fill Volume")
    fill.append(["Chainage", "Fill area (m2)", "Fill volume (m3)"])
    for i in range(21):
        row = i + 2
        fill.append([i*20, 10 + i/2, f"=(B{row-1}+B{row})*20/2" if i else None])
    fill.append(["Total Fill", 3500])
    book = folder / "Cost Estimate Road works R1.xlsx"
    workbook.properties.created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    buffer.seek(0)
    with ZipFile(buffer) as generated, ZipFile(book, "w") as stable:
        for name in sorted(generated.namelist()):
            data = generated.read(name)
            if name == "docProps/core.xml":
                data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)",
                              rb"\g<1>2026-01-01T00:00:00Z\2", data)
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            stable.writestr(entry, data, compress_type=ZIP_DEFLATED)
    return [*files, book]


def seed(files: list[Path], synthetic: bool):
    title = "Synthetic corridor audit" if synthetic else "Netrang–Sagbara DPR"
    initialize()
    with SessionLocal() as db:
        project = db.scalar(select(Project).where(Project.name == title, Project.is_synthetic == synthetic))
        if project is None:
            project = Project(name=title, highway_number="Demo corridor" if synthetic else "NH-753B",
                              length_km=12.5 if synthetic else None, location=None if synthetic else "Gujarat",
                              is_synthetic=synthetic)
            db.add(project)
            db.commit()
        for file in files:
            doc = db.scalar(select(Document).where(Document.project_id == project.id, Document.filename == file.name)
                            .order_by(Document.id).limit(1)) if synthetic else None
            registered = False
            if doc is None:
                doc, registered = register_document(db, project, file.name, path=file)
            if registered or doc.status != "PROCESSED":
                doc = process_document(db, doc.id)
            print(f"{doc.status:10} {doc.filename} ({doc.page_count})", flush=True)
        run = run_validation(db, project.id)
        print(f"Project {project.id} · {run.status} · {run.stats}", flush=True)
        if run.status != "COMPLETED":
            raise RuntimeError("The demo validation returned module errors.")
        return project.id


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-dir", type=Path)
    args = parser.parse_args()
    if args.sample_dir:
        files = sorted(p for p in args.sample_dir.rglob("*") if p.is_file() and p.suffix.lower() in FORMAT_BY_EXT)
        if not files:
            parser.error("No supported files found in the sample directory.")
        seed(files, False)
    else:
        with TemporaryDirectory() as folder:
            seed(fixtures(Path(folder)), True)
