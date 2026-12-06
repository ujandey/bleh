"""Append-only hash-chained ledger: entry_hash = H(prev_hash || root || timestamp || actor).

Stored as JSON lines. verify() recomputes the chain; any edited/removed/reordered entry breaks it.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

GENESIS = "0" * 64


def entry_hash(prev: str, root: str, ts: str, actor: str) -> str:
    return hashlib.sha256(f"{prev}|{root}|{ts}|{actor}".encode()).hexdigest()


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def append(self, root: str, actor: str, label: str, ts: str | None = None) -> dict:
        es = self.entries()
        prev = es[-1]["entry_hash"] if es else GENESIS
        ts = ts or datetime.now(timezone.utc).isoformat(timespec="seconds")
        e = {"seq": len(es) + 1, "prev_hash": prev, "root": root, "timestamp": ts, "actor": actor, "label": label,
             "entry_hash": entry_hash(prev, root, ts, actor)}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(e) + "\n")
        return e

    def verify(self) -> tuple[bool, int | None]:
        prev = GENESIS
        for e in self.entries():
            if e["prev_hash"] != prev or entry_hash(prev, e["root"], e["timestamp"], e["actor"]) != e["entry_hash"]:
                return False, e["seq"]
            prev = e["entry_hash"]
        return True, None
