# Data inventory and gap table – NH-753B Sagbara–Netrang pack (restricted)

The pack was supplied for NHAI Hackathon 8.0 and is restricted to that purpose. It is **not** in this repository: it is read in place via `RAKSHAK_REAL_PACK_DIR`. Only file-level metadata is listed here. Hand-verified findings with cell references are in `submissions/restricted/REAL_DATA_FINDINGS.md` (git-ignored).

| File (category) | Type | Pages / sheets | Text extractable | Used by engine | Feeds checks |
|---|---|---:|---|---|---|
| Draft DPR (Main Report) R1 | PDF | 77 | yes | yes | 5.4 facts, 5.8 completeness, 5.9 citations, 5.16 layer thicknesses |
| PATSC summary deck R02 | PPTX | 39 slides | yes | yes (text) | 5.4 facts (length) |
| Cost Estimate – Road works R4 | XLSX | 74 sheets | yes (cached values + formulas) | `Abs*` abstracts + RECAP | 5.2, 5.5, 5.10, 5.4 (TPC), 5.3 (unbenchmarked) |
| Curve report | XLSX | 10 sheets | yes | no (document workspace) | radius vs declared minimum (workspace) |
| Plan & profile | PDF | 83 | drawings (not assessed by engine) | no | — |
| Road furniture drawings | PDF | 58 | drawings (not assessed by engine) | no | — |
| Alignment R11 | KMZ | 1 | yes | no (workspace) | — |
| Pavement design report | PDF | 133 | yes | no | (MSA / crust in workspace) |
| Traffic survey report | PDF | 158 | yes | no | — |
| Schedules A, B, C, D | PDF | 19 / 61 / 24 / 12 | yes | no (workspace reads Schedule B limits) | spec limits (workspace) |
| TCS drawings / TCS schedule | PDF | 20 / 5 | yes | no (workspace TCS-9B check) | — |

Page/sheet counts come from the earlier document-workspace import (`submissions/restricted/dataset_inventory.md`). The engine reads 3 of the 15 files; the 3 it reads were re-parsed for this build without errors. The other rows' text-extractability column reflects the workspace import, not a fresh engine check.

## Gap table

| Check | Real data available | Missing | Gap handling |
|---|---|---|---|
| 5.2 Arithmetic | 18 abstract sheets, RECAP | — | run on real data |
| 5.3 Rate benchmarking | quoted rates (+ RA sheet) | official SOR | illustrative SOR is not applied to real items (all unbenchmarked); needs PUBLIC SOR |
| 5.4 Contradictions | DPR, deck, RECAP (HAM/EPC) | revised estimate | run (DPR vs RECAP TPC agree; deck lengths agree) |
| 5.5 Duplicates / overlaps | abstract lines | chainage per line | near-duplicates run; overlaps need chainage |
| 5.6 Change orders | — | sanctioned BOQ, change orders | not enough data |
| 5.7 Escalation | TPC | sanctioned cost / sanction order | not enough data (the RECAP "old amount" columns are earlier revisions, not a sanction) |
| 5.8 Completeness | DPR | — | run (7/7) |
| 5.9 Standards | citations | machine-readable DPR date | citations extracted; applicability not evaluated |
| 5.10 Benford | 130 amounts | — | run (no flag) |
| 5.13 Spec limits | DPR values | verified code limits | Schedule B limits handled in the workspace |
| 5.15 Tender | — | tender / award records | not enough data |
| 5.16 Quantities | layer thicknesses | parsed TCS schedule | not enough data in the engine |

Gap-fill order followed: (a) other real documents, then (b) public sources (none fetched; no official SOR was available offline), then (c) synthetic data shaped like the real pack (sub-estimate naming, `Km x+xxx` chainages, 4-lane cross-section types, ≈ 50–62 km, ₹ 20–30 Cr/km). Synthetic data is used only in the labelled sample packs and is never mixed into the real audit.
