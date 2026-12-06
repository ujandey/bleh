"""Generator determinism, end-to-end pipeline, ARI ordering and the golden snapshot of the moderate pack."""
import hashlib
import json
from pathlib import Path

import pytest

from app.engine.pipeline import run_audit
from synth.generate import generate

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).with_name("golden_moderate.json")


def _digest(d: Path) -> dict:
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(d.iterdir())}


def test_generator_is_byte_identical(tmp_path):
    generate(tmp_path / "a", 5, "heavy")
    generate(tmp_path / "b", 5, "heavy")
    assert _digest(tmp_path / "a") == _digest(tmp_path / "b")
    generate(tmp_path / "c", 6, "heavy")
    assert _digest(tmp_path / "a") != _digest(tmp_path / "c")


def test_labels_validate(tmp_path):
    lab = generate(tmp_path, 9, "heavy")
    assert lab["synthetic"] is True and lab["anomalies"]
    for a in lab["anomalies"]:
        assert set(a) >= {"id", "type", "matches", "exposure_inr", "note"} and a["matches"]
        assert all(set(m) == {"rule_id", "location"} for m in a["matches"])


@pytest.fixture(scope="module")
def results():
    out = {}
    for prof in ("clean", "moderate", "heavy"):
        out[prof] = run_audit(ROOT / "samples" / prof)
    return out


def test_samples_run_fast_and_clean_is_clean(results):
    for prof, r in results.items():
        assert r["timings"]["total_ms"] < 10_000, prof
        assert not r["check_errors"]
    assert len(results["clean"]["findings"]) <= 2


def test_ari_ordering(results):
    assert results["clean"]["ari"] < results["moderate"]["ari"] < results["heavy"]["ari"]


def test_every_finding_is_evidenced(results):
    for f in results["heavy"]["findings"]:
        assert f["rule_id"] and f["explanation"] and f["formula"] and f["evidence"]
        assert f["cag_failure_mode"] and 0 < f["confidence"] < 1
        assert f["evidence"][0]["document"]
        assert "fraud" not in f["explanation"].lower() and "corrupt" not in f["explanation"].lower()


def test_golden_moderate(results):
    snap = sorted([f["rule_id"], f["location"], f["severity"], f["exposure_inr"]] for f in results["moderate"]["findings"])
    if not GOLDEN.exists():  # first run writes the snapshot; later changes must be deliberate (delete + regenerate)
        GOLDEN.write_text(json.dumps(snap, indent=1), encoding="utf-8")
    assert snap == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_tamper_localises_edited_row(results):
    from app.engine.tamper import tamper_test
    res = tamper_test(results["moderate"]["_project"])
    assert res["root_before"] != res["root_after"]
    assert res["diverged"] and res["diverged"][0]["label"] == res["edited"]["label"]
    assert res["proof_valid_before"] and not res["proof_valid_after"]
