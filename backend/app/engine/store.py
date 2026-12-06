"""Reviewer decisions (SQLite via SQLAlchemy Core) and the provenance ledger location."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, Text, create_engine, select

ROOT = Path(__file__).resolve().parents[3]
VAR = Path(os.environ.get("RAKSHAK_ENGINE_VAR") or ROOT / "var")
meta = MetaData()
decisions = Table(
    "engine_decisions", meta,
    Column("id", Integer, primary_key=True),
    Column("pack_key", String(200), nullable=False, index=True),
    Column("finding_id", String(80), nullable=False, index=True),
    Column("rule_id", String(40), nullable=False, index=True),
    Column("decision", String(20), nullable=False),  # confirm | dismiss | escalate
    Column("reason", Text, nullable=False),
    Column("reviewer", String(80), nullable=False),
    Column("at", DateTime(timezone=True), nullable=False),
)
_engines: dict[str, object] = {}


def engine(path: Path | None = None):
    path = path or VAR / "engine.sqlite"
    key = str(path)
    if key not in _engines:
        path.parent.mkdir(parents=True, exist_ok=True)
        e = create_engine(f"sqlite:///{path.as_posix()}", future=True)
        meta.create_all(e)
        _engines[key] = e
    return _engines[key]


def record(pack_key: str, finding_id: str, rule_id: str, decision: str, reason: str, reviewer: str, path: Path | None = None) -> dict:
    row = {"pack_key": pack_key, "finding_id": finding_id, "rule_id": rule_id, "decision": decision, "reason": reason,
           "reviewer": reviewer, "at": datetime.now(timezone.utc)}
    with engine(path).begin() as c:
        c.execute(decisions.insert().values(**row))
    return {**row, "at": row["at"].isoformat(timespec="seconds")}


def for_pack(pack_key: str, path: Path | None = None) -> list[dict]:
    with engine(path).connect() as c:
        rows = c.execute(select(decisions).where(decisions.c.pack_key == pack_key).order_by(decisions.c.id)).mappings().all()
    return [{**dict(r), "at": r["at"].isoformat(timespec="seconds") if r["at"] else None} for r in rows]


def rule_stats(path: Path | None = None) -> dict[str, dict[str, int]]:
    """Latest decision per (pack, finding) counts once. confirmed = confirm; reviewed = confirm + dismiss."""
    with engine(path).connect() as c:
        rows = c.execute(select(decisions.c.pack_key, decisions.c.finding_id, decisions.c.rule_id, decisions.c.decision)
                         .order_by(decisions.c.id)).all()
    latest = {}
    for pk, fid, rid, dec in rows:
        latest[(pk, fid)] = (rid, dec)
    out: dict[str, dict[str, int]] = {}
    for rid, dec in latest.values():
        s = out.setdefault(rid, {"confirmed": 0, "reviewed": 0})
        if dec in ("confirm", "dismiss"):
            s["reviewed"] += 1
            s["confirmed"] += dec == "confirm"
    return out
