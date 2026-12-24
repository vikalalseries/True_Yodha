"""Row → schema projections for jobs: the match card, the application row, the
CV badge, and the batch-week helpers they share.

These are pure projections over repository rows. They lived in
`app/routers/jobs/_shared.py`, which put them inside the router package — so any
service that needed one imported `app.routers`, and three call sites
(`cv_workflow`, `matching/on_demand`, `matching/scrape_sweep`) carried a local
import with a comment naming the load cycle they were dodging. A projection is
not a router concern; it lives here, and services import it directly.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.services.internships import hosted_fields
from app.services.listing_description import has_description
from app.services.listing_time import verdict as listing_time
from app.schemas import ApplicationResponse, CVBadge, JobMatchResponse, MatchEval


# How much job_description a LIST payload carries. Every consumer but desktop's
# JdPanel truncates it further anyway (card snippet 200 chars, mobile 260), so
# this is generous headroom for all of them while cutting what was 59.8% of the
# /jobs/matches payload. JdPanel fetches the rest from
# GET /jobs/{job_id}/description when `job_description_truncated` is set.
MATCH_JD_SNIPPET_CHARS = 600


def _jd_snippet(text: str | None) -> tuple[str | None, bool]:
    """(bounded_text, was_truncated). Bounds on characters, not words — the
    callers that re-truncate do so on characters too, so a word-boundary trim
    here would just be a second, differently-wrong cut."""
    if not text:
        return text, False
    if len(text) <= MATCH_JD_SNIPPET_CHARS:
        return text, False
    return text[:MATCH_JD_SNIPPET_CHARS], True


def last_monday() -> date:
    today = date.today()
    return today - timedelta(days=today.weekday())


def _row_batch_week(row: dict, fallback: date) -> date:
    value = row.get("batch_week")
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return fallback


def to_job_match(row: dict, batch_week: date) -> JobMatchResponse:
    job = row.get("jobs") or {}
    # Parse the user_job_matches eval columns through the typed read model: the
    # matcher's output (overlap + credibility + LLM 5-axis) is validated here, at
    # the single read seam, instead of each field being re-guessed via .get().
    # MatchEval is tolerant (extra ignored), so it never narrows the read.
    ev = MatchEval.model_validate(row)
    narrative = ev.reader_narrative
    jd_snippet, jd_truncated = _jd_snippet(job.get("job_description"))
    when = listing_time(job, now=datetime.now(timezone.utc))
    return JobMatchResponse(
        id=row["id"],
        job_id=row["job_id"],
        track_id=ev.track_id,
        title=job.get("job_title") or "",
        company=job.get("company_name"),
        location=job.get("location"),
        location_city=job.get("location_city"),
        location_country=job.get("location_country"),
        location_mode=job.get("location_mode"),
        location_quality=job.get("location_quality"),
        locations=[c for c in (job.get("locations") or []) if c and c.strip()],
        industry=job.get("industry"),
        remote=False,
        overlap_score=ev.overlap_score,
        match_score=ev.match_score,
        verdict=ev.verdict,
        is_strong=ev.is_strong,
        llm_rank=ev.llm_rank,
        llm_explanation=narrative,
        batch_week=_row_batch_week(row, batch_week),
        source_url=job.get("apply_url"),
        matched_skills=ev.matched_skills,
        missing_skills=ev.missing_skills,
        job_summary=job.get("job_summary"),
        job_description=jd_snippet,
        job_description_truncated=jd_truncated,
        title_only=not has_description(job.get("job_description")),
        date_posted=job.get("date_posted"),
        seniority_level=job.get("seniority_level"),
        work_mode=job.get("work_mode"),
        min_years_experience=job.get("min_years_experience"),
        max_years_experience=job.get("max_years_experience"),
        **when.card(),
        is_active=bool(job.get("is_active", True)),
        overall_score=ev.overall_score,
        fit_score=ev.fit_score,
        grade=ev.grade,
        recommendation=ev.recommendation,
        application_angle=ev.application_angle,
        summary=narrative,
        pick_reason=narrative,
        role_fit=ev.role_fit,
        comp_fit=ev.comp_fit,
        growth_fit=ev.growth_fit,
        culture_fit=ev.culture_fit,
        risk_score=ev.risk_score,
        strengths=ev.strengths,
        concerns=ev.concerns,
        archetype=ev.archetype,
        legitimacy_tier=ev.legitimacy_tier,
        legitimacy_reason=ev.legitimacy_reason,
        level_strategy=ev.level_strategy,
        personalization=ev.personalization,
        star_pointers=ev.star_pointers,
        ctc_low_lpa=ev.ctc_low_lpa,
        ctc_high_lpa=ev.ctc_high_lpa,
        ctc_basis=ev.ctc_basis,
        is_recommended=ev.is_recommended,
        baseline_version_id=ev.baseline_version_id,
        target_context_hash=ev.target_context_hash,
        seniority_compatibility=ev.seniority_compatibility,
        **hosted_fields(job),
    )


def to_application(
    row: dict,
    cv_badge: CVBadge | None = None,
    user_skill_keys: set[str] | None = None,
    match_score: int | None = None,
    pending_apply: bool = False,
    tailored_version: int | None = None,
) -> ApplicationResponse:
    job = row.get("jobs") or {}
    # First-class card data. `skills` = the job's skills; `matched`/`missing` split
    # them against the user's CV (lower-cased display-name keys) so the dashboard
    # renders ✓/✗ chips. Without keys (import/status responses) the split is empty
    # but `skills` still flows — the list refetch is what paints the card.
    skills = [s.strip() for s in (job.get("main_skills") or []) if s and s.strip()]
    matched: list[str] = []
    missing: list[str] = []
    if user_skill_keys is not None:
        for s in skills:
            (matched if s.lower() in user_skill_keys else missing).append(s)
    return ApplicationResponse(
        id=row["id"],
        job_id=row["job_id"],
        title=job.get("job_title") or "",
        company=job.get("company_name"),
        job_description=job.get("job_description"),
        status=row["status"],
        source=row.get("source") or "system_match",
        applied_at=row.get("applied_at"),
        response_at=row.get("response_at"),
        checkin_sent_at=row.get("checkin_sent_at"),
        followed_up_at=row.get("followed_up_at"),
        closed_at=row.get("closed_at"),
        offer_received_at=row.get("offer_received_at"),
        notes=row.get("notes"),
        employer_status=row.get("employer_status"),
        created_at=row["created_at"],
        last_stage_changed_at=row.get("last_stage_changed_at"),
        match_score=match_score,
        pending_apply=pending_apply,
        interview_on=row.get("interview_on"),
        cv_badge=cv_badge,
        tailored_version=tailored_version,
        skills=skills,
        matched_skills=matched,
        missing_skills=missing,
        location=job.get("location"),
        location_city=job.get("location_city"),
        location_country=job.get("location_country"),
        location_mode=job.get("location_mode"),
        locations=[c for c in (job.get("locations") or []) if c and c.strip()],
        job_summary=job.get("job_summary"),
        source_url=job.get("apply_url"),
        date_posted=job.get("date_posted"),
        seniority_level=job.get("seniority_level"),
        work_mode=job.get("work_mode"),
        role_domain=job.get("role_domain"),
        min_years_experience=job.get("min_years_experience"),
        max_years_experience=job.get("max_years_experience"),
        **hosted_fields(job),
    )


def to_feed_card(
    row: dict[str, Any],
    floor: float | None = None,
    *,
    rereading: bool = False,
    followed: frozenset[str] = frozenset(),
    on_direction: bool = False,
) -> dict[str, Any]:
    """Single card projection for a `user_job_matches` (+ embedded `jobs`) row.

    Shared by `/jobs/feed` (`published_list.assemble`) and `/jobs/agent-picks`
    (`recommendations.live_agent_picks`) so both surfaces read the exact same
    Match Verdict, reader-voice narrative, pay band, title-only flag, and
    listing-time fields — never a second dict-stitcher in a router.
    """
    from app.services.deal_breakers import below_floor

    job = row.get("jobs") or {}
    me = MatchEval.model_validate(row)
    raw_skills = job.get("main_skills") or []
    skills = [str(s) for s in raw_skills if isinstance(s, str) and s.strip()]
    matched = [str(s) for s in (row.get("matched_skills") or []) if s]
    return {
        "job_id": str(row.get("job_id") or ""),
        "job_title": job.get("job_title") or "Untitled role",
        "company_name": job.get("company_name"),
        "job_description": None,
        "location": job.get("location"),
        "location_city": job.get("location_city"),
        "location_country": job.get("location_country"),
        "location_mode": job.get("location_mode"),
        "location_quality": job.get("location_quality"),
        "locations": list(job.get("locations") or []),
        "role_family": job.get("role_family"),
        "seniority_level": job.get("seniority_level"),
        "min_years_experience": job.get("min_years_experience"),
        "max_years_experience": job.get("max_years_experience"),
        "industry": job.get("industry"),
        "source_url": job.get("apply_url"),
        **listing_time(job, now=datetime.now(timezone.utc)).card(),
        "is_active": bool(job.get("is_active", True)),
        "openings": job.get("openings"),
        "skills": skills[:8],
        "matched_skills": matched,
        "matched_skill_count": len(matched),
        "overall_score": row.get("overall_score"),
        "grade": row.get("grade"),
        "recommendation": row.get("recommendation"),
        "legitimacy_tier": row.get("legitimacy_tier"),
        "legitimacy_reason": row.get("legitimacy_reason"),
        "archetype": row.get("archetype"),
        "pick_reason": me.reader_narrative,
        "match_score": me.match_score,
        "verdict": me.verdict,
        "is_strong": me.is_strong,
        "track_id": row.get("track_id"),
        "ctc_low_lpa": me.ctc_low_lpa,
        "ctc_high_lpa": me.ctc_high_lpa,
        "ctc_basis": me.ctc_basis,
        "pay_below_floor": below_floor(floor, me.ctc_high_lpa),
        "rereading": rereading,
        "on_direction": on_direction,
        # Deterministic feed rows omit `job_description` over the wire
        # (`_FEED_COLUMNS`) and mark `_description_omitted_on_feed` so we don't
        # mislabel them title-only.
        "title_only": (
            False
            if job.get("_description_omitted_on_feed")
            else not has_description(job.get("job_description"))
        ),
        "followed_company": (job.get("company_name") or "").strip() in followed,
        **hosted_fields(job),
    }


def to_agent_pick_card(
    row: dict[str, Any],
    *,
    rank: int,
    tier: str,
    direction: str,
    floor: float | None = None,
    rereading: bool = False,
    followed: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Project one selected pick row onto the `AgentPickItem` shape.

    `agent_comment` is intentionally blank: the card's single reader-facing
    story lives in `pick_reason` / `Why you fit`, never a second top essay.
    """
    card = to_feed_card(
        row,
        floor=floor,
        rereading=rereading,
        followed=followed,
        on_direction=(direction == "on_direction"),
    )
    card["agent_rank"] = rank
    card["agent_tier"] = tier
    card["agent_direction"] = direction
    card["agent_comment"] = ""
    return card


def cv_badge_from_row(row: dict[str, Any] | None) -> CVBadge | None:
    """Project a cv_versions row → CVBadge. Returns None when there's no thread head."""
    if not row:
        return None
    kind = row.get("kind") or "deterministic"
    return CVBadge(
        version_id=int(row["id"]),
        version_number=int(row.get("user_version_number") or 0),
        kind=kind,
        polished=kind in {"polished", "edited"},
    )
