"""Tests for routers/public.py — GET /public/stats.

Covers:
- happy path returns analytics totals + seeker count + taxonomy skills constant
- second call within the TTL is served from cache (no second repo/DB hit)
- zero/None analytics values coerce to ints (never null in the payload)
- SKILLS_MAPPED stays pinned to the shipped frontend skill taxonomy leaf count
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import public as public_router
from app.services import shared_cache
from app.services.background import debounce
from tests.supabase_fake import InMemorySupabase


class _FakeRepo:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls = 0

    def compile_market_analytics(self) -> dict[str, Any]:
        self.calls += 1
        return self.payload


def _admin_db(*, seekers: int = 0, role_families: int = 0, provenance_row: dict[str, Any] | None = None) -> InMemorySupabase:
    return InMemorySupabase(
        {
            "user_profiles": [{"id": f"u{i}", "is_test_account": False} for i in range(seekers)],
            "role_family_labels": [{"family": f"f{i}"} for i in range(role_families)],
            "public_provenance_snapshot": [provenance_row] if provenance_row else [],
        }
    )


@pytest.fixture(autouse=True)
def _reset_cache():
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()
    yield
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()


def _wire(monkeypatch: pytest.MonkeyPatch, repo: _FakeRepo, admin: InMemorySupabase) -> None:
    monkeypatch.setattr(public_router, "get_public_jobs_repository", lambda: repo)
    monkeypatch.setattr(public_router, "get_supabase_admin", lambda: admin)


def test_stats_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _FakeRepo({"total_jobs": 4321, "total_companies": 157})
    admin = _admin_db(
        seekers=3,
        role_families=4,
        provenance_row={
            "id": 1,
            "total": 1043,
            "community": 1043,
            "verified_live": 1043,
            "verified_window_days": 7,
        },
    )
    _wire(monkeypatch, repo, admin)

    res = TestClient(app).get("/public/stats")
    assert res.status_code == 200
    assert res.headers.get("cache-control") == "public, max-age=60, stale-while-revalidate=3600"
    body = res.json()
    assert body["jobs_tracked"] == 4321
    assert body["companies_monitored"] == 157
    assert body["skills_mapped"] == public_router.SKILLS_MAPPED
    assert body["seekers"] == 3
    assert body["role_families"] == 4
    assert body["as_of"]
    prov = body["provenance"]
    assert prov["total"] == 1043
    assert prov["community"] == 1043
    assert prov["agent"] == 0
    assert prov["verified_live"] == 1043
    assert prov["verified_window_days"] == 7


def test_stats_cached_within_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _FakeRepo({"total_jobs": 100, "total_companies": 10})
    admin = _admin_db(seekers=5, role_families=2)
    _wire(monkeypatch, repo, admin)

    client = TestClient(app)
    first = client.get("/public/stats").json()
    after_first = len(admin.queries)
    second = client.get("/public/stats").json()

    assert first == second
    assert repo.calls == 1
    assert after_first > 0
    assert len(admin.queries) == after_first


def test_stats_coerces_missing_values(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _FakeRepo({"total_jobs": None, "total_companies": None})
    admin = _admin_db()
    _wire(monkeypatch, repo, admin)

    body = TestClient(app).get("/public/stats").json()
    assert body["jobs_tracked"] == 0
    assert body["companies_monitored"] == 0
    assert body["seekers"] == 0


def test_skills_mapped_matches_shipped_taxonomy() -> None:
    """Backend /public/stats must report the same skill count as /taxonomy and
    the newsletter proof panel (UX-22)."""
    taxonomy = Path(__file__).resolve().parents[2] / "frontend" / "public" / "data" / "skill_taxonomy.json"
    data = json.loads(taxonomy.read_text(encoding="utf-8"))

    def _leaves(nodes: list[dict[str, Any]]) -> int:
        return sum(_leaves(n["children"]) if n.get("children") else 1 for n in nodes)

    assert public_router.SKILLS_MAPPED == _leaves(data["children"])
