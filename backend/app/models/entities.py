"""Relational data model.

Design rules enforced here:
* Original files are stored on disk (content-addressed by SHA-256); only metadata lives in the DB.
* Raw extracted values are never overwritten: ExtractedClaim keeps ``raw_text``/``raw_value`` next to
  ``normalized_value``.
* Machine findings and human decisions are separate tables (Finding vs ReviewerDecision).
* AuditEvent rows form a SHA-256 hash chain (tamper evidence inside the application).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# --------------------------------------------------------------------------- users / projects
class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer")  # admin|reviewer|viewer
    api_token_hash: Mapped[str | None] = mapped_column(String(128))


class Project(TimestampMixin, Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    highway_number: Mapped[str | None] = mapped_column(String(64))
    length_km: Mapped[float | None] = mapped_column(Float)
    location: Mapped[str | None] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    reference_date: Mapped[str | None] = mapped_column(String(32))  # used for standard applicability
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    documents: Mapped[list[Document]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ProjectMembership(TimestampMixin, Base):
    __tablename__ = "project_memberships"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="reviewer")


# --------------------------------------------------------------------------- documents
class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("project_id", "sha256", name="uq_document_project_sha"),
        Index("ix_documents_project", "project_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    filename: Mapped[str] = mapped_column(String(400), nullable=False)
    title: Mapped[str | None] = mapped_column(String(400))
    doc_type: Mapped[str] = mapped_column(String(64), default="OTHER")
    file_format: Mapped[str] = mapped_column(String(16))
    family_key: Mapped[str | None] = mapped_column(String(200))  # groups revisions of the same document
    revision_label: Mapped[str | None] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    storage_path: Mapped[str] = mapped_column(String(600), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="UPLOADED")  # UPLOADED|PROCESSING|PROCESSED|FAILED
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    status_message: Mapped[str | None] = mapped_column(Text)
    source_reliability: Mapped[float] = mapped_column(Float, default=0.8)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    extraction_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    project: Mapped[Project] = relationship(back_populates="documents")
    pages: Mapped[list[Page]] = relationship(back_populates="document", cascade="all, delete-orphan")


class DocumentRevision(TimestampMixin, Base):
    __tablename__ = "document_revisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    revision_label: Mapped[str | None] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    supersedes_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(Text)


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("document_id", "page_no"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-based physical page / slide / sheet index
    label: Mapped[str | None] = mapped_column(String(200))  # printed page label, slide title or sheet name
    width: Mapped[float | None] = mapped_column(Float)
    height: Mapped[float | None] = mapped_column(Float)
    rotation: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str | None] = mapped_column(Text)
    text_sha256: Mapped[str | None] = mapped_column(String(64))
    is_scanned: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    document: Mapped[Document] = relationship(back_populates="pages")


class ExtractedTable(Base):
    __tablename__ = "extracted_tables"
    __table_args__ = (Index("ix_tables_doc_page", "document_id", "page_no"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)
    table_index: Mapped[int] = mapped_column(Integer, default=0)
    heading: Mapped[str | None] = mapped_column(String(400))
    bbox: Mapped[list[float] | None] = mapped_column(JSON)
    n_rows: Mapped[int] = mapped_column(Integer, default=0)
    n_cols: Mapped[int] = mapped_column(Integer, default=0)
    rows: Mapped[list[list[Any]]] = mapped_column(JSON, default=list)
    cell_bboxes: Mapped[list[Any] | None] = mapped_column(JSON)
    method: Mapped[str] = mapped_column(String(64), default="pymupdf.find_tables")


# --------------------------------------------------------------------------- claims & entities
class EngineeringEntity(TimestampMixin, Base):
    __tablename__ = "engineering_entities"
    __table_args__ = (UniqueConstraint("project_id", "entity_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(200), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    chainage_m: Mapped[float | None] = mapped_column(Float)
    chainage_end_m: Mapped[float | None] = mapped_column(Float)
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class Parameter(Base):
    __tablename__ = "parameters"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    domain: Mapped[str] = mapped_column(String(64), default="general")
    canonical_unit: Mapped[str | None] = mapped_column(String(32))
    tolerance_abs: Mapped[float] = mapped_column(Float, default=0.0)
    tolerance_rel: Mapped[float] = mapped_column(Float, default=0.0)


class ExtractedClaim(TimestampMixin, Base):
    __tablename__ = "extracted_claims"
    __table_args__ = (
        Index("ix_claims_project_param", "project_id", "parameter"),
        Index("ix_claims_entity", "project_id", "entity_key"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSON)
    location_ref: Mapped[str | None] = mapped_column(String(300))  # e.g. "Table 6-2", "Sheet 'RECAP (HAM)'!C45"
    entity_key: Mapped[str] = mapped_column(String(200), nullable=False)
    parameter: Mapped[str] = mapped_column(String(160), nullable=False)
    raw_text: Mapped[str | None] = mapped_column(Text)
    raw_value: Mapped[str | None] = mapped_column(String(200))
    normalized_value: Mapped[float | None] = mapped_column(Float)
    value_text: Mapped[str | None] = mapped_column(String(300))  # for non-numeric values
    unit: Mapped[str | None] = mapped_column(String(32))
    normalized_unit: Mapped[str | None] = mapped_column(String(32))
    precision: Mapped[float | None] = mapped_column(Float)  # rounding step of the value as printed (normalized units)
    extraction_method: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.9)
    validation_status: Mapped[str] = mapped_column(String(32), default="UNVALIDATED")
    is_derived: Mapped[bool] = mapped_column(Boolean, default=False)
    derived_from: Mapped[list[int] | None] = mapped_column(JSON)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)


class EvidenceReference(TimestampMixin, Base):
    __tablename__ = "evidence_references"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    claim_id: Mapped[int | None] = mapped_column(ForeignKey("extracted_claims.id", ondelete="SET NULL"))
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSON)
    location_ref: Mapped[str | None] = mapped_column(String(300))
    excerpt: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(32), default="SOURCE")  # SOURCE|CALCULATION|ABSENCE


# --------------------------------------------------------------------------- quantities / BOQ
class Calculation(TimestampMixin, Base):
    __tablename__ = "calculations"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    calc_key: Mapped[str] = mapped_column(String(200), nullable=False)
    calc_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(400), nullable=False)
    method: Mapped[str] = mapped_column(Text)
    inputs: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    assumptions: Mapped[list[str] | None] = mapped_column(JSON)
    missing_inputs: Mapped[list[str] | None] = mapped_column(JSON)
    qualifications: Mapped[list[str] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="COMPUTED")  # COMPUTED|NOT_ENOUGH_DATA


class Quantity(TimestampMixin, Base):
    __tablename__ = "quantities"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(200))
    quantity_type: Mapped[str] = mapped_column(String(100))
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))  # RECONSTRUCTED|BOQ|EXTRACTED
    calculation_id: Mapped[int | None] = mapped_column(ForeignKey("calculations.id", ondelete="SET NULL"))
    claim_id: Mapped[int | None] = mapped_column(ForeignKey("extracted_claims.id", ondelete="SET NULL"))


class BOQItem(TimestampMixin, Base):
    __tablename__ = "boq_items"
    __table_args__ = (Index("ix_boq_project", "project_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    sheet: Mapped[str] = mapped_column(String(120))
    row: Mapped[int] = mapped_column(Integer)
    sub_estimate: Mapped[str | None] = mapped_column(String(300))
    item_no: Mapped[str | None] = mapped_column(String(32))
    item_code: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(32))
    quantity: Mapped[float | None] = mapped_column(Float)
    rate: Mapped[float | None] = mapped_column(Float)
    amount: Mapped[float | None] = mapped_column(Float)
    quantity_ref: Mapped[str | None] = mapped_column(String(200))
    amount_formula: Mapped[str | None] = mapped_column(String(400))
    computed_amount: Mapped[float | None] = mapped_column(Float)
    arithmetic_status: Mapped[str] = mapped_column(String(32), default="UNCHECKED")
    cell_refs: Mapped[dict[str, str] | None] = mapped_column(JSON)


# --------------------------------------------------------------------------- rules
class TechnicalRule(TimestampMixin, Base):
    __tablename__ = "technical_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(400), nullable=False)
    standard_id: Mapped[str | None] = mapped_column(String(80))
    clause_id: Mapped[str | None] = mapped_column(String(80))
    domain: Mapped[str] = mapped_column(String(64))
    project_stage: Mapped[str | None] = mapped_column(String(64))
    geographic_applicability: Mapped[str | None] = mapped_column(String(120))
    source_document: Mapped[str | None] = mapped_column(String(300))
    validation_logic: Mapped[str] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    versions: Mapped[list[RuleVersion]] = relationship(back_populates="rule", cascade="all, delete-orphan")


class RuleVersion(Base):
    __tablename__ = "rule_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("technical_rules.id", ondelete="CASCADE"), nullable=False)
    edition: Mapped[str | None] = mapped_column(String(40))
    effective_from: Mapped[str | None] = mapped_column(String(32))
    superseded_on: Mapped[str | None] = mapped_column(String(32))
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    notes: Mapped[str | None] = mapped_column(Text)
    rule: Mapped[TechnicalRule] = relationship(back_populates="versions")


# --------------------------------------------------------------------------- graph
class GraphNode(Base):
    __tablename__ = "graph_nodes"
    __table_args__ = (UniqueConstraint("project_id", "node_key"), Index("ix_gn_type", "project_id", "node_type"))
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    node_key: Mapped[str] = mapped_column(String(300), nullable=False)
    node_type: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(400), nullable=False)
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class GraphEdge(Base):
    __tablename__ = "graph_edges"
    __table_args__ = (Index("ix_ge_src", "project_id", "source_key"), Index("ix_ge_tgt", "project_id", "target_key"))
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    source_key: Mapped[str] = mapped_column(String(300), nullable=False)
    target_key: Mapped[str] = mapped_column(String(300), nullable=False)
    edge_type: Mapped[str] = mapped_column(String(40), nullable=False)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JSON)


# --------------------------------------------------------------------------- validation & findings
class ValidationRun(Base):
    __tablename__ = "validation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(32), default="RUNNING")
    stats: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (Index("ix_vr_run", "run_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("validation_runs.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    check_family: Mapped[str] = mapped_column(String(64), nullable=False)  # CROSS_DOC|TABLE_ARITHMETIC|COMPLIANCE|...
    check_key: Mapped[str] = mapped_column(String(300), nullable=False)
    subject: Mapped[str] = mapped_column(String(400))
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # PASS|FAIL|REVIEW_REQUIRED|NOT_ENOUGH_DATA|NOT_APPLICABLE|CONSISTENT
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    finding_id: Mapped[int | None] = mapped_column(ForeignKey("findings.id", ondelete="SET NULL"))


class Finding(TimestampMixin, Base):
    __tablename__ = "findings"
    __table_args__ = (UniqueConstraint("project_id", "fingerprint"), Index("ix_findings_project", "project_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("validation_runs.id", ondelete="SET NULL"))
    code: Mapped[str] = mapped_column(String(32), nullable=False)  # RKS-0001
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    check_key: Mapped[str] = mapped_column(String(300))
    title: Mapped[str] = mapped_column(String(400), nullable=False)
    # Evidence class: VERIFIED_INCONSISTENCY | POTENTIAL_NONCOMPLIANCE | MISSING_EVIDENCE | ANOMALY_REQUIRES_INVESTIGATION
    finding_class: Mapped[str] = mapped_column(String(48), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)  # neutral label, e.g. "Potential duplicate"
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # CRITICAL|MAJOR|MINOR|ADVISORY
    description: Mapped[str] = mapped_column(Text, nullable=False)
    why_flagged: Mapped[str | None] = mapped_column(Text)
    conflicting_values: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    rule_ref: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    calculation: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    confidence: Mapped[float | None] = mapped_column(Float)
    meci: Mapped[float | None] = mapped_column(Float)
    financial_exposure_inr: Mapped[float | None] = mapped_column(Float)
    suggested_action: Mapped[str | None] = mapped_column(Text)
    documents_examined: Mapped[list[str] | None] = mapped_column(JSON)
    missing_evidence: Mapped[list[str] | None] = mapped_column(JSON)
    affected_entities: Mapped[list[str] | None] = mapped_column(JSON)
    reviewer_status: Mapped[str] = mapped_column(String(32), default="NEW")
    reviewer_comment: Mapped[str | None] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(Text)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)  # false if no longer produced by latest run
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    evidence: Mapped[list[FindingEvidence]] = relationship(back_populates="finding", cascade="all, delete-orphan")


class FindingEvidence(Base):
    __tablename__ = "finding_evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), nullable=False)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence_references.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="SUPPORTING")  # SOURCE_A|SOURCE_B|SUPPORTING|CALCULATION|ABSENCE
    label: Mapped[str | None] = mapped_column(String(300))
    finding: Mapped[Finding] = relationship(back_populates="evidence")
    evidence_ref: Mapped[EvidenceReference] = relationship()


class ReviewerDecision(TimestampMixin, Base):
    __tablename__ = "reviewer_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewer_name: Mapped[str] = mapped_column(String(128))
    previous_status: Mapped[str] = mapped_column(String(32))
    new_status: Mapped[str] = mapped_column(String(32))
    comment: Mapped[str | None] = mapped_column(Text)
    modified_fields: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (UniqueConstraint("seq"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    project_id: Mapped[int | None] = mapped_column(Integer)  # deliberately not a FK: audit survives deletion
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), default="system")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ProcessingJob(TimestampMixin, Base):
    __tablename__ = "processing_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    job_type: Mapped[str] = mapped_column(String(32))  # INGEST|VALIDATE
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(32), default="QUEUED")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewQueueItem(TimestampMixin, Base):
    """Uncertain extractions (low OCR confidence, ambiguous parse) awaiting a human."""
    __tablename__ = "review_queue"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list[float] | None] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(300))
    raw_text: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
