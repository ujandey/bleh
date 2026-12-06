"""Hash-linked audit log:  H_t = SHA256(H_{t-1} || canonical_json(Event_t)).

This gives *tamper evidence inside the application database*: editing or deleting any past event
breaks every later hash. It does NOT prove the uploaded source documents are authentic — it only
proves what the application recorded and when.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import AuditEvent

GENESIS = "0" * 64


def canonical(event_type: str, actor: str, project_id: int | None, payload: dict[str, Any], seq: int) -> str:
    return json.dumps(
        {"seq": seq, "type": event_type, "actor": actor, "project_id": project_id, "payload": payload},
        sort_keys=True, separators=(",", ":"), default=str,
    )


def chain_hash(prev_hash: str, body: str) -> str:
    return hashlib.sha256((prev_hash + body).encode("utf-8")).hexdigest()


def record_event(db: Session, event_type: str, payload: dict[str, Any] | None = None, *,
                 actor: str = "system", project_id: int | None = None, commit: bool = True) -> AuditEvent:
    payload = payload or {}
    # The lock must cover the caller's transaction, including commit=False.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE audit_events IN SHARE ROW EXCLUSIVE MODE"))
    else:
        db.execute(text("UPDATE audit_events SET seq = seq WHERE 1 = 0"))
    last = db.execute(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1)).scalar_one_or_none()
    seq = (last.seq + 1) if last else 1
    prev = last.hash if last else GENESIS
    body = canonical(event_type, actor, project_id, payload, seq)
    ev = AuditEvent(seq=seq, project_id=project_id, event_type=event_type, actor=actor, payload=payload,
                    prev_hash=prev, hash=chain_hash(prev, body))
    db.add(ev)
    if commit:
        db.commit()
    else:
        db.flush()
    return ev


def verify_chain(db: Session) -> dict[str, Any]:
    events = db.execute(select(AuditEvent).order_by(AuditEvent.seq)).scalars().all()
    prev = GENESIS
    for i, ev in enumerate(events):
        expected_seq = i + 1
        body = canonical(ev.event_type, ev.actor, ev.project_id, ev.payload, ev.seq)
        if ev.seq != expected_seq:
            return {"valid": False, "events": len(events), "broken_at_seq": ev.seq, "reason": "sequence gap"}
        if ev.prev_hash != prev:
            return {"valid": False, "events": len(events), "broken_at_seq": ev.seq, "reason": "prev_hash mismatch"}
        if chain_hash(prev, body) != ev.hash:
            return {"valid": False, "events": len(events), "broken_at_seq": ev.seq, "reason": "hash mismatch"}
        prev = ev.hash
    return {"valid": True, "events": len(events), "head": prev}


def count_events(db: Session) -> int:
    return db.execute(select(func.count(AuditEvent.id))).scalar_one()
