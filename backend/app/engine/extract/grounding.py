"""5.1 Evidence-grounding gate (anti-hallucination).

A candidate fact {value, unit, quote, page} is accepted only if
  (1) the normalised quote occurs on the cited page (case, whitespace, Indian/western digit grouping and
      ₹/Rs folded), and
  (2) the fact's raw number parses out of the quote (so the value is literally present in the evidence).
Everything else is quarantined with a reason and never reaches a check.
"""
from __future__ import annotations

import re

_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def fold(text: str) -> str:
    t = text.lower().replace("₹", "rs ").replace("rs.", "rs ").replace("–", "-").replace("—", "-")
    t = re.sub(r"(?<=\d),(?=\d)", "", t)  # 1,23,456.00 -> 123456.00
    return re.sub(r"\s+", " ", t).strip()


def numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM.findall(fold(text)):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def check(candidate: dict, pages: dict[int, str]) -> tuple[bool, str]:
    quote = str(candidate.get("quote") or "").strip()
    page = candidate.get("page")
    raw = candidate.get("raw_number", candidate.get("value"))
    if not quote:
        return False, "no supporting quote"
    if not isinstance(page, int) or page not in pages:
        return False, f"cited page {page!r} does not exist"
    if fold(quote) not in fold(pages[page]):
        return False, f"quote not found on page {page}"
    try:
        target = float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        return False, "value is not numeric"
    if not any(abs(n - target) <= max(1e-9, abs(target) * 1e-9) for n in numbers_in(quote)):
        return False, "value does not appear in the quote"
    return True, "grounded"


def gate(candidates: list[dict], pages: dict[int, str]) -> tuple[list[dict], list[dict]]:
    accepted, rejected = [], []
    for c in candidates:
        ok, why = check(c, pages)
        (accepted if ok else rejected).append({**c, "grounding": why})
    return accepted, rejected
