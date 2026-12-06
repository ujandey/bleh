"""Generate portable documents using the authored notes and local audit data."""
from pathlib import Path
import argparse
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from seed_demo import SessionLocal, fixtures, seed
from app.services.reporting.pdf_report import build_report

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "submissions"
NAVY = "#162942"
GREEN = "#126657"


def prose_pdf(source: Path, target: Path):
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=10.5, leading=15, spaceAfter=9, textColor=colors.HexColor(NAVY))
    title = ParagraphStyle("title", parent=body, fontName="Helvetica-Bold", fontSize=26, leading=30, spaceAfter=18)
    subhead = ParagraphStyle("heading", parent=body, fontName="Helvetica-Bold", fontSize=14, leading=18, spaceBefore=9,
                             textColor=colors.HexColor(GREEN), keepWithNext=True)
    content = [Paragraph("RAKSHAK / DPR REVIEW", subhead), Spacer(1,14)]
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        style = title if line.startswith("# ") else subhead if line.startswith("## ") else body
        content.append(Paragraph(escape(line.lstrip("# ")), style))

    def footer(canvas, doc):
        canvas.setFillColor(colors.HexColor(NAVY))
        canvas.setFont("Helvetica", 8)
        canvas.drawString(56, 32, "RAKSHAK  /  HACKATHON 8.0 PROTOTYPE")
        canvas.drawRightString(doc.pagesize[0]-56,32,str(doc.page))

    SimpleDocTemplate(str(target), title=source.stem.replace("_"," "), author="RAKSHAK",
                      leftMargin=56,rightMargin=56,topMargin=52,bottomMargin=49).build(content,onFirstPage=footer,onLaterPages=footer)


SLIDES = [
    ("The engineering integrity layer for India’s highways", "NHAI HACKATHON 8.0",
     ["RAKSHAK · Road Audit, Knowledge, Safety & Highway Assurance Kernel",
      "DPR review across technical schedules, drawings, engineering reports and estimates.",
      "Every observation leads back to its supporting sources."]),
    ("Manual review loses time at document boundaries", "THE PROBLEM",
     ["The same parameter can appear in schedules, reports, GADs and workbooks.",
      "Revisions can change the basis of a quantity without carrying the change downstream.",
      "Reviewers need the original page, condition and calculation to resolve discrepancies."]),
    ("From submitted evidence to a review decision", "THE WORKFLOW",
     ["Extract and normalize values while retaining submitted wording and units.",
      "Compare compatible claims, evaluate selected requirements and record incomplete evidence.",
      "Inspect sources, record a reviewer decision and export the review record."]),
    ("One workstation, reproducible processing", "ARCHITECTURE",
     ["React → FastAPI → SQLAlchemy → SQLite or PostgreSQL.",
      "Local PDF, workbook and OCR adapters feed deterministic checks.",
      "Content-addressed documents, NetworkX provenance and generated PDF reports."]),
    ("The graph connects claims to their consequences", "ENGINEERING PROVENANCE",
     ["Search an engineering entity or finding and expand its neighborhood.",
      "Trace claims to source pages, related revisions and calculation dependencies.",
      "Inspect downstream relationships before deciding which work needs rechecking."]),
    ("Calculate the volume from the actual intervals", "INDEPENDENT QUANTITY RECONSTRUCTION",
     ["Sum the average neighboring cross-section areas times actual station spacing.",
      "Synthetic example · 10 to 20 m² over 400 m yields 6,000 m³.",
      "Check measurement basis, scope and material state before a BOQ comparison."]),
    ("An alert gives the reviewer a specific next action", "INTEGRITY AND REVISIONS",
     ["Review patterned duplicates, changed quantities, rate vintage and missing references.",
      "Separate deterministic differences from candidates and incomplete evidence.",
      "Use the hash-linked record to trace actions taken in the workspace."]),
    ("Open both source pages, then export the record", "LIVE DEMONSTRATION",
     ["For the authorized review, open the verified NH-753B example listed with the restricted deliverables.",
      "Synthetic fallback · 12.500 km in a DPR and 12.550 km in a schedule.",
      "Synthetic BOQ · INR 176,000 stated versus INR 175,000 calculated."]),
    ("Run locally and scale from measured bottlenecks", "FEASIBILITY AND DEPLOYMENT",
     ["No external inference calls are needed for the local workflow.",
      "SQLite supports the workstation and Compose targets PostgreSQL.",
      "Measure extraction time per format and annotate cross-project evidence before scaling."]),
    ("Improve appraisal with independent review", "IMPACT, LIMITATIONS AND ROADMAP",
     ["Current scope · document-declared requirements, traceable comparisons and selected quantities.",
      "Next steps · verified standards library, diverse annotations and repeatable reviewer studies.",
      "Production needs project-scoped identity, resistant audit storage and isolated document processing."]),
]


def presentation():
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    def add(slide, lines, x, y, width, height, size, rgb, bold=False):
        text = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height)).text_frame
        text.word_wrap = True
        for i, line in enumerate(lines):
            p = text.paragraphs[0] if i == 0 else text.add_paragraph()
            p.text = line
            p.font.name = "Aptos"
            p.font.size = Pt(size)
            p.font.bold = bold
            p.font.color.rgb = RGBColor.from_string(rgb)
            p.space_after = Pt(20)

    for title, section, lines in SLIDES:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor.from_string("162942")
        add(slide,[section],.85,.72,11,.48,15,"83DEC4",True)
        add(slide,[title],.85,1.23,11.6,1.8,42,"F3F8FF",True)
        add(slide,lines,.9,3.18,11.5,3.35,22,"DBE6F5")
        add(slide,["RAKSHAK  /  DPR REVIEW"],.9,6.86,11,.36,12,"83DEC4",True)
    deck.save(OUT / "presentation.pptx")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--restricted-project-id", type=int)
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    for file in ("concept_note","technical_documentation"):
        prose_pdf(ROOT / "documentation" / f"{file}.md", OUT / f"{file}.pdf")
    presentation()
    with TemporaryDirectory() as directory:
        project_id = seed(fixtures(Path(directory)), True)
    with SessionLocal() as db:
        (OUT / "sample_audit_report.pdf").write_bytes(build_report(db, project_id))
        if args.restricted_project_id is not None:
            restricted = OUT / "restricted"
            restricted.mkdir(exist_ok=True)
            (restricted / "nh753b_audit_report.pdf").write_bytes(build_report(db,args.restricted_project_id))


if __name__ == "__main__":
    main()
