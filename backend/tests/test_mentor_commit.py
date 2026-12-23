"""What a tapped Mentor card saves (#79 MA2).

Each kind must reach the module that owns the write, and the card must not be
trusted: the track gate, the role it names and the CV's shape are checked again.
"""
from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal, get_user_db
from app.main import app
from app.repositories.career_reservoir import CareerReservoirRepository
from app.repositories.cv import CVVersionsRepository
from app.routers import mentor as router_mod
from app.services import background, job_tracks, mentor_commit, mentor_proposals, press, targeting_write
from tests.supabase_fake import InMemorySupabase

USER = "11111111-1111-1111-1111-111111111111"

CV = {
    "contact": {"name": "Asha", "title": "", "email": "a@x.com", "phone": "", "location": "", "linkedin": ""},
    "summary": "Operations lead.",
    "education": [],
    "experience": [
        {"company": "Capgemini", "role": "Analyst", "dates": "2023 - Present", "location": "Pune",
         "bullets": ["Ran supply planning for 3 plants"]},
    ],
    "projects": [],
    "skills_line": "Excel, SQL",
    "achievements": [],
    "certs": [],
}


class _Users:
    """The port `followed_companies` and `targeting_write` talk to."""

    def __init__(self, profile: dict[str, Any] | None = None, followed: list[str] | None = None) -> None:
        self.profile = profile if profile is not None else {"target_role_titles": ["Operations Lead"], "coin_balance": 2700}
        self.followed = list(followed or [])
        self.calls: list[tuple[str, str]] = []

    def get_profile(self, _uid: str) -> dict[str, Any]:
        return dict(self.profile)

    def unfollow_company(self, _uid: str, name: str) -> None:
        self.calls.append(("unfollow", name))
        self.followed = [n for n in self.followed if n != name]

    def follow_company(self, _uid: str, name: str) -> dict[str, Any]:
        self.calls.append(("follow", name))
        if len(self.followed) >= 10:
            return {"outcome": "limit_reached"}
        self.followed.append(name)
        return {"outcome": "followed", "company_name": name}


class _Tracks:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []
        self.created: list[dict[str, Any]] = []
        self.archived: list[int] = []

    def list_for_user(self, _uid: str) -> list[dict[str, Any]]:
        return self.rows

    def create(self, _uid: str, *, label: str, role_titles: list[str], position: int) -> dict[str, Any]:
        row = {"id": 50 + len(self.created), "label": label, "role_titles": role_titles, "position": position}
        self.created.append(row)
        return row

    def update(self, _uid: str, track_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        row = next((r for r in self.rows if r["id"] == track_id), None)
        if row is None:
            return None
        row.update(patch)
        return row

    def archive(self, _uid: str, track_id: int) -> bool:
        if not any(r["id"] == track_id for r in self.rows):
            return False
        self.archived.append(track_id)
        return True


class _Memory:
    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []

    def add(self, _uid: str, **kw: Any) -> dict[str, Any]:
        self.added.append(kw)
        return {"id": "m1"}


class _Cv(CVVersionsRepository):
    """The in-memory adapter does not assign ids on insert; Postgres does."""

    def create(self, user_id: str, spec: Any) -> dict[str, Any]:
        row = super().create(user_id, spec)
        row.setdefault("id", 2)
        return row


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch):
    scheduled: list[tuple[Any, ...]] = []
    enqueued: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []
    monkeypatch.setattr(background, "enqueue", lambda *a, **k: enqueued.append({"args": a, **k}))
    monkeypatch.setattr(targeting_write, "apply", lambda _repo, _uid, patch: applied.append(patch))
    monkeypatch.setattr("app.services.matching.title_filter.enqueue_draft", lambda *a, **k: None)
    monkeypatch.setattr("app.services.matching.pile.invalidate", lambda *a, **k: None)

    def build(*, with_cv: bool = True, users: _Users | None = None, tracks: _Tracks | None = None):
        db = InMemorySupabase(
            {
                "cv_versions": [{
                    "id": 1, "user_id": USER, "kind": "baseline_upload", "user_version_number": 1,
                    "body_text": "old", "cv_structured": copy.deepcopy(CV),
                    "created_at": "2026-05-01T00:00:00+00:00",
                }] if with_cv else [],
                "career_stories": [],
            },
            strict_filters=False,
        )
        seams = mentor_commit.Seams(
            users_repo=users or _Users(),
            cv_repo=_Cv(db),  # type: ignore[arg-type]
            tracks_repo=tracks or _Tracks(),
            reservoir_repo=CareerReservoirRepository(db),  # type: ignore[arg-type]
            memory_repo=_Memory(),
            schedule=lambda *a: scheduled.append(a),
        )
        return db, seams

    return build, scheduled, enqueued, applied


