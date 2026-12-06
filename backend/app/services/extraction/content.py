"""In-memory representation of extracted document content (format-independent)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TextBlock:
    bbox: tuple[float, float, float, float]
    text: str


@dataclass
class PageData:
    page_no: int
    text: str
    label: str | None = None
    width: float | None = None
    height: float | None = None
    rotation: int = 0
    is_scanned: bool = False
    ocr_confidence: float | None = None
    blocks: list[TextBlock] = field(default_factory=list)
    low_confidence_lines: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class TableData:
    page_no: int
    index: int
    rows: list[list[str]]
    heading: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    cell_bboxes: list[list[Any]] | None = None
    method: str = "pymupdf.find_tables"


@dataclass
class DocumentContent:
    file_format: str
    pages: list[PageData] = field(default_factory=list)
    tables: list[TableData] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.pages)
