"""The Mentor's journey and its free opener (#79 MA1).

What matters here is what the user is promised: opening the drawer costs nothing
and calls no model, a table that will not answer thins the opener instead of
breaking it, and no contact detail reaches the model.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal, get_user_db
from app.main import app
from app.services import mentor, mentor_journey
from app.services.concurrent_reads import READ_CONTRACT_MAX_SECTIONS
from tests.supabase_fake import InMemorySupabase

USER = "11111111-1111-1111-1111-111111111111"
NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


def _baseline(created: str = "2026-05-01T00:00:00+00:00", **structured: Any) -> dict[str, Any]:
    cv = {
        "contact": {"name": "A", "email": "a@x.com", "phone": "", "linkedin": ""},
        "summary": "Operations lead.",
        "skills_line": "Excel, SQL, Planning",
        "experience": [
            {"company": "Capgemini", "role": "Analyst", "dates": "2023 - Present", "bullets": ["Ran supply planning"]}
        ],
    }
    cv.update(structured)
    return {"created_at": created, "cv_structured": cv}


# ── the diagnostic ───────────────────────────────────────────────────────────


def test_a_cv_seven_months_old_is_stale_and_names_the_current_role() -> None:
    fresh = mentor_journey.freshness_signals(_baseline(), {}, [], now=NOW)
    assert fresh["cv_age_months"] == 7
    assert fresh["stale_cv"] is True
    assert fresh["current_role_drift"] == {"company": "Capgemini", "role": "Analyst"}


def test_a_cv_from_last_month_is_not_stale() -> None:
    fresh = mentor_journey.freshness_signals(_baseline("2026-11-25T00:00:00+00:00"), {}, [], now=NOW)
    assert fresh["stale_cv"] is False
    assert fresh["current_role_drift"] is None


def test_missing_contact_fields_are_named_never_their_values() -> None:
    fresh = mentor_journey.freshness_signals(_baseline(), {}, [], now=NOW)
    assert fresh["missing_contact_fields"] == ["phone", "linkedin"]
    summary = mentor_journey.cv_summary(_baseline())
    assert "a@x.com" not in repr(summary)


def test_only_stories_told_after_the_cv_count_as_unpromoted() -> None:
    stories = [{"created_at": "2026-04-01T00:00:00+00:00"}, {"created_at": "2026-09-01T00:00:00+00:00"}]
    assert mentor_journey.freshness_signals(_baseline(), {}, stories, now=NOW)["unpromoted_stories_count"] == 1


def test_stories_that_were_not_read_are_unknown_not_zero() -> None:
    assert mentor_journey.freshness_signals(_baseline(), {}, None, now=NOW)["unpromoted_stories_count"] is None


def test_confirming_a_direction_after_the_upload_is_not_a_pivot() -> None:
    """Onboarding stamps `target_updated_at` minutes after the CV lands, so the
    timestamp says "finished signing up", not "changed direction"."""
    profile = {"target_role_titles": ["Operations Lead"], "target_updated_at": "2026-10-01T00:00:00+00:00"}
    assert mentor_journey.freshness_signals(_baseline(), profile, [], now=NOW)["pivot_proof_gap"] is False


def test_a_target_the_cv_already_speaks_to_is_no_gap() -> None:
    profile = {"target_role_titles": ["Supply Planning"]}
    assert mentor_journey.freshness_signals(_baseline(), profile, [], now=NOW)["pivot_proof_gap"] is False


def test_a_target_with_no_overlap_is_a_gap() -> None:
    profile = {"target_role_titles": ["Product Marketing"]}
    assert mentor_journey.freshness_signals(_baseline(), profile, [], now=NOW)["pivot_proof_gap"] is True


@pytest.mark.parametrize("section", [
    {"experience": [{"company": "X", "role": "Analyst", "dates": "", "bullets": ["Owned product marketing."]}]},
    {"projects": [{"name": "Launch", "bullets": ["Marketing plan for a campus app"]}]},
    {"education": [{"school": "X", "degree": "MBA, Marketing"}]},
])
def test_proof_counts_wherever_the_cv_carries_it(section: dict[str, Any]) -> None:
    """A fresher's proof sits in projects and education, and a bullet's last word
    carries a full stop."""
    profile = {"target_role_titles": ["Marketing"]}
    assert mentor_journey.freshness_signals(_baseline(**section), profile, [], now=NOW)["pivot_proof_gap"] is False


@pytest.mark.parametrize("structured", [{}, {"contact": {"name": "A"}}])
def test_a_cv_whose_layout_was_never_read_is_not_called_incomplete(structured: dict[str, Any]) -> None:
    baseline = {"created_at": "2026-12-01T00:00:00+00:00", "cv_structured": structured}
    fresh = mentor_journey.freshness_signals(baseline, {"target_role_titles": ["Product Marketing"]}, [], now=NOW)
    assert fresh["has_baseline_cv"] is True
    assert fresh["missing_contact_fields"] == []
    assert fresh["pivot_proof_gap"] is False


def test_no_cv_means_no_signals_rather_than_a_guess() -> None:
    fresh = mentor_journey.freshness_signals(None, {"target_role_titles": ["PM"]}, [], now=NOW)
    assert fresh["has_baseline_cv"] is False
    assert fresh["stale_cv"] is False and fresh["pivot_proof_gap"] is False


# ── the opener ───────────────────────────────────────────────────────────────


def _journey(**fresh: Any) -> dict[str, Any]:
    base = mentor_journey.freshness_signals(_baseline(), {}, [], now=NOW)
    return {"freshness": {**base, **fresh}, "tracks": {"can_open_another": True}}


def test_a_stale_cv_leads_with_catch_up_and_a_headline_grounded_in_their_role() -> None:
    out = mentor_journey.opener(_journey(), {})
    assert out["stale_cv"] is True
    assert "7 months" in out["headline"] and "Capgemini" in out["headline"]
    assert out["chips"][0]["label"] == "Catch up my CV (2 min)"


def test_there_are_never_more_than_three_chips() -> None:
    journey = _journey(pivot_proof_gap=True)
    out = mentor_journey.opener(journey, {"target_role_titles": ["Product Marketing"]})
    assert len(out["chips"]) == mentor_journey.MAX_CHIPS
    assert [c["key"] for c in out["chips"]][:3] == ["catch_up", "bridge", "contact"]


def test_a_user_without_a_cv_is_never_offered_a_second_track() -> None:
    journey = {"freshness": mentor_journey.freshness_signals(None, {}, [], now=NOW), "tracks": {"can_open_another": False}}
    keys = [c["key"] for c in mentor_journey.opener(journey, {})["chips"]]
    assert "track" not in keys


def test_every_chip_carries_the_prompt_a_tap_sends() -> None:
    assert all(c["prompt"] for c in mentor_journey.opener(_journey(), {})["chips"])


# ── context ──────────────────────────────────────────────────────────────────


class _Db(InMemorySupabase):
    """The shared adapter, with tables that can be made to time out."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]], *, dead: tuple[str, ...] = ()) -> None:
        super().__init__(tables)
        self._dead = dead

    def table(self, name: str) -> Any:
        if name in self._dead or "*" in self._dead:
            raise RuntimeError("timeout")
        return super().table(name)


