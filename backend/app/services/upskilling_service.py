"""Upskilling ladder service (PRD §4, §7) — Surface A.

The server holds the answer key. `start_set` serves questions WITHOUT
`correct_index`; grading happens only in `submit_set`. Tokens are awarded
strictly on a clear and only the first clear of each (skill, level), via the
existing idempotent `reward_xp` RPC (xp_service.reward) — no new ledger.

A clear writes only `skill_assessed_level`. Learning progress is deliberately
kept out of `user_skills`, because CV-derived skills feed scoring and matching.

Surface B (gap calibration) lands in Slice 5 alongside its entry points.
"""

from __future__ import annotations

import random

from fastapi import HTTPException, status

from supabase import Client

from app.database import get_supabase_admin
from app.repositories.job_skills_read_model import fetch_all_rows
from app.services import background, practice_payoff, skill_drill, xp_service
from app.services.xp_policy import (
    UPSKILLING_PASS_BAR,
    UPSKILLING_SET_SIZE,
    upskilling_award_for,
)

CLEAR_ACTION = "upskilling_clear"
# Idempotency key for the first-clear reward. Keyed per user by (skill, level),
# not by attempt id, so re-clearing an already-cleared level pays 0 while a
# different user can earn their own first clear. The PRD's ref_id=attempt_id
# text predates this refinement; attempt ids only dedupe one attempt's retries.
CLEAR_REF_TABLE = "skill_level_clear"
SKILL_DISPLAY_COLUMNS = "id, taxonomy_key, display_name, practice_mode"
SNAPSHOT_TABLE = "quiz_attempt_question_snapshots"


def _is_levelled_skill(row: dict) -> bool:
    """Deploy-safe L3 practice boundary.

    Old test fixtures and a pre-migration deployment have no field, so absence
    temporarily retains the former behavior. Once the migration lands every
    real taxonomy row carries a generated, non-null practice_mode.
    """
    return (row.get("practice_mode") or "levelled") == "levelled"


def _clear_ref_id(skill_id: int, level: int) -> str:
    return f"{skill_id}:{level}"


# ── Ladder list ──────────────────────────────────────────────────────────────


def list_activity_dates(db: Client, user_id: str, limit: int = 180) -> list[str]:
    """Recent practice-activity timestamps (ISO), newest-first — powers the home
    practice streak. Reads graded upskilling sets (quiz_attempts,
    mode='upskilling', submitted); gap calibrations are diagnostic and excluded.
    `db` is the caller's token client: these are their own attempts (OQ2).
    """
    result = (
        db.table("quiz_attempts")
        .select("submitted_at")
        .eq("user_id", user_id)
        .eq("mode", "upskilling")
        .not_.is_("submitted_at", "null")
        .order("submitted_at", desc=True)
        .limit(limit)
        .execute()
    )
    return [str(row["submitted_at"]) for row in (result.data or []) if row.get("submitted_at")]


def list_skills(user_id: str) -> list[dict]:
    """Practiceable skills + per-level progress.

    cleared_level/assessed_level come from skill_assessed_level (the DEC-1a
    source of truth). user_skills only marks whether the skill was found on the
    CV; inferred CV levels do not count as cleared practice. Demand, skill state,
    and next action live on GET /career-skill-path — this endpoint owns progress
    and bank readiness only.
    """
    admin = get_supabase_admin()

    # Skills with a servable bank: count active questions per (skill, level).
    # Walked page by page: one read stops at 1,000 rows, and the bank passed that.
    bank_rows = [
        row for row in fetch_all_rows(
            admin,
            table="skill_questions",
            columns=(
                "id, skill_id, skill_key, level, status, retired_at, verified_at, "
                "question_text, options, correct_index, explanation"
            ),
            query_builder=lambda query: query.eq("status", "active"),
        )
        if skill_drill.is_servable(row)
    ]
    # skill_id -> { level -> count }, plus skill_key memo
    bank: dict[int, dict[int, int]] = {}
    keys: dict[int, str] = {}
    for r in bank_rows:
        sid = int(r["skill_id"])
        lvl = int(r["level"])
        bank.setdefault(sid, {})[lvl] = bank.get(sid, {}).get(lvl, 0) + 1
        keys.setdefault(sid, r.get("skill_key") or "")

    if not bank:
        return []

    skill_ids = list(bank.keys())

    # Display names from the taxonomy.
    name_rows = (
        admin.table("skills").select(SKILL_DISPLAY_COLUMNS).in_("id", skill_ids).execute()
    ).data or []
    levelled_rows = [row for row in name_rows if _is_levelled_skill(row)]
    levelled_ids = {int(row["id"]) for row in levelled_rows}
    bank = {skill_id: levels for skill_id, levels in bank.items() if skill_id in levelled_ids}
    if not bank:
        return []
    skill_ids = list(bank.keys())
    names = {
        int(r["id"]): (r.get("display_name") or r.get("taxonomy_key") or "")
        for r in levelled_rows
    }

    # Per-user assessed + legacy levels.
    assessed_rows = (
        admin.table("skill_assessed_level")
        .select("skill_id, assessed_level")
        .eq("user_id", user_id)
        .in_("skill_id", skill_ids)
        .execute()
    ).data or []
    assessed = {int(r["skill_id"]): int(r["assessed_level"] or 0) for r in assessed_rows}

    legacy_rows = (
        admin.table("user_skills")
        .select("skill_id, matched_level")
        .eq("user_id", user_id)
        .in_("skill_id", skill_ids)
        .execute()
    ).data or []
    on_cv_ids = {int(r["skill_id"]) for r in legacy_rows}

    out: list[dict] = []
    for sid in skill_ids:
        levels_with_bank = [lvl for lvl, n in bank[sid].items() if n >= UPSKILLING_SET_SIZE]
        max_bank_level = max(levels_with_bank, default=0)
        a_lvl = assessed.get(sid, 0)
        cleared = min(a_lvl, 5)
        out.append(
            {
                "skill_id": sid,
                "skill_key": keys.get(sid, ""),
                "display_name": names.get(sid, keys.get(sid, "")),
                "cleared_level": cleared,
                "next_level": min(cleared + 1, 5),
                "assessed_level": a_lvl,
                "on_cv": sid in on_cv_ids,
                "demand": "none",
                "job_count": 0,
                "max_bank_level": max_bank_level,
                "locked": max_bank_level == 0,
            }
        )
    out.sort(key=lambda s: (s["cleared_level"], -s["max_bank_level"]))
    return out


