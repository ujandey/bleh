"""SHA-256 Merkle tree over pages and BOQ rows; proofs and divergence localisation.

leaf_i = H(0x00 || data_i); node = H(0x01 || left || right); an odd node is promoted unchanged.
Tamper-evident (detects change), not tamper-proof, and not a blockchain.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass


def h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def leaf_hash(data: str | bytes) -> str:
    return h(b"\x00" + (data.encode("utf-8") if isinstance(data, str) else data))


def _node(a: str, b: str) -> str:
    return h(b"\x01" + bytes.fromhex(a) + bytes.fromhex(b))


@dataclass
class MerkleTree:
    levels: list[list[str]]  # levels[0] = leaves

    @classmethod
    def build(cls, leaves: list[str]) -> "MerkleTree":
        if not leaves:
            return cls([[h(b"")]])
        levels = [list(leaves)]
        while len(levels[-1]) > 1:
            cur = levels[-1]
            nxt = [_node(cur[i], cur[i + 1]) if i + 1 < len(cur) else cur[i] for i in range(0, len(cur), 2)]
            levels.append(nxt)
        return cls(levels)

    @property
    def root(self) -> str:
        return self.levels[-1][0]

    def proof(self, index: int) -> list[tuple[str, str]]:
        """Sibling path [(side, hash)] from leaf to root; side is 'L' or 'R' for the sibling position."""
        path = []
        for level in self.levels[:-1]:
            sib = index ^ 1
            if sib < len(level):
                path.append(("L" if sib < index else "R", level[sib]))
            index //= 2
        return path


def verify_proof(leaf: str, proof: list[tuple[str, str]], root: str) -> bool:
    cur = leaf
    for side, sib in proof:
        cur = _node(sib, cur) if side == "L" else _node(cur, sib)
    return cur == root


def localise(a: MerkleTree, b: MerkleTree) -> list[int]:
    """Indices of differing leaves found by descending only into differing subtrees (same leaf count)."""
    if a.root == b.root:
        return []
    if len(a.levels[0]) != len(b.levels[0]):
        n = max(len(a.levels[0]), len(b.levels[0]))
        return [i for i in range(n) if i >= len(a.levels[0]) or i >= len(b.levels[0]) or a.levels[0][i] != b.levels[0][i]]
    top = len(a.levels) - 1
    frontier = [0]
    for lvl in range(top, 0, -1):
        nxt = []
        for i in frontier:
            for c in (2 * i, 2 * i + 1):
                if c < len(a.levels[lvl - 1]) and a.levels[lvl - 1][c] != b.levels[lvl - 1][c]:
                    nxt.append(c)
        frontier = nxt
    return frontier
