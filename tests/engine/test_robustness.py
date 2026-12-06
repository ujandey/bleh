"""Robustness: bad files, Indian formats, Devanagari, big PDFs, grounding gate, LLM failures, custom-rule safety."""
import json
import time

import fitz
import pytest
from openpyxl import Workbook

from app.engine.checks.custom_rules import RuleParseError, parse_rule
from app.engine.checks.spec import violates
from app.engine.extract import grounding
from app.engine.ingest.pack import PackError, load_pack
from app.engine.pipeline import run_project
from app.engine.provenance.ledger import Ledger


def _pdf(path, pages):
    doc = fitz.open()
    for text in pages:
        p = doc.new_page()
        if text:
            p.insert_text((50, 72), text, fontsize=10)
    doc.save(path)


def test_empty_and_corrupt_files_give_clean_errors(tmp_path):
    (tmp_path / "empty.pdf").write_bytes(b"")
    (tmp_path / "broken.xlsx").write_bytes(b"PK\x03\x04 not really a workbook")
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 garbage")
    p = load_pack(tmp_path)
    errs = {d.name: d.parse_error for d in p.documents}
    assert "empty" in errs["empty.pdf"]
    assert errs["broken.xlsx"].startswith("could not read workbook")
    assert errs["broken.pdf"]
    res = run_project(p)  # still runs end to end
    assert res["ari"] == 0


def test_empty_directory_is_a_pack_error(tmp_path):
    with pytest.raises(PackError):
        load_pack(tmp_path)
    with pytest.raises(PackError):
        load_pack(tmp_path / "missing")


def test_scanned_pdf_without_text_layer(tmp_path):
    _pdf(tmp_path / "scan.pdf", ["", ""])
    d = load_pack(tmp_path).documents[0]
    assert "no text layer" in d.parse_error and "OCR" in d.parse_error


def test_csv_indian_numbers_rupee_symbol_and_odd_headers(tmp_path):
    (tmp_path / "boq.csv").write_text(
        "Some title row,,,,,\nSl. No.,Item of Work,Unit,Qty.,Rate,Amount\n"
        '1.01,Earthwork,cum,"1,000.00","₹ 250","₹ 2,50,000.00"\n'
        '1.02,GSB,cum,"2,000",1850,"47,00,000"\n'
        ',Grand Total,,,,"49,60,000"\n', encoding="utf-8")
    p = load_pack(tmp_path)
    assert [ln.amount for ln in p.boq] == [250000.0, 4700000.0]
    res = run_project(p)
    # 2,000 × 1,850 = 37,00,000 ≠ 47,00,000 (residual 10 lakh > 0.5 %); the grand total equals the stated lines
    assert [(f["rule_id"], f["location"], f["exposure_inr"]) for f in res["findings"]] == [("ARITH-LINE", "1.02", 1_000_000.0)]


def test_merged_header_cells(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Bill of Quantities"])
    ws.append(["Item No", "Description", "Unit", "Quantity", "Rate", "Amount", ""])
    ws.merge_cells("F2:G2")
    ws.append(["1", "Excavation", "cum", 10, 5, 50])
    wb.save(tmp_path / "boq.xlsx")
    assert len(load_pack(tmp_path).boq) == 1


def test_devanagari_text_page(tmp_path):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 72), "Total length of the project: 12.500 km", fontsize=10)
    page.insert_text((50, 100), "सड़क निर्माण", fontsize=10)
    doc.save(tmp_path / "dpr.pdf")
    res = run_project(load_pack(tmp_path))
    assert any(f["attribute"] == "length" and f["value"] == 12.5 for f in res["facts"])


def test_300_page_pdf_is_fast(tmp_path):
    _pdf(tmp_path / "big.pdf", [f"Page {i} of the report. Design speed: 100 km/h" for i in range(300)])
    t = time.perf_counter()
    res = run_project(load_pack(tmp_path))
    assert res["documents"][0]["pages"] == 300
    assert time.perf_counter() - t < 20


PAGES = {1: "Total length of the project: 56.230 km\nDesign speed: 100 km/h"}


def test_grounding_accepts_verbatim_and_folds_formats():
    ok, _ = grounding.check({"quote": "total LENGTH of the project:  56.230 km", "page": 1, "raw_number": "56.230"}, PAGES)
    assert ok
    ok, _ = grounding.check({"quote": "Rs 1,25,000", "page": 1, "raw_number": "125000"}, {1: "cost Rs 125000 only"})
    assert ok