# ── Serve a set (no answer key) ──────────────────────────────────────────────


def start_set(
    user_id: str,
    skill_id: int | None,
    level: int,
    *,
    taxonomy_key: str | None = None,
    job_id: str | None = None,
) -> dict:
    """Serve one level's set. The skill is named by id or by taxonomy key.

    A Preparation room's level rows know a skill by its key (the ladder's
    job_skills read never selected an id), so a set from step 2 starts by key in
    the same one read. `job_id` is the room the set was started from, stored on
    the attempt so practice in a room can be counted (ARCHITECTURE_ONE_PREP P2).

    A level with fewer than ten questions starts being written by this press
    (`skill_drill`) and answers `{"building": True}`; nothing is recorded until
    there is a set to sit.
    """
    admin = get_supabase_admin()

    skill_query = admin.table("skills").select(SKILL_DISPLAY_COLUMNS)
    skill_query = (
        skill_query.eq("id", skill_id) if skill_id is not None
        else skill_query.eq("taxonomy_key", taxonomy_key or "")
    )
    skill_result = skill_query.maybe_single().execute()
    if not skill_result or not skill_result.data or not _is_levelled_skill(skill_result.data):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="There is no five-level drill for this skill.",
        )
    skill_id = int(skill_result.data["id"])

    pool = skill_drill.questions(admin, skill_id, level)
    if len(pool) < UPSKILLING_SET_SIZE:
        if skill_drill.request(user_id, skill_result.data, level) == "capped":
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="That's all the new drills for today. This one can be made tomorrow.",
            )
        return {"building": True, "skill_id": skill_id, "level": level}

    drawn = random.sample(pool, UPSKILLING_SET_SIZE)
    question_ids = [int(q["id"]) for q in drawn]
    skill_key = drawn[0].get("skill_key") or ""

    attempt = (
        admin.table("quiz_attempts")
        .insert(
            {
                "user_id": user_id,
                "skill_id": skill_id,
                "level": level,
                "mode": "upskilling",
                "question_ids": question_ids,
                "max_score": UPSKILLING_SET_SIZE,
                **({"job_id": job_id} if job_id else {}),
            }
        )
        .execute()
    ).data[0]
    _snapshot_attempt_questions(admin, str(attempt["id"]), drawn)

    return {
        "set_id": str(attempt["id"]),
        "skill_id": skill_id,
        "skill_key": skill_key,
        "level": level,
        "questions": [
            {
                "id": int(q["id"]),
                "question_text": q["question_text"],
                "options": list(q["options"]),
            }
            for q in drawn
        ],
    }


# ── Grade + award ────────────────────────────────────────────────────────────


