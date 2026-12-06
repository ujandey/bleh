"""Dependency-aware risk propagation (bounded, explainable).

    R(v) = U(v) + α · Σ_{u ∈ pred(v)} R(u) / indeg(v),     0 < α < 1

Normalising by in-degree and damping by α makes the operator a contraction (‖·‖∞ ≤ α < 1), so the
fixed point exists, is unique and R ≤ max U / (1 − α); cycles cannot cause infinite recursion and a
source is not counted repeatedly through parallel paths beyond its averaged share.

Two independent channels are propagated and never mixed:
  * error channel  — from verified inconsistencies / potential non-compliance
  * uncertainty channel — from missing evidence / unsupported assumptions
A missing value therefore never propagates as a confirmed engineering error.
"""
from __future__ import annotations

from collections import defaultdict

FLOW_EDGES = {"AFFECTS", "CONTRIBUTES_TO_COST"}
CLASS_CHANNEL = {"VERIFIED_INCONSISTENCY": ("err", 1.0), "POTENTIAL_NONCOMPLIANCE": ("err", 0.8),
                 "ANOMALY_REQUIRES_INVESTIGATION": ("unc", 0.6), "MISSING_EVIDENCE": ("unc", 0.5)}
SEV = {"CRITICAL": 1.0, "MAJOR": 0.75, "MINOR": 0.4, "ADVISORY": 0.2}


def propagate(nodes: dict[str, dict], edges: list[dict], seeds: dict[str, dict[str, float]], alpha: float = 0.85,
              iters: int = 200, tol: float = 1e-10) -> dict[str, dict]:
    """seeds: node_key -> {"err": u, "unc": u}. Returns node_key -> {err, unc, err_norm, unc_norm, contributors}."""
    preds: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        if e["edge_type"] in FLOW_EDGES and e["source_key"] in nodes and e["target_key"] in nodes:
            preds[e["target_key"]].append(e["source_key"])
    R = {k: {"err": seeds.get(k, {}).get("err", 0.0), "unc": seeds.get(k, {}).get("unc", 0.0)} for k in nodes}
    for _ in range(iters):
        delta = 0.0
        new = {}
        for v in nodes:
            ps = preds.get(v, [])
            agg = {"err": 0.0, "unc": 0.0}
            for u in ps:
                for ch in agg:
                    agg[ch] += R[u][ch]
            vals = {}
            for ch in ("err", "unc"):
                base = seeds.get(v, {}).get(ch, 0.0)
                vals[ch] = base + (alpha * agg[ch] / len(ps) if ps else 0.0)
                delta = max(delta, abs(vals[ch] - R[v][ch]))
            new[v] = vals
        R = new
        if delta < tol:
            break
    bound = 1.0 / (1.0 - alpha)
    out = {}
    for v, vals in R.items():
        if vals["err"] <= 1e-9 and vals["unc"] <= 1e-9:
            continue
        contrib = []
        for u in preds.get(v, []):
            for ch in ("err", "unc"):
                if R[u][ch] > 1e-9:
                    contrib.append({"from": u, "channel": ch, "share": alpha * R[u][ch] / len(preds[v])})
        contrib.sort(key=lambda c: -c["share"])
        out[v] = {"err": vals["err"], "unc": vals["unc"], "err_norm": min(1.0, vals["err"] / bound),
                  "unc_norm": min(1.0, vals["unc"] / bound), "own_err": seeds.get(v, {}).get("err", 0.0),
                  "own_unc": seeds.get(v, {}).get("unc", 0.0), "contributors": contrib[:5]}
    return out


def seeds_from_findings(findings: list, node_keys: set[str], affected_resolver) -> dict[str, dict[str, float]]:
    seeds: dict[str, dict[str, float]] = defaultdict(lambda: {"err": 0.0, "unc": 0.0})
    for f in findings:
        if not getattr(f, "is_active", True) or getattr(f, "reviewer_status", "NEW") in ("REJECTED", "RESOLVED"):
            continue
        ch, w = CLASS_CHANNEL.get(f.finding_class, ("unc", 0.5))
        u = w * SEV.get(f.severity, 0.4)
        for nk in affected_resolver(f):
            if nk in node_keys:
                seeds[nk][ch] = max(seeds[nk][ch], u)  # max, not sum: one issue per node is not double counted
    return dict(seeds)
