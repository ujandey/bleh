"""Tamper test and version diff built on the Merkle structure.

tamper_test: copy the BOQ leaves of the current estimate, change one number in the copy, rebuild the tree, and
localise the divergent leaf by descending only into subtrees whose hashes differ. The original is untouched.
version_diff: leaf-level diff between the sanctioned (v1) and reported (v2) BOQ keyed by item code.
"""
from __future__ import annotations

from app.engine.models import BOQLine, Project
from app.engine.provenance.merkle import MerkleTree, leaf_hash, localise, verify_proof


def row_data(ln: BOQLine) -> str:
    return f"{ln.item_code}|{ln.description}|{ln.unit}|{ln.quantity}|{ln.rate}|{ln.amount}"


def tamper_test(project: Project, index: int | None = None, delta: float = 1.0) -> dict:
    lines = project.boq
    if not lines:
        return {"error": "no BOQ rows to tamper with"}
    labels = [f"{ln.source.document} · {ln.source.sheet} row {ln.source.row} (item {ln.item_code})" for ln in lines]
    leaves = [leaf_hash(row_data(ln)) for ln in lines]
    before = MerkleTree.build(leaves)
    i = index if index is not None else max(range(len(lines)), key=lambda k: (lines[k].amount or 0))
    edited = lines[i].model_copy(update={"amount": (lines[i].amount or 0) + delta})
    leaves2 = list(leaves)
    leaves2[i] = leaf_hash(row_data(edited))
    after = MerkleTree.build(leaves2)
    found = localise(before, after)
    proof = before.proof(i)
    return {
        "document": lines[i].source.document, "leaves": len(leaves),
        "edited": {"index": i, "label": labels[i], "field": "amount", "before": lines[i].amount, "after": edited.amount},
        "root_before": before.root, "root_after": after.root,
        "diverged": [{"index": k, "label": labels[k], "leaf_before": leaves[k], "leaf_after": leaves2[k]} for k in found],
        "proof_path_length": len(proof), "proof": [{"side": s, "hash": h} for s, h in proof],
        "proof_valid_before": verify_proof(leaves[i], proof, before.root),
        "proof_valid_after": verify_proof(leaves[i], proof, after.root),  # original row no longer proves membership
        "note": "Tamper-evident (detects change), not tamper-proof, and not a blockchain. The original pack was not modified.",
    }


def version_diff(project: Project) -> dict:
    if not project.original_boq:
        return {"error": "no sanctioned (v1) BOQ in this pack"}
    v1 = {ln.item_code: ln for ln in project.original_boq}
    v2 = {ln.item_code: ln for ln in project.boq}
    t1 = MerkleTree.build([leaf_hash(row_data(v1[k])) for k in sorted(v1)])
    t2 = MerkleTree.build([leaf_hash(row_data(v2[k])) for k in sorted(v2)])
    changed, added, removed = [], [], []
    for k in sorted(set(v1) | set(v2)):
        a, b = v1.get(k), v2.get(k)
        if a and not b:
            removed.append({"item": k, "description": a.description})
        elif b and not a:
            added.append({"item": k, "description": b.description, "amount": b.amount, "row": b.source.row})
        elif leaf_hash(row_data(a)) != leaf_hash(row_data(b)):  # type: ignore[arg-type]
            fields = {f: [getattr(a, f), getattr(b, f)] for f in ("description", "unit", "quantity", "rate", "amount")
                      if getattr(a, f) != getattr(b, f)}
            changed.append({"item": k, "fields": fields, "row_v1": a.source.row, "row_v2": b.source.row})  # type: ignore[union-attr]
    return {"root_v1": t1.root, "root_v2": t2.root, "v1_rows": len(v1), "v2_rows": len(v2),
            "changed": changed, "added": added, "removed": removed}
