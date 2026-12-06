import os
import subprocess
import sys
import time
from pathlib import Path

import fitz
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from scripts.seed_demo import fixtures

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.browser
def test_reviewer_browser_workflow(tmp_path):
    if not (ROOT / "frontend/dist/index.html").is_file():
        pytest.skip("Build the frontend first")
    with sync_playwright() as pw:
        executable = Path(pw.chromium.executable_path)
        edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        if not executable.is_file() and not edge.is_file():
            pytest.skip("Install Chromium via playwright install chromium")
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"),
                   RAKSHAK_DATABASE_URL=f"sqlite:///{(tmp_path / 'browser.db').as_posix()}",
                   RAKSHAK_STORAGE_DIR=str(tmp_path / "storage"), RAKSHAK_CACHE_DIR=str(tmp_path / "cache"))
        with (tmp_path / "server.log").open("w") as log:
            process = subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port)],
                                       cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            for _ in range(240):
                try:
                    if httpx.get(url + "/api/health",timeout=.5).is_success:
                        break
                except httpx.HTTPError:
                    pass
                if process.poll() is not None:
                    pytest.fail((tmp_path/"server.log").read_text(errors="replace"))
                time.sleep(.25)
            else:
                pytest.fail("Server startup exceeded 60 seconds")
            browser = pw.chromium.launch(executable_path=str(executable if executable.is_file() else edge))
            page = browser.new_page(viewport={"width":1440,"height":1000},accept_downloads=True)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url + "/#/workspace")
            expect(page.get_by_role("heading",name="The engineering integrity layer for India’s highways.")).to_be_visible()
            page.get_by_role("button",name="Start new DPR audit").click()
            page.get_by_label("Project name").fill("Browser audit")
            page.get_by_label("Synthetic demonstration").check()
            page.get_by_role("button",name="Create project").click()
            page.get_by_label("Project documents").set_input_files(fixtures(tmp_path))
            page.get_by_role("button",name="Upload documents").click()
            expect(page.get_by_text(" · Queued",exact=False).first).to_be_visible()
            expect(page.get_by_text("PROCESSED",exact=True)).to_have_count(4,timeout=30000)
            page.get_by_role("link",name="Overview",exact=True).click()
            expect(page.get_by_role("heading",name="Project overview")).to_be_visible()
            expect(page.get_by_text("COMPLETED",exact=True)).to_be_visible(timeout=30000)
            archive = os.environ.get("RAKSHAK_SCREENSHOTS")
            if archive:
                Path(archive).mkdir(parents=True,exist_ok=True)
                page.screenshot(path=Path(archive)/"synthetic-overview.png",full_page=True)
            page.get_by_role("link",name="Findings & review").click()
            page.get_by_role("button",name="Design length of project highway",exact=False).first.click()
            dialog = page.get_by_role("dialog")
            expect(dialog.get_by_role("heading",name="Source evidence")).to_be_visible()
            dialog.locator(".evidence button").first.click()
            expect(page.get_by_role("img",name="Source page 1")).to_be_visible()
            page.get_by_role("img",name="Source page 1").evaluate("(image) => image.decode()")
            page.get_by_role("button",name="Back to observation").click()
            page.get_by_label("Review status",exact=True).select_option("CONFIRMED")
            page.get_by_label("Reviewer comment").fill("Verified both controlled source extracts.")
            page.get_by_role("button",name="Save decision").click()
            expect(dialog.get_by_text("Verified both controlled source extracts.",exact=False).last).to_be_visible()
            page.get_by_role("button",name="Close",exact=True).click()
            page.get_by_role("link",name="Audit report").click()
            with page.expect_download() as result:
                page.get_by_role("link",name="Export PDF").click()
            target = tmp_path / "report.pdf"
            result.value.save_as(target)
            with fitz.open(target) as report:
                assert "Browser audit" in report[0].get_text()
            assert errors == []
            browser.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