async def submit_set(
    user_id: str,
    set_id: str,
    answers: list[dict],
    idempotency_key: str,
) -> dict:
    admin = get_supabase_admin()

    attempt_res = (
        admin.table("quiz_attempts").select("*").eq("id", set_id).maybe_single().execute()
    )
    attempt = attempt_res.data if attempt_res else None
    if not attempt or str(attempt["user_id"]) != str(user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Set not found.")
    if attempt.get("mode") != "upskilling":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Not an upskilling set."
        )

    skill_id = int(attempt["skill_id"])
    level = int(attempt["level"])
    question_ids = [int(x) for x in (attempt.get("question_ids") or [])]

    # Idempotent replay: an already-graded attempt returns its prior verdict.
    if attempt.get("submitted_at"):
        return await _replay_result(admin, attempt, question_ids)

    # Load the served questions WITH keys (server-side only). New attempts use
    # immutable snapshots; legacy attempts fall back to the original bank rows.
    q_rows = _answer_key_rows(admin, str(attempt["id"]), question_ids)
    keyed = {int(r.get("id") or r["question_id"]): r for r in q_rows}
    selected = {int(a["question_id"]): int(a["selected_index"]) for a in answers}

    results = []
    score = 0
    for qid in question_ids:
        kq = keyed.get(qid)
        if not kq:
            continue
        correct_index = int(kq["correct_index"])
        sel = selected.get(qid, -1)
        is_correct = sel == correct_index
        if is_correct:
            score += 1
        results.append(
            {
                "question_id": qid,
                "correct_index": correct_index,
                "is_correct": is_correct,
                "explanation": kq["explanation"],
                "rationales": kq.get("rationales") or {},
            }
        )

    max_score = len(question_ids)
    passed = score >= UPSKILLING_PASS_BAR

    # First-clear detection BEFORE awarding (the reward RPC is the safety net).
    earned_if_first = upskilling_award_for(score)
    first_clear = passed and not _level_already_paid(admin, user_id, skill_id, level)
    tokens_awarded = earned_if_first if first_clear else 0

    # Persist the graded attempt + append answers.
    admin.table("quiz_attempts").update(
        {
            "score": score,
            "max_score": max_score,
            "passed": passed,
            "tokens_awarded": tokens_awarded,
            "idempotency_key": idempotency_key,
            "submitted_at": "now()",
        }
    ).eq("id", set_id).execute()

    admin.table("quiz_answers").upsert(
        [
            {
                "attempt_id": set_id,
                "question_id": r["question_id"],
                "selected_index": selected.get(r["question_id"], -1),
                "is_correct": r["is_correct"],
            }
            for r in results
        ],
        on_conflict="attempt_id,question_id",
    ).execute()

    prior_assessed = 0
    if passed:
        prior_assessed = _bump_assessed_level(admin, user_id, skill_id, level)

    certificate = None
    if passed:
        from app.repositories.skill_certificates import SkillCertificates
        certificate = SkillCertificates(admin).issue_for_pass(
            user_id=user_id, skill_id=skill_id, level=level, attempt_id=set_id
        )
        # A certificate IS CV evidence (learning grill decision 8), so it lands
        # on the Main CV without a claim step. Off this request: the user is
        # looking at their score, not waiting on a baseline write.
        verification_id = str(certificate.get("verification_id") or "")
        if verification_id:
            background.enqueue(
                background.LANE_BULK,
                "certificate_to_cv",
                payload={"user_id": user_id, "verification_id": verification_id},
                correlation_id=verification_id,
            )

    # Award only the first clear of this (skill, level).
    if first_clear and tokens_awarded > 0:
        await xp_service.reward(
            user_id=user_id,
            amount=tokens_awarded,
            action=CLEAR_ACTION,
            reason=f"Upskilling clear · skill {skill_id} · L{level} · {score}/{max_score}",
            ref_table=CLEAR_REF_TABLE,
            ref_id=_clear_ref_id(skill_id, level),
        )

    next_level_unlocked = level + 1 if passed and level < 5 else None

    # What the clear bought, in jobs. The loop used to end in a score and a coin
    # total and say nothing about the market — the one thing the user practised
    # for. None when no live role asks for this skill: silence, never a "0".
    payoff = None
    if passed:
        payoff = practice_payoff.roles_cleared(
            admin, user_id, skill_id, from_level=prior_assessed, to_level=level,
        )

    return {
        "score": score,
        "max": max_score,
        "passed": passed,
        "first_clear": first_clear,
        "tokens_awarded": tokens_awarded,
        "next_level_unlocked": next_level_unlocked,
        "results": results,
        "certificate": certificate,
        "payoff": payoff.as_dict() if payoff else None,
    }


# ── helpers ──────────────────────────────────────────────────────────────────


def _level_already_paid(admin, user_id: str, skill_id: int, level: int) -> bool:
    """True if this user already banked the first-clear reward for the level.

    Mirrors the reward_xp idempotency check, so we report tokens honestly even
    before the RPC short-circuits."""
    prior = (
        admin.table("coin_ledger")
        .select("id")
        .eq("user_id", user_id)
        .eq("action", CLEAR_ACTION)
        .eq("ref_table", CLEAR_REF_TABLE)
        .eq("ref_id", _clear_ref_id(skill_id, level))
        .gt("delta", 0)
        .limit(1)
        .execute()
    ).data or []
    return len(prior) > 0


