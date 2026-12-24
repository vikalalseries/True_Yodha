"""A crawler's revisit of a company page is answered from the shared cache.

85% of 3,356 company-page renders on 2026-12-22 were named crawlers, about five
API reads per company a day, hours apart. Each read paid a Supabase hop and the
company's cold heap pages on the request path; a burst of eight ran 2-3.4s each
and opened the Notices below. The page is the same for every reader, so the
database answers it once per freshness window and the request never waits on it.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.routers.companies as companies_router
from app.main import app
from app.repositories.jobs import JobsRepository, get_public_jobs_repository
from app.services import shared_cache
from app.services.background import debounce

NOTICE_CAUSE_KEY = "slow_200:slow_read:app/repositories/jobs.py:fetch_company_jobs_page"
NOTICE_CAUSE_KEY = "slow_200:slow_read:app/routers/companies.py:_company_has_listing"
NOTICE_CAUSE_KEY = "slow_200:slow_read:app/routers/companies.py:<lambda>"
NOTICE_CAUSE_KEY = "capacity_503:upstream.read_timeout:app/repositories/jobs.py:fetch_company_jobs_page"
NOTICE_CAUSE_KEY = "capacity_503:upstream.read_timeout:app/routers/companies.py:<lambda>"


@pytest.fixture(autouse=True)
def _empty_cache():
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()
    debounce._LOCAL_LEASES.clear()
    yield
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()
    debounce._LOCAL_LEASES.clear()
    app.dependency_overrides.pop(get_public_jobs_repository, None)


class _Query:
    def __init__(self, db: "_DB", name: str) -> None:
        self._db = db
        self._name = name
        self._payload: dict[str, Any] | None = None

    def select(self, *a: Any, **k: Any) -> "_Query":
        return self

    def ilike(self, *a: Any, **k: Any) -> "_Query":
        return self

    def order(self, *a: Any, **k: Any) -> "_Query":
        return self

    def in_(self, *a: Any, **k: Any) -> "_Query":
        return self

    def insert(self, payload: dict[str, Any]) -> "_Query":
        self._payload = payload
        return self

    def execute(self) -> SimpleNamespace:
        if self._payload is not None:
            row = {"created_at": "2026-12-23T00:00:00+00:00", **self._payload}
            self._db.tables.setdefault(self._name, []).append(row)
            return SimpleNamespace(data=[row])
        self._db.reads.append(self._name)
        return SimpleNamespace(data=list(self._db.tables.get(self._name, [])))


class _DB:
    """Every read the company page can make, counted."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]]) -> None:
        self.tables = tables
        self.reads: list[str] = []

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def rpc(self, name: str, params: dict[str, Any]) -> SimpleNamespace:
        # Both company RPCs read the company's jobs.
        self.reads.append(name)
        rows = self.tables.get("roles", [])[: params["p_limit"]]
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=rows))


def _role(i: int) -> dict[str, Any]:
    return {
        "job_id": f"j{i}",
        "job_title": f"Role {i}",
        "location": "Mumbai",
        "total_count": 36,
        "role_total": 3,
        "openings": 12,
        "primary_skills": ["Python (Programming Language)"],
    }


def _wire(monkeypatch: pytest.MonkeyPatch, db: _DB) -> None:
    monkeypatch.setattr(companies_router, "get_supabase_admin", lambda: db)
    app.dependency_overrides[get_public_jobs_repository] = lambda: JobsRepository(db)  # type: ignore[arg-type]


def test_a_crawl_revisit_of_the_first_page_reads_the_database_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _DB({"roles": [_role(i) for i in range(3)]})
    _wire(monkeypatch, db)

    with TestClient(app) as client:
        first = client.get("/companies/Asian Paints/jobs?page=1&page_size=50")
        second = client.get("/companies/Asian Paints/jobs?page=1&page_size=50")

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert second.json()["total"] == 36
    assert second.json()["role_total"] == 3
    assert second.json()["jobs"][0]["openings"] == 12
    assert db.reads == ["company_roles_page"]


def test_a_crawler_back_later_the_same_day_reads_nothing_and_the_next_day_refreshes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shivam, 2026-12-23: company pages refresh once a day. Crawlers return to a
    company every four to five hours; at an hour's freshness each return was a
    database read, behind the reader or not."""
    db = _DB({"roles": [_role(i) for i in range(3)]})
    _wire(monkeypatch, db)
    clock = [1_800_000_000.0]
    monkeypatch.setattr(
        shared_cache, "time", SimpleNamespace(time=lambda: clock[0], monotonic=time.monotonic)
    )
    # A refresh behind the reader still reads the database: run it in line so it counts.
    monkeypatch.setattr(
        shared_cache, "_REFRESH_POOL", SimpleNamespace(submit=lambda fn, *a, **kw: fn(*a, **kw))
    )

    with TestClient(app) as client:
        client.get("/companies/Asian Paints/jobs")
        clock[0] += 5 * 3600
        client.get("/companies/Asian Paints/jobs")
        assert db.reads == ["company_roles_page"]

        clock[0] += 20 * 3600
        client.get("/companies/Asian Paints/jobs")

    assert db.reads == ["company_roles_page", "company_roles_page"]


def test_the_same_company_spelled_another_way_is_the_same_page_under_its_own_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _DB({"roles": [_role(i) for i in range(3)]})
    _wire(monkeypatch, db)

    with TestClient(app) as client:
        client.get("/companies/Asian Paints/jobs")
        other = client.get("/companies/asian paints /jobs")

    assert db.reads == ["company_roles_page"]
    assert other.json()["company_name"] == "asian paints "


def test_a_reader_paging_past_the_first_page_reads_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _DB({"roles": [_role(i) for i in range(3)]})
    _wire(monkeypatch, db)

    with TestClient(app) as client:
        client.get("/companies/Axis Bank/jobs?page=2&page_size=50")
        client.get("/companies/Axis Bank/jobs?page=2&page_size=50")

    assert db.reads == ["company_roles_page", "company_roles_page"]


def test_a_crawl_revisit_of_the_company_summary_reads_the_database_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = _DB({"roles": [_role(0)], "application_reviews": []})
    _wire(monkeypatch, db)

    with TestClient(app) as client:
        first = client.get("/companies/Unilever")
        second = client.get("/companies/Unilever")

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert sorted(db.reads) == ["application_reviews", "company_jobs_for_notes"]


def test_a_company_with_nothing_is_still_404(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _DB({"roles": [], "application_reviews": []})
    _wire(monkeypatch, db)

    with TestClient(app) as client:
        assert client.get("/companies/Nobody Inc").status_code == 404
        assert client.get("/companies/Nobody Inc").status_code == 404


def test_a_review_just_written_is_on_the_next_render(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _DB({"roles": [_role(0)], "application_reviews": []})
    _wire(monkeypatch, db)

    with TestClient(app) as client:
        before = client.get("/companies/Unilever").json()
        JobsRepository(db).insert_application_review(  # type: ignore[arg-type]
            job_application_id=7,
            user_id="u1",
            company_name="Unilever",
            star_rating=2,
            last_stage="applied",
            outcome="ghosted",
            written_note=None,
        )
        after = client.get("/companies/Unilever").json()

    assert before["review_count"] == 0
    assert after["review_count"] == 1
    assert after["ghost_rate"] == 1.0

