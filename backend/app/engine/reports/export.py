"""Audit report export: JSON, CSV and PDF (findings, evidence, formulas, reviewer decisions, methodology, limitations)."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

METHODOLOGY = [
    "Deterministic checks (BOQ arithmetic, rate benchmarking, cross-document contradictions, duplicates and chainage overlaps, "
    "change-order integrity, cost-per-km escalation, mandatory content, standards applicability, Benford screening, "
    "specification limits, tender integrity, quantity plausibility) run on facts extracted from the submitted documents.",
    "Optional LLM extraction is accepted only if the quoted text is found on the cited page and the value appears in the quote.",
    "Audit Risk Index = 100·(1 − Π(1 − s_i·c_i)) after collapsing findings on the same line item; a relative triage score, "
    "not a probability of corruption. Exposure-at-risk takes the maximum per line item across rules, never the sum.",
    "Rule confidence is updated from reviewer decisions with a Beta(2,2) prior: c = (2 + confirmed)/(4 + reviewed).",
]
LIMITATIONS = [
    "The tool flags potential irregularities for review; human reviewers decide. No finding is an allegation of wrongdoing.",
    "Benchmark rates, standards edition dates and specification limits shipped with the tool are ILLUSTRATIVE and must be "
    "replaced with official SOR / IRC / MoRTH sources before use.",
    "Benford and round-number tests are screening signals that prioritise review, not evidence of wrongdoing.",
    "Provenance hashing is tamper-evident (detects change), not tamper-proof, and not a blockchain.",
    "Thresholds are configurable heuristics. Synthetic benchmark results are not real-world performance.",
]


def to_json(res: dict, decisions: list[dict]) -> bytes:
    body = {k: v for k, v in res.items() if not k.startswith("_") and k != "graph"}
    body["decisions"] = decisions
    body["methodology"] = METHODOLOGY
    body["limitations"] = LIMITATIONS
    body["exported_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return json.dumps(body, indent=1, default=str).encode("utf-8")


def _latest(decisions: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for d in decisions:
        out[d["finding_id"]] = d
    return out


def to_csv(res: dict, decisions: list[dict]) -> bytes:
    latest = _latest(decisions)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["finding_id", "rule_id", "severity", "title", "formula", "exposure_inr", "confidence", "priority",
                "evidence", "provenance", "cag_failure_mode", "decision", "reason", "reviewer"])
    for f in res["findings"]:
        d = latest.get(f["finding_id"], {})
        ev = " | ".join(_ev(e) for e in f["evidence"])
        w.writerow([f["finding_id"], f["rule_id"], f["severity"], f["title"], f["formula"], f["exposure_inr"],
                    round(f["confidence"], 3), round(f["priority"], 3), ev, "/".join(f["provenance"]), f["cag_failure_mode"],
                    d.get("decision", "pending"), d.get("reason", ""), d.get("reviewer", "")])
    return buf.getvalue().encode("utf-8-sig")


def _ev(e: dict) -> str:
    parts = [e["document"]]
    for k, fmt in (("page", "p.{}"), ("sheet", "sheet {}"), ("row", "row {}"), ("cell", "{}")):
        if e.get(k) is not None:
            parts.append(fmt.format(e[k]))
    return ", ".join(parts) + (f" — “{e['quote'][:90]}”" if e.get("quote") else "") + f" [{e.get('provenance', '')}]"


def to_pdf(res: dict, decisions: list[dict]) -> bytes:
    latest = _latest(decisions)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm,
                            title="RAKSHAK audit report", author="RAKSHAK", invariant=1)
    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["BodyText"], fontSize=8, leading=10)
    p = lambda t, st=small: Paragraph(escape(str(t)).replace("₹", "Rs ").replace("≤", "<=").replace("≥", ">="), st)  # noqa: E731
    proj = res["project"]
    story = [Paragraph("RAKSHAK – DPR audit report", ss["Title"]), p(proj["name"], ss["Heading3"])]
    if res.get("synthetic_notice"):
        story.append(p("NOTICE: " + res["synthetic_notice"], ParagraphStyle("warn", parent=small, textColor=colors.HexColor("#9a3412"), fontSize=10)))
    else:
        story.append(p("Data provenance: REAL (restricted). Findings are potential discrepancies for review, hand-verified against the source pages before use."))
    story += [Spacer(1, 4 * mm), Table([
        ["Audit Risk Index", f"{res['ari']:.1f} / 100 – {res['ari_note']}"],
        ["Exposure at risk", f"Rs {res['exposure_inr']:,.0f} (max per line item across rules)"],
        ["Findings", ", ".join(f"{k}: {v}" for k, v in sorted(res["by_severity"].items())) or "none"],
        ["Extraction mode", f"{res['mode']}; grounding acceptance {res['grounding']['acceptance_rate']}"],
        ["Documents", "; ".join(f"{d['name']} ({d['pages']} p.)" for d in res["documents"])],
    ], colWidths=[40 * mm, 140 * mm], style=TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8), ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                                                       ("VALIGN", (0, 0), (-1, -1), "TOP")]))]
    story += [Spacer(1, 5 * mm), p("Findings (ordered by review priority)", ss["Heading2"])]
    rows = [[p("Rule / severity"), p("Finding, formula and evidence"), p("Exposure (Rs)"), p("Decision")]]
    for f in res["findings"]:
        d = latest.get(f["finding_id"], {})
        text = (f"<b>{escape(f['title'])}</b><br/>{escape(f['explanation'])}<br/><font face='Courier'>{escape(f['formula'])}</font><br/>"
                + "<br/>".join("Evidence: " + escape(_ev(e)) for e in f["evidence"]))
        rows.append([p(f"{f['rule_id']}\n{f['severity']}\nc={f['confidence']:.2f}"),
                     Paragraph(text.replace("₹", "Rs ").replace("≤", "<=").replace("≥", ">="), small),
                     p(f"{f['exposure_inr']:,.0f}" if f["exposure_inr"] else "—"),
                     p(f"{d.get('decision', 'pending')}\n{d.get('reason', '')}")])
    story.append(Table(rows, colWidths=[28 * mm, 112 * mm, 20 * mm, 22 * mm], repeatRows=1,
                       style=TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                         ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0"))])))
    story += [Spacer(1, 5 * mm), p("Methodology", ss["Heading2"])] + [p("• " + m) for m in METHODOLOGY]
    story += [Spacer(1, 3 * mm), p("Limitations", ss["Heading2"])] + [p("• " + m) for m in LIMITATIONS]
    doc.build(story)
    return buf.getvalue()
