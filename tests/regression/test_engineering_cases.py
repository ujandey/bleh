from datetime import datetime, timezone

import pytest

from app.core.config import get_settings
from app.models import BOQItem, Document, ExtractedClaim
from app.services.boq.audit import _duplicates
from app.services.revisions.compare import check_revisions
from app.services.risk.propagation import propagate
from app.services.validation.cross_doc import check_cross_document
from app.services.validation.structures import check_structures
from app.services.validation.types import ANOMALY, CheckOutput


def document(id, revision=None):
    return Document(id=id, filename=f"Schedule R{id}.pdf", title=f"Schedule R{id}", source_reliability=1,
                    doc_type="TECHNICAL_SCHEDULE", family_key="schedule", revision_label=revision,
                    created_at=datetime(2026,9,id,tzinfo=timezone.utc))


def claim(doc, entity, parameter, number, *, text=None, confidence=.95):
    return ExtractedClaim(document_id=doc, entity_key=entity, parameter=parameter, normalized_value=number,
                          normalized_unit="m", confidence=confidence, precision=0, value_text=text, raw_text=str(number),
                          page_no=1, location_ref="Page 1")


def item(doc, row, description, quantity):
    return BOQItem(document_id=doc, row=row, sheet="Abstract", item_code="", description=description, unit="m3",
                   quantity=quantity, rate=10, amount=quantity*10, cell_refs={"quantity":f"D{row}", "description":f"B{row}"})


def test_structure_match_detects_chainage_and_span_differences():
    docs = {i:document(i) for i in (1,2)}
    a, b = "structure:major_bridge:12500", "structure:major_bridge:12505"
    loc = [claim(1,a,"structure.chainage",12500),claim(2,b,"structure.chainage",12505)]
    spans = [claim(1,a,"structure.span_arrangement",120,text="3x40"),claim(2,b,"structure.span_arrangement",125,text="5x25")]
    matched = check_structures(loc + spans,docs,30)
    assert {f.check_key.split(":")[0] for f in matched.findings} == {"structloc","structspan"}
    assert all(len(f.evidence)==2 and f.finding_class==ANOMALY for f in matched.findings)
    assert matched.results[0].details["matched"] == 1
    assert check_structures(loc + spans,docs,2).findings[0].check_key.startswith("structunmatched")


def test_outside_tolerance_cannot_be_consistent_with_low_extraction_score():
    docs = {i:document(i) for i in (1,2)}
    claims = [claim(i,"project","project.design_length",number,confidence=.0001) for i,number in [(1,12500),(2,12501)]]
    settings = get_settings().model_copy(update={"meci_review_threshold": 1e9})
    out = check_cross_document(claims,docs,settings)
    assert out.results[0].status == "REVIEW_REQUIRED"
    claims[1].normalized_unit = "m3"
    assert check_cross_document(claims,docs,settings).results[0].status == "REVIEW_REQUIRED"


def test_duplicate_candidate_requires_same_unit_and_quantity():
    docs = {1:document(1)}
    a = item(1,2,"Compacted embankment fill",200)
    b = item(1,3,"Compacted embankment fill",200)
    c = item(1,4,"Drainage channels",200)
    c.unit = "m"
    out = CheckOutput()
    _duplicates(out,[a,b,c],docs,{(1,"Abstract"):1})
    assert len(out.findings) == 1
    assert out.findings[0].finding_class == ANOMALY
    assert len(out.findings[0].evidence) == 2


def test_unexplained_new_scope_and_numerical_revision_order():
    old, new = document(1,"R2"), document(2,"R10")
    outcome = check_revisions({1:old,2:new},[],
                              [item(1,2,"Compacted fill",100),item(2,2,"Compacted fill",105),
                               item(2,3,"New drainage channels",20)],{})
    alert = next(f for f in outcome.findings if f.check_key.endswith(":new"))
    assert alert.missing_evidence == ["change-of-scope approval reference"]
    assert alert.financial_exposure_inr == 200
    assert outcome.calculations[0]["result"]["E_Q"] == 50


def test_stable_risk_and_uncertainty_on_cyclic_graph():
    edge = lambda a,b: {"source_key":a,"target_key":b,"edge_type":"AFFECTS"}
    risks = propagate({"a":{},"b":{}}, [edge("a","b"),edge("b","a")], {"a":{"unc":1}}, alpha=.5)
    assert risks["a"]["unc"] == pytest.approx(4/3)
    assert risks["b"]["unc"] == pytest.approx(2/3)
    assert risks["b"]["err"] == 0
    assert risks["b"]["contributors"][0]["from"] == "a"
