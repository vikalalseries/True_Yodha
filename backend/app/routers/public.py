"""Public, no-auth platform stats — landing-page Engine counters.

GET /public/stats returns the live counts behind the landing page's
"Engine" section (design spec docs/DESIGN_landing_myro_engine.md §6).
Cached in-process for 1h — this endpoint must never add DB pressure
per pageview. The frontend floors the values for display ("4,300+")
so public numbers only ever grow.
"""

import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase_admin
from app.repositories.search_queries import SearchQueriesRepository
from app.repositories.job_provenance import read_provenance
from app.repositories.jobs import get_public_jobs_repository
from app.repositories.scores import ScoresRepository
from app.security import ServiceUnavailable, redact_sensitive_text, visitor_gate
from app.security.anon_rate_limit import enforce_anon_rate
from app.services import cv_parser, cv_restructure, cv_rewrite, job_query_parser, llm_spender
from app.services.cv_pdf_html import (
    CVPdfError,
    content_disposition as _content_disposition,
    render_html_to_pdf,
    sanitize_pdf_filename as _sanitize_pdf_filename,
)
from app.services.llm_provider import get_click_provider
from app.services.job_matcher import DEFAULT_REQUIRED_LEVEL, MAX_LEVEL, is_levelled_skill
from app.services.matching.filter_spec import FilterSpec
from app.services.matching.job_query import JobQuery
from app.services.scoring.formulas import build_skill_level_map
from app.services.scoring.orchestrator import project_score
from app.services import billing_catalogue, human_check, landing_reach, landing_roles, shared_cache

# Public pages are the front door: a visitor's AI is a person's AI, billed to
# OpenRouter like a user's (Shivam, 2026-11-25). See llm_spender.
router = APIRouter(
    prefix="/public", tags=["public"], dependencies=[Depends(llm_spender.bill_visitor)]
)

_log = logging.getLogger("app.public")

# Taxonomy leaf count matching frontend/public/data/skill_taxonomy.json (pinned
# by test_public_stats.py so backend /public/stats and /taxonomy never drift).
SKILLS_MAPPED = 35_108

# How many industry groups the public payload carries. The taxonomy is ~10
# canonical groups; the long tail is single-digit counts that read as noise.
INDUSTRY_GROUPS_SHOWN = 5

# Role domains are the clean, product-facing cut of the corpus ("Data &
# Analytics", "Sales & Marketing") — unlike `role_family_labels`, whose labels
# are skill-derived and read as raw ATS titles. A handful of rows carry junk
# domains with single-digit counts, so the payload takes the head and applies a
# floor rather than trusting the tail.
ROLE_DOMAINS_SHOWN = 8
_ROLE_DOMAIN_MIN_OPEN = 50

_CACHE_TTL_SECONDS = 3600
_CACHE_STALE_SECONDS = 1800  # serve stale up to 30min past TTL while one replica refreshes


def _count_seekers() -> int:
    # Myro's own accounts are not seekers. The flag lives on the row, so this
    # one asks the column directly rather than through
    # `test_accounts.excluded_user_ids` — the counters that cannot (they count
    # rows in OTHER tables by user_id) go through the module.
    result = (
        get_supabase_admin()
        .table("user_profiles")
        .select("id", count="exact")
        .eq("is_test_account", False)
        .limit(1)
        .execute()
    )
    return int(result.count or 0)


def _count_role_families() -> int:
    """Size of the verified role-family taxonomy (Tier-0 snapshot, `role_family_labels`).

    A head-only exact count — the row bodies are never read. Behind the same
    1h stats cache as everything else here, so this is one count per hour.
    """
    result = (
        get_supabase_admin()
        .table("role_family_labels")
        .select("family", count="exact")
        .limit(1)
        .execute()
    )
    return int(result.count or 0)


