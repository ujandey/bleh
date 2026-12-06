"""Playwright smoke test of the judge demo: load sample -> dashboard -> open finding -> dismiss with reason -> tamper -> export PDF."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.browser
def test_engine_demo_flow(tmp_path):
    if not (ROOT / "frontend/dist/index.html").is_file():
        pytest.skip("Build the frontend first")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), RAKSHAK_DATABASE_URL=f"sqlite:///{(tmp_path / 'e2e.db').as_posix()}",
               RAKSHAK_STORAGE_DIR=str(tmp_path / "storage"), RAKSHAK_CACHE_DIR=str(tmp_path / "cache"), RAKSHAK_ENGINE_VAR=str(tmp_path / "engine"))
    env.pop("RAKSHAK_REAL_PACK_DIR", None)
    with (tmp_path / "server.log").open("w") as log:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(240):
            try:
                if httpx.get(url + "/api/engine/packs", timeout=.5).is_success:
                    break
            except httpx.HTTPError:
                pass
            if proc.poll() is not None:
                pytest.fail((tmp_path / "server.log").read_text(errors="replace"))
            time.sleep(.25)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 720}, accept_downloads=True)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            t = time.perf_counter()
            page.goto(url)
            expect(page.get_by_test_id("load-sample")).to_be_enabled()
            assert time.perf_counter() - t < 5
            t = time.perf_counter()
            page.get_by_test_id("load-sample").click()
            expect(page.get_by_text("AUDIT RISK INDEX / 100")).to_be_visible(timeout=10_000)
            assert time.perf_counter() - t < 10
            expect(page.get_by_text("SYNTHETIC DATA.")).to_be_visible()
            page.get_by_role("tab", name="Findings queue", exact=False).click()
            first = page.get_by_test_id("finding-card").first
            first.click()
            expect(page.get_by_label("Formula with values")).to_be_visible()
            page.get_by_test_id("dismiss").click()
            expect(page.get_by_role("alert")).to_contain_text("reason is required")
            page.get_by_test_id("reason").fill("Checked against the cited row; explained by an approved revision")
            page.get_by_test_id("dismiss").click()
            expect(page.get_by_text("Last decision: dismiss")).to_be_visible()
            page.get_by_role("tab", name="Integrity").click()
            page.get_by_test_id("tamper").click()
            expect(page.get_by_text("Divergence localised to:")).to_be_visible()
            with page.expect_download() as dl:
                page.get_by_role("link", name="Export PDF").click()
            path = dl.value.path()
            assert Path(path).read_bytes()[:4] == b"%PDF"
            assert not errors, errors
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
