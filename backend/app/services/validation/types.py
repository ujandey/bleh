"""Shared drafts produced by every check module and persisted by the engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Evidence classes (never conflated)
VERIFIED = "VERIFIED_INCONSISTENCY"          # deterministic arithmetic / document-vs-document contradiction
NONCOMPLIANCE = "POTENTIAL_NONCOMPLIANCE"     # design value vs an applicable requirement
MISSING = "MISSING_EVIDENCE"                  # required support not found in the submitted material
ANOMALY = "ANOMALY_REQUIRES_INVESTIGATION"    # pattern that needs a human to interpret

SEVERITY_ORDER = {"CRITICAL": 0, "MAJOR": 1, "MINOR": 2, "ADVISORY": 3}


@dataclass
class EvidenceDraft:
    document_id: int | None
    page_no: int | None
    location_ref: str | None
    excerpt: str | None = None
    bbox: list[float] | None = None
    role: str = "SUPPORTING"  # SOURCE_A|SOURCE_B|SUPPORTING|CALCULATION|ABSENCE
    label: str | None = None
    claim_id: int | None = None
    kind: str = "SOURCE"


@dataclass
class FindingDraft:
    check_family: str
    check_key: str  # stable identity -> fingerprint (reviewer decisions survive re-runs)
    title: str
    finding_class: str
    category: str
    severity: str
    description: str
    why_flagged: str
    suggested_action: str
    conflicting_values: list[dict[str, Any]] = field(default_factory=list)
    rule_ref: dict[str, Any] | None = None
    calculation: dict[str, Any] | None = None
    confidence: float | None = None
    meci: float | None = None
    financial_exposure_inr: float | None = None
    documents_examined: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    affected_entities: list[str] = field(default_factory=list)
    evidence: list[EvidenceDraft] = field(default_factory=list)


@dataclass
class ResultDraft:
    check_family: str
    check_key: str
    subject: str
    status: str  # PASS|FAIL|REVIEW_REQUIRED|NOT_ENOUGH_DATA|NOT_APPLICABLE|CONSISTENT|INCONSISTENT
    details: dict[str, Any] = field(default_factory=dict)
    finding_key: str | None = None


@dataclass
class CheckOutput:
    findings: list[FindingDraft] = field(default_factory=list)
    results: list[ResultDraft] = field(default_factory=list)
    calculations: list[dict[str, Any]] = field(default_factory=list)
    graph_nodes: list[dict[str, Any]] = field(default_factory=list)
    graph_edges: list[dict[str, Any]] = field(default_factory=list)

    def extend(self, other: CheckOutput) -> None:
        self.findings.extend(other.findings)
        self.results.extend(other.results)
        self.calculations.extend(other.calculations)
        self.graph_nodes.extend(other.graph_nodes)
        self.graph_edges.extend(other.graph_edges)
