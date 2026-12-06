"""Property-based tests (hypothesis): ARI, Merkle, interval overlap, contradiction symmetry."""
import itertools

from hypothesis import given, settings
from hypothesis import strategies as st

from app.engine.checks.contradictions import relative_spread
from app.engine.checks.duplicates import overlapping_pairs
from app.engine.models import Finding
from app.engine.provenance.merkle import MerkleTree, leaf_hash, localise, verify_proof
from app.engine.scoring.ari import ari_from_pairs, audit_risk_index, dedupe, exposure_at_risk

unit = st.floats(min_value=0, max_value=1, allow_nan=False)
pairs = st.lists(st.tuples(unit, unit), max_size=30)


@given(pairs)
def test_ari_bounded(ps):
    assert 0.0 <= ari_from_pairs(ps) <= 100.0


@given(pairs, st.tuples(unit, unit))
def test_ari_monotone(ps, extra):
    assert ari_from_pairs(ps + [extra]) >= ari_from_pairs(ps) - 1e-9


@given(pairs)
def test_ari_order_independent(ps):
    assert abs(ari_from_pairs(ps) - ari_from_pairs(list(reversed(ps)))) < 1e-9


def test_ari_edges():
    assert ari_from_pairs([]) == 0
    assert ari_from_pairs([(1.0, 1.0)]) == 100
    assert abs(ari_from_pairs([(0.5, 0.4)]) - 20.0) < 1e-9  # 100·(1 − (1 − 0.2))


def _f(fid, s, c, key, exp=None):
    return Finding(finding_id=fid, rule_id="R", check="c", title="t", explanation="e", formula="f", severity="HIGH",
                   severity_weight=s, confidence=c, base_confidence=c, line_key=key, exposure_inr=exp)


def test_ari_dedupes_same_line_item():
    one = [_f("a", 0.5, 0.8, "BOQ:1.01", 100)]
    three = one + [_f("b", 0.3, 0.9, "BOQ:1.01", 400), _f("c", 0.2, 0.5, "BOQ:1.01", 50)]
    assert len(dedupe(three)) == 1
    assert audit_risk_index(three) == audit_risk_index(one)
    assert exposure_at_risk(three) == 400  # max across rules, never the sum


blobs = st.lists(st.binary(max_size=20), min_size=1, max_size=40)


@settings(max_examples=60)
@given(blobs, st.data())
def test_merkle_root_changes_iff_leaf_changes(data, d):
    leaves = [leaf_hash(b) for b in data]
    t1 = MerkleTree.build(leaves)
    i = d.draw(st.integers(0, len(data) - 1))
    new = d.draw(st.binary(max_size=20))
    leaves2 = list(leaves)
    leaves2[i] = leaf_hash(new)
    t2 = MerkleTree.build(leaves2)
    assert (t1.root != t2.root) == (new != data[i])
    if new != data[i]:
        assert localise(t1, t2) == [i]
    assert verify_proof(leaves[i], t1.proof(i), t1.root)
    assert not verify_proof(leaf_hash(b"forged" + data[i]), t1.proof(i), t1.root)


ivs = st.lists(st.tuples(st.integers(0, 500), st.integers(0, 500)), max_size=25)


@given(ivs)
def test_sweep_line_equals_brute_force(raw):
    intervals = [(a, b, i) for i, (a, b) in enumerate(raw)]
    brute = []
    for (s1, e1, i), (s2, e2, j) in itertools.combinations(intervals, 2):
        ov = min(max(s1, e1), max(s2, e2)) - max(min(s1, e1), min(s2, e2))
        if ov > 0:
            brute.append((min(i, j), max(i, j), ov))
    assert overlapping_pairs(intervals) == sorted(brute)


@given(st.lists(st.floats(min_value=-1e9, max_value=1e9, allow_nan=False), min_size=2, max_size=10), st.randoms())
def test_contradiction_symmetric_in_source_order(vals, rnd):
    shuffled = list(vals)
    rnd.shuffle(shuffled)
    assert relative_spread(vals) == relative_spread(shuffled)
