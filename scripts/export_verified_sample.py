"""Validate the NH-753B demo references and save the restricted package locally."""
import argparse
import json
import re
from pathlib import Path

import fitz
import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8000")
    parser.add_argument("--project-id",type=int,required=True)
    parser.add_argument("--verification-file",type=Path,
                        default=ROOT / "submissions" / "restricted" / "verification_inputs.json",
                        help="Local JSON containing finding_prefix and sources keyed by document filename")
    args = parser.parse_args()
    verification = json.loads(args.verification_file.read_text(encoding="utf-8"))
    finding_prefix = verification["finding_prefix"]
    expected_sources = verification["sources"]
    out = ROOT / "submissions" / "restricted"
    out.mkdir(parents=True,exist_ok=True)
    base = f"/api/projects/{args.project_id}"
    with httpx.Client(base_url=args.url,timeout=180) as client:
        def get(path):
            response = client.get(path)
            response.raise_for_status()
            return response

        dashboard = get(base + "/dashboard").json()
        assert not dashboard["project"]["is_synthetic"]
        documents = get(base + "/documents").json()
        observations = get(base + "/findings").json()
        selected = next(f for f in observations if f["title"].startswith(finding_prefix))
        finding = get(f"/api/findings/{selected['id']}").json()
        checks = []
        for source in finding["evidence"]:
            document_id, page = source["document_id"], source["page_no"]
            if not document_id or not page:
                continue
            entry = next(d for d in documents if d["id"] == document_id)
            expected = expected_sources.get(entry["filename"])
            if not expected:
                continue
            document = get(f"/api/documents/{document_id}/file").content
            with fitz.open(stream=document,filetype="pdf") as pdf:
                original = pdf[page-1]
                text = re.sub(r"\s+","",original.get_text())
                assert all(value in text for value in expected), source
            params = "?zoom=1.2"
            if source["bbox"]:
                params += "&highlight=" + ",".join(map(str,source["bbox"]))
            raster = get(f"/api/documents/{document_id}/pages/{page}/image" + params)
            (out / f"evidence-{document_id}-page-{page}.png").write_bytes(raster.content)
            page_data = get(f"/api/documents/{document_id}/pages/{page}").json()
            rows = [row for table in page_data["tables"] for row in table["rows"]
                    if all(value in re.sub(r"\s+","",str(row)) for value in expected)]
            assert rows, (entry["filename"],expected)
            checks.append({"source":entry["filename"],"page":page,"expected":expected,
                           "actual_table_row":rows[0],"reference":source["location_ref"]})
        assert {check["source"] for check in checks} == set(expected_sources), checks
        report = get(base + "/report.pdf").content
        with fitz.open(stream=report,filetype="pdf") as doc:
            assert any(selected["code"] in page.get_text() for page in doc)
            print(f"Verified PDF contains {len(doc)} pages and {selected['code']}.")
        (out / "nh753b_audit_report.pdf").write_bytes(report)
        (out / "verified_observation.json").write_text(json.dumps(
            {"source_checks":checks,"observation":finding,"run":dashboard},indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
        rows = ["# NH-753B restricted dataset inventory", "",
                "Document | Format | Pages / sheets | Revision | Document class | Claims | Tables",
                "--- | --- | ---: | --- | --- | ---: | ---:"]
        for d in documents:
            summary = d["summary"]
            rows.append(f'{d["filename"]} | {d["file_format"]} | {d["page_count"]} | {d["revision_label"] or "Unspecified"}'
                        f' | {d["doc_type_label"]} | {summary.get("claims",0)} | {summary.get("tables",0)}')
        rows += ["","The principal relationships cover Schedule B and the standalone TCS schedule, the DPR and design reports, and the BOQ abstract and measurement worksheets.",
                 "", f'Manually inspect {selected["code"]}, {finding["title"]}. The JSON pairs the reported comparison with verified original PDF pages and extracted table rows.']
        (out / "dataset_inventory.md").write_text("\n".join(rows)+"\n",encoding="utf-8")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width":1440,"height":1000})
        page.goto(args.url + f"/#/{args.project_id}/dashboard")
        page.get_by_role("heading",name="Project overview").wait_for()
        page.get_by_role("button",name="All findings").wait_for()
        page.get_by_text("COMPLETED",exact=True).wait_for()
        page.screenshot(path=out/"nh753b-dashboard.png",full_page=True)
        page.get_by_role("link",name="Findings & review").click()
        page.get_by_label("Search observations").fill(finding_prefix)
        page.get_by_role("button",name=finding_prefix,exact=False).first.click()
        page.get_by_role("heading",name="Source evidence").wait_for()
        page.screenshot(path=out/"nh753b-verified-observation.png",full_page=True)
        browser.close()


if __name__ == "__main__":
    main()