def _compile_public_stats() -> dict[str, Any]:
    # compile_market_analytics is snapshot-backed + in-process cached, so this
    # is cheap after the first call.
    analytics = get_public_jobs_repository().compile_market_analytics()
    provenance = read_provenance(get_supabase_admin())

    # Top industry groups by open count. `by_industry` is already sorted
    # descending and skips ungrouped rows, so this is a slice, not a re-sort.
    by_industry = analytics.get("by_industry") or []
    industry_groups = [
        {"name": str(name), "jobs": int(count)}
        for name, count in by_industry[:INDUSTRY_GROUPS_SHOWN]
    ]

    role_domains = [
        {"name": str(name), "jobs": int(count)}
        for name, count in (analytics.get("by_role") or [])
        if int(count) >= _ROLE_DOMAIN_MIN_OPEN
    ][:ROLE_DOMAINS_SHOWN]

    return {
        "jobs_tracked": int(analytics.get("total_jobs") or 0),
        "companies_monitored": int(analytics.get("total_companies") or 0),
        "skills_mapped": SKILLS_MAPPED,
        "seekers": _count_seekers(),
        # The shape of the index, not just its size — how the corpus divides
        # into normalised industry groups and verified role families. Myrology
        # reads these to state what a chart would be matched against.
        "industry_groups": industry_groups,
        "total_industries": int(analytics.get("total_industries") or 0),
        "role_families": _count_role_families(),
        "role_domains": role_domains,
        # Where the corpus came from, and how much of it we have personally
        # opened recently. Shares one read model with the authed rail card so
        # the public and signed-in answers can never drift.
        "provenance": provenance,
        # Baked in at compute time, not request time — this IS the freshness
        # stamp (ARCHITECTURE_READ_PATH.md S1/S3): it stays fixed across every
        # cache-served response until the next background refresh actually runs,
        # so it never claims freshness a stale-while-revalidate hit doesn't have.
        "as_of": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/stats")
def get_public_stats(response: Response) -> dict[str, Any]:
    # Browser + CDN can reuse for a minute; shared_cache already owns the heavy
    # build. Without this, every landing tab refetch hits the origin even when
    # the payload is identical for an hour.
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=3600"
    return shared_cache.get_or_compute(
        "public_stats",
        _compile_public_stats,
        ttl_seconds=_CACHE_TTL_SECONDS,
        stale_seconds=_CACHE_STALE_SECONDS,
    )



# ─── Landing role chips and search (spec #66 L1, L2b) ─────────────────────────
#
# The eight roles the landing offers as chips, with open jobs and the skills
# employers ask for, per experience band, and every other qualifying family by
# name and count for the hero's search. A slice of `market_analytics_snapshot`
# (Tier 0): the snapshot write builds it, so a visitor costs one cached read at
# most, and a searched family one more.


class LandingRoleSkill(BaseModel):
    skill: str
    share: float  # fraction of the slice's openings that ask for it


class LandingRoleBand(BaseModel):
    band: str  # intern | entry | mid | senior | lead | executive
    jobs: int
    companies: int
    thin: bool  # too few openings or employers to read a market from
    skills: list[LandingRoleSkill]


class LandingRoleCompany(BaseModel):
    name: str
    jobs: int


class LandingRole(BaseModel):
    family: str
    jobs: int
    companies: int
    top_companies: list[LandingRoleCompany]
    skills: list[LandingRoleSkill]
    bands: list[LandingRoleBand]


class LandingRoleName(BaseModel):
    family: str
    jobs: int


class LandingRolesResponse(BaseModel):
    roles: list[LandingRole]
    more: list[LandingRoleName] = []  # every other family, for the search


def _all_landing_roles() -> list[dict[str, Any]]:
    # A snapshot written before L1 has no key: an empty list, and the page hides
    # the chapters rather than showing a number it did not read. The dirty guard
    # rebuilds such a snapshot on its next run.
    return get_public_jobs_repository().compile_market_analytics().get("landing_roles") or []


def _compile_landing_roles_cached() -> dict[str, Any]:
    # Keyed by the compile's version: a deploy that changes the payload's shape
    # never serves the older shape from cache.
    return shared_cache.get_or_compute(
        f"public_landing_roles:v{landing_roles.LANDING_ROLES_VERSION}",
        lambda: landing_roles.offer(_all_landing_roles()),
        ttl_seconds=_CACHE_TTL_SECONDS,
        stale_seconds=_CACHE_STALE_SECONDS,
    )


def _landing_role(family: str) -> dict[str, Any] | None:
    """One family the landing offers, in full: a chip from the cached offer, a
    searched family from its own cache entry. A name the offer does not list
    reads nothing and caches nothing, so a crafted request cannot make the
    server read or store an arbitrary family."""
    offered = _compile_landing_roles_cached()
    chip = next((role for role in offered["roles"] if role.get("family") == family), None)
    if chip is not None:
        return chip
    if not any(item["family"] == family for item in offered["more"]):
        return None
    return shared_cache.get_or_compute(
        f"public_landing_role:v{landing_roles.LANDING_ROLES_VERSION}:{family}",
        lambda: next((role for role in _all_landing_roles() if role.get("family") == family), None),
        ttl_seconds=_CACHE_TTL_SECONDS,
        stale_seconds=_CACHE_STALE_SECONDS,
    )


@router.get("/landing-roles", response_model=LandingRolesResponse)
def get_landing_roles(response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=3600"
    return _compile_landing_roles_cached()


@router.get("/landing-role", response_model=LandingRole)
def get_landing_role(response: Response, family: str = Query(..., min_length=1, max_length=200)) -> dict[str, Any]:
    """A family found by the hero's search, with the chapters a chip carries.
    A query parameter, not a path: family names hold slashes ("UI/UX")."""
    role = _landing_role(family)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not offered")
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=3600"
    return role


# ─── The reviewer's open slots (spec #66 L5) ─────────────────────────────────
#
# The landing's reviewer chapter shows how many of the five Human Check slots
# are free, live. One indexed read of the open checks, shared by every visitor
# for a minute: the count moves only when someone buys or a check is delivered.
# A stale count is safe because the page never refuses a sale on it (ENG3: a
# check sells in every state, with its "ready by" shown before paying).

_SLOTS_TTL_SECONDS = 60


class HumanCheckSlots(BaseModel):
    capacity: int  # checks one reviewer holds open at once
    slots_open: int
    check_hours: int  # the promise: a check comes back within this
    ready_by: str  # when a check bought now comes back
    price_paise: int  # the Apply Pack, which carries one check


def _compile_human_check_slots() -> dict[str, Any]:
    slots = human_check.availability(human_check.SupabaseHumanCheckStore())
    return {
        "capacity": human_check.MAX_OPEN_CHECKS,
        "slots_open": slots.slots_open,
        "check_hours": human_check.CHECK_HOURS,
        "ready_by": slots.ready_by.isoformat(),
        "price_paise": billing_catalogue.by_alias("apply_pack").price_paise,
    }


@router.get("/human-check", response_model=HumanCheckSlots)
def get_human_check_slots(response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = f"public, max-age={_SLOTS_TTL_SECONDS}"
    return shared_cache.get_or_compute(
        "public_human_check_slots",
        _compile_human_check_slots,
        ttl_seconds=_SLOTS_TTL_SECONDS,
        stale_seconds=_SLOTS_TTL_SECONDS * 10,
    )


# ─── Public CV-score preview (no auth) ───────────────────────────────────────
#
# The pre-login "drop your CV, see your real Myro Score" demo. Runs the REAL
# scoring engine compute-only: parse → build_skill_level_map → project_score
# (no user, no persist — ScoresRepository over the admin client only touches
# global taxonomy reference data because include_market_signals=False). The
# CV bytes are read, parsed, and discarded in-request — nothing is stored
# (PV1). Everything actionable (jobs, practice, save, tailor, full skill list)
# stays gated behind signup; this endpoint returns the score + domain split
# only — the hook, not the product.

# The ceiling every upload door states ("up to 10 MB") and the authed path holds.
# It was 5MB here under a "same as authed" comment; phone photos made the drift bite.
_MAX_CV_BYTES = 10 * 1024 * 1024

# Soft per-IP sliding-window limit. In-process (per worker) — a soft cost guard,
# NOT the primary bot defence (that's Turnstile). Good enough at current scale;
# promote to a Redis window if multi-instance precision is ever needed.
#
# Per-action buckets keyed by (action, ip): scoring, AI bullet rewrite, and
# whole-CV restructure each have their own ceiling because they cost different
# amounts of LLM budget. Unlimited actions (page-fill, hide/show bullets) never
# touch the server, so there's nothing to cap there.

_TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


class AnonDomainScore(BaseModel):
    name: str
    score: int


class AnonContact(BaseModel):
    name: str = ""
    title: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin: str = ""


class AnonTarget(BaseModel):
    family: str
    band: str | None  # None: every level of the role
    jobs: int  # live listings at that level
    within_reach: int  # of those, naming 2+ skills this CV holds
    matched: list[str]  # the role's skills (as the landing showed them) this CV holds
    missing: list[str]  # the rest


class AnonScoreResponse(BaseModel):
    """Compute-only preview — the score + domain split the landing Readout
    renders, plus the parsed CV reformatted to the Myro standard so a
    logged-out user can see (but not download) their own CV the Myro way.
    Nothing is persisted (PV1); skill names, jobs, and download stay gated."""

    score: int
    verdict: str
    domains: list[AnonDomainScore]
    gaps: list[AnonDomainScore]       # weakest domains → "improve before applying"
    strengths: list[AnonDomainScore]  # strongest domains → "already strong"
    skills_detected: int
    # The CV reformatted to the Myro standard (PdfPage shape). None when the
    # provider returned skills but no structured payload (degraded but scorable).
    cv: dict[str, Any] | None = None
    contact: AnonContact | None = None
    # The role and level picked on the landing, read against this CV (spec #66
    # L7). None when no pick came with the upload, or it is not a landing role.
    target: AnonTarget | None = None


class PublicJobFitPreviewResponse(BaseModel):
    job_id: str
    title: str
    company: str | None
    fit_pct: float
    matched_count: int
    total_skills: int
    matched_skills: list[str]
    missing_skills: list[str]
    cv_preview: AnonScoreResponse


def _client_ip(request: Request) -> str:
    return visitor_gate.client_ip(request)




async def _verify_turnstile(token: str | None, ip: str) -> None:
    """Verify Turnstile or disable the protected feature in production."""
    if not settings.turnstile_enabled:
        return
    secret = settings.turnstile_secret
    if not secret:
        if settings.is_production:
            _log.error(
                "TURNSTILE_SECRET is missing; anonymous CV endpoints are disabled"
            )
            raise ServiceUnavailable("Verification is temporarily unavailable.")
        return
    if not token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification required.")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.post(
                _TURNSTILE_VERIFY_URL,
                data={"secret": secret, "response": token},
            )
        ok = bool(resp.json().get("success"))
    except Exception:
        _log.warning("Turnstile verify call failed; rejecting to stay fail-closed")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification failed.")
    if not ok:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification failed.")


def _verdict_for(score: int) -> str:
    if score >= 75:
        return "Strong profile — ready to apply to most matched roles."
    if score >= 55:
        return "Strong enough to apply, with a few high-value gaps still holding the profile back."
    if score >= 35:
        return "A solid base. Closing a few in-demand gaps will move this fast."
    return "Early-stage profile — the biggest gains are the gaps below."


async def _score_anon_cv(
    request: Request,
    file: UploadFile | None,
    cf_turnstile_token: str | None,
    text: str | None = None,
    response: Response | None = None,
) -> tuple[dict[str, Any], dict[str, int], AnonScoreResponse]:
    ip = _client_ip(request)
    visitor_gate.assert_free_try("score", request, ip)
    enforce_anon_rate("score", ip)
    await _verify_turnstile(cf_turnstile_token, ip)

    # Paste-text path (#4, Vaibhav email): the pasted text IS the raw CV text, so
    # skip file transport + extraction entirely — a small form POST that dodges
    # the multipart-upload failures some networks/regions hit. Same guards after.
    pasted = (text or "").strip()
    if pasted:
        raw_text = pasted[: _MAX_CV_BYTES]
    elif file is not None:
        # Read with a hard ceiling — one extra byte tells us it's over the cap.
        data = await file.read(_MAX_CV_BYTES + 1)
        if len(data) > _MAX_CV_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="That file is over 10MB. Try a smaller file, or paste your CV text.",
            )

        # The bytes decide the form (PDF, Word, slides, text, photo, scan), never the MIME.
        try:
            raw_text = await cv_parser.read_cv_file(data)
        except cv_parser.UnsupportedCVFile as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.message) from exc
        except cv_parser.CVReaderUnavailable as exc:
            raise ServiceUnavailable("We couldn't read this photo or scan just now. Try again in a minute.") from exc
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Upload your CV, or paste your CV text.",
        )

    # CVUP4 — a file with no CV text in it is refused before the parse spends anything.
    if len(raw_text.strip()) < cv_parser.MIN_CV_TEXT_CHARS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Paste a bit more of your CV — a few lines of experience and skills."
                if pasted
                else "We couldn't read any text in this file. If it's a photo, take it in good light, or paste your CV text."
            ),
        )

    parsed = await cv_parser.parse_cv_text(raw_text, provider=get_click_provider())
    if parsed.get("provider_failed"):
        raise ServiceUnavailable("Our CV analysis service is busy right now. Try again in a moment.")

    skills_detected = parsed.get("skills_detected", [])
    if not skills_detected:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="We couldn't pull skills from this CV. Add named tools, technologies, and bullet achievements, then try again.",
        )

    # Real engine, compute-only. include_market_signals=False mirrors the authed
    # CV-ingest path (record_cv_score) and keeps this off the demand tables.
    # Anon has no confirmed seniority band → entry (L2), the safe default.
    level_map = build_skill_level_map(skills_detected)
    repo = ScoresRepository(get_supabase_admin())
    projection = project_score(
        repo, level_map, include_market_signals=False, target_seniority=None
    )

    score = int(round(projection.total_score))
    domains = sorted(
        (AnonDomainScore(name=name, score=int(round(value))) for name, value in projection.domain_scores.items()),
        key=lambda d: d.score,
        reverse=True,
    )
    strengths = [d for d in domains if d.score >= 50][:3]
    gaps = [d for d in reversed(domains) if d.score < 50][:3]

    # Split the parsed structured CV into the PdfPage body shape + a contact
    # block. The body keys mirror the frontend CVStructured type; contact is
    # rendered into the CV header. Both are None when extraction was degraded.
    structured = parsed.get("cv_structured") or None
    cv_body: dict[str, Any] | None = None
    contact: AnonContact | None = None
    if structured:
        contact = AnonContact(**(structured.get("contact") or {}))
        cv_body = {
            "summary":      structured.get("summary"),
            "education":    structured.get("education") or [],
            "experience":   structured.get("experience") or [],
            "projects":     structured.get("projects") or [],
            "skills_line":  structured.get("skills_line"),
            "achievements": structured.get("achievements") or [],
            "certs":        structured.get("certs") or [],
        }

    preview = AnonScoreResponse(
        score=score,
        verdict=_verdict_for(score),
        domains=domains,
        gaps=gaps,
        strengths=strengths,
        skills_detected=len(skills_detected),
        cv=cv_body,
        contact=contact,
    )
    visitor_gate.record_free_try("score", request, response, ip)
    return parsed, level_map, preview


