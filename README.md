# RAKSHAK – DPR audit engine

**RAKSHAK checks an Indian highway Detailed Project Report pack (DPR, BOQ, revised estimate and tender record) for costly errors and integrity gaps before money moves. Every finding comes with the page or row, the formula with real numbers, and a ₹ exposure. A human then confirms, dismisses or escalates it.**

> Sample packs are **synthetic**. Benchmark rates, standard-edition dates and specification limits shipped with the tool are **ILLUSTRATIVE – replace with official SOR / IRC / MoRTH sources**. The tool flags *potential irregularities for review*; it never alleges wrongdoing.

## The problem (as cited in the research report – verify against the original CAG PDFs)

* Projects advanced without credible DPRs or cost-benefit analysis (CAG Report 19/2023, Bharatmala Phase-I).
* DPRs not appraised with due diligence, and executed specifications drifting from the DPR.
* Benefit-Cost Ratio missing from DPRs (CAG Report 7/2025, Madhya Pradesh roads).
* Central funds charged for ineligible items (about ₹3.18 Cr on utility/land shifting).
* Cost escalation against sanction (₹23.89 Cr/km vs ₹13.98 Cr/km, +70.9 %; replayable at `/api/engine/escalation-case`).

## 60-second quickstart

```bash
docker compose up --build          # then open http://127.0.0.1:8000 and click "Load sample DPR"
```

Without Docker (Python 3.12+, Node 22+):

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
python tasks.py setup                              # or: make setup
python tasks.py demo                               # or: make demo  -> http://127.0.0.1:8000
```

No API key and no internet are needed. A sample audit takes about 0.3 s on the server and about 1 s end to end in the browser.

| Command | What it does |
|---|---|
| `python tasks.py test` / `make test` | 95 unit, property (hypothesis), golden, API and robustness tests (+ 2 frontend unit tests) |
| `python tasks.py eval` / `make eval` | Synthetic benchmark: train seed 1, held-out seeds 101–110 → `evaluation/RESULTS.md` |
| `python tasks.py e2e` / `make e2e` | Playwright: load sample → dashboard → open finding → dismiss with reason → tamper test → export PDF |
| `python tasks.py samples` | Regenerate `samples/clean|moderate|heavy` (byte-identical for the same seed) |

## What a judge sees

1. **Load sample DPR**. The pipeline runs Ingest → Extract → Ground → Check → Score.
2. **Dashboard**: the Audit Risk Index gauge with a "Why this score?" breakdown, ₹ exposure at risk, findings by severity and by CAG failure mode, DPR completeness, a Benford chart, cost per km, and NNLS quantity reconstruction.
3. **Findings queue**, sorted by review priority. Each card shows the formula with real numbers and the evidence side by side: the rendered PDF page, or the workbook rows with the cited row highlighted. Confirm, Dismiss and Escalate each need a reason, and every decision updates that rule's confidence ("this rule was confirmed 7 of 9 times").
4. **Knowledge graph** of documents, facts, BOQ items and findings, with contradictions as red edges.
5. **Integrity**: Merkle roots over every page and BOQ row, a **Tamper test** that edits one number in a copy and localises the changed row, a v1 → v2 BOQ diff, and the hash-chained ledger.
6. **Benchmark**: held-out precision, recall and F1 per rule, ablations, and the hallucination test.
7. **Export** the audit as PDF, JSON or CSV, including reviewer decisions, methodology and limitations.

![Dashboard](documentation/screenshots/engine-dashboard.png)
![Finding with evidence](documentation/screenshots/engine-finding.png)
![Tamper test](documentation/screenshots/engine-integrity.png)

## Architecture

```
PDF / XLSX / CSV / PPTX ──► ingest (pdfplumber/PyMuPDF, openpyxl; Indian number formats, merged cells, OCR hook)
        │
        ▼
extract ── rule extractor (always) ──┐
        └─ LLM extractor (optional) ─┴─► grounding gate: the quote must be on the cited page and contain the value
        │                                 (everything else is quarantined and shown)
        ▼
checks 5.2–5.17 (pure functions, Check.run(project) -> [Finding]) ─► scoring: ARI (noisy-OR), exposure, priority,
        │                                                            Beta–Bernoulli rule confidence
        ▼
provenance: SHA-256 Merkle tree per document + hash-chained ledger ─► FastAPI ─► React/Tailwind/Recharts UI
```

Code: `backend/app/engine/` (engine), `backend/app/api/routes_engine.py` (API), `synth/` (generator), `evaluation/` (benchmark), `frontend/src/Sentinel.tsx` (UI). The earlier document-review workspace (OCR, per-document claims, Schedule B compliance) is still available at `#/workspace`.

## Benchmark (synthetic, held-out seeds 101–110, 30 packs)

| | Precision | Recall | F1 | Max false positives on a clean pack |
|---|---:|---:|---:|---:|
| Overall | 1.000 | 0.980 | 0.990 | 0 |

The weakest rule is rate padding, with recall 0.887: a padded rate that started below the benchmark can still fall within the 20 % band. The ARI ordering clean (0) < moderate (≈89) < heavy (≈99.7) holds on every seed, and the hallucinating mock LLM had 0 of its 198 invented candidates accepted. The generator and the checks were written by the same team, so read these numbers as consistency checks, not field accuracy. Full table and ablations: [evaluation/RESULTS.md](evaluation/RESULTS.md).

## Real data (NH-753B Sagbara–Netrang)

The supplied pack is restricted to the hackathon. It is read in place, never committed and never sent to an external service: the LLM path is refused for REAL data. To enable it, set `RAKSHAK_REAL_PACK_DIR` to the pack folder before `python tasks.py demo`, then use the "NH-753B (real, restricted)" button. Every real-data finding was checked by hand against the cited workbook cell's value and formula. The verification log and screenshots are in `submissions/restricted/` (git-ignored). See [DATA_INVENTORY.md](DATA_INVENTORY.md) for the file inventory and gap table.

## Documents

[DEMO_SCRIPT.md](DEMO_SCRIPT.md) · [PITCH.md](PITCH.md) · [METHODS.md](METHODS.md) · [ASSUMPTIONS.md](ASSUMPTIONS.md) · [LIMITATIONS.md](LIMITATIONS.md) · [DATA_INVENTORY.md](DATA_INVENTORY.md) · [evaluation/RESULTS.md](evaluation/RESULTS.md)

## Optional LLM-assisted extraction

`pip install -r backend/requirements-llm.txt`, then set `RAKSHAK_LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` (and optionally `ANTHROPIC_MODEL`, default `claude-opus-5-5`). Responses are cached on disk by input hash. If the key is missing, the call times out or the JSON is malformed (retried once), the offline rules are used and the UI shows "Offline rules".
