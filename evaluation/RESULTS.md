# Synthetic benchmark results

> **SYNTHETIC DATA ONLY.** These numbers measure detection of anomalies injected by `synth/generate.py` into generated DPR packs. They are **not** real-world performance. Regenerate with `make eval` (or `python tasks.py eval`).

> **Read with care:** the generator and the checks were written by the same team, so high scores mainly show that each check finds the pattern it was designed for, at the stated thresholds, without firing on clean packs. Real DPRs are messier; see LIMITATIONS.md and the hand-verified real-data log.

* Train seed (threshold tuning only): [1] — overall P 0.980 / R 0.980 / F1 0.980
* Held-out seeds (reported): 101–110 × profiles ['clean', 'moderate', 'heavy'] = 30 packs

## Held-out results per rule

| Rule | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| ARITH-LINE | 50 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| ARITH-PCT | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| ARITH-TOTAL | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| BENFORD | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| COMPLETE-BCR | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| COST-ESC | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| DUP-NEAR | 29 | 0 | 1 | 1.000 | 0.967 | 0.983 |
| DUP-OVERLAP | 30 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| QTY-PLAUS | 20 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| RATE-DEV | 71 | 0 | 9 | 1.000 | 0.887 | 0.940 |
| ROUND-SPIKE | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| SCOPE-FUNDING | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| SCOPE-RESIDUAL | 30 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| SCOPE-UNAUTH | 30 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| SPEC-LIMIT | 30 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| STD-VERSION | 20 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| TENDER-DEVIATION | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| TENDER-ELIGIBILITY | 20 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| TENDER-ORDER | 11 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| TENDER-SHORT-WINDOW | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| TENDER-SINGLE-BID | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| TENDER-UNLINKED | 10 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| XDOC-CONFLICT | 30 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| **Overall** | **481** | **0** | **10** | **1.000** | **0.980** | **0.990** |

**Targets:** recall ≥ 0.90 → MET (0.980); precision ≥ 0.80 → MET (1.000); ≤ 2 false positives on each clean pack → MET (max 0).

## Audit Risk Index by profile (held-out)

| Profile | mean | min | max |
|---|---:|---:|---:|
| clean | 0.0 | 0.0 | 0.0 |
| moderate | 89.11 | 88.25 | 89.69 |
| heavy | 99.66 | 99.58 | 99.75 |

Ordering clean < moderate < heavy holds on every seed: **True**

## Runtime and grounding

* Mean audit runtime per pack: 0.249 s (max 0.391 s)
* Grounding acceptance rate (rule extraction): 1.0
* Hallucinating mock LLM: 0 invented facts accepted, 198 candidates quarantined

## Ablations (held-out)

| Variant | Precision | Recall | F1 | Max FP on clean |
|---|---:|---:|---:|---:|
| Default (rate tests combined with AND, rule extraction) | 1.000 | 0.980 | 0.990 | 0 |
| Rate tests combined with OR | 0.932 | 0.998 | 0.964 | 3 |
| + LLM extraction (offline faithful mock) | 1.000 | 0.980 | 0.990 | 0 |

The LLM ablation uses an offline mock that quotes the page faithfully, so it shows the pipeline is stable when LLM facts are added (grounded duplicates are merged); it does not measure a real model's extraction quality.

## Remaining errors (held-out)

* seed 103 moderate: MISS rate_padding@6.05: rate padded by 48%
* seed 104 moderate: MISS rate_padding@1.07: rate padded by 37%
* seed 104 heavy: MISS near_duplicate@1.14: 1.14 duplicates 1.08
* seed 107 moderate: MISS rate_padding@9.19: rate padded by 37%
* seed 107 heavy: MISS rate_padding@6.01: rate padded by 43%
* seed 108 heavy: MISS rate_padding@6.20: rate padded by 41%
* seed 109 heavy: MISS rate_padding@6.27: rate padded by 40%
* seed 110 moderate: MISS rate_padding@9.09: rate padded by 42%
* seed 110 heavy: MISS rate_padding@6.06: rate padded by 48%
* seed 110 heavy: MISS rate_padding@9.20: rate padded by 37%

_Generated in 29.0 s._