def _compute_public_fit(
    skill_rows: list[dict[str, Any]],
    level_map: dict[str, int],
) -> tuple[float, list[str], list[str], int]:
    user_lower = {k.lower(): v for k, v in level_map.items() if k and v > 0}
    matched: list[str] = []
    missing: list[str] = []
    max_possible = 0.0
    score = 0.0
    seen: set[str] = set()

    # Same formula as the authed matcher (S4): weight by the DEPTH the job asks
    # for, with partial credit for holding a skill below that. It used to weight
    # `is_primary`, which is TRUE on 94.2% of prod rows — so the pre-login fit
    # and the authed fit answered the same question two different ways, and one
    # of them was sorting by a constant.
    for row in skill_rows:
        if not is_levelled_skill(row):
            continue
        key = (row.get("taxonomy_key") or "").strip()
        lower = key.lower()
        if not key or lower in seen:
            continue
        seen.add(lower)
        try:
            weight = float(int(row.get("required_level") or DEFAULT_REQUIRED_LEVEL))
        except (TypeError, ValueError):
            weight = float(DEFAULT_REQUIRED_LEVEL)
        weight = min(max(weight, 1.0), float(MAX_LEVEL))
        max_possible += weight
        held = user_lower.get(lower)
        if held is None:
            missing.append(key)
            continue
        score += weight * min(held / weight, 1.0)
        matched.append(key)

    pct = round(score / max_possible * 100, 1) if max_possible else 0.0
    return pct, matched, missing, len(seen)


