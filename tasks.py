"""Cross-platform task runner (the Makefile calls this). Usage: python tasks.py <setup|demo|test|eval|e2e|samples|real>

  setup    install Python + frontend dependencies, build the UI, apply migrations
  demo     start the app on http://127.0.0.1:8000 (open it and click "Load sample DPR")
  test     unit + property + golden + API + robustness tests (no browser)
  eval     synthetic benchmark (train seed 1, held-out seeds 101-110) -> evaluation/RESULTS.md
  e2e      Playwright browser tests (needs: python -m playwright install chromium)
  samples  regenerate samples/clean|moderate|heavy (seed 11, byte-identical)
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable
NPM = "npm.cmd" if os.name == "nt" else "npm"
ENV = dict(os.environ, PYTHONPATH=str(ROOT / "backend"))


def run(*cmd: str, **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=kw.pop("cwd", ROOT), env=ENV, **kw)
    if r.returncode:
        sys.exit(r.returncode)


def setup() -> None:
    run(PY, "-m", "pip", "install", "-r", "backend/requirements-dev.txt")
    run(NPM, "--prefix", "frontend", "ci")
    run(NPM, "--prefix", "frontend", "run", "build")
    run(PY, "-m", "alembic", "upgrade", "head")


def demo() -> None:
    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        run(NPM, "--prefix", "frontend", "run", "build")
    run(PY, "-m", "alembic", "upgrade", "head")
    print("\n  RAKSHAK is starting: open http://127.0.0.1:8000 and click 'Load sample DPR'\n", flush=True)
    run(PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000", "--workers", "1")


def test() -> None:
    run(PY, "-m", "pytest", "-q", "-m", "not browser")


def e2e() -> None:
    run(PY, "-m", "pytest", "-q", "-m", "browser")


def eval_() -> None:
    run(PY, "evaluation/run_eval.py")


def samples() -> None:
    run(PY, "synth/generate.py", "--out", "samples", "--seed", "11")


if __name__ == "__main__":
    tasks = {"setup": setup, "demo": demo, "test": test, "e2e": e2e, "eval": eval_, "samples": samples}
    if len(sys.argv) != 2 or sys.argv[1] not in tasks:
        print(__doc__)
        sys.exit(2)
    tasks[sys.argv[1]]()
