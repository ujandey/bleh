# API and data contract

Open the live server's `/docs` for the generated OpenAPI description. Requests and responses use JSON except for multipart uploads, original files, page rasters and reports.

| Operation | Route | Contract |
|---|---|---|
| Start or list audits | POST /api/projects, GET /api/projects | Project identity, highway number, scope, reference date and processing counts |
| Upload and monitor | POST /api/projects/{id}/documents, GET /api/projects/{id}/jobs | Multipart field `files`, with per-file acceptance and durable job IDs |
| Run checks | POST /api/projects/{id}/validate | Queues validation and returns a job ID or an existing-queue indication |
| Read engineering data | GET /api/projects/{id}/claims, /crossdoc, /compliance, /boq-items, /calculations, /integrity | Source coordinates, raw and normalized values, check statuses and qualifications |
| Read a source | GET /api/documents/{id}/pages/{n}, /pages/{n}/image, /sheet, /file | One-based page number or sheet name and cell; originals downloaded as attachments |
| Inspect provenance | GET /api/projects/{id}/graph, /graph/search, /graph/trace | Typed nodes and edges, bounded neighborhood and downstream dependencies |
| Review observations | GET /api/findings/{id}, POST /api/findings/{id}/review | Evidence and history; reviewer records status, comment and resolution |
| Verify and export | GET /api/audit/verify, /api/projects/{id}/report.pdf | Audit chain state and PDF review report |

The role header is for the local demo. The browser admits only its own origin, and the documented launch uses a loopback listener. A verified document or arithmetic inconsistency is distinct from a human confirmation. Treat failure or partial validation statuses as visible diagnostics. A successful upload means the file registered for background processing.
