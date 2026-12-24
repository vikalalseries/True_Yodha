"""One role, one card (#82).

A company posts one role in many cities, and each opening is a job of its own.
Every list a person reads shows the role once and says how many openings it has.
A role is the company plus the database's label for the job (`public.job_role`,
read as `role_key`). Nothing here compares titles.

Rows are `jobs` columns: `job_id`, `company_name`, `role_key`. A match row nests
them, so pass it through `job_of` first.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

Role = tuple[str, str]
Row = TypeVar("Row")


def job_of(match_row: Mapping[str, Any]) -> dict[str, Any]:
    """The job inside a match row, with its id."""
    return {**(match_row.get("jobs") or {}), "job_id": match_row.get("job_id")}


def role_of(job: Mapping[str, Any]) -> Role | None:
    """What makes two jobs the same card. None when the job has no role to compare."""
    company, role = (
        " ".join(str(job.get(field) or "").casefold().split())
        for field in ("company_name", "role_key")
    )
    return (company, role) if role else None


def one_per_role(
    rows: Iterable[Row], *, job: Callable[[Row], Mapping[str, Any]] = job_of  # type: ignore[assignment]
) -> list[Row]:
    """The first row of each role, in the order given: rank first, then call this.
    Match rows by default. A row with no role is never merged."""
    seen: set[Role] = set()
    out: list[Row] = []
    for row in rows:
        role = role_of(job(row))
        if role is not None:
            if role in seen:
                continue
            seen.add(role)
        out.append(row)
    return out


@dataclass(frozen=True)
class RoleSet:
    """Jobs, and the roles they stand for: what a person passed on, or what is
    already on their list. A role covers its openings in every city."""

    job_ids: frozenset[str] = frozenset()
    roles: frozenset[Role] = frozenset()

    @classmethod
    def of(cls, jobs: Iterable[Mapping[str, Any]]) -> "RoleSet":
        rows = list(jobs)
        return cls(
            job_ids=frozenset(str(row["job_id"]) for row in rows if row.get("job_id")),
            roles=frozenset(role for row in rows if (role := role_of(row)) is not None),
        )

    def covers(self, job: Mapping[str, Any]) -> bool:
        return str(job.get("job_id") or "") in self.job_ids or role_of(job) in self.roles

    def __or__(self, other: "RoleSet") -> "RoleSet":
        return RoleSet(self.job_ids | other.job_ids, self.roles | other.roles)


def passed_by(db: Any, user_id: str) -> RoleSet:
    """What this person passed on. A row without a role is one listing they
    dismissed (a dead link, a job cleared from Saved), and covers only itself."""
    return RoleSet.of(
        db.table("user_dismissed_job_cards")
        .select("job_id, company_name, role_key")
        .eq("user_id", user_id)
        .execute()
        .data
        or []
    )
