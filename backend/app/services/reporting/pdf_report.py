"""Professional PDF audit report (reportlab). Content comes only from persisted findings, results and
calculations — nothing is generated or paraphrased by a language model."""
from __future__ import annotations

import io
from collections import Counter
from datetime import datetime, timezone

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Calculation, Document, Finding, FindingEvidence, Project, ReviewerDecision, ValidationResult, ValidationRun,
)
from app.services.audit.hashchain import verify_chain
from app.services.ingestion.classifier import TYPES
from app.services.normalization.numbers import fmt_inr

NAVY = colors.HexColor("#0B1F3A")
SLATE = colors.HexColor("#475569")
LIGHT = colors.HexColor("#F1F5F9")
SEV_COL = {"CRITICAL": colors.HexColor("#B91C1C"), "MAJOR": colors.HexColor("#C2410C"), "MINOR": colors.HexColor("#B45309"),
           "ADVISORY": colors.HexColor("#475569")}
CLASS_LABEL = {"VERIFIED_INCONSISTENCY": "Verified inconsistency", "POTENTIAL_NONCOMPLIANCE": "Potential non-compliance",
               "MISSING_EVIDENCE": "Missing / insufficient evidence", "ANOMALY_REQUIRES_INVESTIGATION": "Anomaly – requires investigation"}


def _styles():
    ss = getSampleStyleSheet()
    st = {
        "title": ParagraphStyle("t", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=26, textColor=NAVY, leading=30),
        "h1": ParagraphStyle("h1", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=15, textColor=NAVY, spaceBefore=6, spaceAfter=6),
        "h2": ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, textColor=NAVY, spaceBefore=8, spaceAfter=4),
        "body": ParagraphStyle("b", parent=ss["BodyText"], fontName="Helvetica", fontSize=9, leading=12),
        "small": ParagraphStyle("s", parent=ss["BodyText"], fontName="Helvetica", fontSize=7.6, leading=9.6, textColor=SLATE),
        "cell": ParagraphStyle("c", parent=ss["BodyText"], fontName="Helvetica", fontSize=7.6, leading=9.4),
        "cellb": ParagraphStyle("cb", parent=ss["BodyText"], fontName="Helvetica-Bold", fontSize=7.6, leading=9.4),
        "center": ParagraphStyle("ce", parent=ss["BodyText"], alignment=TA_CENTER, fontSize=9, textColor=SLATE),
    }
    return st


def _esc(s) -> str:
    return (str(s) if s is not None else "—").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")