def _card(kind: str, payload: dict[str, Any]) -> Any:
    card = mentor_proposals.parse({"kind": kind, "title": "T", "summary": "s", "payload": payload})
    assert card is not None
    return card


# ── update_targets ───────────────────────────────────────────────────────────


def test_targets_go_through_the_one_targeting_write(world) -> None:
    build, _s, _e, applied = world
    _db, seams = build()
    result = mentor_commit.commit(
        _card("update_targets", {"add_roles": ["Supply Chain Manager"], "remove_roles": ["Operations Lead"],
                                 "locations": ["Bengaluru"], "seniority": "senior"}),
        USER, seams,
    )
    assert applied == [{
        "target_role_titles": ["Supply Chain Manager"], "target_locations": ["Bengaluru"], "target_seniority": "senior",
    }]
    assert result.applied and result.invalidated_scopes == ["profile", "market", "tracks", "preflightOrder"]


def test_new_roles_join_the_ones_they_already_have(world) -> None:
    build, _s, _e, applied = world
    _db, seams = build()
    mentor_commit.commit(_card("update_targets", {"add_roles": ["Planner"]}), USER, seams)
    assert applied[0]["target_role_titles"] == ["Operations Lead", "Planner"]


def test_deal_breakers_are_added_to_theirs_not_swapped(world) -> None:
    build, _s, _e, applied = world
    _db, seams = build(users=_Users({"target_role_titles": ["PM"], "deal_breakers": ["night shifts"]}))
    mentor_commit.commit(_card("update_targets", {"deal_breakers": ["Relocation"]}), USER, seams)
    assert applied[0]["deal_breakers"] == ["night shifts", "Relocation"]


def test_work_mode_is_kept_as_a_preference_beside_the_others(world) -> None:
    build, _s, _e, applied = world
    _db, seams = build()
    mentor_commit.commit(_card("update_targets", {"work_mode": "remote"}), USER, seams)
    assert applied == []
    assert seams.memory_repo.added == [{"kind": "preference", "text": "remote work"}]


# ── follow_companies ─────────────────────────────────────────────────────────


def test_a_swap_unfollows_first_so_the_slots_are_free(world) -> None:
    build, _s, _e, _a = world
    full = [f"Old{i}" for i in range(10)]
    users = _Users(followed=full)
    _db, seams = build(users=users)
    result = mentor_commit.commit(
        _card("follow_companies", {"follow": [f"New{i}" for i in range(6)], "unfollow": full[:6]}), USER, seams,
    )
    kinds = [c[0] for c in users.calls]
    assert kinds == ["unfollow"] * 6 + ["follow"] * 6
    assert result.warnings == [] and len(users.followed) == 10
    assert result.new_coin_balance == 2700
    assert result.invalidated_scopes == ["followedCompanies", "market", "coins"]


def test_a_follow_that_fails_is_reported_and_the_rest_still_land(world) -> None:
    build, _s, _e, _a = world
    users = _Users(followed=[f"C{i}" for i in range(9)])
    _db, seams = build(users=users)
    result = mentor_commit.commit(_card("follow_companies", {"follow": ["A", "B"]}), USER, seams)
    assert users.followed[-1] == "A"
    assert result.applied and len(result.warnings) == 1 and "B" in result.warnings[0]


def test_when_nothing_could_be_followed_it_is_an_error_not_a_success(world) -> None:
    build, _s, _e, _a = world
    _db, seams = build(users=_Users(followed=[f"C{i}" for i in range(10)]))
    with pytest.raises(mentor_commit.CommitError):
        mentor_commit.commit(_card("follow_companies", {"follow": ["A"]}), USER, seams)


# ── manage_track ─────────────────────────────────────────────────────────────


