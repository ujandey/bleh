# 3-minute demo script

Setup: `python tasks.py demo` (or `docker compose up`), browser at 1280×720 on http://127.0.0.1:8000. Optional: set `RAKSHAK_REAL_PACK_DIR` for the NH-753B button. Do one dry run first; decisions persist in `var/engine.sqlite` (delete it for a fresh "0 of 0" history).

| Time | Screen | Say |
|---|---|---|
| 0:00 | Landing | "CAG has repeatedly found highway projects moving ahead on DPRs nobody checked properly: no Benefit-Cost Ratio, ineligible items charged, costs per km up 70 % against sanction. These are figures as cited in our research report. A DPR pack is hundreds of pages and thousands of BOQ cells. RAKSHAK reads the pack and tells an officer exactly where to look." |
| 0:30 | Click **Load sample DPR** | "This is a synthetic pack: 11-page DPR, sanctioned BOQ, revised estimate with change orders, tender record. Ingest, extract, ground, check, score: done in about a second, no internet, no API key." |
| 0:45 | Dashboard | "One number to triage: the Audit Risk Index, here about 88. ₹ exposure at risk, never double-counted. Findings grouped by CAG failure mode." |
| 1:00 | Findings queue → open #1 | "Top priority: the awarded bidder is below the turnover criterion. The criterion, 1.5 times the estimate, is read from the tender page itself, never assumed. Here is the formula with the real numbers, and the evidence side by side: the bidders sheet row highlighted, and the actual PDF page." |
| 1:20 | Open the chainage overlap or rate card | "A drain priced twice over the same 12 km stretch. Overlap length, rate, exposure, both rows." Type a reason and **Confirm**: "The officer decides. A reason is mandatory, and the rule's confidence updates: 'this rule was confirmed 1 of 1 times'." |
| 1:40 | Dashboard → **Why this score?** | "No black box. ARI = 100 × (1 − product of (1 − severity × confidence)), with the top contributors listed. It is bounded, never drops when a finding is added, and one bad line caught by three rules counts once." |
| 2:00 | Benford card, Grounding card | "Benford only runs when there are at least 100 amounts, and it is labelled a screening signal. If an LLM helps extract facts, a fact counts only when its quote is found on the cited page; a deliberately hallucinating model got zero facts through." |
| 2:10 | Integrity → **Run tamper test** | "Every page and BOQ row is hashed into a Merkle tree. Change one rupee in a copy: the root changes and the tool points to the exact row. Tamper-evident, not a blockchain." |
| 2:30 | (optional) **NH-753B (real, restricted)** | "On the real Sagbara–Netrang estimate: a retaining-wall item with 1.07 lakh cubic metres priced at zero rate, and an RE-wall item whose unit, rate and amount are all #REF!, so it is missing from the ₹109 Cr sub-estimate. Both hand-verified against the cells, both framed for review, not as accusations." |
| 2:40 | Benchmark tab | "We test on held-out synthetic packs: precision 1.00, recall 0.98, zero false positives on clean packs. Synthetic, so a consistency check, and we say that on screen. Export PDF, JSON or CSV with every decision. Thank you." |

## 90-second fallback

0:00 problem (one sentence) → 0:15 Load sample → 0:30 open finding #1 and show the formula and evidence → 0:55 Confirm with a reason → 1:05 tamper test → 1:20 benchmark numbers and close.

## If the live demo fails

Use the screenshot set in `documentation/screenshots/` (engine-landing, engine-dashboard, engine-why, engine-finding, engine-graph, engine-integrity, engine-benchmark, engine-how), plus `submissions/restricted/engine/real-*.png` for the real pack. The API keeps working without the UI: `curl -X POST localhost:8000/api/engine/runs -H 'Content-Type: application/json' -d '{"pack":"moderate"}'`.
