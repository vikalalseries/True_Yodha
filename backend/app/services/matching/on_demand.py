"""
services/matching/on_demand.py — brain-on-open (Consolidation D).

When a user opens (or saves) a job ANYWHERE, we want the Matching Brain's verdict
on it — but never a per-request bulk LLM call. This runs the brain for ONE job,
exactly once, and caches the result into `user_job_matches` so every later read
(the feed JOIN, the drawer, the dashboard) is free.

Reuses the JobRanking facade (`ranking.rank_one`) for the eval and the same
credibility gate + row shape as the batch persister — the only difference is the
row is written with `is_recommended=False` (opening a job must not promote it into
the user's top-3 recommended set).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.services.job_projection import last_monday
from app.services import background, job_matcher, llm_ranker, onboarding_service
from app.services.llm_provider import LLMProvider, get_judgment_provider
from app.services.match_credibility import evaluate_credibility
from app.services.matching import judgment_meter, ranking, targeting
from app.services.model_outcome import (
    ModelOutcome,
    is_settled_permanent,
    retry_transient,
)

logger = logging.getLogger(__name__)

# Display subset the frontend patches onto its local job object.
_BRAIN_FIELDS = (
    "overall_score", "grade", "recommendation", "summary", "pick_reason", "application_angle",
    "role_fit", "comp_fit", "growth_fit", "culture_fit", "risk_score",
    "strengths", "concerns", "archetype", "legitimacy_tier", "legitimacy_reason",
)


def _brain_result(src: dict[str, Any], *, cached: bool) -> dict[str, Any]:
    """The display subset, with strengths/concerns coerced to lists (a cached DB
    row may store them NULL) and reader narrative gated through MatchEval so no
    3rd-person evaluator summary leaks onto any surface (ADR-0024)."""
    from app.schemas.jobs import MatchEval

    out = {k: src.get(k) for k in _BRAIN_FIELDS}
    out["strengths"] = list(out.get("strengths") or [])
    out["concerns"] = list(out.get("concerns") or [])
    narrative = MatchEval.model_validate(out).reader_narrative
    out["summary"] = narrative
    out["pick_reason"] = narrative
    out["cached"] = cached
    return out


def _shape_single_job(
    meta: dict[str, Any], job_skill_rows: list[dict[str, Any]], user_skill_map: dict[str, int]
) -> dict[str, Any]:
    """Build the get_top_matches-shaped dict for ONE job, bypassing the overlap
    floor (a user may open a job that shares zero CV skills — still brain it).

    Calls job_matcher's scoring rather than reimplementing it. This used to
    mirror the weight constants with a comment hoping the number would not
    drift from the batch path; a shared function is what makes that true.
    """
    user_lower = {k.lower(): v for k, v in user_skill_map.items()}
    overlap, matched, missing = job_matcher.overlap(job_skill_rows, user_lower)
    missing = missing[: job_matcher.MAX_MISSING_SKILLS]
    return {
        "job_id": str(meta["job_id"]),
        "title": meta.get("job_title") or "",
        "company": meta.get("company_name"),
        "industry": meta.get("industry"),
        "location": meta.get("location"),
        "description": (meta.get("job_description") or "")[:800],
        **job_matcher.listing_fields(meta),
        "matched_skills": list(dict.fromkeys(matched)),
        "missing_skills": missing,
        "overlap_score": overlap,
    }


def _ranking_profile(repo: Any, user_id: str) -> dict[str, Any]:
    profile = targeting.for_ranking(repo, user_id).ranking_profile()
    if hasattr(repo, "get_latest_baseline_id"):
        profile["baseline_version_id"] = repo.get_latest_baseline_id(user_id)
    return profile


def _stored_job_eval(
    repo: Any, user_id: str, job_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any], bool]:
    jid = str(job_id)
    cached = repo.get_cached_match_evals(user_id, [jid], full=True).get(jid)

    # The Targeting Brief, not the raw profile columns: a verdict computed here is
    # cached permanently per (user, job), so reading only `user_profiles` would make
    # every fact the user has told Myro invisible to it forever. Read BEFORE the
    # cache decision because the decision needs the key — one small indexed
    # user_memory read per open, against an LLM call when it misses.
    profile = _ranking_profile(repo, user_id)
    eval_ctx = onboarding_service.eval_context_key(profile)

    # A cached verdict counts only if it carries a real score AND was reasoned from
    # what we believe NOW. "Rated once, ever" was the rule; it meant a verdict
    # computed before the user told Myro anything could never be revisited. Same
    # key, still free; different key, re-rate — the cost lands only where the
    # inputs actually moved. A score-less row is a Provisional Match, not a
    # verdict, and always computes — unless a Model Outcome already settled
    # permanently for this context (malformed / invalid_input).
    if cached and onboarding_service.eval_matches_context(cached, eval_ctx):
        if cached.get("overall_score") is not None:
            return _brain_result(cached, cached=True), profile, False
        if is_settled_permanent(cached):
            return None, profile, True
    return None, profile, False


def enqueue_job_eval(user_id: str, job_id: str) -> None:
    if not background.claim(f"brain:{user_id}:{job_id}", 120):
        return
    background.enqueue(
        background.LANE_FAST,
        "job_brain_eval",
        payload={"user_id": user_id, "job_id": str(job_id)},
        correlation_id=f"brain:{user_id}:{job_id}",
    )


def open_job_eval(
    repo: Any, user_id: str, job_id: str, *, require_coins: bool = False
) -> dict[str, Any] | None:
    """Return the stored verdict, or enqueue the write and return None.

    Opening a job may start a named write. It must not wait on a model.
    A permanent Model Outcome is not a verdict and does not enqueue again.
    When `require_coins` is True (a user-started POST /jobs/{id}/brain), a 0
    balance refuses before enqueuing so the ₹199 door opens (#68 P4).
    """
    stored, _profile, settled = _stored_job_eval(repo, user_id, job_id)
    if stored is not None:
        return stored
    if not settled:
        if require_coins:
            judgment_meter.assert_can_judge(user_id)
        elif not judgment_meter.can_judge(user_id):
            logger.info("metric on_demand.paused_out_of_coins user=%s job=%s", user_id, job_id)
            return None
        enqueue_job_eval(user_id, job_id)
    return None


async def ensure_job_eval(
    repo: Any,
    provider: LLMProvider,
    user_id: str,
    job_id: str,
    *,
    allow_retry: bool = False,
) -> dict[str, Any] | None:
    """Compute + cache the brain eval for one job if it is not already stored.

    The HTTP open path uses ``open_job_eval``. This is the named write the
    worker runs. Returns ``None`` if the job doesn't exist, the Model Outcome
    is not ``ok``, or a permanent outcome already settled for this context.
    """
    stored, profile, settled = _stored_job_eval(repo, user_id, job_id)
    if stored is not None or settled:
        return stored
    if not judgment_meter.can_judge(user_id):
        logger.info("metric on_demand.paused_out_of_coins user=%s job=%s", user_id, job_id)
        return None

    jid = str(job_id)
    meta_rows = repo.get_jobs_by_ids([jid])
    if not meta_rows:
        return None

    skill_rows = repo.get_user_skill_rows(user_id)
    user_skill_map: dict[str, int] = {
        row["skills"]["taxonomy_key"]: row["matched_level"]
        for row in skill_rows
        if row.get("skills")
    }
    job_skill_rows = repo.get_all_job_skill_rows(job_ids=[jid])
    shaped = _shape_single_job(meta_rows[0], job_skill_rows, user_skill_map)
    from app.services.matching.paper_facts import stamp_shortlist
    stamp_shortlist(repo, user_id, [shaped], job_skill_rows, user_skill_map)

    outcome = await ranking.rank_one(
        profile, profile.get("cv_markdown") or "", shaped, provider
    )
    retry_transient(outcome, allow_retry=allow_retry)
    if outcome.kind == "ok" and isinstance(outcome.value, dict):
        _persist(repo, user_id, shaped, profile, outcome.value)
        return _brain_result(outcome.value, cached=False)
    if not outcome.retryable:
        _persist_refusal(repo, user_id, shaped, profile, outcome)
        logger.info(
            "on_demand brain: settled kind=%s job=%s detail=%s",
            outcome.kind, jid, outcome.detail,
        )
        return None
    logger.info("on_demand brain: eval unavailable for job=%s", jid)
    return None


@background.handler("job_brain_eval")
async def _job_brain_eval_handler(payload: dict[str, Any], allow_retry: bool) -> None:
    from app.database import get_supabase_admin
    from app.repositories.jobs import JobsRepository

    user_id = payload["user_id"]
    job_id = str(payload["job_id"])
    db = get_supabase_admin()
    repo = JobsRepository(db, db)
    await ensure_job_eval(
        repo, get_judgment_provider(), user_id, job_id, allow_retry=allow_retry
    )


def _persist(
    repo: Any, user_id: str, shaped: dict[str, Any], profile: dict[str, Any], ev: dict[str, Any]
) -> None:
    """Write ONE user_job_matches row, is_recommended=False. The verdict columns
    come from `llm_ranker.verdict_columns`, the batch persister's own, so the two
    rows cannot drift; the only divergence is no top-3 promotion (opening a job
    must not recommend it)."""

    credibility = evaluate_credibility(profile, shaped, ev.get("overall_score"), ev.get("recommendation"))
    row = {
        "user_id": user_id,
        "job_id": shaped["job_id"],
        "batch_week": str(last_monday()),
        "overlap_score": shaped["overlap_score"],
        "matched_skills": shaped.get("matched_skills") or [],
        "missing_skills": shaped.get("missing_skills") or [],
        "llm_rank": None,
        **llm_ranker.verdict_columns(ev),
        "recommendation": credibility.recommendation,
        "is_recommended": False,
        "baseline_version_id": profile.get("baseline_version_id"),
        "target_context_hash": credibility.context_hash,
        "eval_context_hash": onboarding_service.eval_context_key(profile),
        "eval_outcome": "ok",
        "seniority_compatibility": credibility.seniority_compatibility,
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }
    repo.upsert_single_match_eval(user_id, row)
    if row.get("overall_score") is not None:
        judgment_meter.record(user_id, [shaped["job_id"]], row["eval_context_hash"])


def _persist_refusal(
    repo: Any,
    user_id: str,
    shaped: dict[str, Any],
    profile: dict[str, Any],
    outcome: ModelOutcome,
) -> None:
    """Record a permanent Model Outcome so the next open does not re-enqueue."""
    credibility = evaluate_credibility(profile, shaped, None, None)
    repo.upsert_single_match_eval(user_id, {
        "user_id": user_id,
        "job_id": shaped["job_id"],
        "batch_week": str(last_monday()),
        "overlap_score": shaped["overlap_score"],
        "matched_skills": shaped.get("matched_skills") or [],
        "missing_skills": shaped.get("missing_skills") or [],
        "overall_score": None,
        "grade": None,
        "recommendation": None,
        "is_recommended": False,
        "baseline_version_id": profile.get("baseline_version_id"),
        "target_context_hash": credibility.context_hash,
        "eval_context_hash": onboarding_service.eval_context_key(profile),
        "eval_outcome": outcome.kind,
        "seniority_compatibility": credibility.seniority_compatibility,
        "computed_at": datetime.now(timezone.utc).isoformat(),
    })
