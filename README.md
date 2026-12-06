# RAKSHAK

**Road Audit, Knowledge, Safety & Highway Assurance Kernel**

The engineering integrity layer for India's highways.

RAKSHAK extracts highway engineering data from submitted documents, runs deterministic checks and lets reviewers open the source page or workbook cell behind an observation. Read [the concept note](documentation/concept_note.md), [technical documentation](documentation/technical_documentation.md) and [demo script](documentation/demo.md).

## Run locally

Prerequisites are Python 3.12+ and Node 22.12+ with npm. PowerShell commands below run from this repository root. On macOS and Linux, replace `.venv/Scripts/python` with `.venv/bin/python`, `npm.cmd` with `npm`, and set `PYTHONPATH` using `export PYTHONPATH=backend`.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
$env:PYTHONPATH = 'backend'
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python scripts/seed_demo.py
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Open [the workspace](http://127.0.0.1:8000/) or [OpenAPI explorer](http://127.0.0.1:8000/docs). The default reviewer can create projects and upload documents. To practice an administrative action, use the local role picker. After package installation the core workflow runs offline. SQLite, source files and caches live in `var/`. For scanned pages install `backend/requirements-ocr.txt` and set `RAKSHAK_OCR_ENGINE=rapidocr` before launching. The PaddleOCR-derived local models run through ONNX.

## Restricted NHAI sample

The official Hackathon 8.0 notice restricts the supplied NH‑753B material to the hackathon. Keep the sources, database, caches and real audit exports in the authorized local environment. The public reproducibility fixture is synthetic. Run this command before starting the server to import the supplied folder.

```powershell
.venv/Scripts/python scripts/seed_demo.py --sample-dir '../_dataset_raw/NH753B Sagbara Netrang/x'
```

Uploads are also available in the Documents workspace. Large drawings take longer than ordinary text PDFs. Use the same database configuration for importing and serving. [NHAI Hackathon portal](https://hackathon.nhai.org/Hackathon/)

## PostgreSQL and Compose

Copy `.env.example` to `.env`, set a URL-safe `POSTGRES_PASSWORD`, and run `docker compose up --build`. The app container applies Alembic migrations. It publishes only to host loopback, and the database has no published port. The browser uses the same local URL. Native PostgreSQL 17 was exercised independently. Docker was unavailable on the verification workstation. Treat this as a single-operator prototype because role selection uses a client header. Use a trusted workstation and a single server worker. A production deployment requires a verified identity provider, project authorization, durable jobs and workload isolation.

## Verify

```powershell
.venv/Scripts/python -m playwright install chromium
.venv/Scripts/python -m pytest
npm.cmd --prefix frontend test
.venv/Scripts/python -m alembic check
```

The browser test starts an isolated local API and exercises the built frontend. Run `.venv/Scripts/python scripts/package_submission.py` to regenerate the concept note, technical PDF, presentation and synthetic report.
