"""5.10 Statistical screening: Benford's Law (screening signal only).

P(d) = log10(1 + 1/d), d = 1..9.  χ² = Σ (O_d − E_d)²/E_d, df = 8, critical 15.507 (α = 0.05).
Nigrini MAD = (1/9) Σ |p_d − P(d)|: <0.006 close, 0.006–0.012 acceptable, 0.012–0.015 marginal, >0.015 non-conformity.
Run only when n ≥ 100. A finding is raised only if χ² > critical AND MAD > 0.015.
Also: first-two-digits MAD (10..99) and a round-number spike detector (amounts divisible by 1000).
"""
from __future__ import annotations

import math

from app.engine.checks.base import make_finding
from app.engine.config import thresholds
from app.engine.models import Finding, Project, SourceRef

SCREENING_NOTE = "This is a screening signal that prioritises review, not evidence of wrongdoing."
BENFORD_P = [math.log10(1 + 1 / d) for d in range(1, 10)]


def first_digit(x: float) -> int | None:
    x = abs(x)
    if x == 0 or not math.isfinite(x):
        return None
    while x >= 10:
        x /= 10
    while x < 1:
        x *= 10
    return int(x)


def first_two(x: float) -> int | None:
    x = abs(x)
    if x < 10 or not math.isfinite(x):
        return None
    while x >= 100:
        x /= 10
    return int(x)


def mad_band(mad: float) -> str:
    if mad < 0.006:
        return "close conformity"
    if mad < 0.012:
        return "acceptable conformity"
    if mad <= 0.015:
        return "marginal conformity"
    return "non-conformity"


def benford_test(values: list[float]) -> dict:
    digits = [d for d in (first_digit(v) for v in values) if d]
    n = len(digits)
    obs = [digits.count(d) for d in range(1, 10)]
    exp = [n * p for p in BENFORD_P]
    chi2 = sum((o - e) ** 2 / e for o, e in zip(obs, exp)) if n else 0.0
    props = [o / n for o in obs] if n else [0.0] * 9
    mad = sum(abs(p - q) for p, q in zip(props, BENFORD_P)) / 9 if n else 0.0
    two = [d for d in (first_two(v) for v in values) if d]
    n2 = len(two)
    mad2 = (sum(abs(two.count(d) / n2 - math.log10(1 + 1 / d)) for d in range(10, 100)) / 90) if n2 else 0.0
    return {"n": n, "observed": obs, "expected": [round(e, 3) for e in exp], "observed_share": props,
            "expected_share": BENFORD_P, "chi2": chi2, "mad": mad, "band": mad_band(mad), "mad_first_two": mad2}


def round_spike(values: list[float], modulus: int = 1000) -> dict:
    ints = [v for v in values if abs(v) >= modulus]
    hits = [v for v in ints if abs(v - round(v)) < 1e-6 and round(v) % modulus == 0]
    expected = len(ints) / modulus
    ratio = (len(hits) / expected) if expected else 0.0
    return {"n": len(ints), "hits": len(hits), "expected": expected, "ratio": ratio}


class BenfordCheck:
    name = "benford"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        lines = [ln for ln in project.boq if ln.amount and ln.amount > 0]
        amounts = [ln.amount for ln in lines]  # type: ignore[misc]
        res = benford_test(amounts)
        spike = round_spike(amounts)
        res["round_spike"] = spike
        res["ran"] = res["n"] >= self.t["benford_min_n"]
        res["note"] = SCREENING_NOTE if res["ran"] else f"sample too small (n = {res['n']} < {self.t['benford_min_n']}) — test not run"
        project.meta["benford"] = res
        if not res["ran"]:
            return []
        out = []
        doc = lines[0].source.document if lines else "BOQ"
        prov = lines[0].source.provenance if lines else "SYNTHETIC"
        ref = SourceRef(document=doc, quote=f"{res['n']} BOQ line amounts", provenance=prov)
        if res["chi2"] > self.t["benford_chi2_crit"] and res["mad"] > self.t["benford_mad_nonconform"]:
            out.append(make_finding(
                "BENFORD", title=f"BOQ amounts deviate from Benford's Law ({res['band']})",
                explanation=f"First-digit distribution of {res['n']} amounts departs from the Benford expectation. {SCREENING_NOTE}",
                formula=(f"χ² = Σ(O−E)²/E = {res['chi2']:.2f} > 15.51 (df 8, α 0.05); "
                         f"MAD = (1/9)Σ|p_d − log10(1+1/d)| = {res['mad']:.4f} > 0.015"),
                evidence=[ref], location="pack:benford", line_key="benford", data={k: res[k] for k in ("observed", "expected", "chi2", "mad", "band")}))
        if spike["hits"] >= 5 and spike["ratio"] > self.t["round_spike_ratio"]:
            out.append(make_finding(
                "ROUND-SPIKE", title=f"{spike['hits']} BOQ amounts are exact multiples of ₹1,000",
                explanation=f"Round amounts appear {spike['ratio']:.0f}× more often than a uniform last-three-digit model predicts. {SCREENING_NOTE}",
                formula=f"observed {spike['hits']} vs expected n/1000 = {spike['expected']:.2f} → ratio {spike['ratio']:.1f} > {self.t['round_spike_ratio']}",
                evidence=[ref], location="pack:round", line_key="round-spike", data=spike))
        return out