def _landing_target(role: str | None, level: str | None, level_map: dict[str, int]) -> AnonTarget | None:
    """The landing pick read against the CV. Only a role the landing offers (a
    chip or a searched family) and one of the six bands: anything else reads
    nothing, so a crafted form cannot make the server page through an
    arbitrary family."""
    if not role or (level and level not in landing_roles.BANDS):
        return None
    picked = _landing_role(role)
    if picked is None:
        return None
    held = {key for key, value in level_map.items() if key and value > 0}
    matched, missing = landing_reach.role_gap(picked, level, held)
    reach, open_now = landing_reach.count_within_reach(landing_reach.family_reach_index(role), level, held)
    return AnonTarget(
        family=role,
        band=level or None,
        jobs=open_now,
        within_reach=reach,
        matched=matched,
        missing=missing,
    )


@router.post("/score-cv", response_model=AnonScoreResponse)
async def score_cv_preview(
    request: Request,
    response: Response,
    file: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    cf_turnstile_token: str | None = Form(default=None),
    role: str | None = Form(default=None),
    level: str | None = Form(default=None),
) -> AnonScoreResponse:
    _parsed, level_map, preview = await _score_anon_cv(request, file, cf_turnstile_token, text, response)
    # Sync on a cold family (a paged read); off the event loop so it never
    # stalls other requests.
    preview.target = await run_in_threadpool(_landing_target, role, level, level_map)
    return preview


