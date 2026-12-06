"""Spreadsheet extraction. Both cached values and formulas are kept so the audit can verify
arithmetic, follow cross-sheet references and detect broken formulas (#REF!)."""
from __future__ import annotations

import pickle
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter

from app.core.config import get_settings
from app.services.extraction.content import DocumentContent, PageData, TableData

MAX_ROWS = 20000
MAX_COLS = 60
EMPTY_ROW_STOP = 400
ERROR_VALUES = {"#REF!", "#DIV/0!", "#VALUE!", "#N/A", "#NAME?", "#NUM!", "#NULL!"}


@dataclass
class SheetModel:
    name: str
    index: int
    values: dict[tuple[int, int], Any] = field(default_factory=dict)
    formulas: dict[tuple[int, int], str] = field(default_factory=dict)
    max_row: int = 0
    max_col: int = 0
    truncated: bool = False

    def v(self, r: int, c: int):
        return self.values.get((r, c))

    def f(self, r: int, c: int) -> str | None:
        return self.formulas.get((r, c))

    def errors(self) -> list[tuple[int, int, str]]:
        out = []
        for (r, c), v in self.values.items():
            if isinstance(v, str) and v.strip() in ERROR_VALUES:
                out.append((r, c, v.strip()))
        for (r, c), f in self.formulas.items():
            if "#REF!" in f and (r, c) not in {(e[0], e[1]) for e in out}:
                out.append((r, c, "#REF! in formula"))
        return out


@dataclass
class WorkbookModel:
    sheets: dict[str, SheetModel]
    order: list[str]

    def sheet(self, name: str) -> SheetModel | None:
        if name in self.sheets:
            return self.sheets[name]
        low = {k.strip().lower(): k for k in self.sheets}
        key = low.get(name.strip().lower())
        return self.sheets.get(key) if key else None


def addr(r: int, c: int) -> str:
    return f"{get_column_letter(c)}{r}"


def cell_ref(sheet: str, r: int, c: int) -> str:
    return f"'{sheet}'!{addr(r, c)}"


def _load(path: Path) -> WorkbookModel:
    wb_v = openpyxl.load_workbook(path, data_only=True, read_only=True)
    wb_f = openpyxl.load_workbook(path, data_only=False, read_only=True)
    sheets: dict[str, SheetModel] = {}
    order: list[str] = []
    for idx, ws_v in enumerate(wb_v.worksheets):
        ws_f = wb_f[ws_v.title]
        sm = SheetModel(name=ws_v.title, index=idx + 1)
        empty_run = 0
        for r_i, (row_v, row_f) in enumerate(zip(
                ws_v.iter_rows(max_col=MAX_COLS, values_only=True),
                ws_f.iter_rows(max_col=MAX_COLS, values_only=True)), start=1):
            if r_i > MAX_ROWS:
                sm.truncated = True
                break
            any_val = False
            for c_i, (val, fv) in enumerate(zip(row_v, row_f), start=1):
                if val is not None:
                    sm.values[(r_i, c_i)] = val
                    any_val = True
                    sm.max_col = max(sm.max_col, c_i)
                if isinstance(fv, str) and fv.startswith("="):
                    sm.formulas[(r_i, c_i)] = fv
                    any_val = True
                    sm.max_col = max(sm.max_col, c_i)
            if any_val:
                sm.max_row = r_i
                empty_run = 0
            else:
                empty_run += 1
                if empty_run > EMPTY_ROW_STOP:
                    break
        sheets[sm.name] = sm
        order.append(sm.name)
    wb_v.close()
    wb_f.close()
    return WorkbookModel(sheets=sheets, order=order)


def load_workbook_model(path: Path, sha256: str | None = None) -> WorkbookModel:
    settings = get_settings()
    cache = settings.cache_dir / f"{sha256}.wb.pkl" if sha256 else None
    if cache and cache.exists():
        with open(cache, "rb") as f:
            return pickle.load(f)
    try:
        model = _load(path)
    except Exception as exc:
        raise ValueError(f"corrupt or unreadable spreadsheet: {exc}") from exc
    if cache:
        with open(cache, "wb") as f:
            pickle.dump(model, f, protocol=pickle.HIGHEST_PROTOCOL)
    return model


def _fmt(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}" if abs(v) < 1e6 else f"{v:.2f}"
    return re.sub(r"\s+", " ", str(v)).strip()


def extract_xlsx(path: Path, sha256: str | None = None, progress_cb=None) -> DocumentContent:
    wb = load_workbook_model(path, sha256)
    content = DocumentContent(file_format="xlsx")
    for i, name in enumerate(wb.order):
        sm = wb.sheets[name]
        # Searchable text: header rows + labels (first 3000 rows), not every numeric cell
        lines = []
        for r in range(1, min(sm.max_row, 3000) + 1):
            cells = [_fmt(sm.v(r, c)) for c in range(1, min(sm.max_col, 30) + 1)]
            if any(cells):
                lines.append(" | ".join(x for x in cells if x))
        content.pages.append(PageData(page_no=sm.index, text="\n".join(lines), label=name))
        disp_rows = []
        for r in range(1, min(sm.max_row, 400) + 1):
            disp_rows.append([_fmt(sm.v(r, c)) for c in range(1, min(sm.max_col, 40) + 1)])
        content.tables.append(TableData(page_no=sm.index, index=0, rows=disp_rows, heading=name,
                                        method="openpyxl.sheet"))
        errs = sm.errors()
        if errs:
            content.warnings.append(f"sheet '{name}': {len(errs)} error cells (e.g. {addr(errs[0][0], errs[0][1])} {errs[0][2]})")
        if sm.truncated:
            content.warnings.append(f"sheet '{name}': truncated at {MAX_ROWS} rows")
        if progress_cb:
            progress_cb((i + 1) / len(wb.order))
    content.meta = {"sheets": wb.order}
    return content


def extract_csv(path: Path) -> DocumentContent:
    import pandas as pd
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding_errors="replace")
    except Exception as exc:
        raise ValueError(f"unreadable CSV: {exc}") from exc
    rows = [list(df.columns)] + df.values.tolist()
    content = DocumentContent(file_format="csv")
    content.pages.append(PageData(page_no=1, text="\n".join(" | ".join(map(str, r)) for r in rows[:3000]),
                                  label=path.name))
    content.tables.append(TableData(page_no=1, index=0, rows=[[str(c) for c in r] for r in rows[:5000]],
                                    heading=path.name, method="pandas.read_csv"))
    return content