def test_a_track_opens_once_the_user_has_a_cv(world) -> None:
    build, _s, _e, _a = world
    tracks = _Tracks()
    _db, seams = build(tracks=tracks)
    result = mentor_commit.commit(
        _card("manage_track", {"action": "open", "label": "Marketing", "role_titles": ["PMM"]}), USER, seams,
    )
    assert tracks.created == [{"id": 50, "label": "Marketing", "role_titles": ["PMM"], "position": 2}]
    assert result.invalidated_scopes == ["tracks", "market"]


def test_the_gate_is_checked_again_at_commit_time(world) -> None:
    build, _s, _e, _a = world
    tracks = _Tracks()
    _db, seams = build(with_cv=False, tracks=tracks)
    with pytest.raises(mentor_commit.CommitError) as err:
        mentor_commit.commit(
            _card("manage_track", {"action": "open", "label": "Mkt", "role_titles": ["PMM"]}), USER, seams,
        )
    assert err.value.detail == "Upload your CV first." and tracks.created == []


def test_the_cap_of_three_holds_at_commit_time(world) -> None:
    build, _s, _e, _a = world
    rows = [{"id": 1, "label": "A", "role_titles": [], "position": 2}, {"id": 2, "label": "B", "role_titles": [], "position": 3}]
    _db, seams = build(tracks=_Tracks(rows))
    with pytest.raises(mentor_commit.CommitError) as err:
        mentor_commit.commit(_card("manage_track", {"action": "open", "label": "C", "role_titles": ["x"]}), USER, seams)
    assert str(job_tracks.MAX_TRACKS) in err.value.detail


def test_rename_and_close_only_touch_the_users_own_tracks(world) -> None:
    build, _s, _e, _a = world
    tracks = _Tracks([{"id": 7, "label": "Old", "role_titles": [], "position": 2}])
    _db, seams = build(tracks=tracks)
    mentor_commit.commit(_card("manage_track", {"action": "rename", "track_id": 7, "label": "New"}), USER, seams)
    assert tracks.rows[0]["label"] == "New"
    mentor_commit.commit(_card("manage_track", {"action": "close", "track_id": 7}), USER, seams)
    assert tracks.archived == [7]
    with pytest.raises(mentor_commit.CommitError) as err:
        mentor_commit.commit(_card("manage_track", {"action": "close", "track_id": 99}), USER, seams)
    assert err.value.status == 404


# ── edit_master_cv ───────────────────────────────────────────────────────────


def test_a_cv_edit_is_a_new_revision_and_the_old_one_is_untouched(world) -> None:
    build, _s, enqueued, _a = world
    db, seams = build()
    result = mentor_commit.commit(
        _card("edit_master_cv", {"bullet_edit": {
            "company": "Capgemini", "role": "analyst", "new_text": "Cut plan-vs-actual gaps across 3 plants",
        }}), USER, seams,
    )
    inserted = db.inserted["cv_versions"]
    assert len(inserted) == 1
    new = inserted[0]
    assert new["kind"] == "baseline_upload" and new["confidence_label"] == "user-edited"
    assert new["cv_structured"]["experience"][0]["bullets"][-1] == "Cut plan-vs-actual gaps across 3 plants"
    assert new["cv_structured"]["experience"][0]["bullets"][0] == "Ran supply planning for 3 plants"
    assert "bullet" in result.summary and result.invalidated_scopes[0] == "cvVersions"
    assert enqueued and enqueued[0]["payload"]["user_id"] == USER


def test_a_promotion_updates_the_role_in_place(world) -> None:
    build, _s, _e, _a = world
    db, seams = build()
    mentor_commit.commit(_card("edit_master_cv", {"role_update": {
        "company": "Capgemini", "old_role": "Analyst", "new_role": "Senior Analyst", "new_dates": "2023 - Present",
    }}), USER, seams)
    row = db.inserted["cv_versions"][0]["cv_structured"]["experience"][0]
    assert row["role"] == "Senior Analyst" and row["company"] == "Capgemini"


def test_a_new_role_goes_on_top(world) -> None:
    build, _s, _e, _a = world
    db, seams = build()
    mentor_commit.commit(_card("edit_master_cv", {"add_role": {
        "company": "Asian Paints", "role": "Planner", "dates": "Jan 2026 - Present", "bullets": ["Owns S&OP"],
    }}), USER, seams)
    roles = db.inserted["cv_versions"][0]["cv_structured"]["experience"]
    assert [r["company"] for r in roles] == ["Asian Paints", "Capgemini"]