@router.post("/jobs/{job_id}/fit-preview", response_model=PublicJobFitPreviewResponse)
async def job_fit_preview(
    job_id: str,
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    cf_turnstile_token: str | None = Form(default=None),
) -> PublicJobFitPreviewResponse:
    _parsed, level_map, preview = await _score_anon_cv(request, file, cf_turnstile_token, response=response)
    job = get_public_jobs_repository().get_job_skills(job_id)
    if not job or not job.get("skills"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found or has no skills")

    fit_pct, matched, missing, total = _compute_public_fit(job["skills"], level_map)
    return PublicJobFitPreviewResponse(
        job_id=job_id,
        title=job.get("job_title") or "",
        company=job.get("company_name"),
        fit_pct=fit_pct,
        matched_count=len(matched),
        total_skills=total,
        matched_skills=matched,
        missing_skills=missing,
        cv_preview=preview,
    )


# ─── Public CV playground — AI actions (no auth, no persist) ──────────────────
#
# The pre-login playground (/cv-preview) lets a logged-out user improve the CV
# they just scored: per-bullet Mentor rewrite + whole-CV restructure. Both reuse
# the EXACT same pure services as the authed surface (cv_rewrite.suggest_rewrite,
# cv_restructure.suggest_restructure) — compute-only, applies nothing, persists
# nothing (PV1). The authed surface charges Myro Coins on restructure-keep; anon
# is free as a deliberate loss-leader (neutralised by the 3000-coin welcome grant
# on signup, XP-DB1). Guarded by Turnstile (when provisioned) + per-action IP
# caps. There is NO main-CV job here, so role/company/keywords are optional and
# the rewrite/restructure fall back to generic best-practice (grill Q1).


class AnonRewriteRequest(BaseModel):
    bullet:           str
    role:             str | None = None
    missing_keywords: list[str] = []
    metric:           str | None = None
    allow_no_metric:  bool = False
    # The fix kind the rail promised + the exact phrases to remove. Same contract
    # as the authed twin — the logged-out surface runs the same fix loop.
    intent:           str | None = None
    target_phrases:   list[str] = []
    cf_turnstile_token: str | None = None


class AnonRewriteResponse(BaseModel):
    mode:           str               # "rewrite" | "question" | "error"
    rewritten_text: str | None = None
    question:       str | None = None
    rationale:      str | None = None


class AnonRewriteVariant(BaseModel):
    angle: str
    label: str
    text:  str
    why:   str = ""


class AnonRewriteVariantsResponse(BaseModel):
    # variants[0] = the recommendation (strongest-first). suggest_metric never fires
    # pre-login (no reservoir) — anon sees variants | question | error only.
    mode:      str
    variants:  list[AnonRewriteVariant] = []
    question:  str | None = None
    rationale: str | None = None


class AnonRestructureRequest(BaseModel):
    cv_text:          str
    role:             str | None = None
    company:          str | None = None
    missing_keywords: list[str] = []
    cf_turnstile_token: str | None = None


class AnonRestructureResponse(BaseModel):
    mode:          str               # "proposal" | "error"
    proposed_text: str | None = None
    changes:       list[str] = []
    rationale:     str | None = None
    playbook:      str | None = None
    uncertainty:   str | None = None


@router.post("/rewrite-bullet", response_model=AnonRewriteResponse)
async def rewrite_bullet_preview(
    body: AnonRewriteRequest,
    request: Request,
    response: Response,
) -> AnonRewriteResponse:
    ip = _client_ip(request)
    visitor_gate.assert_free_try("rewrite", request, ip)
    enforce_anon_rate("rewrite", ip)
    await _verify_turnstile(body.cf_turnstile_token, ip)

    result = await cv_rewrite.suggest_rewrite(
        body.bullet,
        body.role,
        body.missing_keywords,
        body.metric,
        allow_no_metric=body.allow_no_metric,
    )
    if result.get("mode") == "rewrite":
        visitor_gate.record_free_try("rewrite", request, response, ip)
    return AnonRewriteResponse(**result)


@router.post("/rewrite-bullet/variants", response_model=AnonRewriteVariantsResponse)
async def rewrite_bullet_variants_preview(
    body: AnonRewriteRequest,
    request: Request,
    response: Response,
) -> AnonRewriteVariantsResponse:
    """3-angle rewrite (metric/impact/scope) for the pick-a-version flow. Shares
    the same IP bucket + no-fabrication question branch as the single rewrite."""
    ip = _client_ip(request)
    visitor_gate.assert_free_try("rewrite", request, ip)
    enforce_anon_rate("rewrite", ip)
    await _verify_turnstile(body.cf_turnstile_token, ip)

    result = await cv_rewrite.suggest_rewrite_variants(
        body.bullet,
        body.role,
        body.missing_keywords,
        body.metric,
        allow_no_metric=body.allow_no_metric,
        intent=body.intent,
        target_phrases=body.target_phrases,
    )
    if result.get("mode") == "variants":
        visitor_gate.record_free_try("rewrite", request, response, ip)
    return AnonRewriteVariantsResponse(
        mode=result["mode"],
        variants=[AnonRewriteVariant(**v) for v in result.get("variants", [])],
        question=result.get("question"),
        rationale=result.get("rationale"),
    )


@router.post("/restructure", response_model=AnonRestructureResponse)
async def restructure_preview(
    body: AnonRestructureRequest,
    request: Request,
    response: Response,
) -> AnonRestructureResponse:
    ip = _client_ip(request)
    visitor_gate.assert_free_try("restructure", request, ip)
    enforce_anon_rate("restructure", ip)
    await _verify_turnstile(body.cf_turnstile_token, ip)

    result = await cv_restructure.suggest_restructure(
        cv_text=body.cv_text,
        role=body.role,
        company=body.company,
        missing_keywords=body.missing_keywords,
    )
    if result.get("mode") == "proposal":
        visitor_gate.record_free_try("restructure", request, response, ip)
    # suggest_restructure returns a superset (includes a couple of internal keys);
    # the response_model filters to the public shape.
    return AnonRestructureResponse(
        mode=result["mode"],
        proposed_text=result.get("proposed_text"),
        changes=result.get("changes") or [],
        rationale=result.get("rationale"),
        playbook=result.get("playbook"),
        uncertainty=result.get("uncertainty"),
    )


# ─── Public WYSIWYG CV export (no auth) ──────────────────────────────────────
#
# ADR-0020: every CV artifact — authed OR logged-out — renders from the SAME
# `.cvb-pdf-page` sheet through the SAME headless-Chromium renderer, so the
# downloaded PDF is byte-for-byte what the user previewed (Geist embedded, ₹
# survives, no browser-print reflow). The authed path is POST /cv/export-pdf
# (principal-gated); this is its anon twin. The renderer is stateless (HTML →
# PDF, no DB, no user), so it's safe behind the same Turnstile + per-IP guard
# as the other /public CV endpoints. On 503 the client falls back to native
# print — a visible sheet exists in the playground.


class AnonExportPdfRequest(BaseModel):
    html: str = Field(..., min_length=40, max_length=512_000)
    filename: str | None = Field(default=None, max_length=160)
    cf_turnstile_token: str | None = None


@router.post("/cv/export-pdf")
async def export_cv_pdf_public(
    body: AnonExportPdfRequest,
    request: Request,
) -> Response:
    ip = _client_ip(request)
    enforce_anon_rate("export", ip)
    await _verify_turnstile(body.cf_turnstile_token, ip)

    try:
        # sync_playwright() cannot run inside the asyncio event loop — this route
        # is `async` (for the awaited Turnstile check), so the blocking render must
        # hop to a worker thread (mirrors the authed `def` route's threadpool run).
        pdf_bytes = await run_in_threadpool(render_html_to_pdf, body.html)
    except CVPdfError as exc:
        # Soft failure — the playground falls back to native print on 503.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=redact_sensitive_text(exc),
        ) from exc
    safe = _sanitize_pdf_filename(body.filename)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition(safe)},
    )


