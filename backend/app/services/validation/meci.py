"""Multi-Source Engineering Contradiction Index (MECI) — a product-specific heuristic, not an
established statistic.

    d_ij  = |x_i - x_j| / max(|x_i|, |x_j|, eps)
    MECI  = max_{i<j}  [ d_ij / (tau_ij + eps) ] * sqrt(c_i c_j r_i r_j)

tau_ij is the *relative* tolerance for the pair. It is rounding-aware: two printed values agree if
they differ by no more than half of the sum of their printed rounding steps, plus any configured
engineering tolerance:  tau_ij = (abs_tol + (p_i + p_j)/2) / max(|x_i|, |x_j|, eps).

c (extraction confidence) and r (source reliability) are heuristic priors in [0, 1]; MECI is a
ranking aid for reviewers, not a probability. MECI >= threshold (default 1) => human review.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import combinations

EPS = 1e-9


@dataclass
class Obs:
    value: float
    confidence: float
    reliability: float
    precision: float = 0.0
    ref: object = None  # opaque pointer back to the claim


@dataclass
class PairResult:
    i: int
    j: int
    d: float
    tau: float
    abs_diff: float
    abs_tol: float
    weight: float
    score: float
    within_tolerance: bool


def pair(a: Obs, b: Obs, abs_tol: float = 0.0) -> PairResult:
    denom = max(abs(a.value), abs(b.value), EPS)
    diff = abs(a.value - b.value)
    d = diff / denom
    tol_abs = abs_tol + (max(a.precision, 0.0) + max(b.precision, 0.0)) / 2.0
    tau = tol_abs / denom
    weight = math.sqrt(max(a.confidence, 0) * max(b.confidence, 0) * max(a.reliability, 0) * max(b.reliability, 0))
    within = diff <= tol_abs + 1e-9 * denom
    score = 0.0 if within else (d / (tau + EPS)) * weight
    return PairResult(0, 0, d, tau, diff, tol_abs, weight, score, within)


def meci(obs: list[Obs], abs_tol: float = 0.0, cap: float = 1e6) -> tuple[float, list[PairResult]]:
    """Return (MECI, all pairwise results sorted by score desc). Single observation -> 0."""
    results = []
    for (i, a), (j, b) in combinations(enumerate(obs), 2):
        r = pair(a, b, abs_tol)
        r.i, r.j = i, j
        results.append(r)
    results.sort(key=lambda r: r.score, reverse=True)
    top = min(results[0].score, cap) if results else 0.0
    return top, results


def qdi(q_boq: float, q_recon: float) -> float:
    """Quantity Reconstruction Discrepancy Index."""
    return abs(q_boq - q_recon) / max(abs(q_boq), abs(q_recon), EPS)