@pytest.mark.parametrize("cand,reason", [
    ({"quote": "Total length of the project: 99.000 km", "page": 1, "raw_number": "99"}, "quote not found"),
    ({"quote": "Design speed: 100 km/h", "page": 1, "raw_number": "120"}, "value does not appear"),
    ({"quote": "Design speed: 100 km/h", "page": 7, "raw_number": "100"}, "does not exist"),
    ({"quote": "", "page": 1, "raw_number": "100"}, "no supporting quote"),
])
def test_grounding_quarantines_hallucinations(cand, reason):
    ok, why = grounding.check(cand, PAGES)
    assert not ok and reason in why


class _Hallucinator:
    model = "mock-bad"

    def complete(self, system, user):
        return json.dumps([{"attribute": "length", "raw_number": "999", "unit": "km", "quote": "length 999 km"},
                           {"attribute": "design_speed", "raw_number": "100", "unit": "km/h", "quote": "Design speed: 100 km/h", "page": 9}])


class _Broken:
    model = "mock-broken"
    calls = 0

    def complete(self, system, user):
        type(self).calls += 1
        return "this is not json"


class _Timeout:
    model = "mock-timeout"

    def complete(self, system, user):
        raise TimeoutError("simulated LLM timeout")


def _dpr(tmp_path):
    _pdf(tmp_path / "dpr.pdf", ["Total length of the project: 56.230 km\nDesign speed: 100 km/h"])
    return load_pack(tmp_path)


def test_hallucinating_llm_fully_quarantined(tmp_path):
    res = run_project(_dpr(tmp_path), use_llm=True, llm_client=_Hallucinator(), cache_dir=tmp_path / "c")
    assert res["mode"] == "LLM-assisted"
    assert res["grounding"]["by_method"]["llm"] == 0
    assert all(f["method"] != "llm" for f in res["facts"])
    assert len([r for r in res["rejected_extractions"] if r["method"] == "llm"]) == 2


def test_malformed_json_retried_once_then_offline(tmp_path):
    _Broken.calls = 0
    res = run_project(_dpr(tmp_path), use_llm=True, llm_client=_Broken(), cache_dir=tmp_path / "c")
    assert _Broken.calls == 2 and res["llm"]["errors"] == 1
    assert any(f["attribute"] == "length" for f in res["facts"])  # rule extraction still delivered


def test_llm_timeout_falls_back(tmp_path):
    res = run_project(_dpr(tmp_path), use_llm=True, llm_client=_Timeout(), cache_dir=tmp_path / "c")
    assert res["llm"]["errors"] == 1 and len(res["facts"]) == 2


def test_missing_api_key_runs_offline(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    res = run_project(_dpr(tmp_path), use_llm=True)
    assert res["mode"] == "Offline rules" and "offline" in res["llm"]["skipped"]


def test_real_data_never_sent_to_llm(tmp_path):
    p = _dpr(tmp_path)
    p.provenance = "REAL"
    res = run_project(p, use_llm=True, llm_client=_Hallucinator())
    assert res["mode"] == "Offline rules" and "never sent" in res["llm"]["skipped"]


def test_custom_rule_parsing():
    r = parse_rule("carriageway width must be at least 10 m")
    assert (r.attribute, r.operator, r.threshold, r.unit, r.origin) == ("carriageway_width", ">=", 10.0, "m", "custom")
    r = parse_rule("Maximum gradient must be no more than 3 %")
    assert (r.attribute, r.operator, r.threshold) == ("max_gradient", "<=", 3.0)
    r = parse_rule("design speed between 100 and 80 km/h")
    assert (r.operator, r.threshold, r.threshold_high) == ("between", 80.0, 100.0)
    assert violates(r, 60) and not violates(r, 90)


@pytest.mark.parametrize("text", ["", "carriageway width must be nice", "the moon must be at least 3 m",
                                  "carriageway width at least 10 km/h", "__import__('os').system('rm -rf /')",
                                  "design speed >= 80 km/h; DROP TABLE rules", "x" * 500, "eval(1) gradient at most 3 %"])
def test_custom_rule_rejects_malformed_and_malicious(text):
    with pytest.raises(RuleParseError):
        parse_rule(text)


def test_ledger_chain_detects_tampering(tmp_path):
    led = Ledger(tmp_path / "ledger.jsonl")
    for i in range(3):
        led.append("ab" * 32, "reviewer", f"v{i}", ts=f"2026-01-0{i + 1}T00:00:00+00:00")
    assert led.verify() == (True, None)
    lines = (tmp_path / "ledger.jsonl").read_text().splitlines()
    e = json.loads(lines[1])
    e["root"] = "cd" * 32
    lines[1] = json.dumps(e)
    (tmp_path / "ledger.jsonl").write_text("\n".join(lines) + "\n")
    assert led.verify() == (False, 2)
