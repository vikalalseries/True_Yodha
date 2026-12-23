"""The first press on a skill writes its drill; everyone after gets it (#80)."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from app.services import skill_drill
from app.services.background import debounce
from app.services.llm_provider import LLMProviderError, get_second_reader
from tests.supabase_fake import InMemorySupabase

SKILL = {"id": 7, "display_name": "Financial Services", "l1_domain": "Finance", "l2_cluster": "General"}


@pytest.fixture(autouse=True)
def _no_redis(monkeypatch):
    """Claims and counts on the per-process fallback, empty for each test."""
    monkeypatch.setattr(debounce.settings, "redis_url", "")
    for store in (debounce._LOCAL_CLAIMS, debounce._LOCAL_LEASES, debounce._LOCAL_COUNTS):
        store.clear()


class Writer:
    """Writes five new questions a call. Option text says whether it is right,
    so a checker can answer from the text alone after the options move."""

    def __init__(self, fail: bool = False, stem: str = "Question") -> None:
        self.calls = 0
        self.fail = fail
        self.stem = stem

    async def complete_with_metadata(self, _messages, **_kw) -> Any:
        if self.fail:
            raise LLMProviderError("down")
        self.calls += 1
        batch = [
            {
                "question_text": f"{self.stem} {self.calls}-{i}",
                "options": ["right", "wrong a", "wrong b", "wrong c"],
                "correct_index": 0,
                "explanation": "Because.",
            }
            for i in range(5)
        ]
        return SimpleNamespace(content=json.dumps({"questions": batch}), model="writer-model")


class Checker:
    """Judges the options blind; defends a second one in the first `disagree`."""

    def __init__(self, disagree: int = 0) -> None:
        self.disagree = disagree

    async def complete(self, messages, **_kw) -> str:
        text = messages[1]["content"]
        asked = json.loads(text[text.index("["):text.rindex("Reply as JSON")].strip())
        answers = []
        for item in asked:
            right = item["options"].index("right")
            also = [(right + 1) % 4] if item["index"] < self.disagree else []
            answers.append({"index": item["index"], "defensible": [right, *also], "fair": True})
        return json.dumps({"answers": answers})


def _db(*rows: dict) -> InMemorySupabase:
    return InMemorySupabase({"skills": [SKILL], "skill_questions": list(rows)}, strict_filters=False)


def _question(n: int, **over) -> dict:
    return {
        "id": n, "skill_id": 7, "level": 1, "status": "active", "retired_at": None,
        "verified_at": "2026-08-30", "question_text": f"Old {n}", "explanation": "e",
        "options": ["a", "b", "c", "d"], "correct_index": 1, **over,
    }


async def _run(db, writer, checker, level=1):
    with (
        patch("app.services.skill_drill.get_supabase_admin", return_value=db),
        patch("app.services.skill_drill.get_click_provider", return_value=writer),
        patch("app.services.skill_drill.get_second_reader", return_value=checker),
    ):
        return await skill_drill.build(7, level)


# ── what is written ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_skill_with_no_questions_ends_with_a_full_servable_level():
    db = _db()
    assert await _run(db, Writer(), Checker()) == "ready"

    saved = db.tables["skill_questions"]
    assert len(skill_drill.questions(db, 7, 1)) == len(saved) >= 10
    assert all(row["options"][row["correct_index"]] == "right" for row in saved)


@pytest.mark.asyncio
async def test_a_question_with_a_second_defensible_answer_is_never_saved():
    db = _db()
    await _run(db, Writer(), Checker(disagree=3))

    # 20 written, 3 contested: 17 saved, and the contested ones are nowhere.
    assert len(db.tables["skill_questions"]) == 17


@pytest.mark.asyncio
async def test_a_hedged_question_is_dropped_before_anyone_checks_it():
    writer = Writer(stem="What does a high bounce rate usually mean?")
    db = _db()
    assert await _run(db, writer, Checker()) == "idle"
    assert db.tables["skill_questions"] == []


@pytest.mark.asyncio
async def test_a_short_first_try_is_topped_up_once():
    db, writer = _db(), Writer()
    assert await _run(db, writer, Checker(disagree=11)) == "ready"
    assert writer.calls == 7  # four batches kept nine; three more for the one missing


@pytest.mark.asyncio
async def test_a_level_that_stays_short_keeps_what_was_agreed_for_the_next_press():
    db = _db()
    assert await _run(db, Writer(), Checker(disagree=20)) == "idle"
    assert db.tables["skill_questions"] == []

    partial = _db(*[_question(n) for n in range(6)])
    writer = Writer()
    await _run(partial, writer, Checker())
    # Four were missing: fourteen asked for (four and the spare ten), not twenty.
    assert writer.calls == 3


@pytest.mark.asyncio
async def test_checked_questions_left_in_review_are_used_before_any_are_written():
    db = _db(*[_question(n, status="review") for n in range(10)])
    writer = Writer()
    assert await _run(db, writer, Checker()) == "ready"
    assert writer.calls == 0


@pytest.mark.asyncio
async def test_unchecked_or_retired_review_questions_stay_out():
    db = _db(_question(1, status="review", verified_at=None), _question(2, status="review", retired_at="2026-08-30"))
    await _run(db, Writer(), Checker())
    kept = {row["id"]: row["status"] for row in db.tables["skill_questions"] if "id" in row}
    assert kept == {1: "review", 2: "review"}


def test_the_checker_is_never_a_model_that_wrote(monkeypatch):
    monkeypatch.setattr("app.services.llm_provider.settings.groq_api_key", "k")
    monkeypatch.setattr("app.services.llm_provider.settings.openrouter_api_key", "k")

    def ladder(wrote: set[str]) -> set[str]:
        out: set[str] = set()
        for _client, model, extra in get_second_reader(wrote)._providers:
            out |= {model, *((extra or {}).get("models") or [])}
        return out

    assert "openai/gpt-oss-120b" in ladder({"meta-llama/llama-3.3-70b-instruct"})
    assert "meta-llama/llama-3.3-70b-instruct" not in ladder({"meta-llama/llama-3.3-70b-instruct"})
    assert "openai/gpt-oss-120b" not in ladder({"openai/gpt-oss-120b"})
    # A dated name is the same model.
    assert "openai/gpt-4o-mini" not in ladder({"openai/gpt-4o-mini-2024-07-18"})
    assert ladder({"openai/gpt-oss-120b"}), "someone must be left to check"


# ── who builds, and how often ───────────────────────────────────────────────


def _press(user: str, skill_id: int = 7, level: int = 1):
    with patch("app.services.skill_drill.background.enqueue") as enqueue:
        return skill_drill.request(user, {"id": skill_id}, level), enqueue.call_count


def test_ten_people_pressing_at_once_start_one_build():
    results = [_press(f"u{n}") for n in range(10)]
    assert {state for state, _ in results} == {"building"}
    assert sum(count for _, count in results) == 1


def test_a_person_can_start_five_new_drills_a_day_and_join_any_running():
    for n in range(skill_drill.NEW_DRILLS_PER_PERSON):
        assert _press("u1", skill_id=100 + n) == ("building", 1)
    assert _press("u1", skill_id=999) == ("capped", 0)
    assert _press("u1", skill_id=100) == ("building", 0)  # already running: free to join
    assert _press("u2", skill_id=999) == ("building", 1)


def test_the_platform_stops_at_its_own_daily_limit(monkeypatch):
    monkeypatch.setattr(skill_drill, "NEW_DRILLS_PER_DAY", 2)
    assert [_press(f"u{n}", skill_id=n)[0] for n in range(3)] == ["building", "building", "capped"]


def test_a_limit_that_cannot_be_counted_starts_nothing():
    with patch("app.services.skill_drill.debounce.count_up", return_value=None):
        assert _press("u1") == ("capped", 0)


# ── what the waiting screen is told ─────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("writer", [Writer(fail=True), Writer()])
async def test_the_lease_is_freed_whether_the_build_works_or_not(writer):
    db = _db()
    with patch("app.services.skill_drill.get_supabase_admin", return_value=db):
        with patch("app.services.skill_drill.background.enqueue") as enqueue:
            skill_drill.request("u1", {"id": 7}, 1)
        assert skill_drill.state(7, 1) == "building"

        with (
            patch("app.services.skill_drill.get_click_provider", return_value=writer),
            patch("app.services.skill_drill.get_second_reader", return_value=Checker()),
        ):
            await skill_drill._write_drill(enqueue.call_args.kwargs["payload"], False)

        assert skill_drill.state(7, 1) == ("idle" if writer.fail else "ready")
