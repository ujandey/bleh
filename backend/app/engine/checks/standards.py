"""5.9 Temporal standards applicability.

For milestone date T, applicable edition = argmax_k { t_k ≤ T } over the editions' effective dates.
A citation is flagged if it names an edition that is superseded at T, or not yet effective at T.
The edition table is ILLUSTRATIVE (to be verified).
"""
from __future__ import annotations

from datetime import date

from app.engine.checks.base import make_finding
from app.engine.config import standards
from app.engine.models import Finding, Project, SourceRef


def applicable_edition(editions: list[dict], T: date) -> dict | None:
    eligible = [e for e in editions if date.fromisoformat(e["effective_from"]) <= T]
    return max(eligible, key=lambda e: date.fromisoformat(e["effective_from"])) if eligible else None


class StandardsCheck:
    name = "standards"

    def run(self, project: Project) -> list[Finding]:
        T = project.milestone_date
        reg = standards()["standards"]
        if T is None:
            project.meta["standards"] = "not enough data (no milestone date)"
            return []
        out, seen = [], set()
        for c in project.citations:
            entry = reg.get(c.standard)
            if entry is None:
                continue
            app = applicable_edition(entry["editions"], T)
            cited = next((e for e in entry["editions"] if e["year"] == c.year), None)
            if app is None or app["year"] == c.year:
                continue
            key = (c.standard, c.year)
            if key in seen:
                continue
            seen.add(key)
            if cited and date.fromisoformat(cited["effective_from"]) > T:
                status = "not yet effective"
            elif c.year < app["year"]:
                status = "superseded"
            else:
                status = "not in edition registry"
            reg_ref = SourceRef(document="standards_versions.json", cell=c.standard,
                                quote=f"editions {[e['year'] for e in entry['editions']]} (ILLUSTRATIVE – verify)",
                                provenance="SYNTHETIC")
            out.append(make_finding(
                "STD-VERSION", title=f"{c.raw} cited; edition {status} at {T.isoformat()}",
                explanation=(f"The DPR cites {c.standard} ({c.year}). For the milestone date {T.isoformat()} the "
                             f"applicable edition in the registry is {app['year']}. Edition dates are illustrative."),
                formula=f"applicable = argmax_k {{t_k ≤ {T.isoformat()}}} = {c.standard}-{app['year']} ≠ cited {c.year}",
                evidence=[c.source, reg_ref], location=f"{c.standard}-{c.year}", line_key=f"std:{c.standard}:{c.year}",
                data={"cited": c.year, "applicable": app["year"], "status": status}))
        return out