def _db(*, dead: tuple[str, ...] = ()) -> _Db:
    return _Db({
        "user_profiles": [{"id": USER, "target_role_titles": ["Operations Lead"]}],
        "cv_versions": [{"id": 1, "user_id": USER, "kind": "baseline_upload", **_baseline()}],
        "followed_companies": [
            {"user_id": USER, "company_name": "Amazon", "created_at": "2026-12-02"},
            {"user_id": USER, "company_name": "Meesho", "created_at": "2026-12-01"},
        ],
        "job_tracks": [],
        "career_stories": [
            {"id": 1, "user_id": USER, "status": "active", "created_at": "2026-09-01T00:00:00+00:00"},
        ],
        "jobs": [{"job_id": "j1", "job_title": "Planner", "company_name": "Amazon", "location": "Pune"}],
    }, dead=dead)


@pytest.fixture(autouse=True)
def _no_recall(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import memory_recall, memory_semantic

    async def _none(*_a: Any, **_k: Any) -> list[Any]:
        return []

    monkeypatch.setattr(memory_semantic, "retrieve", _none)
    monkeypatch.setattr(memory_recall, "recall_stories", _none)


def _journey_of(db: _Db, **kw: Any) -> dict[str, Any]:
    return asyncio.run(mentor.context(db, USER, "hi", **kw))["journey"]


def test_context_carries_followed_companies_tracks_and_the_cv_summary() -> None:
    journey = _journey_of(_db())
    assert journey["followed_companies"] == {"count": 2, "names": ["Amazon", "Meesho"]}
    assert journey["tracks"]["can_open_another"] is True
    assert journey["cv"]["role_count"] == 1
    assert journey["freshness"]["stale_cv"] is True
    assert journey["freshness"]["unpromoted_stories_count"] == 1
    assert "job" not in journey


def test_a_conversation_opened_on_a_job_knows_which_job() -> None:
    assert _journey_of(_db(), job_id="j1")["job"] == {
        "job_id": "j1", "job_title": "Planner", "company_name": "Amazon", "location": "Pune",
        "has_tailored_cv": False,
    }


def test_no_contact_value_reaches_the_journey() -> None:
    assert "a@x.com" not in repr(_journey_of(_db(), job_id="j1"))


def test_one_dead_table_thins_the_journey_and_leaves_the_rest() -> None:
    journey = _journey_of(_db(dead=("cv_versions",)))
    assert journey["followed_companies"]["count"] == 2
    assert "freshness" not in journey, "a CV that could not be read is not a missing CV"
    assert journey["tracks"]["can_open_another"] is False


def test_a_dead_profile_read_fails_the_turn_rather_than_charging_for_a_stranger() -> None:
    with pytest.raises(RuntimeError):
        asyncio.run(mentor.context(_db(dead=("user_profiles",)), USER, "hi"))


def test_no_wave_is_wider_than_the_read_contract(monkeypatch) -> None:
    widths: list[int] = []
    real = mentor_journey.run_concurrently

    def _spy(sections: Any, **kw: Any) -> Any:
        widths.append(len(sections))
        return real(sections, **kw)

    monkeypatch.setattr(mentor_journey, "run_concurrently", _spy)
    _journey_of(_db(), job_id="j1")
    assert widths and max(widths) <= READ_CONTRACT_MAX_SECTIONS


# ── GET /mentor/opener ───────────────────────────────────────────────────────


@pytest.fixture
def open_drawer(monkeypatch):
    app.dependency_overrides[get_principal] = lambda: Principal(id=USER, token="t")

    def _open(db: _Db) -> Any:
        # The opener reads the caller's own rows through their token (OQ2).
        app.dependency_overrides[get_user_db] = lambda: db
        with TestClient(app) as client:
            return client.get("/mentor/opener")

    yield _open
    app.dependency_overrides.clear()


def test_opening_the_drawer_charges_nothing_and_calls_no_model(open_drawer, monkeypatch) -> None:
    from app.routers import mentor as router_mod
    from app.services import intent_chat_service

    async def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the opener must not touch coins or a model")

    monkeypatch.setattr(router_mod.press, "admit", _boom)
    monkeypatch.setattr(router_mod.press, "settle", _boom)
    monkeypatch.setattr(intent_chat_service, "converse", _boom)

    body = open_drawer(_db()).json()
    assert body["stale_cv"] is True
    assert 1 <= len(body["chips"]) <= 3
    assert body["headline"]


def test_the_opener_reads_only_what_it_says(open_drawer) -> None:
    db = _db()
    open_drawer(db)
    assert sorted(q.table for q in db.queries) == ["cv_versions", "job_tracks", "user_profiles"]


def test_a_cv_that_could_not_be_read_is_never_asked_for_again(open_drawer) -> None:
    """The person has a CV; the read timed out. "Upload your CV" would be false."""
    body = open_drawer(_db(dead=("cv_versions",))).json()
    assert "Upload" not in body["headline"]
    assert body["stale_cv"] is False


def test_someone_with_no_cv_is_asked_to_upload_one(open_drawer) -> None:
    db = _db()
    db.tables["cv_versions"] = []
    assert "Upload your CV" in open_drawer(db).json()["headline"]


def test_the_opener_still_answers_when_every_table_is_down(open_drawer) -> None:
    response = open_drawer(_db(dead=("*",)))
    assert response.status_code == 200
    assert response.json()["chips"]
