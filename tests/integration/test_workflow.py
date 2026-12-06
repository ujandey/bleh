import time

import fitz

from scripts.seed_demo import fixtures


def wait_for_audit(client, project):
    for _ in range(180):
        jobs = client.get(f"/api/projects/{project}/jobs").json()
        if jobs and jobs[0]["type"] == "VALIDATE" and jobs[0]["status"] in ("COMPLETED", "FAILED"):
            assert jobs[0]["status"] == "COMPLETED", jobs[0]
            return
        time.sleep(0.1)
    raise AssertionError("Validation did not finish")


def test_fixture_bytes_are_reproducible(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    assert [p.read_bytes() for p in fixtures(first)] == [p.read_bytes() for p in fixtures(second)]


def test_full_audit(client, operator, tmp_path):
    created = client.post("/api/projects", json={"name": "Synthetic integration", "is_synthetic":True}, headers=operator)
    assert created.status_code == 201, created.text
    project = created.json()["id"]
    base = f"/api/projects/{project}"
    paths = fixtures(tmp_path)
    batch = [("files", (p.name, p.read_bytes())) for p in paths]
    r = client.post(base + "/documents", files=batch, headers=operator)
    assert r.status_code == 202, r.text
    assert all(x["accepted"] for x in r.json()["results"])
    wait_for_audit(client, project)
    dash = client.get(base + "/dashboard").json()
    assert dash["documents"]["processed"] == 4
    assert dash["last_run"]["status"] == "COMPLETED", dash["last_run"]
    assert dash["claims"] >= 8
    findings = client.get(base + "/findings").json()
    discrepancy = next(f for f in findings if f["check_family"] == "xdoc" and "length" in f["title"].lower())
    detail = client.get(f"/api/findings/{discrepancy['id']}").json()
    assert len(detail["evidence"]) >= 2
    for evidence in detail["evidence"]:
        assert evidence["page_no"] == 1
        res = client.get(f"/api/documents/{evidence['document_id']}/pages/1/image")
        assert res.status_code == 200 and res.content.startswith(b"\x89PNG")
    matrix = client.get(base + "/crossdoc").json()["rows"]
    assert any(r["status"] == "INCONSISTENT" for r in matrix)
    assert any(r["status"] == "CONSISTENT" for r in matrix)
    assert client.get(base + "/graph").json()["edges"]
    items = client.get(base + "/boq-items").json()
    assert [(i["arithmetic_status"], i["computed_amount"]) for i in items] == [
        ("FAIL", 175000), ("PASS", 60000), ("NOT_ENOUGH_DATA", 0)
    ]
    assert client.get(base + "/calculations").json()
    review_path = f"/api/findings/{discrepancy['id']}/review"
    assert client.post(review_path, json={"status": "CONFIRMED"}).status_code == 403
    confirmed = client.post(review_path, json={"status":"CONFIRMED","comment":"Checked both source pages."}, headers=operator)
    assert confirmed.json()["decisions"][0]["to"] == "CONFIRMED"
    assert client.get(f"/api/findings/{discrepancy['id']}").json()["reviewer_status"] == "CONFIRMED"
    queued = client.post(base + "/validate", headers=operator)
    assert queued.json()["queued"]
    wait_for_audit(client, project)
    assert client.get(f"/api/findings/{discrepancy['id']}").json()["reviewer_status"] == "CONFIRMED"
    dupe = client.post(base + "/documents", files=[batch[0]], headers=operator).json()["results"][0]
    assert dupe["duplicate_of"]
    assert client.get("/api/audit/verify").json()["valid"]
    response = client.get(base + "/report.pdf")
    with fitz.open(stream=response.content, filetype="pdf") as report:
        extracted = "".join(page.get_text() for page in report)
        assert "Synthetic integration" in extracted
        assert "Checked both source pages" in extracted
    removed = client.delete(base, headers={"X-Rakshak-User":"admin"})
    assert removed.status_code == 200, removed.text
    assert removed.json()["files_removed"] == 4
    assert client.get(base).status_code == 404


def test_bad_uploads_and_browser_boundary(client, operator):
    project = client.post("/api/projects", json={"name":"Upload validation"}, headers=operator).json()["id"]
    bad = [("files", ("unknown.exe", b"bad")), ("files", ("empty.csv", b"")), ("files", ("broken.pdf", b"not a pdf"))]
    result = client.post(f"/api/projects/{project}/documents", files=bad, headers=operator).json()
    assert all(not r["accepted"] for r in result["results"])
    assert client.get("/api/projects", headers={"Host":"outside.invalid"}).status_code == 400
    assert client.post("/api/projects", headers={**operator, "Origin":"https://outside.invalid"}, json={"name":"Cross origin"}).status_code == 403


def test_numbered_revision_order_independent_of_upload_order(client, operator, tmp_path):
    project = client.post("/api/projects", json={"name":"Revision ordering"}, headers=operator).json()["id"]
    base = f"/api/projects/{project}"
    batch = []
    for revision, length in [(10, "12.600"), (2,"12.500")]:
        with fitz.open() as pdf:
            pdf.new_page().insert_text((50,60), f"Design length is {length} km")
            batch.append(("files", (f"Draft DPR Main Report R{revision}.pdf", pdf.tobytes())))
    result = client.post(base + "/documents", files=batch, headers=operator).json()
    wait_for_audit(client, project)
    newest, earliest = [r["document"]["id"] for r in result["results"]]
    metadata = client.get(f"/api/documents/{newest}").json()
    assert metadata["revisions"][0]["supersedes_document_id"] == earliest
    assert {c["document_id"]:c["validation_status"] for c in client.get(base+"/claims").json()} == {
        newest:"SINGLE_SOURCE", earliest:"SUPERSEDED",
    }
