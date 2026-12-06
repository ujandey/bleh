import os
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

import pytest

_ISOLATION = TemporaryDirectory(prefix="rakshak-tests-")
_root = Path(_ISOLATION.name)
os.environ["RAKSHAK_DATABASE_URL"] = os.environ.get(
    "RAKSHAK_TEST_DATABASE_URL", f"sqlite:///{(_root / 'test.db').as_posix()}"
)
os.environ["RAKSHAK_STORAGE_DIR"] = str(_root / "storage")
os.environ["RAKSHAK_CACHE_DIR"] = str(_root / "cache")
os.environ["RAKSHAK_OCR_ENGINE"] = "none"


def pytest_sessionfinish():
    if "app.database.session" in sys.modules:
        sys.modules["app.database.session"].engine.dispose()
    _ISOLATION.cleanup()

@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as api:
        yield api

@pytest.fixture
def operator():
    return {"X-Rakshak-User": "reviewer"}
