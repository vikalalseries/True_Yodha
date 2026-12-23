"""Validation rules for typed Mentor action cards (#79 MA2)."""
from __future__ import annotations

from typing import Any

import pytest

from app.services import mentor_proposals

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