# ─── Public job-gen search (no auth) ─────────────────────────────────────────
#
# Backlog #33, Q2/Q3: "tell us the job you want" → REAL openings only. The NL
# prompt is parsed to structured filters (role + location), then the existing
# live feed is searched. No fabrication, ever — every card is a real `jobs` row.
# This is the secondary landing proof-search; apply/save stay gated to signup.
# Thinnest durable path: one parse step in, real cards out.

_JOB_SEARCH_MAX_QUERY = 200


class JobSearchInterpreted(BaseModel):
    role: str
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    skills: list[str] = []


class JobSearchCard(BaseModel):
    job_id: str
    title: str
    company: str | None = None
    location: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    first_seen: str | None = None


class JobSearchResponse(BaseModel):
    cards: list[JobSearchCard]
    total: int
    interpreted: JobSearchInterpreted
    # Filters we relaxed to surface the closest real roles (e.g. ["location"]).
    # Empty = strict match. Drives the "showing closest matches" note (#33 Q3).
    relaxed: list[str] = []


class JobSearchRequest(BaseModel):
    query: str
    cf_turnstile_token: str | None = None
    session_id: str | None = None  # anon correlation → links forward to signup


@router.post("/job-search", response_model=JobSearchResponse)
async def public_job_search(
    body: JobSearchRequest,
    request: Request,
    response: Response,
) -> JobSearchResponse:
    ip = _client_ip(request)
    visitor_gate.assert_free_try("job_search", request, ip)
    enforce_anon_rate("job_search", ip)
    await _verify_turnstile(body.cf_turnstile_token, ip)

    query = " ".join((body.query or "").split())[:_JOB_SEARCH_MAX_QUERY]
    if len(query) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Tell us the kind of role you want — e.g. 'product roles in Bangalore'.",
        )

    filters = await job_query_parser.parse_job_query(query, get_click_provider())
    # NL parse → canonical FilterSpec → tuned SQL (Consolidation C). `filters` still
    # feeds the `interpreted` echo + the search log; the spec drives the query.
    spec = FilterSpec.from_nl_parse(filters)
    result = JobQuery.public(get_public_jobs_repository(), spec)

    cards = [
        JobSearchCard(
            job_id=str(row.get("job_id") or ""),
            title=row.get("job_title") or "",
            company=row.get("company_name"),
            location=row.get("location"),
            location_city=row.get("location_city"),
            location_country=row.get("location_country"),
            location_mode=row.get("location_mode"),
            first_seen=row.get("first_seen"),
        )
        for row in result["rows"]
        if row.get("job_id")
    ]
    SearchQueriesRepository.record(
        surface="landing",
        query=query,
        session_id=body.session_id,
        parsed=filters,
        result_count=int(result["total"]),
    )
    visitor_gate.record_free_try("job_search", request, response, ip)
    return JobSearchResponse(
        cards=cards,
        total=int(result["total"]),
        interpreted=JobSearchInterpreted(**filters),
        relaxed=result["relaxed"],
    )


