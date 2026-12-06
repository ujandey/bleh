"""5.3 Rate benchmarking (padding detector).

Indexed benchmark  r_b' = r_b · CPI_t / CPI_base
Deviation          d = (r − r_b')/r_b'          flagged if |d| > θ (default 20 %)
Robust z (≥5 comparables, Iglewicz–Hoaglin)   z = 0.6745 (r − median)/MAD, flagged if |z| > 3.5
Exposure           max(0, r − r_b')·q
Default (rate_combine = "and"): flagged if |d| > θ and, when ≥5 comparables exist, |z| > 3.5 as well
(two independent benchmarks must agree). rate_combine = "or" flags if either fires (evaluated as an ablation). Items without a benchmark are 'unbenchmarked' and never flagged.
"""
from __future__ import annotations

import statistics

from app.engine.checks.base import inr, make_finding
from app.engine.config import sor, thresholds
from app.engine.models import Finding, Project, SourceRef


def indexed_benchmark(rate: float, cpi_t: float, cpi_base: float) -> float:
    return rate * cpi_t / cpi_base


def deviation(r: float, rb: float) -> float:
    return (r - rb) / rb


def robust_z(r: float, comparables: list[float]) -> float | None:
    """0.6745·(r − median)/MAD; None when MAD = 0 or fewer than 2 values."""
    if len(comparables) < 2:
        return None
    med = statistics.median(comparables)
    mad = statistics.median([abs(x - med) for x in comparables])
    if mad == 0:
        return None
    return 0.6745 * (r - med) / mad


class RateCheck:
    name = "rates"

    def __init__(self, overrides: dict | None = None, year: int | None = None):
        self.t = thresholds(overrides)
        self.year = year

    def run(self, project: Project) -> list[Finding]:
        data = sor()
        cpi = data["cpi"]
        base = cpi["index"][str(cpi["base_year"])]
        year = self.year or (project.milestone_date.year if project.milestone_date else cpi["base_year"])
        cpi_t = cpi["index"].get(str(year), cpi["index"][max(cpi["index"])])
        catalogue = {it["code"]: it for it in data["items"]}
        out: list[Finding] = []
        unbenchmarked = 0
        for ln in project.boq:
            item = catalogue.get(ln.sor_code or "")
            if item is None or ln.rate is None or item["unit"].lower() != ln.unit.lower():
                unbenchmarked += 1
                continue
            rb = indexed_benchmark(item["rate"], cpi_t, base)
            d = deviation(ln.rate, rb)
            comps = [indexed_benchmark(c, cpi_t, base) for c in item.get("comparable_rates", [])]
            z = robust_z(ln.rate, comps) if len(comps) >= self.t["rate_min_comparables"] else None
            dev_flag = abs(d) > self.t["rate_deviation"]
            z_flag = z is not None and abs(z) > self.t["rate_robust_z"]
            if self.t.get("rate_combine", "and") == "or":
                flagged = dev_flag or z_flag
            else:  # default: when comparables exist both benchmarks must agree (see METHODS.md, eval ablation)
                flagged = dev_flag and (z is None or z_flag)
            if not flagged:
                continue
            q = ln.quantity or 0.0
            exposure = max(0.0, ln.rate - rb) * q
            bench_ref = SourceRef(document="illustrative_sor.json", cell=item["code"],
                                  quote=f"{item['description']} — {inr(item['rate'])}/{item['unit']} (base {cpi['base_year']}) "
                                        "ILLUSTRATIVE – replace with official SOR", provenance="SYNTHETIC")
            zs = f"; robust z = 0.6745·({ln.rate:,.2f} − median)/MAD = {z:.2f} (|z| > {self.t['rate_robust_z']})" if z is not None else ""
            direction = "above" if d > 0 else "below"
            out.append(make_finding(
                "RATE-DEV", title=f"Rate {abs(d):.0%} {direction} benchmark for item {ln.item_code}",
                explanation=(f"Quoted rate {inr(ln.rate)}/{ln.unit} vs indexed benchmark {inr(rb)}/{ln.unit}. "
                             "Benchmarks are ILLUSTRATIVE – replace with official SOR."),
                formula=(f"d = (r − r_b)/r_b = ({ln.rate:,.2f} − {rb:,.2f})/{rb:,.2f} = {d:+.3f} (θ = {self.t['rate_deviation']:.2f})"
                         f"{zs}; exposure = max(0, r − r_b)·q = {inr(exposure)}"),
                evidence=[ln.source, bench_ref], location=ln.item_code, exposure=exposure, line_key=ln.line_id,
                data={"rate": ln.rate, "benchmark": rb, "deviation": d, "robust_z": z,
                      "nearest_comparables": sorted(comps, key=lambda c: abs(c - ln.rate))[:3],
                      "cpi_year": year}))
        project.meta["unbenchmarked_items"] = unbenchmarked
        return out
