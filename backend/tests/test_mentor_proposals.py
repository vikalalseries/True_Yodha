"""Which Mentor cards a person may see (#79 MA2).

The rule behind every test here: a card on screen must be one that Apply can
carry out right now. A dead button is worse than no card.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.services import mentor, mentor_proposals

JOURNEY: dict[str, Any] = {
    "freshness": {"has_baseline_cv": True},
    "followed_companies": {"count": 2, "names": ["Amazon", "Spotify"]},
    "tracks": {
        "can_open_another": True,
        "items": [
            {"id": None, "label": "Ops", "role_titles": ["Operations Lead"], "position": 1, "is_profile": True},
            {"id": 7, "label": "Marketing", "role_titles": ["PMM"], "position": 2, "is_profile": False},
        ],
    },
}
PROFILE = {"target_role_titles": ["Operations Lead"]}


def _card(kind: str, payload: dict[str, Any], title: str = "T") -> dict[str, Any]:
    return {"kind": kind, "title": title, "summary": "a -> b", "payload": payload}


def _validate(cards: list[dict[str, Any]], journey: dict[str, Any] | None = JOURNEY) -> list[Any]:
    return mentor_proposals.validate(cards, journey=journey, profile=PROFILE)


def test_a_card_with_nothing_to_apply_is_dropped() -> None:
    assert _validate([
        _card("update_targets", {"add_roles": [], "locations": []}),
        _card("follow_companies", {"follow": [], "unfollow": []}),
        _card("edit_master_cv", {}),
    ]) == []


def test_at_most_three_cards_a_turn() -> None:
    cards = [_card("update_targets", {"add_roles": [f"Role {i}"]}) for i in range(6)]
    assert len(_validate(cards)) == mentor_proposals.MAX_PROPOSALS_PER_TURN == 3


def test_every_card_gets_an_id_the_client_can_key_on() -> None:
    ids = [c.id for c in _validate([_card("update_targets", {"add_roles": ["A"]}), _card("update_targets", {"add_roles": ["B"]})])]
    assert len(set(ids)) == 2 and all(ids)


def test_an_unknown_kind_is_dropped_not_raised() -> None:
    assert _validate([_card("delete_account", {}), "nonsense", {"kind": "update_targets"}]) == []


def test_a_role_they_already_target_is_not_proposed_back() -> None:
    assert _validate([_card("update_targets", {"add_roles": ["operations lead"]})]) == []


def test_a_follow_they_already_have_is_not_proposed_and_a_swap_keeps_both_halves() -> None:
    cards = _validate([_card("follow_companies", {"follow": ["amazon", "Meesho"], "unfollow": ["Spotify", "Netflix"]})])
    assert cards[0].payload.follow == ["Meesho"]
    assert cards[0].payload.unfollow == ["Spotify"]


def test_opening_a_track_is_dropped_when_the_gate_is_shut() -> None:
    shut = {**JOURNEY, "tracks": {**JOURNEY["tracks"], "can_open_another": False}}
    card = _card("manage_track", {"action": "open", "label": "Mkt", "role_titles": ["PMM"]})
    assert _validate([card], shut) == []
    assert _validate([card], None) == [], "an unreadable gate is a shut gate"
    assert len(_validate([card])) == 1


def test_a_track_card_can_only_touch_a_stored_track_never_the_profile_one() -> None:
    assert len(_validate([_card("manage_track", {"action": "close", "track_id": 7})])) == 1
    assert _validate([_card("manage_track", {"action": "close", "track_id": 99})]) == []
    assert _validate([_card("manage_track", {"action": "close", "track_id": None})]) == []


def test_without_a_cv_a_cv_edit_becomes_one_upload_card() -> None:
    no_cv = {**JOURNEY, "freshness": {"has_baseline_cv": False}}
    cards = _validate([
        _card("edit_master_cv", {"summary": "New summary"}),
        _card("edit_master_cv", {"skills_line": "SQL"}),
    ], no_cv)
    assert [(c.kind, c.payload.action) for c in cards] == [("ui_action", "open_replace_cv")]


def test_a_cv_edit_that_changes_nothing_is_dropped() -> None:
    assert _validate([_card("edit_master_cv", {"contact": {"email": "  "}, "summary": " "})]) == []
    assert _validate([_card("edit_master_cv", {"story_context": {"title": "t", "narrative": "n"}})]) == []


def test_a_job_screen_card_needs_a_job() -> None:
    assert _validate([_card("ui_action", {"action": "open_tailor"})]) == []
    with_job = {**JOURNEY, "job": {"job_id": "j1"}}
    card = _validate([_card("ui_action", {"action": "open_prep"})], with_job)[0]
    assert card.payload.job_id == "j1"


@pytest.mark.parametrize("href", ["https://evil.example", "//evil.example", "javascript:alert(1)"])
def test_a_card_never_carries_an_off_site_link(href: str) -> None:
    card = _validate([_card("ui_action", {"action": "open_companies", "href": href})])[0]
    assert card.payload.href is None


# ── through converse ─────────────────────────────────────────────────────────


class _Users:
    def __init__(self, _db: Any) -> None: ...

    def get_profile(self, _user_id: str) -> dict[str, Any]:
        return dict(PROFILE)


def _wire(monkeypatch: pytest.MonkeyPatch, model_reply: dict[str, Any], seen: dict[str, Any] | None = None) -> None:
    from app.repositories import users
    from app.services import intent_chat_service, memory_recall, memory_semantic, mentor_journey

    async def _none(*_a: Any, **_k: Any) -> list[Any]:
        return []

    async def _converse(_profile, _messages, _provider, **kw):
        if seen is not None:
            seen.update(kw)
        return model_reply

    monkeypatch.setattr(users, "UsersRepository", _Users)
    monkeypatch.setattr(memory_semantic, "retrieve", _none)
    monkeypatch.setattr(memory_recall, "recall_stories", _none)
    monkeypatch.setattr(mentor_journey, "gather", lambda *_a, **_k: JOURNEY)
    monkeypatch.setattr(intent_chat_service, "converse", _converse)


def test_cards_reach_every_surface_while_the_filter_diff_still_only_reaches_job_intent(monkeypatch) -> None:
    reply = {
        "reply": "ok", "proposed_diff": {"add_roles": ["PM"]}, "answered": True,
        "action_proposals": [_card("update_targets", {"add_roles": ["Product Manager"]})],
    }
    for surface in ("cv", "skills", "prep", "market"):
        _wire(monkeypatch, reply)
        turn = asyncio.run(mentor.converse(object(), "u1", surface, [{"role": "user", "content": "hi"}], object()))
        assert [c.kind for c in turn.actions] == ["update_targets"], surface
        assert turn.proposals is None
    _wire(monkeypatch, reply)
    turn = asyncio.run(mentor.converse(object(), "u1", "job_intent", [{"role": "user", "content": "hi"}], object()))
    assert turn.proposals == {"add_roles": ["PM"]}


def test_extract_mode_never_returns_cards(monkeypatch) -> None:
    """Pre-flight turns each claim into its own yes/no row already."""
    _wire(monkeypatch, {"reply": "Got it.", "answered": True,
                        "action_proposals": [_card("update_targets", {"add_roles": ["PM"]})]})
    turn = asyncio.run(mentor.converse(
        object(), "u1", "job_intent", [{"role": "user", "content": "hi"}], object(), extract=True,
    ))
    assert turn.actions == []


def test_catch_up_selects_the_interview_and_grounds_it_in_their_own_stories(monkeypatch) -> None:
    from app.services import mentor_grounding

    class _Grounding:
        def prompt_block(self) -> str:
            return "Apply STAR. Their story: payments migration."

    async def _assemble(query: str, **kw: Any) -> _Grounding:
        assert kw["user_id"] == "u1"
        return _Grounding()

    seen: dict[str, Any] = {}
    _wire(monkeypatch, {"reply": "What do you own now?", "answered": True, "action_proposals": []}, seen)
    monkeypatch.setattr(mentor_grounding, "assemble", _assemble)
    asyncio.run(mentor.converse(
        object(), "u1", "cv", [{"role": "user", "content": "catch me up"}], object(), catch_up=True,
    ))
    assert seen["mode"] == "catch_up"
    assert "payments migration" in seen["grounding"]


def test_a_grounding_outage_does_not_fail_the_catch_up_turn(monkeypatch) -> None:
    from app.services import mentor_grounding

    async def _boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("retriever down")

    seen: dict[str, Any] = {}
    _wire(monkeypatch, {"reply": "Go on.", "answered": True, "action_proposals": []}, seen)
    monkeypatch.setattr(mentor_grounding, "assemble", _boom)
    turn = asyncio.run(mentor.converse(
        object(), "u1", "cv", [{"role": "user", "content": "hi"}], object(), catch_up=True,
    ))
    assert turn.reply == "Go on." and seen["grounding"] == ""


def test_converse_with_cards_writes_nothing(monkeypatch) -> None:
    """Proposing is not applying: the repositories a commit uses are never built."""
    from app.services import mentor_commit, targeting_write

    def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("converse must not save anything")

    monkeypatch.setattr(mentor_commit, "commit", _boom)
    monkeypatch.setattr(targeting_write, "apply", _boom)
    _wire(monkeypatch, {"reply": "ok", "answered": True,
                        "action_proposals": [_card("update_targets", {"add_roles": ["Product Manager"]})]})
    turn = asyncio.run(mentor.converse(object(), "u1", "cv", [{"role": "user", "content": "hi"}], object()))
    assert len(turn.actions) == 1