def test_only_the_contact_values_on_the_card_are_written(world) -> None:
    build, _s, _e, _a = world
    db, seams = build()
    mentor_commit.commit(_card("edit_master_cv", {"contact": {"phone": "+91 99999 00000"}}), USER, seams)
    contact = db.inserted["cv_versions"][0]["cv_structured"]["contact"]
    assert contact["phone"] == "+91 99999 00000" and contact["email"] == "a@x.com"


def test_a_role_it_cannot_find_is_refused_never_guessed(world) -> None:
    build, _s, enqueued, _a = world
    db, seams = build()
    with pytest.raises(mentor_commit.CommitError) as err:
        mentor_commit.commit(_card("edit_master_cv", {"bullet_edit": {
            "company": "Infosys", "role": "Analyst", "new_text": "x",
        }}), USER, seams)
    assert "Infosys" in err.value.detail
    assert db.inserted.get("cv_versions") in (None, []) and enqueued == []


def test_the_same_card_tapped_twice_does_not_stack_a_second_copy(world) -> None:
    build, _s, _e, _a = world
    db, seams = build()
    payload = {"add_role": {"company": "Capgemini", "role": "Analyst", "dates": "2023 - Present", "bullets": []}}
    result = mentor_commit.commit(_card("edit_master_cv", payload), USER, seams)
    assert result.applied is False and "already" in result.summary
    assert db.inserted.get("cv_versions") in (None, [])


def test_no_cv_means_no_edit(world) -> None:
    build, _s, _e, _a = world
    _db, seams = build(with_cv=False)
    with pytest.raises(mentor_commit.CommitError) as err:
        mentor_commit.commit(_card("edit_master_cv", {"summary": "x"}), USER, seams)
    assert err.value.detail == "Upload your CV first."


# ── dual save (A6) ───────────────────────────────────────────────────────────


def test_a_new_role_is_also_saved_to_dump_your_past_and_memory_is_refreshed(world) -> None:
    build, scheduled, _e, _a = world
    db, seams = build()
    result = mentor_commit.commit(_card("edit_master_cv", {
        "add_role": {"company": "Asian Paints", "role": "Planner", "dates": "Jan 2026 - Present", "bullets": ["Owns S&OP"]},
        "story_context": {"title": "Took over S&OP at Asian Paints", "narrative": "I moved from Capgemini to run S&OP planning for the south region.", "result": "Weekly plan accuracy tracked"},
    }), USER, seams)

    story = db.inserted["career_stories"][0]
    assert story["title"] == "Took over S&OP at Asian Paints"
    assert story["source"] == "manual" and story["metrics"] == []
    assert story["narrative"]["action"].startswith("I moved from Capgemini")
    names = [fn.__name__ for fn, *_ in scheduled]
    assert names == ["learn_from_turn", "maybe_synthesize"]
    assert scheduled[0][2].startswith("I moved from Capgemini")
    assert "careerReservoirProfile" in result.invalidated_scopes and "personaCanvas" in result.invalidated_scopes


def test_a_bullet_with_no_story_card_still_lands_in_dump_your_past(world) -> None:
    build, _s, _e, _a = world
    db, seams = build()
    mentor_commit.commit(_card("edit_master_cv", {"bullet_edit": {
        "company": "Capgemini", "role": "Analyst", "new_text": "Cut plan-vs-actual gaps across 3 plants",
    }}), USER, seams)
    assert db.inserted["career_stories"][0]["title"] == "Analyst at Capgemini"


def test_a_contact_fix_saves_no_story(world) -> None:
    build, scheduled, _e, _a = world
    db, seams = build()
    mentor_commit.commit(_card("edit_master_cv", {"contact": {"phone": "+91 99999 00000"}}), USER, seams)
    assert db.inserted.get("career_stories") in (None, []) and scheduled == []


