"""`role_family_demand` reads public hourly snapshot rows via `shared_cache`.

Measured live on 2026-12-24: a three-family scope (`Banking Services`,
`General Finance`, `Business Operations`) scanned 9,048 buffers and took
1,012 ms on Micro, opening `slow_200:slow_read:app/repositories/scores.py:family_demand_rows`
on `GET /skills/role-standing` (5,320 ms wall time under contention).
`role_family_profile` refreshes once an hour via pg_cron and holds no per-user
data, so repeated reads for the same `(families, seniority)` scope are served
from `shared_cache` without re-hitting Postgres.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.repositories.scores import ScoresRepository
from app.services import shared_cache
from app.services.background import debounce

NOTICE_CAUSE_KEY = "slow_200:slow_read:app/repositories/scores.py:family_demand_rows"


@pytest.fixture(autouse=True)
def _empty_cache():
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()
    debounce._LOCAL_LEASES.clear()
    yield
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()
    debounce._LOCAL_LEASES.clear()


class _RecordingDB:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, name: str, params: dict[str, Any]) -> SimpleNamespace:
        self.calls.append((name, params))
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=list(self.rows)))


def test_family_demand_rows_hits_database_once_per_normalized_scope() -> None:
    db = _RecordingDB(
        [{"taxonomy_key": "sql", "jobs_with_skill": 120, "jobs_must_have": 80, "job_count": 200, "weighted_demand": 200}]
    )
    repo = ScoresRepository(db)  # type: ignore[arg-type]

    first = repo.family_demand_rows(["General Finance", "Banking Services"])
    second = repo.family_demand_rows(["Banking Services", " General Finance ", "Banking Services"])

    assert first == second
    assert db.calls == [
        ("role_family_demand", {"p_families": ["Banking Services", "General Finance"], "p_seniority": None})
    ]


def test_family_demand_rows_keeps_seniority_bands_isolated() -> None:
    db = _RecordingDB([{"taxonomy_key": "python", "jobs_with_skill": 50, "jobs_must_have": 30, "job_count": 100, "weighted_demand": 80}])
    repo = ScoresRepository(db)  # type: ignore[arg-type]

    repo.family_demand_rows(["Software Development"], seniority="entry")
    repo.family_demand_rows(["Software Development"], seniority="mid")
    repo.family_demand_rows(["Software Development"], seniority="entry")

    assert [params["p_seniority"] for _, params in db.calls] == ["entry", "mid"]
