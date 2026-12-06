# Technical documentation

## System architecture

The React workbench uses the same origin as the FastAPI API. A bounded in-process queue performs extraction and validation. SQLAlchemy models persist the audit and the document store retains original bytes by SHA-256. NetworkX constructs a scoped provenance graph and exposes local neighborhoods and downstream links. ReportLab generates review PDFs from persisted findings and decisions. SQLite supports the demo and a PostgreSQL Compose profile is provided.

## Extraction and storage

Upload validates file extensions and signatures, calculates SHA-256 while streaming to disk and rejects identical uploads within a project. PDF pages retain text, rotation, dimensions and text fingerprints. Ruled tables retain cell relationships. Workbook sheets retain cached values and formulas separately. DOCX and PPTX store structural pages or slides. Raster and scanned-page text uses local OCR when installed. Uncertainty is surfaced through warnings and the extraction review queue. Drawings are inspected as source text and images, with manual geometry verification.

## Data model

Projects own documents, jobs, runs and findings. Each document retains revisions, pages, extracted tables and claims. A claim has raw and normalized values, engineering context, extraction method, heuristic confidence, page and bounds where available. Findings link via FindingEvidence to EvidenceReference. ReviewerDecision stores decision history. GraphNode and GraphEdge persist local relationships. Calculations, quantities and workbook items retain engineering and arithmetic details. AuditEvent keeps a transaction-serialized SHA-256 chain.

## Comparison and engineering checks

Claim comparison groups by parameter, unit, engineering entity and relevant document family. Engineering tolerance combines a configured allowance and printed rounding precision. MECI divides relative disagreement by relative tolerance, weighted by the geometric mean of confidence and reliability priors. Pairwise details expose tolerance and disagreement. Compatible rounding intervals suppress spurious differences. Heuristic matching requires inspection where structures are nearby or chainage systems differ.

For chainages x and cross-sectional areas A, trapezoidal volume is the sum of mean neighboring areas multiplied by each actual station interval. QDI divides absolute quantity difference by the larger absolute quantity. Comparisons depend on compatible units, chainage extent, scope and material state. Input uncertainty can be bounded in the calculator. Geometry and material suitability remain reviewer questions.

BOQ checks compare cached amounts against quantity times rate. Empty amounts require more data. Signed items require inspection of deduction and credit conventions. Revision comparisons record changed fields and estimate positive quantity and new-item exposure where comparable rates and a base are available. Exposure is a scenario value. Approval and rate checks report the evidence available in the submission.

## Rule governance

The rule registry records source, declared edition, domain, stage and review status. Contract schedule and design-file checks have project-specific applicability. Registry edition checks remain advisory when the governing date, published text or contract applicability is incomplete. The product does not certify IRC or MoRTH compliance. Source references and review decisions remain inspectable.

## Risk and integrity

A bounded, damped graph model assigns prioritization to downstream relationships. Missing evidence remains separately classified. Document hashes fingerprint submitted bytes. Page text hashes fingerprint extracted text. Hash links expose changes to stored audit events relative to an independently trusted head. They establish neither source authenticity nor full audit immutability.

## Performance and evaluation

The supplied-project run processed 15 documents, 774 pages or sheets and 1,031 extracted claims. Ingestion took about 12 minutes summed across documents with OCR disabled. Validation reruns took 5–9 seconds using cached workbook data. Controlled fixtures evaluate known values and reference retrieval. The supplied-project evidence is a targeted manual spot check. Representative precision, recall, false-positive rate and reviewer agreement require a separately annotated set and independent reviewers. A reproducible baseline compares direct values and text search with graph-linked source and dependency retrieval.

## Security and deployment

The prototype operates on loopback, restricts browser origins and serves originals as attachments. Originals and derived caches remain local. The core runs without third-party inference. A local role header demonstrates review interactions. Broad use requires federated identity, membership checks, durable queueing, document parsing isolation and independently secured audit heads.

## Known limitations and roadmap

Semantic adapters target recognizable engineering labels and tables. Complex merged tables, unclassified drawings and workbook formulas without cached values can require manual work. Exact GAD geometry, concrete takeoff across arbitrary workbooks, systematic approval workflow and verified rate databases remain future work. Extend the rule registry through reviewed, dated source versions and evaluate across distinct contracts before operational reliance. Native PostgreSQL 17 migration and workflows were exercised. Compose runtime verification requires an environment with Docker.