def _bump_assessed_level(admin, user_id: str, skill_id: int, level: int) -> int:
    """Raise the proven level, and return what it was BEFORE.

    The caller needs the prior level to say what this clear actually bought —
    "three more roles", not a running total the user cannot attribute — and it is
    already read here, so returning it saves a second round trip on a path the
    user is watching."""
    existing = (
        admin.table("skill_assessed_level")
        .select("assessed_level")
        .eq("user_id", user_id)
        .eq("skill_id", skill_id)
        .maybe_single()
        .execute()
    )
    prev = int((existing.data or {}).get("assessed_level") or 0) if existing else 0
    new_level = max(prev, level)
    admin.table("skill_assessed_level").upsert(
        {
            "user_id": user_id,
            "skill_id": skill_id,
            "assessed_level": new_level,
            "last_assessed_at": "now()",
        },
        on_conflict="user_id,skill_id",
    ).execute()
    return prev


def _snapshot_attempt_questions(admin, attempt_id: str, questions: list[dict]) -> None:
    if not questions:
        return
    admin.table(SNAPSHOT_TABLE).insert(
        [
            {
                "attempt_id": attempt_id,
                "question_id": int(q["id"]),
                "position": idx,
                "skill_id": int(q["skill_id"]),
                "skill_key": q.get("skill_key") or "",
                "level": int(q.get("level") or 0),
                "question_text": q["question_text"],
                "options": list(q["options"]),
                "correct_index": int(q["correct_index"]),
                "explanation": q["explanation"],
                "rationales": q.get("rationales") or {},
                "source_url": q.get("source_url"),
                "source_provenance": q.get("source_provenance"),
                "license_posture": q.get("license_posture"),
                "reviewer": q.get("reviewer"),
                "verified_at": q.get("verified_at"),
                "content_edition_id": q.get("content_edition_id"),
            }
            for idx, q in enumerate(questions)
        ]
    ).execute()


def _answer_key_rows(admin, attempt_id: str, question_ids: list[int]) -> list[dict]:
    snapshots = (
        admin.table(SNAPSHOT_TABLE)
        .select("*")
        .eq("attempt_id", attempt_id)
        .execute()
    ).data or []
    if snapshots:
        order = {qid: idx for idx, qid in enumerate(question_ids)}
        return sorted(
            snapshots,
            key=lambda row: (
                int(row.get("position") or order.get(int(row["question_id"]), 0)),
                order.get(int(row["question_id"]), 0),
            ),
        )

    return (
        admin.table("skill_questions")
        .select("*")
        .in_("id", question_ids)
        .execute()
    ).data or []


async def _replay_result(admin, attempt: dict, question_ids: list[int]) -> dict:
    """Reconstruct a graded set's response without re-awarding (idempotent)."""
    q_rows = _answer_key_rows(admin, str(attempt["id"]), question_ids)
    keyed = {int(r.get("id") or r["question_id"]): r for r in q_rows}
    ans_rows = (
        admin.table("quiz_answers")
        .select("question_id, is_correct")
        .eq("attempt_id", attempt["id"])
        .execute()
    ).data or []
    correctness = {int(r["question_id"]): bool(r["is_correct"]) for r in ans_rows}

    results = [
        {
            "question_id": qid,
            "correct_index": int(keyed[qid]["correct_index"]),
            "is_correct": correctness.get(qid, False),
            "explanation": keyed[qid]["explanation"],
            "rationales": keyed[qid].get("rationales") or {},
        }
        for qid in question_ids
        if qid in keyed
    ]
    score = int(attempt.get("score") or 0)
    level = int(attempt["level"])
    passed = bool(attempt.get("passed"))
    tokens = int(attempt.get("tokens_awarded") or 0)
    certificate = None
    if passed:
        from app.repositories.skill_certificates import SkillCertificates
        certificate = SkillCertificates(admin).for_attempt(str(attempt["id"]))
        if certificate:
            from app.repositories.skill_certificates import cv_line, verify_path
            certificate = {
                **certificate,
                "verify_path": verify_path(str(certificate.get("verification_id") or "")),
                "cv_line": cv_line(certificate),
                "certificate_status": "on_cv" if certificate.get("cv_promoted_at") else "issued",
            }
    return {
        "score": score,
        "max": int(attempt.get("max_score") or len(question_ids)),
        "passed": passed,
        "first_clear": tokens > 0,
        "tokens_awarded": tokens,
        "next_level_unlocked": level + 1 if passed and level < 5 else None,
        "results": results,
        "certificate": certificate,
    }
