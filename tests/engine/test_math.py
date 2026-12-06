"""Hand-computed unit tests for every formula in the check engine."""
import math
from datetime import date

import numpy as np
import pytest

from app.engine.checks.arithmetic import is_arith_error, line_residual, tolerance
from app.engine.checks.benford import BENFORD_P, benford_test, first_digit, first_two, mad_band, round_spike
from app.engine.checks.contradictions import relative_spread, resolve_entities
from app.engine.checks.duplicates import overlapping_pairs, qty_delta
from app.engine.checks.escalation import escalation, ladder_severity
from app.engine.checks.quantity import coefficient, reconstruct
from app.engine.checks.rates import deviation, indexed_benchmark, robust_z
from app.engine.checks.scope import scope_residual
from app.engine.checks.standards import applicable_edition
from app.engine.checks.tender import award_deviation, order_violations
from app.engine.extract.rule_extractor import money_to_inr
from app.engine.ingest.pack import parse_amount
from app.engine.scoring.learning import calibrate, rule_precision


# 5.2 arithmetic ---------------------------------------------------------------------------------------------
def test_line_residual_examples():
    assert line_residual(100, 250, 25_000) == 0
    assert line_residual(100, 250, 26_000) == 1_000


def test_tolerance_and_boundary():
    assert tolerance(50) == 0.5               # absolute floor
    assert tolerance(25_000) == 125.0          # 0.5 % of 25,000
    # tolerance is relative to the STATED amount a: a = 25,125 -> tol 125.625 > residual 125 (not flagged);
    # a = 25,126 -> tol 125.63 < residual 126 (flagged)
    assert not is_arith_error(100, 250, 25_125)
    assert is_arith_error(100, 250, 25_126)
    assert not is_arith_error(1, 10, 10.5)     # residual 0.5 == abs floor
    assert is_arith_error(1, 10, 10.51)


# 5.3 rates --------------------------------------------------------------------------------------------------
def test_rate_deviation_and_index():
    assert indexed_benchmark(1000, 107.0, 100.0) == pytest.approx(1070.0)
    assert deviation(1284, 1070) == pytest.approx(0.2)
    assert deviation(856, 1070) == pytest.approx(-0.2)


def test_robust_z_known_values():
    comps = [90, 95, 100, 105, 110]  # median 100, |dev| = 10,5,0,5,10 -> MAD 5
    assert robust_z(130, comps) == pytest.approx(0.6745 * 30 / 5)
    assert robust_z(100, comps) == 0
    assert robust_z(100, [100, 100, 100]) is None  # MAD = 0
    assert robust_z(1, [1]) is None


# units ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,val", [("1,23,456.00", 123456.0), ("₹ 12,345", 12345.0), ("Rs. 1.5", 1.5), ("(1,234)", -1234.0),
                                     ("12,52,58,10,373", 125258103730 / 10), ("-", None), ("abc", None), (None, None), (7, 7.0)])
def test_parse_amount_indian_formats(raw, val):
    assert parse_amount(raw) == (pytest.approx(val) if val is not None else None)


def test_money_units():
    assert money_to_inr("1,252.58", "Crore") == pytest.approx(1252.58e7)
    assert money_to_inr("45", "lakh") == pytest.approx(45e5)
    assert money_to_inr("1,000", None) == 1000.0


# 5.4 contradictions ------------------------------------------------------------------------------------------
def test_relative_spread():
    assert relative_spread([56.23, 56.355]) == pytest.approx(0.125 / 56.355)
    assert relative_spread([10, 10, 10]) == 0


def test_entity_resolution_fuzzy():
    m = resolve_entities(["Main Carriageway", "main carriageway ", "Main  Carriage-way", "Service Road"])
    assert m["Main Carriageway"] == m["main carriageway "] == m["Main  Carriage-way"]
    assert m["Service Road"] != m["Main Carriageway"]


# 5.5 duplicates ----------------------------------------------------------------------------------------------
def test_overlap_pairs_known():
    assert overlapping_pairs([(0, 1000, 0), (500, 1500, 1), (1500, 2000, 2)]) == [(0, 1, 500)]
    assert overlapping_pairs([(0, 100, 0), (100, 200, 1)]) == []  # touching is not overlapping
    assert qty_delta(100, 98) == pytest.approx(0.02)
    assert qty_delta(0, 0) == 0


# 5.6 scope ---------------------------------------------------------------------------------------------------
def test_scope_residual():
    assert scope_residual(120, 100, [15, 5]) == 0
    assert scope_residual(130, 100, [15]) == 15


