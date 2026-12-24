"""Where a role is open: the job page's choice of cities (#82 R2).

A card stands for a role; its job page lets the person pick which opening to
save, tailor for and apply to. One opening per city, the one `role_openings`
says should stand for it.
"""
from __future__ import annotations

from typing import Any

from app.services.concurrent_reads import run_concurrently
from app.services.match_credibility import location_compatible


def for_job(repo: Any, user_id: str, job_id: str) -> list[dict[str, Any]]:
    """Each place this job's role is open in: the person's own first, then where
    it has most openings."""
    reads = run_concurrently(
        {
            "places": lambda: repo.role_openings(job_id, user_id),
            "profile": lambda: repo.get_list_columns(user_id),
        },
        label="jobs.openings",
    )

    def rank(row: dict[str, Any]) -> int:
        """Their city, then a posting that names only their state, then the rest."""
        if not location_compatible(reads["profile"], row):
            return 2
        return 0 if row.get("location_city") else 1

    places = sorted(reads["places"], key=rank) if reads["profile"].get("target_locations") else reads["places"]
    return [
        {"job_id": str(row["job_id"]), "place": _place(row), "openings": int(row["openings"])}
        for row in places
    ]


def _place(row: dict[str, Any]) -> str:
    # "Maharashtra, India" and "India, India" are postings that name no city.
    named = row.get("location_city") or str(row.get("location") or "").split(",")[0]
    return str(named).strip() or "Anywhere"
