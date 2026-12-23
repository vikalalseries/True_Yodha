"""One skill, one level, ten questions: where a drill comes from.

A Preparation room offers Practice on every skill its job asks for. Until
2026-12-23 the questions existed for 26 of 35,000 skills, so 594 of the 637
buttons in real rooms answered "still filling", and nothing was filling them.

Now the first press writes the drill and everyone after gets it at once (#80
§5). It is the forward pass applied to content: a skill nobody practises costs
nothing, and the one person who wants it waits a few seconds, once.

What a person is scored on has to be right, because a cleared level goes on
their record and into their certificate. So one model writes the questions and a
different one, not shown the key, names every option it could defend; a question
is kept only when that is exactly the key's one. Nothing is corrected: a
contested question is dropped.

`state` is what the waiting screen reads, and it is derived, never stored:
ready (ten good questions), building (someone holds the lease), or idle (nobody
is building it, which after a press means the build failed and can be pressed
again).
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Literal

from app.database import get_supabase_admin
from app.services import background
from app.services.background import debounce
from app.services.learning_ladder_prompts import (
    GeneratedQuestion,
    TargetSkill,
    build_generate_prompt,
    build_solve_prompt,
    dedupe_hash,
    parse_generated_questions,
    questions_solved_alike,
)
from app.services.llm_provider import LLMProviderError, get_click_provider, get_second_reader
from app.services.xp_policy import UPSKILLING_SET_SIZE

logger = logging.getLogger(__name__)

JOB_TYPE = "drill_write"
DrillState = Literal["ready", "building", "idle"]

# A build that outlives this is dead; the next press may start another.
LEASE_SECONDS = 120
_BUILD_TIMEOUT_SECONDS = 100
_DAY = 24 * 60 * 60

# Writing a drill is free to the person who asks for it: they are making it for
# everyone. These two numbers are what keeps that affordable (Shivam, 2026-12-23).
NEW_DRILLS_PER_PERSON = 5
NEW_DRILLS_PER_DAY = 100

# Five questions fit any strong model's reply without being cut off. Batches are
# written side by side, so four take as long as one, and the spare ten cover the
# questions that do not survive the check (4 of 15 on the first drill read).
_BATCH = 5
_SPARE = 10
_FOCUS = (
    "what the core terms and ideas mean",
    "choosing the right step in a realistic work situation",
    "common mistakes and how to spot them",
    "how the parts relate, and what follows from a change in one",
)


# "What does a high bounce rate usually mean?" has as many answers as sites, and
# two models agree on a favourite. The writer is told not to; this makes sure.
_HEDGED = re.compile(r"\b(usually|typically|often|most likely|most common(ly)?)\b", re.IGNORECASE)


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _structure_complete(row: dict) -> bool:
    options = row.get("options")
    if (
        not isinstance(options, list)
        or len(options) != 4
        or not all(_has_text(option) for option in options)
    ):
        return False
    try:
        correct_index = int(row.get("correct_index"))
    except (TypeError, ValueError):
        return False
    return 0 <= correct_index < len(options)


def is_servable(row: dict) -> bool:
    """Whether a question may be asked and scored.

    `verified_at` is the gate: a second model, on its own, gave the same answer
    as the key. It replaced a "has a link" check on 2026-08-30 that had let 7
    wrong answer keys score real people.
    """
    return (
        row.get("status") == "active"
        and row.get("retired_at") is None
        and row.get("verified_at") is not None
        and _has_text(row.get("question_text"))
        and _has_text(row.get("explanation"))
        and _structure_complete(row)
    )


def questions(db: Any, skill_id: int, level: int) -> list[dict]:
    """Every question that may be asked at this level."""
    rows = (
        db.table("skill_questions")
        .select("*")
        .eq("skill_id", skill_id)
        .eq("level", level)
        .eq("status", "active")
        .execute()
    ).data or []
    return [row for row in rows if is_servable(row)]


def _lease_key(skill_id: int, level: int) -> str:
    return f"drill:{skill_id}:{level}"


def state(skill_id: int, level: int) -> DrillState:
    if len(questions(get_supabase_admin(), skill_id, level)) >= UPSKILLING_SET_SIZE:
        return "ready"
    return "building" if debounce.lease_held(_lease_key(skill_id, level)) else "idle"


def request(user_id: str, skill: dict[str, Any], level: int) -> Literal["building", "capped"]:
    """Start writing this drill, or join the build already running.

    Ten people pressing at once start one build: the lease is the claim. Only
    the press that starts a build counts against a limit.
    """
    skill_id = int(skill["id"])
    key = _lease_key(skill_id, level)
    if debounce.lease_held(key):
        return "building"
    day = datetime.now(timezone.utc).date().isoformat()
    for counter, limit in (
        (f"drill:{user_id}:{day}", NEW_DRILLS_PER_PERSON),
        (f"drill:everyone:{day}", NEW_DRILLS_PER_DAY),
    ):
        total = debounce.count_up(counter, _DAY)
        # A limit that cannot be counted is a limit that is not there.
        if total is None or total > limit:
            logger.warning("metric drill.capped counter=%s total=%s", counter.split(":")[1], total)
            return "capped"
    token = debounce.acquire_lease(key, LEASE_SECONDS)
    if token:
        background.enqueue(
            background.LANE_FAST,
            JOB_TYPE,
            payload={"skill_id": skill_id, "level": level, "user_id": user_id, "lease": token},
            correlation_id=f"{skill_id}:{level}:{token[:8]}",
        )
    return "building"


@background.handler(JOB_TYPE)
async def _write_drill(payload: dict[str, Any], allow_retry: bool) -> None:
    """Never raises: a failed build frees the lease, and the person who is
    waiting presses again. A queue retry would hold them for a minute first."""
    skill_id, level = int(payload["skill_id"]), int(payload["level"])
    try:
        await asyncio.wait_for(build(skill_id, level), timeout=_BUILD_TIMEOUT_SECONDS)
    except (LLMProviderError, asyncio.TimeoutError) as exc:
        logger.warning(
            "metric drill.build_failed skill=%d level=%d reason=%s",
            skill_id, level, exc.__class__.__name__,
        )
    finally:
        debounce.release_lease(_lease_key(skill_id, level), str(payload.get("lease") or ""))


async def build(skill_id: int, level: int) -> DrillState:
    """Bring one level up to ten questions, writing only what is missing."""
    started = perf_counter()
    admin = get_supabase_admin()
    found = (
        admin.table("skills")
        .select("id, display_name, l1_domain, l2_cluster")
        .eq("id", skill_id)
        .maybe_single()
        .execute()
    )
    if not found or not found.data:
        return "idle"
    skill = TargetSkill(
        id=skill_id,
        display_name=str(found.data["display_name"]),
        l1_domain=str(found.data.get("l1_domain") or ""),
        l2_cluster=str(found.data.get("l2_cluster") or ""),
    )
    # Questions checked in August that never went live: use them before writing.
    admin.table("skill_questions").update({"status": "active"}).eq("skill_id", skill_id).eq(
        "level", level
    ).eq("status", "review").not_.is_("verified_at", "null").is_("retired_at", "null").execute()

    have = questions(admin, skill_id, level)
    seen = {dedupe_hash(str(row["question_text"])) for row in have}
    missing = UPSKILLING_SET_SIZE - len(have)
    asked = kept = 0
    for first_focus in (0, 1):  # a second try only for what the first left short
        if missing <= 0:
            break
        drafts = await _write(skill, level, missing + _SPARE, seen, first_focus)
        agreed = await _agreed(skill, drafts)
        _publish(admin, skill, level, agreed)
        asked += len(drafts)
        kept += len(agreed)
        missing -= len(agreed)
    outcome: DrillState = "ready" if missing <= 0 else "idle"
    logger.warning(
        "metric drill.built skill=%d level=%d outcome=%s asked=%d kept=%d ms=%d",
        skill_id, level, outcome, asked, kept, round((perf_counter() - started) * 1000),
    )
    return outcome


async def _write(
    skill: TargetSkill, level: int, count: int, seen: set[str], first_focus: int,
) -> list[tuple[GeneratedQuestion, str]]:
    """New questions, each with the model that wrote it. `seen` grows."""
    batches = -(-count // _BATCH)
    writer = get_click_provider()
    replies = await asyncio.gather(
        *(
            writer.complete_with_metadata(
                build_generate_prompt(
                    skill, level, count=_BATCH, focus=_FOCUS[(first_focus + i) % len(_FOCUS)],
                ),
                max_tokens=2000,
            )
            for i in range(batches)
        ),
        return_exceptions=True,
    )
    failed = [r for r in replies if isinstance(r, BaseException)]
    if len(failed) == len(replies):
        raise failed[0]
    drafts: list[tuple[GeneratedQuestion, str]] = []
    for reply in replies:
        if isinstance(reply, BaseException):
            continue
        for question in parse_generated_questions(reply.content):
            key = dedupe_hash(question.question_text)
            if key not in seen and not _HEDGED.search(question.question_text):
                seen.add(key)
                drafts.append((_shuffled(question), reply.model))
    return drafts


def _shuffled(question: GeneratedQuestion) -> GeneratedQuestion:
    """Models put the right answer in the same few places; people notice."""
    order = random.sample(range(len(question.options)), len(question.options))
    return GeneratedQuestion(
        question_text=question.question_text,
        options=[question.options[i] for i in order],
        correct_index=order.index(question.correct_index),
        explanation=question.explanation,
    )


async def _agreed(
    skill: TargetSkill, drafts: list[tuple[GeneratedQuestion, str]],
) -> list[GeneratedQuestion]:
    """The drafts a model that wrote none of them finds fair, with one answer."""
    if not drafts:
        return []
    batch = [question for question, _model in drafts]
    raw = await get_second_reader({model for _question, model in drafts}).complete(
        build_solve_prompt(skill, batch), max_tokens=4000, temperature=0,
    )
    return questions_solved_alike(batch, raw)


def _publish(admin: Any, skill: TargetSkill, level: int, agreed: list[GeneratedQuestion]) -> None:
    if not agreed:
        return
    now = datetime.now(timezone.utc)
    admin.table("skill_questions").upsert(
        [
            {
                "skill_id": skill.id,
                "skill_key": skill.display_name,
                "level": level,
                "question_text": q.question_text,
                "options": q.options,
                "correct_index": q.correct_index,
                "explanation": q.explanation,
                "dedupe_hash": dedupe_hash(q.question_text),
                "status": "active",
                "review_status": "published",
                "generation_provenance": "llm_generated_model_verified",
                "verified_at": now.date().isoformat(),
                "published_at": now.isoformat(),
            }
            for q in agreed
        ],
        on_conflict="skill_id,level,dedupe_hash",
        ignore_duplicates=True,
    ).execute()