class AnonDownloadEvent(BaseModel):
    """Metadata-only record of a pre-login CV download (#34 S6, Q13b=C).
    NO CV content — PV1-clean. `anon_session_id` is a random client id that
    links forward to signup; `saved_intent` distinguishes 'Save & download'
    (chose to sign up) from 'Just download'."""

    anon_session_id: str | None = None
    score: int | None = None
    fix_count: int | None = None
    career_level: str | None = None
    file_format: str | None = None
    saved_intent: bool = False


@router.post("/cv-download-event", status_code=status.HTTP_204_NO_CONTENT)
async def record_cv_download_event(request: Request, body: AnonDownloadEvent) -> Response:
    """Record that an anon visitor downloaded a CV. Fire-and-forget telemetry —
    the download already happened client-side, so a slow/failed insert never
    blocks it. Metadata only; the CV body is not captured here (consent-gated,
    #17)."""
    enforce_anon_rate("download_event", _client_ip(request))
    try:
        get_supabase_admin().table("anon_cv_download_events").insert({
            "anon_session_id": (body.anon_session_id or "")[:64] or None,
            "score": body.score,
            "fix_count": body.fix_count,
            "career_level": (body.career_level or "")[:40] or None,
            "file_format": (body.file_format or "")[:16] or None,
            "saved_intent": body.saved_intent,
        }).execute()
    except Exception:  # noqa: BLE001 — telemetry must never surface to the user
        _log.warning("metric anon_download.persist_failed")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
