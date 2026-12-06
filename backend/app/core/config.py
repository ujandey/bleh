"""Central configuration. All values can be overridden with environment variables
(prefix ``RAKSHAK_``) or a ``.env`` file. No secrets are hard-coded."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]  # repository root (RAKSHAK/)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAKSHAK_", env_file=str(ROOT_DIR / ".env"), extra="ignore")

    app_name: str = "RAKSHAK"
    environment: str = "local"
    # SQLite is the zero-install default for the offline demo. Production: postgresql+psycopg://...
    database_url: str = f"sqlite:///{(ROOT_DIR / 'var' / 'rakshak.db').as_posix()}"
    storage_dir: Path = ROOT_DIR / "var" / "storage"
    cache_dir: Path = ROOT_DIR / "var" / "cache"
    knowledge_base_dir: Path = ROOT_DIR / "knowledge_base"
    frontend_dist: Path = ROOT_DIR / "frontend" / "dist"

    max_upload_mb: int = 1024
    allowed_extensions: tuple[str, ...] = (
        ".pdf", ".xlsx", ".xlsm", ".csv", ".docx", ".pptx", ".png", ".jpg", ".jpeg", ".kmz", ".kml",
    )

    # OCR: "rapidocr" (PaddleOCR models via ONNX runtime, offline) | "none"
    ocr_engine: str = "rapidocr"
    ocr_min_confidence: float = 0.80  # below this, OCR lines are queued for human review

    # LLM is optional and OFF by default. The core audit is fully deterministic.
    llm_provider: str = "none"  # none | anthropic
    llm_model: str = "claude-opus-5-5"
    llm_allow_external: bool = False  # must be explicitly enabled to send any text to a third party

    # Validation thresholds (all documented in documentation/validation_logic.md)
    meci_review_threshold: float = 1.0
    chainage_tolerance_m: float = 0.5
    structure_match_window_m: float = 30.0
    length_tolerance_m: float = 0.5
    cost_tolerance_inr: float = 1.0
    qdi_review_threshold: float = 0.02
    risk_damping: float = Field(default=0.85, ge=0, lt=1)

    # Demo users (role-based access in demo mode; see documentation/limitations.md)
    demo_mode: bool = True


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    s.cache_dir.mkdir(parents=True, exist_ok=True)
    if s.database_url.startswith("sqlite:///"):
        Path(s.database_url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
    return s
