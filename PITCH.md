# Pitch (6 slides) and judge Q&A

## 1. Problem
Highway DPRs decide where crores go, but they are appraised by hand. As cited in our research report (verify against the CAG PDFs): Bharatmala Phase-I projects advanced without credible DPRs or cost-benefit analysis (CAG 19/2023); a missing Benefit-Cost Ratio (CAG 7/2025); ~₹3.18 Cr of ineligible utility/land-shifting charges; ₹23.89 vs ₹13.98 Cr/km against sanction (+70.9 %).

## 2. Why now
DPRs, BOQs and tender records are already digital (PDF/Excel/e-procurement), and NHAI's pipeline is large. Deterministic checks plus grounded extraction make machine pre-audit reliable enough to prioritise human review, without trusting an LLM's word.

## 3. Solution
RAKSHAK: upload a DPR pack and get, in seconds, evidence-first findings across 15 checks: BOQ arithmetic and formula errors, rate padding, cross-document contradictions, duplicates and chainage overlaps, change-order and funding-head integrity, cost-per-km escalation, mandatory content (BCR), standards applicability, Benford screening, specification limits, tender and award integrity, and quantity reconstruction. Each comes with page/row evidence, the formula with real numbers, ₹ exposure and a CAG failure-mode link. Officers confirm, dismiss or escalate with a reason, and the rules learn from it.

## 4. Differentiation
InspectMind, Structured AI, Provision, AutoSitu and Verno focus on drawing QA, contract risk or change propagation, mostly for US construction. None combines **design compliance + cost/financial audit + tamper-evident provenance** for Indian public highway projects. RAKSHAK adds four things:
(1) a grounding gate (an LLM fact counts only if its quote is on the cited page);
(2) the Audit Risk Index (bounded, monotone, explainable noisy-OR);
(3) a Merkle tamper test;
(4) a held-out benchmark that reports its own weak spots.

## 5. Evidence
* Synthetic held-out benchmark (30 packs): precision 1.000, recall 0.980, F1 0.990, 0 false positives on clean packs. The ARI separates clean (0), moderate (≈89) and heavy (≈99.7) on every seed. The hallucinating LLM got 0 facts accepted. (Synthetic and co-designed: a consistency check, stated as such.)
* Real NH-753B estimate, hand-verified cell by cell:
  * a 1,07,340 cum retaining-wall item at zero rate;
  * an RE-wall item with #REF! unit, rate and amount, absent from the ₹109.33 Cr sub-estimate total;
  * broken references in 5 legacy sheets, shown to be outside the RECAP;
  * DPR TPC ₹1,252.58 Cr agrees with RECAP (HAM).
* Runs offline; a sample audit takes ~0.3 s server-side and the real pack ~10 s; 95 Python tests (unit, property, golden, API, robustness) plus 2 Playwright end-to-end tests.

## 6. Roadmap / ask
Plug in the official SOR and IRC/MoRTH edition tables (data files are ready); add NHAI tender and PFMS feeds for the tender, sanction and payment checks; pilot on 10 live DPRs with PIU engineers, using their confirm/dismiss decisions to calibrate rules; then portfolio exposure (Monte Carlo over milestones). **Ask:** access to official SOR data and 3 pilot DPRs.

---

## Answer sheet: 15 likely judge questions

1. **Hallucination?** All checks are deterministic code. An LLM is optional, used only to extract facts, and every fact must quote text found on the cited page and contain the number. Our hallucinating test model got 0 of 198 candidates through; rejected extractions are shown in the UI.
2. **False positives?** 0 on clean synthetic packs. On the real pack we hand-verified every finding and fixed 9 parser causes that had produced false alarms; the fixes are documented. Reviewer dismissals lower a rule's confidence automatically.
3. **Data access?** It works on what a PIU already has: the PDF DPR, the Excel estimate and the tender PDF. No integration is needed to start.
4. **Legal risk / defamation?** Wording is always "potential irregularity – requires review". Nothing names or accuses anyone, humans decide, and every decision and reason is recorded in the export.
5. **Scalability?** About 0.3 s per synthetic pack and ~10 s for a 77-page DPR plus a 74-sheet workbook on a laptop. Checks are stateless and parallel per pack.
6. **India-specific?** Indian number formats (1,23,456), ₹/Lakh/Crore, `Km 12+350` chainages, IRC/MoRTH edition logic, NHAI sub-estimate layouts, HAM vs EPC recaps, and CAG failure modes.
7. **Why not just ChatGPT?** It cannot show the row, the formula or the page reliably, and it can invent numbers. We need reproducible arithmetic, an audit trail and tamper evidence, and RAKSHAK gives identical results on every run.
8. **Privacy?** It runs fully offline. The restricted NH-753B pack is read in place, never committed, and refused by the LLM path in code.
9. **Cost?** Open-source stack, runs on a laptop or a single container. The LLM is optional and its responses are cached.
10. **Who pays / who uses it?** NHAI/MoRTH appraisal cells and PIUs before sanction; independent engineers and internal audit before payments; CAG-style auditors after.
11. **How does it plug into PFMS / PRAGATI / e-tendering?** Through JSON/CSV exports and the REST API today. Next: ingest e-procurement award notices (tender checks) and PFMS releases (escalation and payment checks), and push the ARI and top findings to PRAGATI-style dashboards.
12. **Are your benchmark rates real?** No. They are labelled ILLUSTRATIVE everywhere and the data file is ready for the official SOR. On real data, items without an official benchmark are never flagged.
13. **How do you know the maths is right?** Every formula has hand-computed unit tests. Hypothesis property tests cover ARI bounds, monotonicity and order independence; Merkle root-changes-iff-leaf-changes; sweep-line = brute force; and contradiction symmetry. A golden snapshot guards regressions.
14. **What does the ARI mean?** A relative triage score: 100·(1 − Π(1 − severity·confidence)) after de-duplication. It is not a probability of corruption, and "Why this score?" shows the contributors.
15. **What can't it do yet?** Rate checks without an official SOR, chainage-level overlaps in estimates that lack chainages, the portfolio Monte Carlo, and drawing understanding. All are listed in LIMITATIONS.md.
