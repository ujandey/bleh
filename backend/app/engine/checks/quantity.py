"""5.16 Quantity plausibility and reconstruction.

Geometry from the DPR typical cross-section (TCS) schedule: types k with paved width W_k, granular width G_k,
length L_k; layer thicknesses t_j (mm). Per-km coefficients a_jk:
    bituminous volume  a_jk = 1000·W_k·t_j/1000      granular volume  a_jk = 1000·G_k·t_j/1000
    prime coat area    a_jk = 1000·W_k                tack coat area   a_jk = 1000·W_k
    edge-line marking  a_jk = 4000 (2 carriageways × 2 edges; makes the per-type lengths identifiable)
Expected quantity x̂_j = Σ_k a_jk L_k; flagged if |q_j − x̂_j|/x̂_j > tol_j (default 10 %).
Reconstruction: solve min ‖D(A x − b)‖² s.t. x ≥ 0 (scipy.optimize.nnls, rows scaled by D = 1/b_j) for the km of
each cross-section type implied by the BOQ, and compare Σx with the stated length.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy.optimize import nnls

from app.engine.checks.base import make_finding
from app.engine.config import thresholds
from app.engine.models import Finding, Project, SourceRef

LAYERS = {"bc": ("paved", "thickness_bc"), "dbm": ("paved", "thickness_dbm"), "wmm": ("granular", "thickness_wmm"),
          "gsb": ("granular", "thickness_gsb"), "prime_coat": ("area", None), "tack_coat": ("area", None),
          "edge_line": ("length", None)}
EDGE_LINES_PER_KM = 4000.0  # assumption: 2 carriageways x 2 edge lines, 1000 m each (see ASSUMPTIONS.md)


def coefficient(kind: str, W: float, G: float, t_mm: float | None) -> float:
    """Quantity per km of one cross-section type."""
    if kind == "paved":
        return 1000.0 * W * (t_mm or 0) / 1000.0
    if kind == "granular":
        return 1000.0 * G * (t_mm or 0) / 1000.0
    if kind == "length":
        return EDGE_LINES_PER_KM
    return 1000.0 * W


def reconstruct(A: np.ndarray, b: np.ndarray, scale: bool = True) -> tuple[np.ndarray, float]:
    """NNLS: min ‖D(Ax − b)‖ s.t. x ≥ 0. Returns (x, residual norm of the unscaled system)."""
    A = np.asarray(A, float)
    b = np.asarray(b, float)
    if scale:
        d = np.where(np.abs(b) > 0, 1.0 / np.abs(b), 1.0)
        x, _ = nnls(A * d[:, None], b * d)
    else:
        x, _ = nnls(A, b)
    return x, float(np.linalg.norm(A @ x - b))


class QuantityCheck:
    name = "quantity"

    def __init__(self, overrides: dict | None = None):
        self.t = thresholds(overrides)

    def run(self, project: Project) -> list[Finding]:
        types = project.meta.get("tcs_types") or []
        thick = {f.attribute: f for f in project.facts if f.attribute.startswith("thickness_")}
        if not types:
            project.meta["quantity"] = "not enough data (no typical cross-section schedule)"
            return []
        totals: dict[str, float] = defaultdict(float)
        first_line: dict[str, object] = {}
        for ln in project.boq:
            if ln.work_type in LAYERS and ln.quantity is not None and ln.section != "Service Road":
                totals[ln.work_type] += ln.quantity
                first_line.setdefault(ln.work_type, ln)
        rows, b, names = [], [], []
        out: list[Finding] = []
        expected_all: dict[str, float] = {}
        tcs_src = SourceRef(**types[0]["source"]) if types and types[0].get("source") else None
        for wt, (kind, tkey) in LAYERS.items():
            if tkey and tkey not in thick:
                continue
            t_mm = thick[tkey].value if tkey else None
            coeffs = [coefficient(kind, ty["paved_width"], ty["granular_width"], t_mm) for ty in types]
            expected = sum(c * ty["length_km"] for c, ty in zip(coeffs, types))
            expected_all[wt] = expected
            if wt not in totals:
                continue
            rows.append(coeffs)
            b.append(totals[wt])
            names.append(wt)
            q = totals[wt]
            rel = (q - expected) / expected if expected else 0.0
            if abs(rel) > self.t["qty_tolerance"]:
                ln = first_line[wt]
                ev = [ln.source] + ([thick[tkey].source] if tkey else []) + ([tcs_src] if tcs_src else [])  # type: ignore[attr-defined]
                out.append(make_finding(
                    "QTY-PLAUS", title=f"BOQ quantity for {wt.upper().replace('_', ' ')} is {rel:+.1%} vs DPR geometry",
                    explanation=("Quantity implied by the DPR cross-section schedule and layer thickness differs from the "
                                 "BOQ beyond tolerance."),
                    formula=(f"x̂ = Σ_k a_k·L_k = {' + '.join(f'{c:,.1f}×{ty['length_km']:g}' for c, ty in zip(coeffs, types))} "
                             f"= {expected:,.1f}; |q − x̂|/x̂ = |{q:,.1f} − {expected:,.1f}|/{expected:,.1f} = {abs(rel):.3f} > {self.t['qty_tolerance']}"),
                    evidence=ev, location=ln.item_code, exposure=max(0.0, q - expected) * (ln.rate or 0),  # type: ignore[attr-defined]
                    line_key=ln.line_id, data={"expected": expected, "reported": q, "relative": rel}))  # type: ignore[attr-defined]
        recon = {"expected_quantities": expected_all, "missing_items_reconstructed": {k: v for k, v in expected_all.items() if k not in totals}}
        if len(rows) >= len(types) and rows:
            A, bb = np.array(rows), np.array(b)
            x, resid = reconstruct(A, bb)
            implied = float(x.sum())
            stated = sum(ty["length_km"] for ty in types)
            recon.update({"implied_km_by_type": {ty["name"]: round(float(v), 3) for ty, v in zip(types, x)},
                          "implied_length_km": round(implied, 3), "stated_length_km": stated, "residual_norm": resid})
            rel = (implied - stated) / stated if stated else 0.0
            if abs(rel) > self.t["recon_length_tolerance"]:
                out.append(make_finding(
                    "QTY-RECON", title=f"BOQ pavement quantities imply {implied:,.2f} km, DPR states {stated:,.2f} km",
                    explanation="Non-negative least-squares reconstruction of cross-section lengths from the BOQ disagrees with the stated length.",
                    formula=(f"x* = argmin_{{x≥0}} ‖D(Ax − b)‖² → Σx = {implied:,.3f} km; (Σx − L)/L = {rel:+.3f}; "
                             f"‖Ax − b‖ = {resid:,.1f}"),
                    evidence=[s for s in [tcs_src, *[first_line[n].source for n in names]] if s],  # type: ignore[attr-defined]
                    location="pack:reconstruction", line_key="qty-recon", data=recon))
        project.meta["quantity"] = recon
        return out
