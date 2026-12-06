# Evaluation

## Controlled assessment

Run `.venv/Scripts/python scripts/seed_demo.py` and then `.venv/Scripts/python evaluation/evaluate.py --output evaluation/synthetic_results.json`. The script checks nine annotated field occurrences, three engineering entity labels, three positive and three negative discrepancy cases, page references, reconstructed volume, BOQ products and runtime. The tested mismatch fixture assesses extraction and known checks for this vocabulary and layout. Independent structural matching tests exercise type and chainage-based proximity.

The direct field comparison baseline detects the same synthetic discrepancies. The graph adds persisted source and dependency edges and reduces the need to manually reconstruct those relationships. The basic search baseline recovers the annotated terms on exact pages; it returns source hits without encoding calculation dependencies. No comparative reviewer time study has been conducted.

## Supplied sample

The authorized local package includes the restricted inventory, exact source screenshots, checked TCS-9B rows and audit report. The spot check verifies what the two submitted PDFs print. The reviewer still needs to establish whether both rows refer to identical limits before directing a correction.

The supplied set contained 15 documents and 774 pages, slides or sheets. The initial ingestion took 710.4 seconds summed across documents on the development workstation with OCR disabled. Validation reruns took 5–9 seconds with cached workbook data. These timings describe the supplied corpus on this workstation.

Broader performance, field precision, recall, false-positive rate, human-review agreement and time savings require a representative annotated corpus and independent reviewers. The current evidence supports a working sample audit and reproducible controlled results.
