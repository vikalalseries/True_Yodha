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

from app.deps import Principal, get_principal
from app.main import app
from app.services import mentor, mentor_journey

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


def test_retargeting_after_the_cv_is_a_pivot_gap() -> None:
    profile = {"target_role_titles": ["Operations Lead"], "target_updated_at": "2026-10-01T00:00:00+00:00"}
    assert mentor_journey.freshness_signals(_baseline(), profile, [], now=NOW)["pivot_proof_gap"] is True


def test_a_target_the_cv_already_speaks_to_is_no_gap() -> None:
    profile = {"target_role_titles": ["Supply Planning"]}
    assert mentor_journey.freshness_signals(_baseline(), profile, [], now=NOW)["pivot_proof_gap"] is False


def test_a_target_with_no_overlap_is_a_gap() -> None:
    profile = {"target_role_titles": ["Product Marketing"]}
    assert mentor_journey.freshness_signals(_baseline(), profile, [], now=NOW)["pivot_proof_gap"] is True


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


class _Users:
    def __init__(self, _db: Any) -> None: ...

    def get_profile(self, _user_id: str) -> dict[str, Any]:
        return {"target_role_titles": ["Operations Lead"]}

    def get_followed_companies(self, _user_id: str) -> list[dict[str, Any]]:
        return [{"company_name": "Amazon"}, {"company_name": "Meesho"}]


class _CV:
    def __init__(self, _db: Any) -> None: ...

    def latest_baseline(self, _user_id: str) -> dict[str, Any]:
        return _baseline()


class _Tracks:
    def __init__(self, _db: Any) -> None: ...

    def list_for_user(self, _user_id: str) -> list[dict[str, Any]]:
        return []


class _Stories:
    def __init__(self, _db: Any) -> None: ...

    def list_stories(self, _user_id: str) -> list[dict[str, Any]]:
        return []


def _wire(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> None:
    from app.repositories import career_reservoir, cv, job_tracks, users
    from app.services import memory_recall, memory_semantic

    async def _none(*_a: Any, **_k: Any) -> list[Any]:
        return []

    monkeypatch.setattr(users, "UsersRepository", overrides.get("users", _Users))
    monkeypatch.setattr(cv, "CVVersionsRepository", overrides.get("cv", _CV))
    monkeypatch.setattr(job_tracks, "JobTracksRepository", overrides.get("tracks", _Tracks))
    monkeypatch.setattr(career_reservoir, "CareerReservoirRepository", overrides.get("stories", _Stories))
    monkeypatch.setattr(memory_semantic, "retrieve", _none)
    monkeypatch.setattr(memory_recall, "recall_stories", _none)


def test_context_carries_followed_companies_tracks_and_the_cv_summary(monkeypatch) -> None:
    _wire(monkeypatch)
    journey = asyncio.run(mentor.context(object(), USER, "hi"))["journey"]
    assert journey["followed_companies"] == {"count": 2, "names": ["Amazon", "Meesho"]}
    assert journey["tracks"]["can_open_another"] is True
    assert journey["cv"]["role_count"] == 1
    assert journey["freshness"]["stale_cv"] is True


def test_one_dead_table_thins_the_journey_and_leaves_the_rest(monkeypatch) -> None:
    class _Broken:
        def __init__(self, _db: Any) -> None: ...

        def latest_baseline(self, _user_id: str) -> None:
            raise RuntimeError("timeout")

    _wire(monkeypatch, cv=_Broken)
    context = asyncio.run(mentor.context(object(), USER, "hi"))
    assert context["journey"]["followed_companies"]["count"] == 2
    assert context["journey"]["freshness"]["has_baseline_cv"] is False
    assert context["target_role_titles"] == ["Operations Lead"]


def test_a_dead_profile_read_does_not_fail_the_turn(monkeypatch) -> None:
    class _NoProfile(_Users):
        def get_profile(self, _user_id: str) -> dict[str, Any]:
            raise RuntimeError("down")

    _wire(monkeypatch, users=_NoProfile)
    assert "journey" in asyncio.run(mentor.context(object(), USER, "hi"))


# ── GET /mentor/opener ───────────────────────────────────────────────────────


@pytest.fixture
def client(monkeypatch):
    from app.routers import mentor as router_mod

    monkeypatch.setattr(router_mod, "get_supabase_admin", lambda: object())
    app.dependency_overrides[get_principal] = lambda: Principal(id=USER, token="t")
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_opening_the_drawer_charges_nothing_and_calls_no_model(client, monkeypatch) -> None:
    from app.routers import mentor as router_mod
    from app.services import intent_chat_service

    _wire(monkeypatch)

    def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("the opener must not touch coins or a model")

    async def _boom_async(*_a: Any, **_k: Any) -> None:
        _boom()

    monkeypatch.setattr(router_mod.press, "admit", _boom_async)
    monkeypatch.setattr(router_mod.press, "settle", _boom_async)
    monkeypatch.setattr(intent_chat_service, "converse", _boom_async)

    body = client.get("/mentor/opener").json()
    assert body["stale_cv"] is True
    assert 1 <= len(body["chips"]) <= 3
    assert body["headline"]


def test_the_opener_still_answers_when_every_table_is_down(client, monkeypatch) -> None:
    class _Dead:
        def __init__(self, _db: Any) -> None:
            raise RuntimeError("down")

    _wire(monkeypatch, users=_Dead, cv=_Dead, tracks=_Dead, stories=_Dead)
    response = client.get("/mentor/opener")
    assert response.status_code == 200
    assert response.json()["chips"]
