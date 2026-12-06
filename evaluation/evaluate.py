"""Evaluate a seeded synthetic project using hand-authored fixture expectations."""
import argparse
import json
import sys
from pathlib import Path

import fitz
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.database.session import SessionLocal
from app.models import BOQItem, Calculation, Document, ExtractedClaim, Finding, GraphEdge, Project, ValidationRun
from app.services.extraction.vocab import param_meta


EXPECTED = {
    "Draft DPR Main Report R1.pdf": (12500, 35, 1500),
    "Schedule B R1.pdf": (12550, 50, 1500),
    "Schedule A R1.pdf": (12550, 50, 1500),
}
PARAMETERS = ("project.design_length", "pavement.mcw_flexible.design_traffic", "road.service_road.total_length")
CASES = {
    "design_length": True, "design_traffic": True, "service_road_length": False,
    "wrong_boq_amount": True, "correct_boq_amount": False, "missing_boq_amount": False,
}


def score(actual, expected):
    tp, fp, fn = len(actual & expected), len(actual - expected), len(expected - actual)
    return {"matches": tp, "extra": fp, "missed": fn, "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None}


def evaluate():
    with SessionLocal() as db:
        p = db.scalar(select(Project).where(Project.is_synthetic.is_(True)))
        if p is None:
            raise ValueError("Seed the synthetic project first.")
        docs = {d.id:d for d in db.scalars(select(Document).where(Document.project_id == p.id))}
        if len(docs) != 4:
            raise ValueError("The evaluation requires the four-document controlled fixture in a clean project.")
        claims = list(db.scalars(select(ExtractedClaim).where(ExtractedClaim.project_id == p.id)))
        expected = {(name, 1, field, value) for name, values in EXPECTED.items() for field, value in zip(PARAMETERS,values)}
        extracted = {(docs[c.document_id].filename, c.page_no,c.parameter,c.normalized_value) for c in claims
                     if docs[c.document_id].file_format == "pdf"}
        observations = list(db.scalars(select(Finding).where(Finding.project_id == p.id, Finding.is_active.is_(True))))
        prefixes = {"design_length": "xdoc:project:project.design_length",
                    "design_traffic": "xdoc:project:pavement.mcw_flexible.design_traffic",
                    "service_road_length": "xdoc:project:road.service_road.total_length"}
        detected = {case for case, key in prefixes.items() if any(f.check_key == key for f in observations)}
        items = {item.row:item for item in db.scalars(select(BOQItem).where(BOQItem.project_id == p.id))}
        for row, name in enumerate(("wrong_boq_amount", "correct_boq_amount", "missing_boq_amount"), 2):
            if items[row].arithmetic_status == "FAIL":
                detected.add(name)
        links = list(db.scalars(select(GraphEdge).where(GraphEdge.project_id == p.id)))
        evidence_checks = []
        for c in claims:
            source = docs[c.document_id]
            if source.filename not in EXPECTED or c.parameter not in PARAMETERS:
                continue
            with fitz.open(source.storage_path) as pdf:
                page = pdf[c.page_no-1]
                phrase = {"project.design_length":"Design length", "pavement.mcw_flexible.design_traffic":"Design traffic",
                          "road.service_road.total_length":"Service Road"}[c.parameter]
                evidence_checks.append(c.page_no == 1 and bool(page.search_for(phrase)))
        recon = db.scalar(select(Calculation).where(Calculation.project_id == p.id, Calculation.calc_type == "EARTHWORK_TRAPEZOIDAL"))
        run = db.scalar(select(ValidationRun).where(ValidationRun.project_id == p.id).order_by(ValidationRun.id.desc()))
        expected_signals = {k for k,v in CASES.items() if v}
        direct = {case for case, field in zip(prefixes, PARAMETERS) if len({c.normalized_value for c in claims if c.parameter == field}) > 1}
        direct |= {name for row,name in enumerate(("wrong_boq_amount","correct_boq_amount","missing_boq_amount"),2)
                   if items[row].amount is not None and abs(items[row].quantity * items[row].rate - items[row].amount) > 1}
        return {
            "dataset": "Controlled synthetic fixtures only. This is not a field accuracy estimate.",
            "ground_truth": [{"document": n, "page": pn, "parameter": param_meta(f)["name"], "expected": v,
                              "actual": [t[3] for t in sorted(extracted) if t[:3] == (n,pn,f)]} for n,pn,f,v in sorted(expected)],
            "extraction": score(extracted, expected),
            "synthetic_entity_labels": score({(c.parameter,c.entity_key) for c in claims if c.parameter in PARAMETERS},
                                             {(parameter,"project") for parameter in PARAMETERS}),
            "discrepancy_detection": score(detected, expected_signals),
            "false_positive_rate": len(detected - expected_signals) / sum(not v for v in CASES.values()),
            "evidence_page_checks": {"passed": sum(evidence_checks), "total": len(evidence_checks)},
            "quantity_m3": {"expected": 6000, "actual": recon.result["reconstructed_m3"] if recon else None},
            "boq_computed_inr": {"expected": [175000,60000,0], "actual": [items[r].computed_amount for r in (2,3,4)]},
            "processing": {"ingest_seconds": sum((d.processed_at-d.created_at).total_seconds() for d in docs.values() if d.processed_at),
                           "validation_seconds": run.stats["duration_s"]},
            "baseline": {"direct_comparison": score(direct, expected_signals),
                         "basic_search": {"source_passes":sum(evidence_checks), "queries":len(evidence_checks),
                                          "dependency_edges":0},
                         "rule_only_checks_on_cross_document_cases": 0,
                         "provenance": {"source_edges": sum(e.edge_type == "EXTRACTED_FROM" for e in links),
                                        "dependency_edges":sum(e.edge_type in ("AFFECTS","CONTRIBUTES_TO_COST") for e in links)}},
            "human_review_agreement": None,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    output = json.dumps(evaluate(),indent=2,ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n",encoding="utf-8")
    else:
        print(output)
