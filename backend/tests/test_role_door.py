"""The role door: the first screen's roles, their live jobs, and the programme
a partner names. See services/role_door."""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal
from app.main import app
from app.repositories.jobs import get_public_jobs_repository
from app.repositories.partners import PartnersRepository
from app.routers.jobs import door as door_router
from app.services import role_door
from tests.supabase_fake import InMemorySupabase


def _job(job_id: str, company: str, first_seen: int = 20261220) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "job_title": f"Analyst {job_id}",
        "company_name": company,
        "location_city": "Mumbai",
        "location_country": "India",
        "location_mode": "onsite",
        "first_seen": first_seen,
    }


class _Repo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.phrases: list[tuple[str, ...]] = []
        self.searched: list[tuple[str, bool]] = []

    def live_title_phrases(self, phrases: tuple[str, ...], *, limit: int) -> list[dict[str, Any]]:
        self.phrases.append(phrases)
        return self.rows[:limit]

    def live_job_search(self, role: str, *, any_word: bool = False, limit: int = 60) -> list[dict[str, Any]]:
        self.searched.append((role, any_word))
        return [] if not any_word else self.rows[:limit]

    def search_companies(self, q: str, limit: int = 10) -> list[str]:
        return [n for n in dict.fromkeys(r["company_name"] for r in self.rows) if q.casefold() in n.casefold()][:limit]

    def live_at_company(self, company: str, words: str = "", *, limit: int = 60) -> list[dict[str, Any]]:
        theirs = [r for r in self.rows if r["company_name"] == company]
        asked = words.casefold().split()
        return [r for r in theirs if not asked or any(w in r["job_title"].casefold() for w in asked)][:limit]

    def ids_with_description(self, job_ids: list[str]) -> set[str]:
        return {job_id for job_id in job_ids if job_id not in self.stubs}

    def apply_links(self, job_ids: list[str]) -> dict[str, str]:
        return {job_id: f"https://careers.example/{job_id}" for job_id in job_ids}

    stubs: set[str] = set()


@pytest.mark.parametrize(
    ("programme", "slug"),
    [
        # Finlatics' own programme names (frontend/lib/finlatics-programs.ts).
        ("Financial Analyst", "financial-analyst"),
        ("Investment Banking", "investment-banking"),
        ("Business Analyst & Data Science", "business-analyst"),
        ("Product Management with AI", "product-manager"),
        ("Product Management using AI", "product-manager"),
        ("Derivative Markets", "financial-analyst"),
        ("Financial Markets", "financial-analyst"),
        ("Business Analyst with Excel", "business-analyst"),
        ("Data Science & Machine Learning", "data-analyst"),
        ("Market Research Analyst", "research-analyst"),
        ("Machine Learning", "data-analyst"),
        ("  market   RESEARCH analyst ", "research-analyst"),
    ],
)
def test_a_programme_opens_on_the_role_it_trains_for(programme: str, slug: str) -> None:
    found = role_door.role_for_programme(programme)
    assert found is not None and found.slug == slug


@pytest.mark.parametrize("programme", [None, "", "Full Stack Development"])
def test_a_programme_with_no_role_here_leaves_the_pick_to_the_person(programme: str | None) -> None:
    assert role_door.role_for_programme(programme) is None


def test_one_company_does_not_fill_the_screen() -> None:
    rows = [_job(f"k{i}", "Kotak") for i in range(5)] + [_job("a1", "Axis"), _job("w1", "Wipro")]

    spread = [row["job_id"] for row in role_door.spread_companies(rows)]

    assert spread == ["k0", "k1", "a1", "w1", "k2", "k3", "k4"]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    # Every test reads fresh: the per-role cache is shared across processes in
    # production and would carry one test's rows into the next here.
    monkeypatch.setattr(role_door.shared_cache, "get_or_compute", lambda _key, compute, **_kw: compute())
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1", email="n@example.com")
    yield TestClient(app)
    app.dependency_overrides.clear()


def _serve(monkeypatch: pytest.MonkeyPatch, repo: _Repo, seats: list[dict[str, Any]]) -> InMemorySupabase:
    db = InMemorySupabase({"partner_users": seats})
    monkeypatch.setattr(door_router, "get_supabase_admin", lambda: db)
    app.dependency_overrides[get_public_jobs_repository] = lambda: repo
    return db


