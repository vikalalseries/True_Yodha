"""Upskilling grading + first-clear idempotency (PRD §4.3).

Covers the un-gameable reward contract:
  - server-side grading produces the right score/pass verdict,
  - the FIRST clear of a (skill, level) pays the score tier,
  - a re-clear of an already-paid level pays 0 (idempotent, no double-pay),
  - below the pass bar pays 0,
  - a re-submit of the SAME attempt replays without re-awarding.

Runs on the shared Supabase adapter, so the real query shapes in
upskilling_service are exercised end-to-end without a DB.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.services import upskilling_service
from app.services.xp_policy import upskilling_award_for
from tests.supabase_fake import InMemorySupabase

SKILL_ID = 7
LEVEL = 2


# ── pure tier function ───────────────────────────────────────────────────────


def test_award_tiers():
    assert upskilling_award_for(10) == 50
    assert upskilling_award_for(9) == 30
    assert upskilling_award_for(8) == 20
    assert upskilling_award_for(7) == 0   # below the bar earns nothing
    assert upskilling_award_for(0) == 0


def _FakeAdmin(store):
    """The shared adapter over the test's own `store`, so a test reads back
    what the service wrote."""
    db = InMemorySupabase(auto_ids=True, rpcs={"roles_met_by_skill_level": []})
    db.tables = store
    return db


def _seed_store(*, answer_all_correct=True, prior_clear=False, prior_clear_user="u1"):
    """A started 10-question attempt for (SKILL_ID, LEVEL). correct_index=1 for all."""
    questions = [
        {
            "id": qid,
            "skill_id": SKILL_ID,
            "skill_key": "sql",
            "level": LEVEL,
            "status": "active",
            "question_text": f"Q{qid}",
            "options": ["a", "b", "c", "d"],
            "correct_index": 1,
            "explanation": f"because {qid}",
        }
        for qid in range(1, 11)
    ]
    attempt = {
        "id": "att-1",
        "user_id": "u1",
        "skill_id": SKILL_ID,
        "level": LEVEL,
        "mode": "upskilling",
        "question_ids": [q["id"] for q in questions],
        "max_score": 10,
        "submitted_at": None,
        "score": None,
        "passed": None,
        "tokens_awarded": 0,
    }
    store = {
        "skill_questions": questions,
        "quiz_attempts": [attempt],
        "quiz_answers": [],
        "skill_assessed_level": [],
        "user_skills": [],
        "skill_certificates": [],
        "skills": [{"id": SKILL_ID, "taxonomy_key": "sql", "display_name": "SQL"}],
        "coin_ledger": [],
    }
    if prior_clear:
        store["coin_ledger"].append(
            {
                "id": "led-1",
                "user_id": prior_clear_user,
                "action": upskilling_service.CLEAR_ACTION,
                "ref_table": upskilling_service.CLEAR_REF_TABLE,
                "ref_id": upskilling_service._clear_ref_id(SKILL_ID, LEVEL),
                "delta": 20,
            }
        )
    return store


def _answers(correct: int):
    """First `correct` answers right (index 1), the rest wrong (index 0)."""
    return [
        {"question_id": qid, "selected_index": 1 if qid <= correct else 0}
        for qid in range(1, 11)
    ]


def _reviewed_fields(qid: int, *, correct_index: int = 1):
    return {
        "review_status": "published",
        "content_edition_id": "edition-1",
        "source_url": "https://www.postgresql.org/docs/current/tutorial-select.html",
        "source_provenance": "Official PostgreSQL documentation",
        "license_posture": "official_documentation_reference",
        "reviewer": "content-reviewer",
        "reviewed_at": "2026-07-26T00:00:00+00:00",
        "verified_at": "2026-07-26",
        "question_text": f"Q{qid}",
        "options": ["a", "b", "c", "d"],
        "correct_index": correct_index,
        "explanation": f"because {qid}",
        "rationales": {
            "correct": f"option {correct_index} follows the source",
            "distractors": {
                str(idx): f"option {idx} conflicts with the source"
                for idx in range(4)
                if idx != correct_index
            },
        },
    }


async def _run(store, answers):
    fake = _FakeAdmin(store)
    with patch("app.services.upskilling_service.get_supabase_admin", return_value=fake), \
         patch("app.services.upskilling_service.xp_service.get_xp_balance", new=AsyncMock(return_value=1000)), \
         patch("app.services.upskilling_service.xp_service.reward", new=AsyncMock(return_value=1020)) as reward:
        result = await upskilling_service.submit_set("u1", "att-1", answers, "idem-1")
    return result, reward


# ── behaviors ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_perfect_first_clear_awards_and_advances():
    store = _seed_store()
    result, reward = await _run(store, _answers(10))
    assert result["score"] == 10
    assert result["passed"] is True
    assert result["first_clear"] is True
    assert result["tokens_awarded"] == 50
    assert result["next_level_unlocked"] == LEVEL + 1
    reward.assert_awaited_once()
    # assessed level + grandfathered headline level advanced
    assert store["skill_assessed_level"][0]["assessed_level"] == LEVEL
    assert store["user_skills"] == []
    assert result["certificate"] is not None
    assert result["certificate"]["skill_display_name"] == "SQL"
    assert result["certificate"]["achieved_level"] == LEVEL


@pytest.mark.asyncio
async def test_reclear_already_paid_level_awards_zero():
    store = _seed_store(prior_clear=True)
    result, reward = await _run(store, _answers(10))
    assert result["passed"] is True
    assert result["first_clear"] is False
    assert result["tokens_awarded"] == 0
    reward.assert_not_awaited()


@pytest.mark.asyncio
async def test_other_users_clear_does_not_suppress_reward():
    store = _seed_store(prior_clear=True, prior_clear_user="u2")
    result, reward = await _run(store, _answers(10))
    assert result["passed"] is True
    assert result["first_clear"] is True
    assert result["tokens_awarded"] == 50
    reward.assert_awaited_once()


@pytest.mark.asyncio
async def test_below_bar_awards_zero_and_does_not_unlock():
    store = _seed_store()
    result, reward = await _run(store, _answers(7))  # 7/10 — under the 8 bar
    assert result["score"] == 7
    assert result["passed"] is False
    assert result["tokens_awarded"] == 0
    assert result["next_level_unlocked"] is None
    reward.assert_not_awaited()


@pytest.mark.asyncio
async def test_resubmit_same_attempt_replays_without_reawarding():
    store = _seed_store()
    first, reward1 = await _run(store, _answers(10))
    assert first["tokens_awarded"] == 50
    # second submit of the SAME (now graded) attempt → replay, no new award
    fake = _FakeAdmin(store)
    with patch("app.services.upskilling_service.get_supabase_admin", return_value=fake), \
         patch("app.services.upskilling_service.xp_service.get_xp_balance", new=AsyncMock(return_value=1020)), \
         patch("app.services.upskilling_service.xp_service.reward", new=AsyncMock()) as reward2:
        replay = await upskilling_service.submit_set("u1", "att-1", _answers(10), "idem-1")
    assert replay["score"] == 10
    assert replay["passed"] is True
    reward2.assert_not_awaited()


def test_ladder_uses_taxonomy_display_name_and_exposes_all_servable_banks():
    other_skill_id = SKILL_ID + 1
    scenario_skill_id = SKILL_ID + 2
    bank = [
        {
            "id": level * 100 + offset,
            "skill_id": SKILL_ID,
            "skill_key": "machine-learning",
            "level": level,
            "status": "active",
            **_reviewed_fields(level * 100 + offset),
        }
        for level in range(1, 6)
        for offset in range(10)
    ] + [
        {
            "id": 900 + offset,
            "skill_id": other_skill_id,
            "skill_key": "product-strategy",
            "level": 1,
            "status": "active",
            **_reviewed_fields(900 + offset),
        }
        for offset in range(10)
    ] + [
        {
            "id": 1000 + offset,
            "skill_id": scenario_skill_id,
            "skill_key": "communication",
            "level": 1,
            "status": "active",
            **_reviewed_fields(1000 + offset),
        }
        for offset in range(10)
    ]
    store = {
        "skill_questions": bank,
        "skills": [
            {
                "id": SKILL_ID,
                "taxonomy_key": "machine-learning",
                "display_name": "Machine Learning",
            },
            {
                "id": other_skill_id,
                "taxonomy_key": "product-strategy",
                "display_name": "Product Strategy",
            },
            {
                "id": scenario_skill_id,
                "taxonomy_key": "communication",
                "display_name": "Communication",
                "practice_mode": "scenario",
            },
        ],
        "skill_assessed_level": [
            {"user_id": "u1", "skill_id": SKILL_ID, "assessed_level": 1}
        ],
        "user_skills": [
            {"user_id": "u1", "skill_id": SKILL_ID, "matched_level": 4}
        ],
    }

    with patch(
        "app.services.upskilling_service.get_supabase_admin",
        return_value=_FakeAdmin(store),
    ):
        ladder = upskilling_service.list_skills("u1")

    assert ladder == [
        {
            "skill_id": other_skill_id,
            "skill_key": "product-strategy",
            "display_name": "Product Strategy",
            "cleared_level": 0,
            "next_level": 1,
            "assessed_level": 0,
            "on_cv": False,
            "demand": "none",
            "job_count": 0,
            "max_bank_level": 1,
            "locked": False,
        },
        {
            "skill_id": SKILL_ID,
            "skill_key": "machine-learning",
            "display_name": "Machine Learning",
            "cleared_level": 1,
            "next_level": 2,
            "assessed_level": 1,
            "on_cv": True,
            "demand": "none",
            "job_count": 0,
            "max_bank_level": 5,
            "locked": False,
        }
    ]


def test_skill_display_columns_match_checked_in_schema():
    migration = (
        Path(__file__).resolve().parents[2]
        / "database/migrations/20260813180000_skill_practice_mode.sql"
    ).read_text()
    columns = getattr(upskilling_service, "SKILL_DISPLAY_COLUMNS", "")

    assert columns == "id, taxonomy_key, display_name, practice_mode"
    assert "add column if not exists practice_mode text" in migration.lower()


def test_start_set_rejects_scenario_skills_before_reading_a_question_bank():
    store = {
        "skills": [{
            "id": SKILL_ID,
            "taxonomy_key": "Communication",
            "display_name": "Communication",
            "practice_mode": "scenario",
        }],
        "skill_questions": [],
    }

    with patch(
        "app.services.upskilling_service.get_supabase_admin",
        return_value=_FakeAdmin(store),
    ), pytest.raises(HTTPException) as exc:
        upskilling_service.start_set("u1", SKILL_ID, 1)

    assert exc.value.status_code == 409
    assert "five-level" in str(exc.value.detail)


# ── Practice inside a Preparation room (ARCHITECTURE_ONE_PREP.md P2) ─────────
# The room's level rows know a skill by its taxonomy key, not its id: the
# ladder's job_skills read never selected one. A set starts by key, and the
# room's job is recorded on the attempt so practice in a room is countable
# (quiz_attempts.job_id existed and no row had ever used it).


def _bank_store():
    questions = [
        {"id": qid, "skill_id": SKILL_ID, "skill_key": "sql", "level": 2, "status": "active",
         "retired_at": None, **_reviewed_fields(qid)}
        for qid in range(1, upskilling_service.UPSKILLING_SET_SIZE + 3)
    ]
    return {
        "skills": [{"id": SKILL_ID, "taxonomy_key": "sql", "display_name": "SQL", "practice_mode": "levelled"}],
        "skill_questions": questions,
        "quiz_attempts": [],
        "quiz_attempt_question_snapshots": [],
    }


def test_a_set_starts_by_skill_key_and_records_the_room_it_came_from():
    store = _bank_store()
    with patch("app.services.upskilling_service.get_supabase_admin", return_value=_FakeAdmin(store)):
        out = upskilling_service.start_set("u1", None, 2, taxonomy_key="sql", job_id="job-9")

    assert out["skill_id"] == SKILL_ID
    assert len(out["questions"]) == upskilling_service.UPSKILLING_SET_SIZE
    [attempt] = store["quiz_attempts"]
    assert attempt["skill_id"] == SKILL_ID
    assert attempt["job_id"] == "job-9"


def test_a_set_started_by_id_with_no_room_records_no_job():
    store = _bank_store()
    with patch("app.services.upskilling_service.get_supabase_admin", return_value=_FakeAdmin(store)):
        upskilling_service.start_set("u1", SKILL_ID, 2)

    [attempt] = store["quiz_attempts"]
    assert "job_id" not in attempt or attempt["job_id"] is None


def test_an_unknown_skill_key_is_refused_like_an_unlevelled_skill():
    store = _bank_store()
    with patch("app.services.upskilling_service.get_supabase_admin", return_value=_FakeAdmin(store)), \
         pytest.raises(HTTPException) as exc:
        upskilling_service.start_set("u1", None, 2, taxonomy_key="no such skill")

    assert exc.value.status_code == 409
