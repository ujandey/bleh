"""API flow: load sample -> findings -> decision with reason -> learning -> tamper -> exports -> custom rule -> upload safety."""
import io

import pytest
from fastapi.testclient import TestClient

from app.engine import store


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import app.api.routes_engine as routes
    from app.main import app

    tmp = tmp_path_factory.mktemp("engine")
    store._engines.clear()
    store.VAR = tmp
    routes.UPLOADS = tmp / "uploads"
    routes.LEDGER = routes.Ledger(tmp / "ledger.jsonl")
    with TestClient(app) as c:
        yield c


def test_full_review_flow(client):
    packs = client.get("/api/engine/packs").json()["packs"]
    assert {p["key"] for p in packs} >= {"clean", "moderate", "heavy"}
    run = client.post("/api/engine/runs", json={"pack": "moderate"}).json()
    assert run["mode"] == "Offline rules" and run["findings"] and run["synthetic_notice"]
    rid, f = run["run_id"], run["findings"][0]
    bad = client.post(f"/api/engine/runs/{rid}/findings/{f['finding_id']}/decision", json={"decision": "confirm", "reason": ""})
    assert bad.status_code == 422  # reason is mandatory
    ok = client.post(f"/api/engine/runs/{rid}/findings/{f['finding_id']}/decision", json={"decision": "confirm", "reason": "Checked against row"})
    assert ok.status_code == 200 and ok.json()["rule_history"] == {"confirmed": 1, "reviewed": 1}
    viewer = client.post(f"/api/engine/runs/{rid}/findings/{f['finding_id']}/decision", json={"decision": "dismiss", "reason": "nope"},
                         headers={"X-Rakshak-User": "viewer"})
    assert viewer.status_code == 403
    run2 = client.post("/api/engine/runs", json={"pack": "moderate"}).json()
    same = next(x for x in run2["findings"] if x["finding_id"] == f["finding_id"])
    assert same["confidence"] > f["confidence"]  # confirmation raised the rule's calibrated confidence
    assert run2["decisions"][0]["reason"] == "Checked against row"
    t = client.post(f"/api/engine/runs/{rid}/tamper").json()
    assert t["root_before"] != t["root_after"] and t["diverged"][0]["label"] == t["edited"]["label"]
    assert client.get(f"/api/engine/runs/{rid}/diff").json()["changed"]
    for fmt, magic in (("pdf", b"%PDF"), ("json", b"{"), ("csv", b"\xef\xbb\xbffinding_id")):
        r = client.get(f"/api/engine/runs/{rid}/export.{fmt}")
        assert r.status_code == 200 and r.content.startswith(magic)
    assert b"Checked against row" in client.get(f"/api/engine/runs/{rid}/export.csv").content
    led = client.get("/api/engine/ledger").json()
    assert led["valid"] and led["entries"]


def test_source_viewer(client):
    run = client.post("/api/engine/runs", json={"pack": "heavy"}).json()
    rid = run["run_id"]
    png = client.get(f"/api/engine/runs/{rid}/source", params={"document": "dpr_report.pdf", "page": 1})
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    rows = client.get(f"/api/engine/runs/{rid}/source", params={"document": "revised_estimate.xlsx", "sheet": "Revised BOQ", "row": 10}).json()
    assert any(r["cited"] for r in rows["rows"])
    assert client.get(f"/api/engine/runs/{rid}/source", params={"document": "../../etc/passwd", "page": 1}).status_code == 404


def test_custom_rule_roundtrip(client):
    run = client.post("/api/engine/runs", json={"pack": "clean"}).json()
    assert client.post("/api/engine/rules/parse", json={"text": "import os"}).status_code == 422
    parsed = client.post("/api/engine/rules/parse", json={"text": "carriageway width must be at least 10 m"}).json()["rule"]
    assert parsed["threshold"] == 10 and parsed["operator"] == ">="
    run2 = client.post(f"/api/engine/runs/{run['run_id']}/rules", json={"text": "carriageway width must be at least 10 m"}).json()
    assert [f["rule_id"] for f in run2["findings"]] == ["CUSTOM-RULE"]  # DPR states 7.5 m per direction


def test_upload_validation(client):
    r = client.post("/api/engine/upload", files=[("files", ("../../evil.exe", b"MZ", "application/octet-stream"))])
    assert r.status_code == 415
    r = client.post("/api/engine/upload", files=[("files", ("fake.pdf", b"not a pdf", "application/pdf"))])
    assert r.status_code == 415
    csv = "Item No,Description,Unit,Quantity,Rate,Amount\n1,Earthwork,cum,10,5,60\n".encode()
    r = client.post("/api/engine/upload", files=[("files", ("../boq.csv", io.BytesIO(csv), "text/csv"))])
    assert r.status_code == 200 and r.json()["findings"][0]["rule_id"] == "ARITH-LINE"


def test_unknown_run_and_pack(client):
    assert client.get("/api/engine/runs/nope").status_code == 404
    assert client.post("/api/engine/runs", json={"pack": "../x"}).status_code == 404


def test_escalation_case(client):
    d = client.get("/api/engine/escalation-case").json()
    assert round(d["escalation"] * 100, 1) == 70.9 and d["finding"]["severity"] == "HIGH"
