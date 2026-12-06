"""Loads the engine's data files (rules, thresholds, SOR, standards, CAG modes) once per process."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"


def _load(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


@lru_cache
def rules_config() -> dict[str, Any]:
    return _load("rules_config.json")


@lru_cache
def sor() -> dict[str, Any]:
    return _load("illustrative_sor.json")


@lru_cache
def standards() -> dict[str, Any]:
    return _load("standards_versions.json")


@lru_cache
def cag() -> dict[str, Any]:
    return _load("cag_failure_modes.json")


@lru_cache
def spec_rules_raw() -> dict[str, Any]:
    return _load("spec_rules.json")


def thresholds(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    t = dict(rules_config()["thresholds"])
    if overrides:
        t.update(overrides)
    return t


def rule(rule_id: str) -> dict[str, Any]:
    return rules_config()["rules"][rule_id]
