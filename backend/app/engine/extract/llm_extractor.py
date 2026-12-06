"""Optional LLM-assisted fact extraction (Anthropic API). Never required; never used on REAL data.

* Model: env ANTHROPIC_MODEL (default claude-opus-5-5); key: the SDK's normal credential resolution.
* Responses cached on disk by SHA-256 of (model, prompt) -> reproducible, fast, offline replays.
* Malformed JSON: retry once, then give up (the rule extractor already ran).
* Every returned fact must pass the grounding gate before any check sees it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Protocol

log = logging.getLogger("rakshak.engine.llm")
ATTRS = ["length", "total_project_cost", "sanctioned_cost", "carriageway_width", "design_speed", "row_width",
         "max_gradient", "min_radius", "thickness_bc", "thickness_dbm", "thickness_wmm", "thickness_gsb"]
SYSTEM = ("You extract numeric facts from one page of an Indian highway Detailed Project Report. Return ONLY a JSON array. "
          "Each element: {\"attribute\": one of " + json.dumps(ATTRS) + ", \"raw_number\": the number exactly as printed, "
          "\"unit\": the unit as printed, \"quote\": an exact verbatim substring of the page containing the number}. "
          "Do not compute, convert or infer values. If nothing applies, return [].")


class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class AnthropicClient:
    def __init__(self, model: str | None = None, timeout: float = 30.0):
        import anthropic

        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-opus-5-5")
        self.client = anthropic.Anthropic(timeout=timeout, max_retries=1)

    def complete(self, system: str, user: str) -> str:
        resp = self.client.messages.create(model=self.model, max_tokens=4000, system=system,
                                           output_config={"effort": "low"},
                                           messages=[{"role": "user", "content": user}])
        if resp.stop_reason == "refusal":
            return "[]"
        return "".join(b.text for b in resp.content if b.type == "text")


def available() -> bool:
    if os.environ.get("RAKSHAK_LLM_PROVIDER", "none").lower() != "anthropic":
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _parse(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text, re.S)
    data = json.loads(m.group(0) if m else text)
    if not isinstance(data, list):
        raise ValueError("not a list")
    return [d for d in data if isinstance(d, dict)]


def extract(pages: list[tuple[str, int, str]], client: LLMClient, cache_dir: Path, provenance: str) -> tuple[list[dict], dict]:
    """pages: (document, page_no, text). Returns (candidates, stats)."""
    if provenance == "REAL":
        raise PermissionError("LLM extraction is disabled for REAL (restricted) data")
    cache_dir.mkdir(parents=True, exist_ok=True)
    out, stats = [], {"pages": 0, "cache_hits": 0, "errors": 0}
    model = getattr(client, "model", type(client).__name__)
    for doc, no, text in pages:
        if not text.strip():
            continue
        stats["pages"] += 1
        user = f"Page {no} text:\n<<<\n{text[:12000]}\n>>>"
        key = hashlib.sha256(f"{model}|{SYSTEM}|{user}".encode()).hexdigest()
        cpath = cache_dir / f"{key}.json"
        items = None
        if cpath.exists():
            stats["cache_hits"] += 1
            items = json.loads(cpath.read_text(encoding="utf-8"))
        else:
            for attempt in range(2):
                try:
                    items = _parse(client.complete(SYSTEM, user))
                    cpath.write_text(json.dumps(items), encoding="utf-8")
                    break
                except Exception as e:  # malformed JSON / timeout / API error
                    log.warning("LLM extraction failed (page %s attempt %s): %s", no, attempt + 1, e)
                    items = None
            if items is None:
                stats["errors"] += 1
                continue
        for it in items:
            out.append({"entity": "project", "attribute": it.get("attribute"), "raw_number": it.get("raw_number"),
                        "unit_raw": it.get("unit"), "quote": it.get("quote"), "page": it.get("page", no), "document": doc,
                        "method": "llm", "provenance": provenance})
    return out, stats
