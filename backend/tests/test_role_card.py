"""One role, one card (#82): `role_card`, and the job page's choice of cities."""
from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.deps import Principal, get_principal
from app.main import app
from app.repositories.jobs import JobsRepository, get_token_jobs_repository
from app.services.matching.role_card import RoleSet, one_per_role, passed_by, role_of
from tests.supabase_fake import InMemorySupabase


def _job(job_id: str, role: str | None, company: str = "Axis") -> dict[str, Any]:
    return {"job_id": job_id, "company_name": company, "role_key": role}


def test_a_role_is_the_company_and_the_label_the_database_gave() -> None:
    assert role_of(_job("a", "teller", "Axis  Bank")) == role_of(_job("b", "Teller", "axis bank"))
    assert role_of(_job("a", "engineer | java · 5")) != role_of(_job("a", "engineer | sap abap · 5"))
    assert role_of(_job("a", "teller")) != role_of(_job("a", "teller", "Kotak"))


def test_the_first_of_each_role_is_kept_and_no_label_never_merges() -> None:
    rows = [{"job_id": j["job_id"], "jobs": j} for j in (
        _job("best", "teller"), _job("next", "teller"), _job("kotak", "teller", "Kotak"),
        _job("old", None), _job("older", None),
    )]
    assert [r["job_id"] for r in one_per_role(rows)] == ["best", "kotak", "old", "older"]


def test_a_pass_covers_the_role_and_a_dead_link_only_itself() -> None:
    db = InMemorySupabase(tables={"user_dismissed_job_cards": [
        {"user_id": "me", "job_id": "pune", "company_name": "Axis", "role_key": "teller"},
        {"user_id": "me", "job_id": "dead", "company_name": None, "role_key": None},
        {"user_id": "them", "job_id": "x", "company_name": "Axis", "role_key": "lead"},
    ]})
    passed = passed_by(db, "me")

    assert passed.covers(_job("mumbai", "teller"))
    assert passed.covers(_job("dead", "analyst"))
    assert not passed.covers(_job("alive", "analyst"))
    assert not passed.covers(_job("lead", "lead"))
    assert not passed.covers(_job("unlabelled", None))
    assert (passed | RoleSet.of([_job("l", "lead")])).covers(_job("lead", "lead"))


# ── The job page ─────────────────────────────────────────────────────────────

_OPEN = [
    {"job_id": "delhi", "openings": 40, "location": "Delhi, India", "location_city": "Delhi",
     "location_country": "India", "location_mode": "onsite", "location_states": ["Delhi"]},
    {"job_id": "state", "openings": 9, "location": "Maharashtra, India", "location_city": None,
     "location_country": "India", "location_mode": "onsite", "location_states": ["Maharashtra"]},
    {"job_id": "pune", "openings": 2, "location": "Pune, India", "location_city": "Pune",
     "location_country": "India", "location_mode": "onsite", "location_states": ["Maharashtra"]},
]


def _client(jobs: list[dict[str, Any]], *, cities: list[str]) -> TestClient:
    db = InMemorySupabase(
        tables={"jobs": jobs, "user_profiles": [
            {"id": "me", "target_locations": cities, "target_location_countries": ["India"]}]},
        rpcs={"role_openings": _OPEN},
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id="me")
    app.dependency_overrides[get_token_jobs_repository] = lambda: JobsRepository(db, db)  # type: ignore[arg-type]
    return TestClient(app)


def test_the_persons_city_comes_first_then_where_most_are_open() -> None:
    try:
        places = _client([], cities=["Pune"]).get("/jobs/delhi/openings").json()
        assert places == [
            {"job_id": "pune", "place": "Pune", "openings": 2},
            {"job_id": "state", "place": "Maharashtra", "openings": 9},
            {"job_id": "delhi", "place": "Delhi", "openings": 40},
        ]
        no_cities = _client([], cities=[]).get("/jobs/delhi/openings").json()
        assert [p["job_id"] for p in no_cities] == ["delhi", "state", "pune"]
    finally:
        app.dependency_overrides.clear()


def test_a_chosen_opening_opens_with_its_own_apply_link() -> None:
    job = {"job_id": "pune", "job_title": "Teller", "company_name": "Axis", "location": "Pune, India",
           "location_city": "Pune", "apply_url": "https://axis.example/pune", "main_skills": ["Cash handling"],
           "openings": 51, "is_active": True, "listing_confidence": "active", "first_seen": 20261201}
    try:
        client = _client([job], cities=[])
        card = client.get("/jobs/pune/card").json()
        assert (card["job_id"], card["source_url"], card["openings"]) == ("pune", "https://axis.example/pune", 51)
        assert client.get("/jobs/nowhere/card").status_code == 404
    finally:
        app.dependency_overrides.clear()
