# Acceptance evidence

| Check | Result |
|---|---|
| Python suite on SQLite, including Playwright Chromium | 19 passed, 0 failed, 0 skipped |
| Native PostgreSQL 17 backend suite | 18 passed, 0 failed, 0 skipped; the Chromium test was run separately with SQLite |
| Frontend build and Vitest | Build passed; 2 passed, 0 failed |
| Alembic | Upgrade and schema consistency checked on PostgreSQL; SQLite upgrade tested |
| Optional local OCR | Raster smoke test recovered the target numeric tokens; one line split across OCR boxes |
| Supplied NH-753B audit | 15 processed documents, 774 pages/slides/sheets, 1,031 claims, 2,420 checks and 63 machine observations; zero validation-module errors |
| Original evidence | Checked TCS-9B rows on both original PDF pages and rendered both via the source-view API |
| Artifacts | Opened three public PDFs and the restricted PDF; inspected the ten-slide presentation with its parser |

The browser test starts an isolated local server and exercises creation, upload, background status, evidence viewing, reviewer decisions and PDF download. Backend regression tests cover controlled structure and chainage comparisons, uncertain OCR handling, BOQ arithmetic, numbered revisions, duplicate candidates, bounded risk propagation, hash-chain verification and project deletion. Repeated seeding leaves the fixture at four submitted documents.

Earlier verification runs exposed a PostgreSQL rule identifier limit, rotated PDF table reconstruction, reviewer selector labeling and repeated demo imports. Each was corrected and retested. The final test suites emit dependency deprecation warnings. Docker was unavailable, so the Compose runtime was not exercised. Field-level accuracy and reviewer agreement remain unmeasured on a representative real corpus.