def test_a_story_that_fails_to_save_does_not_undo_the_cv(world, monkeypatch) -> None:
    build, _s, _e, _a = world
    db, seams = build()

    def _boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("stories down")

    monkeypatch.setattr(seams.reservoir_repo, "add_story", _boom)
    result = mentor_commit.commit(_card("edit_master_cv", {"bullet_edit": {
        "company": "Capgemini", "role": "Analyst", "new_text": "Cut plan-vs-actual gaps",
    }}), USER, seams)
    assert result.applied and len(db.inserted["cv_versions"]) == 1
    assert result.warnings == ["Saved to your CV, but not to Dump your past."]


def test_a_story_already_in_dump_your_past_is_not_saved_twice(world) -> None:
    build, _s, _e, _a = world
    db, seams = build()
    payload = {"story_context": {"title": "Cut gaps", "narrative": "x"}, "summary": "Updated summary one"}
    mentor_commit.commit(_card("edit_master_cv", payload), USER, seams)
    mentor_commit.commit(_card("edit_master_cv", {**payload, "summary": "Updated summary two"}), USER, seams)
    assert len(db.inserted["career_stories"]) == 1


# ── ui_action ────────────────────────────────────────────────────────────────


def test_a_screen_card_has_nothing_to_commit(world) -> None:
    build, _s, _e, _a = world
    _db, seams = build()
    with pytest.raises(mentor_commit.CommitError) as err:
        mentor_commit.commit(_card("ui_action", {"action": "open_companies"}), USER, seams)
    assert err.value.status == 422


# ── the route ────────────────────────────────────────────────────────────────


@pytest.fixture
def client(monkeypatch, world):
    build, _s, _e, _a = world
    db, seams = build()

    monkeypatch.setattr(router_mod, "UsersRepository", lambda _db: seams.users_repo)
    monkeypatch.setattr(router_mod, "CVVersionsRepository", lambda _db: seams.cv_repo)
    monkeypatch.setattr(router_mod, "JobTracksRepository", lambda _db: seams.tracks_repo)
    monkeypatch.setattr(router_mod, "CareerReservoirRepository", lambda _db: seams.reservoir_repo)
    monkeypatch.setattr(router_mod, "UserMemoryRepository", lambda _db: seams.memory_repo)
    app.dependency_overrides[get_principal] = lambda: Principal(id=USER, token="t")
    app.dependency_overrides[get_user_db] = lambda: object()
    with TestClient(app) as c:
        yield c, db
    app.dependency_overrides.clear()


def test_commit_costs_no_coins_and_calls_no_model(client, monkeypatch) -> None:
    c, _db = client

    async def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("commit must not touch the press")

    monkeypatch.setattr(press, "admit", _boom)
    monkeypatch.setattr(press, "settle", _boom)
    response = c.post("/mentor/commit", json={"proposal": {
        "kind": "update_targets", "title": "T", "payload": {"add_roles": ["Planner"]},
    }})
    assert response.status_code == 200
    assert response.json()["applied"] is True and response.json()["invalidated_scopes"] == ["profile", "market", "tracks", "preflightOrder"]


def test_commit_answers_a_refused_card_with_its_reason(client) -> None:
    c, _db = client
    response = c.post("/mentor/commit", json={"proposal": {
        "kind": "edit_master_cv", "title": "T",
        "payload": {"bullet_edit": {"company": "Nowhere", "role": "None", "new_text": "x"}},
    }})
    assert response.status_code == 409
    assert "Nowhere" in response.json()["detail"]


def test_commit_rejects_a_kind_it_does_not_know(client) -> None:
    c, _db = client
    assert c.post("/mentor/commit", json={"proposal": {"kind": "wipe", "title": "T", "payload": {}}}).status_code == 422


def test_commit_refuses_a_screen_card(client) -> None:
    c, _db = client
    response = c.post("/mentor/commit", json={"proposal": {
        "kind": "ui_action", "title": "T", "payload": {"action": "open_companies"},
    }})
    assert response.status_code == 422


def test_retired_mentor_converse_and_opener_routes_are_gone(client) -> None:
    """POST /mentor/converse and GET /mentor/opener had zero callers after
    conversation moved to career-agent and must stay removed (2026-12-24)."""
    c, _db = client
    assert c.post("/mentor/converse", json={"surface": "cv", "messages": [{"role": "user", "content": "hi"}]}).status_code == 404
    assert c.get("/mentor/opener").status_code == 404
