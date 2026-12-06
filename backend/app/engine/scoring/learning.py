"""5.17 Learning from reviewer decisions: Beta–Bernoulli precision per rule.

c_rule = (α + confirmed)/(α + β + reviewed), weak prior α = β = 2; escalations count as neither.
Calibrated confidence c_i = base_confidence · c_rule / prior_mean, clipped to (0, 1).
"""
from __future__ import annotations

ALPHA = 2.0
BETA = 2.0


def rule_precision(confirmed: int, reviewed: int, alpha: float = ALPHA, beta: float = BETA) -> float:
    if confirmed < 0 or reviewed < confirmed:
        raise ValueError("need 0 <= confirmed <= reviewed")
    return (alpha + confirmed) / (alpha + beta + reviewed)


def calibrate(base_confidence: float, confirmed: int, reviewed: int) -> float:
    prior_mean = ALPHA / (ALPHA + BETA)
    c = base_confidence * rule_precision(confirmed, reviewed) / prior_mean
    return min(0.99, max(0.01, c))
