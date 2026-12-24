"""A company page's roles in one Supabase hop, grouped per role (#82 R5).

`count(*) over ()` read every matching row to number fifty — Axis Bank took
10,480ms for a 14.8ms page — and the page's primary skills were a second hop.
Both opened `slow_200:slow_read` Notices on 2026-10-03. `#82 R5` keeps the
single-hop RPC (`company_roles_page`), grouping live openings by role so Axis
Bank reads as 700 roles across 9,356 openings rather than thousands of repeats.
"""

from __future__ import annotations

from typing import Any

from app.repositories.jobs import JobsRepository

NOTICE_CAUSE_KEY = "slow_200:slow_read:app/repositories/jobs.py:fetch_company_jobs_page"
NOTICE_CAUSE_KEY = "slow_200:slow_read:app/repositories/job_skills_read_model.py:fetch_all_rows"


class _DB:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.rpcs: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, name: str, params: dict[str, Any]) -> "_DB":
        self.rpcs.append((name, params))
        return self

    def execute(self) -> Any:
        class _R:
            pass

        result = _R()
        result.data = self.rows
        return result

    def table(self, name: str) -> Any:
        raise AssertionError(f"a company page makes one hop; it read {name!r} as well")


def _row(
    i: int,
    total: int,
    *,
    openings: int = 1,
    role_total: int | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "job_id": f"j{i}",
        "job_title": f"Role {i}",
        "location": "Mumbai",
        "total_count": total,
        "primary_skills": ["SQL (Programming Language)", "Python (Programming Language)"],
        "openings": openings,
    }
    if role_total is not None:
        row["role_total"] = role_total
    return row


def test_one_call_brings_grouped_roles_openings_skills_and_totals() -> None:
    rows = [_row(0, 9_356, openings=2_247, role_total=700)] + [
        _row(i, 9_356, openings=5, role_total=700) for i in range(1, 51)
    ]
    db = _DB(rows)

    out = JobsRepository(db).fetch_company_jobs_page("Axis Bank", page=1, page_size=50)  # type: ignore[arg-type]

    assert db.rpcs == [
        ("company_roles_page", {"p_company": "Axis Bank", "p_limit": 51, "p_offset": 0})
    ]
    assert len(out["jobs"]) == 50
    assert out["has_next"] is True, "the extra row, not the snapshot, says there is more"
    assert out["total"] == 9_356
    assert out["role_total"] == 700
    assert out["jobs"][0]["openings"] == 2_247
    assert out["jobs"][0]["primary_skills"] == [
        "SQL (Programming Language)",
        "Python (Programming Language)",
    ]


def test_a_company_newer_than_the_directory_still_counts_what_it_shows() -> None:
    db = _DB([_row(i, 0) for i in range(3)])

    out = JobsRepository(db).fetch_company_jobs_page("Brand New Co", page=1, page_size=50)  # type: ignore[arg-type]

    # A total of 0 would mark a page with three live roles as not indexable.
    assert out["total"] == 3
    assert out["role_total"] == 3
    assert out["jobs"][0]["openings"] == 1
    assert out["has_next"] is False