def _table(rows, widths, st, header=True, zebra=True):
    data = [[Paragraph(_esc(c) if not isinstance(c, Paragraph) else c, st["cellb"] if (header and i == 0) else st["cell"])
             if not isinstance(c, Paragraph) else c for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white)]
    if zebra:
        for i in range(1, len(rows)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    t.setStyle(TableStyle(style))
    if header:
        for i in range(len(data[0])):
            data[0][i].style = ParagraphStyle("hw", parent=st["cellb"], textColor=colors.white)
    return t


def build_report(db: Session, project_id: int, generated_by: str = "system") -> bytes:
    st = _styles()
    p = db.get(Project, project_id)
    docs = db.execute(select(Document).where(Document.project_id == project_id).order_by(Document.id)).scalars().all()
    run = db.execute(select(ValidationRun).where(ValidationRun.project_id == project_id).order_by(ValidationRun.id.desc()).limit(1)).scalar_one_or_none()
    fs = db.execute(select(Finding).where(Finding.project_id == project_id, Finding.is_active == True)  # noqa: E712
                    .options(selectinload(Finding.evidence).selectinload(FindingEvidence.evidence_ref))).scalars().all()
    order = {"CRITICAL": 0, "MAJOR": 1, "MINOR": 2, "ADVISORY": 3}
    fs.sort(key=lambda f: (order[f.severity], f.code))
    results = db.execute(select(ValidationResult).where(ValidationResult.run_id == run.id)).scalars().all() if run else []
    calcs = db.execute(select(Calculation).where(Calculation.project_id == project_id)).scalars().all()
    decisions = db.execute(select(ReviewerDecision).join(Finding).where(Finding.project_id == project_id).order_by(ReviewerDecision.id)).scalars().all()
    doc_by_id = {d.id: d for d in docs}
    now = datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")
    synthetic_banner = "SYNTHETIC DEMONSTRATION DATA — NOT AN NHAI PROJECT" if p.is_synthetic else None

    buf = io.BytesIO()

    def on_page(canvas, doc_):
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, A4[1] - 12 * mm, A4[0], 12 * mm, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawString(15 * mm, A4[1] - 8 * mm, "RAKSHAK · DPR Engineering Integrity Audit")
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 15 * mm, A4[1] - 8 * mm, (p.name or "")[:80])
        canvas.setFillColor(SLATE)
        canvas.setFont("Helvetica", 7)
        canvas.drawString(15 * mm, 9 * mm, "Machine-generated observations for independent review. Not an official NHAI document; "
                                           "no finding is a conclusion until confirmed by an authorised reviewer.")
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Page {doc_.page}")
        if synthetic_banner:
            canvas.setFillColor(colors.HexColor("#B91C1C"))
            canvas.setFont("Helvetica-Bold", 8)
            canvas.drawCentredString(A4[0] / 2, 14 * mm, synthetic_banner)
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                            title=f"RAKSHAK audit report – {p.name}", author="RAKSHAK")
    W = A4[0] - 30 * mm
    S = []
    # 1. cover
    S += [Spacer(1, 30 * mm), Paragraph("RAKSHAK", st["title"]),
          Paragraph("Road Audit, Knowledge, Safety &amp; Highway Assurance Kernel", st["h2"]),
          Paragraph("THE ENGINEERING INTEGRITY LAYER FOR INDIA'S HIGHWAYS", st["small"]), Spacer(1, 14 * mm),
          Paragraph("DPR Engineering Verification &amp; Integrity Audit Report", st["h1"]),
          Paragraph(_esc(p.name), st["h2"]), Spacer(1, 6 * mm)]
    sev = Counter(f.severity for f in fs)
    S.append(_table([["Item", "Value"], ["Highway", p.highway_number or "—"], ["Project length", f"{p.length_km} km" if p.length_km else "—"],
                     ["Location", p.location or "—"], ["Documents examined", str(len(docs))],
                     ["Observations", f"{len(fs)} (Critical {sev['CRITICAL']}, Major {sev['MAJOR']}, Minor {sev['MINOR']}, Advisory {sev['ADVISORY']})"],
                     ["Validation run", f"#{run.id} completed {run.finished_at:%d %b %Y %H:%M} UTC" if run and run.finished_at else "not run"],
                     ["Report generated", f"{now} by {generated_by}"]], [45 * mm, W - 45 * mm], st))
    if synthetic_banner:
        S += [Spacer(1, 6 * mm), Paragraph(f"<font color='#B91C1C'><b>{synthetic_banner}</b></font>", st["body"])]
    S += [Spacer(1, 10 * mm), Paragraph("This report is produced by an automated, deterministic verification engine. Each observation "
                                         "cites the source document location it was derived from. Observations are classified as "
                                         "verified inconsistencies, potential non-compliance, missing evidence or anomalies requiring "
                                         "investigation; none of them is an allegation of wrongdoing.", st["small"]), PageBreak()]
    # 2-3 project info & scope
    S += [Paragraph("1. Project information", st["h1"]),
          Paragraph(_esc(p.description or "No description supplied."), st["body"]),
          Paragraph("2. Audit scope", st["h1"]),
          Paragraph("Automated extraction of DPR reports, technical schedules, cross-section schedules, presentations and cost/BOQ "
                    "workbooks; cross-document consistency of engineering parameters; table and BOQ arithmetic; independent quantity "
                    "reconstruction where cross-section inputs exist; rule-based checks against requirements stated in the contract "
                    "schedules and design files; revision and integrity screening. Engineering drawings are text-extracted only; "
                    "geometry was not measured from drawings.", st["body"])]
    # 4 documents
    S += [Paragraph("3. Documents processed", st["h1"])]
    rows = [["#", "Document", "Type", "Rev.", "Pages/ sheets", "Status", "SHA-256 (first 16)"]]
    for d in docs:
        rows.append([str(d.id), d.filename, TYPES.get(d.doc_type, TYPES["OTHER"]).label, d.revision_label or "—", str(d.page_count),
                     d.status, d.sha256[:16]])
    S.append(_table(rows, [8 * mm, 58 * mm, 34 * mm, 11 * mm, 14 * mm, 20 * mm, W - 145 * mm], st))
    # 5 methodology
    S += [Paragraph("4. Methodology", st["h1"])]
    for t in [
        "<b>Extraction.</b> PDF text and ruled tables (PyMuPDF; row/column structure and cell boxes preserved), spreadsheet values "
        "<i>and</i> formulas (openpyxl), presentation tables (python-pptx); scanned pages via offline OCR with a review queue. Every "
        "claim keeps document, page/cell, raw text, raw value, normalised value, unit, method and a heuristic confidence.",
        "<b>Cross-document comparison.</b> Claims are grouped by entity and parameter; values are unit-normalised and compared with "
        "rounding-aware tolerances. Multi-Source Engineering Contradiction Index MECI = max<sub>i&lt;j</sub> [d<sub>ij</sub>/(τ+ε)]·√(c<sub>i</sub>c<sub>j</sub>r<sub>i</sub>r<sub>j</sub>) ranks conflicts (heuristic, not a probability).",
        "<b>Arithmetic.</b> Chainage spans, row/table totals, BOQ amount = quantity × rate, abstract totals re-summed from their own "
        "SUM ranges, cost roll-ups re-computed using the basis written in each document's own labels.",
        "<b>Quantity reconstruction.</b> V = Σ (A<sub>i</sub>+A<sub>i+1</sub>)/2·(x<sub>i+1</sub>−x<sub>i</sub>) from cross-section areas, then BOQ "
        "reconciliation through the measurement-sheet chain; QDI = |Q<sub>b</sub>−Q<sub>r</sub>|/max(|Q<sub>b</sub>|,|Q<sub>r</sub>|).",
        "<b>Rules.</b> Requirement values are read from the project's own contract schedules/design files; code-edition currency is "
        "screened against a curated registry and never returns PASS.",
        "<b>Integrity.</b> Revision deltas (E<sub>Q</sub>, E<sub>N</sub>, SDFE), approval-evidence register, schedule-of-rates vintage, "
        "broken formula references, unsupported hard-coded factors. Exposure values are amounts needing justification, not losses."]:
        S.append(Paragraph(t, st["body"]))
    # 6 statistics
    S += [Paragraph("5. Processing statistics", st["h1"])]
    stats = run.stats if run else {}
    S.append(_table([["Metric", "Value"], ["Pages / sheets processed", str(sum(d.page_count for d in docs))],
                     ["Claims extracted", str(stats.get("claims", "—"))], ["Tables extracted", str(stats.get("tables", "—"))],
                     ["BOQ items", str(stats.get("boq_items", "—"))], ["Checks performed", str(stats.get("checks_performed", "—"))],
                     ["Check results by status", ", ".join(f"{k} {v}" for k, v in (stats.get("results_by_status") or {}).items())],
                     ["Provenance graph", f"{(stats.get('graph') or {}).get('nodes', '—')} nodes, {(stats.get('graph') or {}).get('edges', '—')} edges"],
                     ["Validation duration", f"{stats.get('duration_s', '—')} s"]], [60 * mm, W - 60 * mm], st))
    # 7 summary
    S += [Paragraph("6. Summary of findings", st["h1"])]
    cls = Counter(f.finding_class for f in fs)
    S.append(_table([["Severity", "Count"]] + [[k, str(sev[k])] for k in ("CRITICAL", "MAJOR", "MINOR", "ADVISORY")], [40 * mm, 25 * mm], st))
    S.append(Spacer(1, 3 * mm))
    S.append(_table([["Evidence class", "Count"]] + [[CLASS_LABEL.get(k, k), str(v)] for k, v in cls.items()], [70 * mm, 25 * mm], st))
    S.append(Spacer(1, 3 * mm))
    S.append(_table([["ID", "Severity", "Class", "Title", "Review"]] +
                    [[f.code, f.severity, CLASS_LABEL.get(f.finding_class, f.finding_class), f.title, f.reviewer_status] for f in fs],
                    [17 * mm, 17 * mm, 32 * mm, W - 92 * mm, 26 * mm], st))
    S.append(PageBreak())
    # 8-11 findings by severity
    sec = 7
    for sv, name in (("CRITICAL", "Critical findings"), ("MAJOR", "Major findings"), ("MINOR", "Minor findings"), ("ADVISORY", "Advisory observations")):
        S.append(Paragraph(f"{sec}. {name}", st["h1"]))
        sec += 1
        group = [f for f in fs if f.severity == sv]
        if not group:
            S.append(Paragraph("None.", st["body"]))
        for f in group:
            S.append(KeepTogether(_observation(f, doc_by_id, st, W)))
            S.append(Spacer(1, 4 * mm))
    # 12 technical validation
    S += [PageBreak(), Paragraph(f"{sec}. Technical validation (rule-based)", st["h1"])]
    sec += 1
    comp = [r for r in results if r.check_family == "COMPLIANCE"]
    if comp:
        S.append(_table([["Rule", "Subject", "Expected", "Actual", "Result"]] +
                        [[(r.details.get("rule") or {}).get("rule_key", ""), r.subject, r.details.get("expected", ""), r.details.get("actual", ""), r.status]
                         for r in comp[:80]], [32 * mm, 38 * mm, 40 * mm, W - 135 * mm, 25 * mm], st))
        S.append(Paragraph("PASS means the design value meets the requirement as stated in the submitted contract schedule/design file; "
                           "it does not certify compliance with the underlying IRC text, which RAKSHAK does not reproduce.", st["small"]))
    else:
        S.append(Paragraph("No rule-based results.", st["body"]))
    # 13 cross-document comparisons
    S += [Paragraph(f"{sec}. Cross-document comparisons", st["h1"])]
    sec += 1
    xd = [r for r in results if r.check_family == "CROSS_DOC" and r.status in ("CONSISTENT", "INCONSISTENT")]
    S.append(Paragraph(f"{sum(r.status == 'CONSISTENT' for r in xd)} parameters corroborated across sources; "
                       f"{sum(r.status == 'INCONSISTENT' for r in xd)} inconsistent.", st["body"]))
    S.append(_table([["Parameter", "Values (source)", "Status"]] +
                    [[r.subject, "; ".join(f"{s.get('display')} ({s.get('document')}, {s.get('location')})" for s in r.details.get("sources", [])[:4]), r.status]
                     for r in sorted(xd, key=lambda r: r.status != "INCONSISTENT")[:60]], [45 * mm, W - 70 * mm, 25 * mm], st))
    # 14 quantity reconstruction
    S += [Paragraph(f"{sec}. Quantity reconstruction", st["h1"])]
    sec += 1
    if not calcs:
        S.append(Paragraph("No reconstructable inputs were found (not applied).", st["body"]))
    for c in calcs:
        res = c.result or {}
        lines = [f"<b>{_esc(c.title)}</b>", f"Method: {_esc(c.method)}"]
        if "reconstructed_m3" in res:
            lines.append(f"Reconstructed: {res['reconstructed_m3']:,.2f} m³ from {c.inputs.get('sections')} sections "
                         f"({c.inputs.get('from')}–{c.inputs.get('to')}), intervals {c.inputs.get('intervals_m')}.")
            rec = res.get("boq_reconciliation")
            if rec:
                lines.append(f"BOQ items total {rec['boq_total_m3']:,.2f} m³; QDI {rec['qdi']:.2%}; documented additions "
                             f"{rec['documented_additions_m3']:,.2f} m³; unexplained residual {rec['unexplained_residual_m3']:,.2f} m³ → "
                             f"{'RECONCILED' if rec['reconciled'] else 'NOT RECONCILED'}.")
        if "q_alt_m3" in res:
            lines.append(f"Alternative-specification quantity {res['q_alt_m3']:,.2f} m³ (Δ {res['delta_m3']:+,.2f} m³, "
                         f"cost effect {fmt_inr(res['cost_effect_inr'])}).")
        if "SDFE" in res:
            lines.append(f"E_Q {fmt_inr(res['E_Q'])}, E_N {fmt_inr(res['E_N'])}, SDFE {res['SDFE']:.2%}.")
        for q in (c.qualifications or []) + (c.assumptions or []):
            lines.append(f"• {_esc(q)}")
        S.append(Paragraph("<br/>".join(lines), st["body"]))
        S.append(Spacer(1, 3 * mm))
    # 15 BOQ & cost
    S += [Paragraph(f"{sec}. BOQ and cost analysis", st["h1"])]
    sec += 1
    boq_r = [r for r in results if r.check_family in ("BOQ_ARITHMETIC", "COST_IDENTITY")]
    S.append(Paragraph(f"{len(boq_r)} BOQ/cost checks executed: " + ", ".join(f"{k} {v}" for k, v in Counter(r.status for r in boq_r).items()) + ".", st["body"]))
    for f in fs:
        if f.check_key.split(":")[0] in ("boq", "abstot", "abssay", "unit", "costid", "costsum", "boqneg", "boqzero"):
            S.append(Paragraph(f"• {f.code} — {_esc(f.title)}", st["body"]))
    # 16 integrity
    S += [Paragraph(f"{sec}. Integrity exceptions", st["h1"])]
    sec += 1
    for f in fs:
        if f.check_key.split(":")[0] in ("approval", "sor", "assume", "dup", "overlap", "refErr", "subestgap", "rev", "tcsrev", "claimrev", "boqrev"):
            S.append(Paragraph(f"• {f.code} [{f.category}] — {_esc(f.title)}", st["body"]))
    S.append(Paragraph("A missing approval reference means the approval was not found in the submitted material; it does not prove "
                       "that the approval does not exist.", st["small"]))
    # 17 evidence references
    S += [PageBreak(), Paragraph(f"{sec}. Evidence references", st["h1"])]
    sec += 1
    ev_rows = [["Finding", "Role", "Document", "Location", "Excerpt"]]
    for f in fs:
        for fe in f.evidence[:6]:
            er = fe.evidence_ref
            d = doc_by_id.get(er.document_id)
            ev_rows.append([f.code, fe.role, d.filename if d else "—", er.location_ref or (f"p.{er.page_no}" if er.page_no else "—"),
                            (er.excerpt or "")[:160]])
    S.append(_table(ev_rows, [16 * mm, 18 * mm, 40 * mm, 45 * mm, W - 119 * mm], st))
    # 18 reviewer decisions
    S += [Paragraph(f"{sec}. Reviewer decisions", st["h1"])]
    sec += 1
    if decisions:
        fmap = {f.id: f.code for f in fs}
        S.append(_table([["When", "Finding", "Reviewer", "From → To", "Comment"]] +
                        [[f"{d.created_at:%d %b %Y %H:%M}", fmap.get(d.finding_id, d.finding_id), d.reviewer_name, f"{d.previous_status} → {d.new_status}", d.comment or ""]
                         for d in decisions], [28 * mm, 18 * mm, 30 * mm, 38 * mm, W - 114 * mm], st))
    else:
        S.append(Paragraph("No reviewer decisions recorded yet — all observations are machine-generated and pending human review.", st["body"]))
    # 19 limitations
    S += [Paragraph(f"{sec}. Limitations and assumptions", st["h1"])]
    sec += 1
    for t in ["Extraction relies on the text layer and ruled tables of the submitted files; unusual layouts may be missed (recall is not 100%).",
              "Drawings are text-extracted only; no dimension is measured from drawing geometry.",
              "Requirement values are those stated in the project's own schedules/design files. IRC/MoRTH clause texts are not reproduced or independently verified.",
              "Confidence and reliability values are heuristic priors, not calibrated probabilities; MECI ranks conflicts for review.",
              "Financial 'exposure' denotes amounts whose basis needs justification; it is never a measured loss.",
              "Audit-log hash chaining evidences integrity of RAKSHAK's own records, not authenticity of the source documents."]:
        S.append(Paragraph(f"• {t}", st["body"]))
    # 20 appendix
    S += [Paragraph(f"{sec}. Appendix", st["h1"])]
    chain = verify_chain(db)
    S.append(_table([["Item", "Value"], ["Audit chain", f"{'valid' if chain['valid'] else 'BROKEN'} — {chain['events']} events, head {str(chain.get('head', ''))[:24]}…"],
                     ["Validation configuration", str(run.config if run else {})],
                     ["Module timings (s)", str((stats or {}).get("module_timings_s", {}))]], [45 * mm, W - 45 * mm], st))
    doc.build(S, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


def _observation(f: Finding, docs, st, W):
    out = [Paragraph(f"<font color='{SEV_COL[f.severity].hexval()}'><b>{f.code} · {f.severity}</b></font> — <b>{_esc(f.title)}</b>", st["body"]),
           Paragraph(f"<i>{CLASS_LABEL.get(f.finding_class, f.finding_class)} · {_esc(f.category)} · Review status: {f.reviewer_status}"
                     + (" · SYNTHETIC" if f.is_synthetic else "") + "</i>", st["small"])]
    src = [e for e in f.evidence if e.role in ("SOURCE_A", "SOURCE_B", "CALCULATION")][:4] or f.evidence[:2]
    rows = [["Source document", "Chapter / page / table / cell", "Extracted value", "Conflicting / expected value"]]
    cv = f.conflicting_values or []
    for i, e in enumerate(src):
        er = e.evidence_ref
        d = docs.get(er.document_id)
        val = cv[i].get("display") if i < len(cv) and isinstance(cv[i], dict) else (er.excerpt or "")[:90]
        other = cv[i + 1].get("display") if i + 1 < len(cv) and isinstance(cv[i + 1], dict) else ""
        rows.append([d.filename if d else "—", er.location_ref or (f"p.{er.page_no}" if er.page_no else "—"), val or "", other or ""])
    out.append(_table(rows, [42 * mm, 50 * mm, (W - 92 * mm) / 2, (W - 92 * mm) / 2], st))
    req = f.rule_ref.get("rule_key") + " — " + (f.rule_ref.get("review_status") or "") if f.rule_ref else "No codal requirement applied (document-consistency observation)."
    details = [["Observation", f.description], ["Why flagged", f.why_flagged or ""], ["Applicable requirement", req],
               ["Suggested action", f.suggested_action or ""]]
    if f.financial_exposure_inr:
        details.append(["Amount needing justification", fmt_inr(f.financial_exposure_inr) + " (not a loss)"])
    if f.missing_evidence:
        details.append(["Missing evidence", "; ".join(f.missing_evidence)])
    out.append(_table(details, [38 * mm, W - 38 * mm], st, header=False))
    return out
