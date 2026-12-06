# RAKSHAK submission package

| Deliverable | Local artifact |
|---|---|
| Concept note | [Concept note PDF](concept_note.pdf) |
| Working prototype | [Run instructions](../README.md) and [demo script](../documentation/demo.md) |
| Discrepancy outputs | [Synthetic audit PDF](sample_audit_report.pdf) and authorized NH-753B evidence in `restricted/` |
| Technical documentation | [Technical PDF](technical_documentation.pdf), [diagrams](../documentation/diagrams.md), [API](../documentation/api.md) and [evaluation](../documentation/evaluation.md) |
| Source and tests | Repository root, including backend, frontend, schema migrations, tests and fixture generators. See [acceptance evidence](../documentation/verification.md). |
| Presentation | [Ten-slide deck](presentation.pptx) |
| Interface screenshots | [Synthetic dashboard](screenshots/synthetic-overview.png) and restricted NH-753B screenshots |

The `restricted/` folder is local and excluded from Git. It contains the authorized audit PDF, inventory, source screenshots and structured observations. Use those files only as permitted by the NHAI Hackathon 8.0 notice. To regenerate them while the audit is running locally, run `scripts/export_verified_sample.py --project-id ID` with a local `restricted/verification_inputs.json`. The file contains a `finding_prefix` string and a `sources` object mapping exact PDF filenames to lists of expected text tokens.
