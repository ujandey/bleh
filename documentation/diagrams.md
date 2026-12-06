# System diagrams

## Architecture and data flow

```mermaid
flowchart LR
    Reviewer --> UI[React workbench]
    UI --> API[FastAPI]
    API --> Queue[In-process jobs]
    API --> DB[(SQLAlchemy database)]
    Queue --> Source[(Content-addressed originals)]
    Queue --> Extract[PDF, workbook and OCR adapters]
    Extract --> DB
    DB --> Check[Deterministic engineering checks]
    Check --> Graph[NetworkX provenance and dependencies]
    Check --> DB
    Graph --> DB
    DB --> PDF[ReportLab audit report]
    PDF --> UI
```

## Entity relationships

```mermaid
erDiagram
    PROJECT ||--o{ DOCUMENT : contains
    DOCUMENT ||--o{ DOCUMENT_REVISION : has
    DOCUMENT ||--o{ PAGE : contains
    DOCUMENT ||--o{ EXTRACTED_CLAIM : supplies
    EXTRACTED_CLAIM ||--o{ EVIDENCE_REFERENCE : supports
    PROJECT ||--o{ VALIDATION_RUN : runs
    VALIDATION_RUN ||--o{ VALIDATION_RESULT : emits
    PROJECT ||--o{ FINDING : tracks
    FINDING ||--o{ FINDING_EVIDENCE : cites
    EVIDENCE_REFERENCE ||--o{ FINDING_EVIDENCE : links
    FINDING ||--o{ REVIEWER_DECISION : receives
    TECHNICAL_RULE ||--o{ RULE_VERSION : versions
```

## Synthetic evidence path

```mermaid
flowchart LR
    A[12.500 km main DPR] -->|EXTRACTED_FROM| D[DPR page 1]
    B[12.550 km schedule] -->|EXTRACTED_FROM| S[Schedule B page 1]
    A -->|CONTRADICTS| B
    A -->|SUPPORTS| F[Design length review]
    B -->|SUPPORTS| F
```