def test_the_door_opens_on_the_programme_the_partner_named(client, monkeypatch) -> None:
    repo = _Repo([_job("j1", "Axis")])
    _serve(monkeypatch, repo, [{
        "user_id": "u1", "link_state": "linked", "programme": "Market Research Analyst",
        "last_sso_at": "2026-12-23T10:00:00+00:00",
    }])

    body = client.get("/jobs/door").json()

    assert body["role"] == "research-analyst"
    assert body["from_programme"] is True
    assert repo.phrases == [role_door.role("research-analyst").phrases]
    assert body["jobs"][0] == {
        "job_id": "j1", "title": "Analyst j1", "company": "Axis", "location_city": "Mumbai",
        "location_country": "India", "location_mode": "onsite", "first_seen": "2026-12-20",
        "source_url": "https://careers.example/j1",
    }
    assert [item["slug"] for item in body["roles"]] == [item.slug for item in role_door.ROLES]


def test_a_pending_seat_does_not_speak_for_the_user(client, monkeypatch) -> None:
    repo = _Repo([])
    _serve(monkeypatch, repo, [{
        "user_id": "u1", "link_state": "pending_connect", "programme": "Investment Banking",
        "last_sso_at": None,
    }])

    body = client.get("/jobs/door").json()

    assert body["role"] == role_door.ROLES[0].slug
    assert body["from_programme"] is False


def test_a_tapped_role_beats_the_programme(client, monkeypatch) -> None:
    repo = _Repo([_job("j1", "Axis")])
    _serve(monkeypatch, repo, [{
        "user_id": "u1", "link_state": "linked", "programme": "Investment Banking", "last_sso_at": None,
    }])

    body = client.get("/jobs/door", params={"role": "data-analyst"}).json()

    assert body["role"] == "data-analyst"
    assert body["from_programme"] is False


def test_a_typed_role_falls_back_to_any_word(client, monkeypatch) -> None:
    repo = _Repo([_job("j1", "Axis")])
    _serve(monkeypatch, repo, [])

    body = client.get("/jobs/door", params={"q": "supply  chain analyst"}).json()

    assert body["role"] is None
    assert repo.searched == [("supply chain analyst", False), ("supply chain analyst", True)]
    assert body["total"] == 1


def test_a_job_with_no_description_comes_after_those_with_one(client, monkeypatch) -> None:
    repo = _Repo([_job("stub", "Kotak"), _job("full", "Axis")])
    repo.stubs = {"stub"}
    _serve(monkeypatch, repo, [])

    body = client.get("/jobs/door", params={"role": "financial-analyst"}).json()

    assert [job["job_id"] for job in body["jobs"]] == ["full", "stub"]
    assert body["total"] == 2


def test_a_count_at_the_ceiling_says_so(client, monkeypatch) -> None:
    repo = _Repo([_job(f"j{i}", f"C{i}") for i in range(role_door.WINDOW)])
    _serve(monkeypatch, repo, [])

    body = client.get("/jobs/door", params={"role": "product-manager"}).json()

    assert body["total"] == role_door.WINDOW
    assert body["capped"] is True
    assert len(body["jobs"]) == role_door.PAGE


def test_the_programme_is_kept_on_the_seat() -> None:
    db = InMemorySupabase({"partner_users": [{"id": "seat-1", "programme": None}]})

    PartnersRepository(db).set_programme("seat-1", "Financial Analyst")

    assert db.tables["partner_users"][0]["programme"] == "Financial Analyst"


def test_a_search_result_carries_the_companys_own_page() -> None:
    found = role_door.search_jobs(_Repo([_job("a", "Zepto")]), "analyst")
    assert found["jobs"][0]["source_url"] == "https://careers.example/a"


def test_naming_a_company_never_answers_with_another_companys_job(client, monkeypatch) -> None:
    repo = _Repo([_job("j1", "Godrej"), _job("j2", "Morgan Stanley")])
    _serve(monkeypatch, repo, [])

    def at(company: str, q: str) -> list[str]:
        found = client.get("/jobs/door", params={"company": company, "q": q}).json()
        return [job["job_id"] for job in found["jobs"]]

    assert at("morgan stanley", "analyst") == ["j2"]
    assert at("morgan stanley", "astronaut") == ["j2"]
    assert at("nobody ltd", "analyst") == []