# 5.7 escalation (research-report case) ------------------------------------------------------------------------
def test_escalation_report_case():
    e = escalation(23.89, 13.98)
    assert e == pytest.approx((23.89 - 13.98) / 13.98)
    assert round(e * 100, 1) == 70.9
    ladder = [[0.25, "MEDIUM"], [0.5, "HIGH"]]
    assert ladder_severity(e, ladder) == "HIGH"
    assert ladder_severity(0.30, ladder) == "MEDIUM"
    assert ladder_severity(0.25, ladder) is None  # threshold is strict


# 5.9 standards ----------------------------------------------------------------------------------------------
def test_applicable_edition():
    eds = [{"year": 2012, "effective_from": "2012-01-01"}, {"year": 2018, "effective_from": "2018-01-01"}]
    assert applicable_edition(eds, date(2025, 3, 1))["year"] == 2018
    assert applicable_edition(eds, date(2015, 3, 1))["year"] == 2012
    assert applicable_edition(eds, date(2010, 1, 1)) is None


# 5.10 Benford ------------------------------------------------------------------------------------------------
def test_benford_exact_probabilities():
    assert BENFORD_P[0] == pytest.approx(math.log10(2)) == pytest.approx(0.30103, abs=1e-5)
    assert BENFORD_P[8] == pytest.approx(math.log10(10 / 9))
    assert sum(BENFORD_P) == pytest.approx(1.0)
    assert first_digit(0.00456) == 4 and first_digit(98765) == 9 and first_digit(0) is None
    assert first_two(98765) == 98 and first_two(5) is None


def test_benford_conforming_sample_passes():
    rng = np.random.default_rng(42)
    vals = 10 ** rng.uniform(2, 8, size=3000)  # log-uniform over 6 decades -> Benford
    r = benford_test(list(vals))
    assert r["chi2"] < 15.507 and r["mad"] < 0.012


def test_benford_manipulated_sample_fails():
    rng = np.random.default_rng(1)
    vals = list(rng.uniform(5_000, 9_999, size=500))  # leading digits 5-9 only
    r = benford_test(vals)
    assert r["chi2"] > 15.507 and r["mad"] > 0.015 and r["band"] == "non-conformity"


def test_mad_bands_and_round_spike():
    assert mad_band(0.005) == "close conformity" and mad_band(0.01) == "acceptable conformity"
    assert mad_band(0.013) == "marginal conformity" and mad_band(0.02) == "non-conformity"
    s = round_spike([5000.0] * 10 + [1234.56] * 990)
    assert s["hits"] == 10 and s["expected"] == pytest.approx(1.0) and s["ratio"] == pytest.approx(10.0)


# 5.15 tender ---------------------------------------------------------------------------------------------------
def test_tender_order_and_deviation():
    d = {"dpr_approval": date(2025, 1, 1), "sanction": date(2025, 2, 1), "tender_issue": date(2025, 3, 1), "award": date(2025, 2, 15)}
    assert order_violations(d) == [("tender_issue", "award")]  # award (15 Feb) precedes tender issue (1 Mar)
    assert award_deviation(115, 100) == pytest.approx(0.15)


# 5.16 quantity / NNLS -------------------------------------------------------------------------------------------
def test_nnls_recovers_exact_solution():
    A = np.array([[2.0, 1.0], [1.0, 3.0], [1.0, 1.0]])
    x_true = np.array([4.0, 2.0])
    x, resid = reconstruct(A, A @ x_true)
    assert np.allclose(x, x_true) and resid == pytest.approx(0, abs=1e-9)


def test_nnls_respects_nonnegativity():
    A = np.array([[1.0, 0.0], [0.0, 1.0]])
    x, _ = reconstruct(A, np.array([3.0, -2.0]), scale=False)
    assert x[1] == 0 and x[0] == pytest.approx(3.0)


def test_geometry_coefficients():
    assert coefficient("paved", 18.0, 20.0, 40) == pytest.approx(720.0)    # 1000 m × 18 m × 0.04 m
    assert coefficient("granular", 18.0, 20.0, 250) == pytest.approx(5000.0)
    assert coefficient("area", 18.0, 20.0, None) == pytest.approx(18000.0)
    assert coefficient("length", 18.0, 20.0, None) == 4000.0


# 5.17 learning ---------------------------------------------------------------------------------------------------
def test_beta_bernoulli():
    assert rule_precision(0, 0) == 0.5
    assert rule_precision(7, 9) == pytest.approx(9 / 13)
    base = 0.7
    assert calibrate(base, 0, 0) == pytest.approx(0.7)
    up, down = calibrate(base, 7, 9), calibrate(base, 0, 9)
    assert up > base > down and 0 < down < up < 1
    with pytest.raises(ValueError):
        rule_precision(3, 2)
