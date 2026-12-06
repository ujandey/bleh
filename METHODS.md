# Methods

Every check is a pure function `Check.run(project) -> list[Finding]` in `backend/app/engine/checks/`. Thresholds live in `backend/app/engine/data/rules_config.json` and are configurable heuristics, tuned only on the train seed. Each formula below has hand-computed tests in `tests/engine/test_math.py` and, where stated, property tests in `tests/engine/test_properties.py`.

## Formulas

| § | Check | Formula (as implemented) | Edge cases | Tests |
|---|---|---|---|---|
| 5.1 | Grounding gate | accept iff `fold(quote) ⊂ fold(page_text)` and `value ∈ numbers(quote)`; fold = lower-case, whitespace, ₹/Rs, Indian/western digit grouping | missing page, empty quote, non-numeric value → quarantined with a reason | `test_robustness.py::test_grounding_*`, `test_hallucinating_llm_fully_quarantined` |
| 5.2 | BOQ arithmetic | `residual = |q·r − a|`, flagged if `> max(₹0.5, 0.005·|a|)`; totals `|stated − Σ lines|`; percentages `|stated − p·base|`; formula-error cells (#REF!, #N/A) aggregated per sheet; `q > 0 ∧ r = 0` flagged | tolerance relative to the *stated* amount; a bare "Total" closes a block | `test_line_residual_examples`, `test_tolerance_and_boundary`, `test_csv_indian_numbers…` |
| 5.3 | Rate benchmarking | `r_b' = r_b·CPI_t/CPI_base`; `d = (r − r_b')/r_b'`; robust `z = 0.6745(r − median)/MAD` when ≥ 5 comparables; flag `|d| > 0.20` **and** (`|z| > 3.5` when z exists); exposure `max(0, r − r_b')·q` | MAD = 0 → z undefined; items without a benchmark are never flagged; combination rule chosen by the held-out ablation (OR: precision 0.932 and 3 FPs on a clean pack) | `test_rate_deviation_and_index`, `test_robust_z_known_values` |
| 5.4 | Contradictions | `(max v − min v)/max(max|v|, ε₀) > ε_a` per (entity, attribute); ε: length 0.5 %, cost 1 %, width 1 %; entity resolution: normalised key + rapidfuzz ≥ 90 | single source or mixed units → skipped; procurement modes (HAM/EPC) are separate entities | `test_relative_spread`, `test_entity_resolution_fuzzy`, property `test_contradiction_symmetric_in_source_order` |
| 5.5 | Duplicates / overlaps | TF-IDF char 3–5-gram cosine > 0.85 ∧ same unit ∧ `|Δq|/max q < 0.05`; overlaps: sorted sweep over intervals of the same item, `overlap = min(e) − max(s) > 0`, exposure `overlap/span·q·r` | context filter (lift/layer/side/location words), differing numeric specs, zero quantities, disjoint chainages → not duplicates | `test_overlap_pairs_known`, property `test_sweep_line_equals_brute_force` |
| 5.6 | Scope | `R = Q_rep − (Q_orig + ΣΔQ_approved)`, flagged if `|R| > 0.01·max(1, |Q_final|)`; no origin → unauthorised; nature × ineligible head (config) → funding | pending or rejected change orders are ignored | `test_scope_residual`, API flow |
| 5.7 | Escalation | `(C_cur/L − C_sanc/L_sanc)/(C_sanc/L_sanc)`; ladder > 25 % MEDIUM, > 50 % HIGH | needs sanctioned cost, current cost and length, otherwise "not enough data" | `test_escalation_report_case` (+70.9 %) |
| 5.8 | Completeness | 7 required sections by heading (strong) or keyword (weak); score = found/7; missing BCR → HIGH | absence in the text ≠ the study was never done | pipeline tests (missing-BCR labels) |
| 5.9 | Standards | applicable edition `argmax_k {t_k ≤ T}`; cited ≠ applicable → superseded / not yet effective | no milestone date → not evaluated | `test_applicable_edition` |
| 5.10 | Benford | `P(d) = log10(1 + 1/d)`; `χ² = Σ(O−E)²/E` (df 8, crit 15.507); Nigrini `MAD = (1/9)Σ|p_d − P(d)|`; finding only if n ≥ 100 ∧ χ² > crit ∧ MAD > 0.015; first-two-digit MAD and a round-number spike (`hits/(n/1000) > 3`, ≥ 5 hits) reported | MAD bands are calibrated for large n, so the band is never used alone | `test_benford_exact_probabilities`, `…_conforming_sample_passes`, `…_manipulated_sample_fails`, `test_mad_bands_and_round_spike` |
| 5.13 | Spec limits | rule `{attribute, operator, threshold[, high], unit, effective_from}`; applies when `effective_from ≤ T` | unit mismatch → not evaluated; all shipped rules are UNVERIFIED | `test_custom_rule_parsing`, API custom-rule test |
| 5.14 | Plain-English rules | restricted grammar → `SpecRule` (Pydantic); blocklist for code-like input; never `eval` | malformed / malicious / over-long input → `RuleParseError` | `test_custom_rule_rejects_malformed_and_malicious` |
| 5.15 | Tender | order `dpr_approval ≤ sanction ≤ tender_issue ≤ award`; `(award − estimate)/estimate` beyond ±15 %; `turnover < k·estimate` with k read from the document; single bid; window < 21 days; DPR-ID link | k never assumed; the 15 % band and 21 days are illustrative screening values | `test_tender_order_and_deviation` |
| 5.16 | Quantities | `x̂_j = Σ_k a_jk·L_k` from the TCS schedule (volume = 1000·W·t, area = 1000·W, edge lines 4000 per km); flag `|q − x̂|/x̂ > 10 %`; NNLS `min ‖D(Ax − b)‖², x ≥ 0` (scipy), `D = 1/b` | an edge-line row makes the per-type lengths identifiable; missing items are reconstructed from `A·L` | `test_nnls_recovers_exact_solution`, `test_nnls_respects_nonnegativity`, `test_geometry_coefficients` |
| 5.17 | Learning | `c_rule = (2 + confirmed)/(4 + reviewed)`; `c_i = base·c_rule/0.5`, clipped to [0.01, 0.99] | escalations count as neither confirmed nor dismissed | `test_beta_bernoulli`, API flow (confidence rises after a confirmation) |
| 5.11 | Provenance | leaf `H(0x00‖data)`, node `H(0x01‖l‖r)`; ledger `entry = H(prev‖root‖ts‖actor)`; localise by descending only into differing subtrees | tamper-evident only | property `test_merkle_root_changes_iff_leaf_changes`, `test_ledger_chain_detects_tampering`, `test_tamper_localises_edited_row` |
| 6 | ARI | collapse findings by line item (keep max s·c); `ARI = 100(1 − Π(1 − s_i c_i))`; exposure = Σ over lines of the max exposure across rules; `priority = c·s·log10(1 + ₹)` | relative triage score, not a probability | property `test_ari_bounded`, `…_monotone`, `…_order_independent`, `test_ari_edges`, `test_ari_dedupes_same_line_item`, ordering test |

5.12 (portfolio Monte Carlo) is deferred; see LIMITATIONS.md.

## Traceability to the build brief

The research report itself (`deep-research-report.md`) was not in the workspace. Traceability is therefore against the brief's summary of it (Section 1) and the brief's requirements.

| Brief item | Module | Test / evidence |
|---|---|---|
| CAG: no credible DPR / CBA | `checks/completeness.py` | missing-BCR labels in the benchmark |
| CAG: DPR not appraised; spec drift | `checks/contradictions.py`, `checks/spec.py`, `checks/standards.py`, `checks/quantity.py` | benchmark rows XDOC, SPEC, STD, QTY |
| CAG: missing BCR | `COMPLETE-BCR` (HIGH) | benchmark |
| CAG: ineligible charges | `checks/scope.py` (`SCOPE-FUNDING`) | benchmark |
| CAG: cost escalation | `checks/escalation.py` + `/api/engine/escalation-case` | `test_escalation_report_case`, `test_escalation_case` |
| CAG: award without approved DPR / ineligible bidder | `checks/tender.py` | benchmark rows TENDER-* |
| MVP: DPR values vs code limits | `checks/spec.py` + `data/spec_rules.json` | API custom-rule test |
| Report 4.3 quantity reconstruction | `checks/quantity.py` | NNLS tests |
| Report 4.9 learning from reviewers | `scoring/learning.py`, `engine/store.py` | `test_beta_bernoulli`, API flow |
| Differentiator: evidence-first findings | `models.Finding`, UI evidence viewer | `test_every_finding_is_evidenced`, e2e |
| Differentiator: tamper evidence | `provenance/`, `tamper.py` | property and e2e tamper tests |
| Differentiator: ARI | `scoring/ari.py` | property tests |
| Honest evaluation | `synth/generate.py`, `evaluation/run_eval.py` | `RESULTS.md` |
| Human-in-the-loop | decisions API + UI | `test_full_review_flow`, e2e |
