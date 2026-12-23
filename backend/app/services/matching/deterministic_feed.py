"""$0-LLM deterministic /market discovery feed (ADR-0027 amended).

Before a seeker pulls 'Run Myro Search', `/market` serves an instant, honest
deterministic list (`overall_score=None`, `ranked_count=0`) assembled in three
tiers, each ordered by maximum deterministic fit with the seeker's direction,
CV skills, experience span, and locations:

  1. Followed Companies first — best-matching live openings at companies the
     seeker follows (`FOLLOWED_SHOW_PER_COMPANY` cap per employer).
  2. Deterministic Pile — roles from `public.user_piles` (Title Scan +
     `nomic-embed-text-v1.5` vector fusion) or direction `role_family` scope,
     1 best-matching opening per company first.
  3. 1-per-company Verified MNC Top Openings — 15-minute cached India MNC pool
     across Myro's core Finance/Strategy/BA and Data/BI/AI/Tech cohorts, scored
     against whatever CV skills or location preferences exist on the profile.
"""
from __future__ import annotations

import re
import time
from typing import Any

from app.services import direction
from app.services.job_eligibility import person_year_span

DETERMINISTIC_FEED_LIMIT = 18
FOLLOWED_SHOW_PER_COMPANY = 3
_MNC_CACHE_TTL_SECONDS = 900.0

# Matches Myro's audited seeker cohorts (68% Finance/Strategy/BA, 32% Data/BI/AI/Tech).
COHORT_FAMILIES: tuple[str, ...] = (
    "Financial Analysis",
    "Business Analysis",
    "Investment Management",
    "Business Strategy",
    "Risk Management",
    "Data Analysis",
    "Business Intelligence (BI) Software",
    "Artificial Intelligence and Machine Learning (AI/ML)",
    "Software Development",
    "Project Management",
    "Accounting",
    "Marketing Strategy and Techniques",
)

_STOPWORDS = frozenset({
    "and", "or", "the", "of", "in", "for", "to", "a", "an", "with", "at", "by", "on",
    "associate", "specialist", "officer", "executive", "junior", "senior", "lead",
})

_mnc_pool_cache: tuple[float, list[dict[str, Any]]] | None = None


def clear_mnc_pool_cache() -> None:
    global _mnc_pool_cache
    _mnc_pool_cache = None


def get_cached_mnc_pool() -> list[dict[str, Any]] | None:
    if _mnc_pool_cache is None:
        return None
    ts, rows = _mnc_pool_cache
    if (time.monotonic() - ts) > _MNC_CACHE_TTL_SECONDS:
        return None
    return [dict(r) for r in rows]


def set_cached_mnc_pool(rows: list[dict[str, Any]]) -> None:
    global _mnc_pool_cache
    _mnc_pool_cache = (time.monotonic(), [dict(r) for r in rows])


def _tokens(texts: list[str]) -> set[str]:
    out: set[str] = set()
    for text in texts:
        for tok in re.findall(r"[a-z0-9+#]{2,}", (text or "").casefold()):
            if tok not in _STOPWORDS:
                out.add(tok)
    return out


def _company_key(job: dict[str, Any]) -> str:
    return " ".join(str(job.get("company_name") or "").casefold().split())


def _title_city_key(job: dict[str, Any]) -> tuple[str, str, str]:
    return (
        _company_key(job),
        " ".join(str(job.get("job_title") or "").casefold().split()),
        " ".join(str(job.get("location_city") or "").casefold().split()),
    )


def _matches_direction(job: dict[str, Any], profile: dict[str, Any]) -> bool:
    """Whether a job aligns with the person's stated role families or target titles."""
    target_families = {
        str(f).strip().casefold()
        for f in (profile.get("target_roles") or [])
        if str(f).strip()
    }
    target_titles = [
        str(t).strip()
        for t in (profile.get("target_role_titles") or [])
        if str(t).strip()
    ]
    job_family = str(job.get("role_family") or "").strip().casefold()
    if job_family and job_family in target_families:
        return True
    direction_tokens = _tokens([*target_titles, *(profile.get("target_roles") or [])])
    title_tokens = _tokens([str(job.get("job_title") or "")])
    return bool(title_tokens & direction_tokens)


def score_deterministic_job(
    job: dict[str, Any],
    profile: dict[str, Any],
    user_skill_keys: set[str],
    *,
    pile_rank: int | None = None,
) -> tuple[float, list[str], bool]:
    """Return `(deterministic_score_0_to_96, matched_skills, span_compatible)`.

    Combines direction family + title alignment, CV skill overlap, experience
    span compatibility, location preference, and Pile RRF rank without any LLM call.
    """
    raw_skills = [
        str(s).strip()
        for s in (job.get("main_skills") or [])
        if isinstance(s, str) and str(s).strip()
    ]
    matched_skills = [s for s in raw_skills if s.casefold() in user_skill_keys]

    aim = direction.of(profile)
    target_families = {
        str(f).strip().casefold()
        for f in (profile.get("target_roles") or [])
        if str(f).strip()
    }
    target_titles = [
        str(t).strip()
        for t in (profile.get("target_role_titles") or [])
        if str(t).strip()
    ]
    direction_tokens = _tokens([*target_titles, *(profile.get("target_roles") or [])])

    job_family = str(job.get("role_family") or "").strip().casefold()
    job_title = str(job.get("job_title") or "")
    title_tokens = _tokens([job_title])

    score = 10.0  # Base score for a live verified opening
    on_dir = False

    # 1. Direction fit (0–32 pts)
    if aim.is_set or target_families or target_titles:
        if job_family and job_family in target_families:
            score += 20.0
            on_dir = True
        token_hits = len(title_tokens & direction_tokens)
        if token_hits > 0:
            weight = 12.0 if (job_family and job_family in target_families) else 20.0
            score += min(weight, weight * (token_hits / max(1, min(2, len(direction_tokens)))))
            on_dir = True
        if not on_dir and not matched_skills:
            score -= 16.0

    # 2. CV Skill overlap (0–36 pts: rewards both matched skill count and requirement coverage)
    if user_skill_keys and raw_skills:
        count_pts = min(20.0, 9.0 * len(matched_skills))
        ratio_pts = 16.0 * (len(matched_skills) / max(1, min(4, len(raw_skills))))
        score += min(36.0, count_pts + ratio_pts)

    # 3. Seniority & experience span compatibility (-30 to +12 pts)
    span = person_year_span(profile)
    min_yrs_raw = job.get("min_years_experience")
    min_yrs: float | None = None
    if min_yrs_raw is not None:
        try:
            min_yrs = float(min_yrs_raw)
        except (TypeError, ValueError):
            min_yrs = None

    span_compatible = True
    if span is not None:
        _lo, hi = span
        if min_yrs is not None:
            if min_yrs <= hi + 0.5:
                score += 10.0
            elif min_yrs > hi + 1.5:
                score -= 28.0
                span_compatible = False
    else:
        # Unset direction/years: our real seeker base is 78% intern/entry (0–2 yrs).
        if min_yrs is None or min_yrs <= 3.0:
            score += 8.0
        elif min_yrs >= 6.0:
            score -= 12.0

    # 4. Location & Pile fusion rank (0–12 pts)
    target_locs = {
        str(loc).strip().casefold()
        for loc in (profile.get("target_locations") or [])
        if str(loc).strip()
    }
    city = str(job.get("location_city") or "").strip().casefold()
    mode = str(job.get("location_mode") or "").strip().casefold()
    if target_locs:
        if (city and city in target_locs) or ("remote" in target_locs and mode == "remote"):
            score += 6.0
    if pile_rank is not None and pile_rank >= 0:
        score += 6.0 / (1.0 + 0.12 * pile_rank)

    clamped = round(max(5.0, min(95.0, score)), 1)
    return clamped, matched_skills, span_compatible


def to_synthetic_match_row(
    job: dict[str, Any],
    *,
    overlap_score: float,
    matched_skills: list[str],
) -> dict[str, Any]:
    """Wrap a `jobs` row in the `user_job_matches` shape `published_list._card` consumes,
    leaving `overall_score=None` so it never masquerades as an AI verdict."""
    # `_FEED_COLUMNS` intentionally omits multi-KB `job_description` on list reads;
    # preserve honest `title_only=False` unless `job_description` was present and empty.
    job_copy = dict(job)
    if "job_description" not in job_copy:
        job_copy["_description_omitted_on_feed"] = True
    return {
        "job_id": str(job.get("job_id") or ""),
        "overall_score": None,
        "recommendation": None,
        "overlap_score": overlap_score,
        "matched_skills": matched_skills,
        "jobs": job_copy,
    }


def select_three_tier_rows(
    *,
    followed_jobs: list[dict[str, Any]],
    pile_jobs: list[dict[str, Any]],
    mnc_jobs: list[dict[str, Any]],
    profile: dict[str, Any],
    user_skill_keys: set[str],
    pile_rank_by_id: dict[str, int],
    exclude_job_ids: set[str],
    include_non_followed: bool,
    limit: int = DETERMINISTIC_FEED_LIMIT,
) -> list[dict[str, Any]]:
    """Rank and deduplicate across the 3 deterministic tiers:
    (1) Followed Companies -> (2) Deterministic Pile -> (3) 1-per-company Verified MNCs."""
    seen_ids = set(exclude_job_ids)
    seen_title_city: set[tuple[str, str, str]] = set()
    chosen: list[dict[str, Any]] = []
    shown_companies: dict[str, int] = {}

    def _score_bucket(rows: list[dict[str, Any]]) -> list[tuple[bool, float, int, dict[str, Any], list[str]]]:
        from app.services.matching import admission

        scored: list[tuple[bool, float, int, dict[str, Any], list[str]]] = []
        for idx, job in enumerate(rows):
            jid = str(job.get("job_id") or "")
            if not jid or jid in seen_ids or not job.get("is_active", True):
                continue
            if not admission.admit(profile, job).admitted:
                continue
            fit_score, matched, compat = score_deterministic_job(
                job,
                profile,
                user_skill_keys,
                pile_rank=pile_rank_by_id.get(jid),
            )
            scored.append((compat, fit_score, -idx, job, matched))
        scored.sort(key=lambda item: (1 if item[0] else 0, item[1], item[2]), reverse=True)
        return scored

    # Tier 1: Followed Companies first (best deterministic fit per followed company).
    # When the person has a direction set, do not pad Tier 1 with completely off-direction
    # followed roles (e.g. Legal Counsel or Enterprise Architect for a Marketing seeker)
    # whenever on-direction roles exist in followed or pile.
    aim_set = direction.of(profile).is_set
    scored_followed = _score_bucket(followed_jobs)
    has_compat_followed = any(item[0] for item in scored_followed)
    for compat, fit_score, _neg_idx, job, matched in scored_followed:
        if len(chosen) >= limit:
            break
        if has_compat_followed and not compat:
            continue
        if aim_set and not _matches_direction(job, profile):
            continue
        jid = str(job.get("job_id") or "")
        tkey = _title_city_key(job)
        ckey = _company_key(job)
        if jid in seen_ids or (tkey[1] and tkey in seen_title_city):
            continue
        if ckey and shown_companies.get(ckey, 0) >= FOLLOWED_SHOW_PER_COMPANY:
            continue
        seen_ids.add(jid)
        if tkey[1]:
            seen_title_city.add(tkey)
        if ckey:
            shown_companies[ckey] = shown_companies.get(ckey, 0) + 1
        chosen.append(to_synthetic_match_row(job, overlap_score=fit_score, matched_skills=matched))

    if not include_non_followed or len(chosen) >= limit:
        return chosen

    # Tier 2: Deterministic Pile (1 best-matching job per company first).
    scored_pile = _score_bucket(pile_jobs)
    for max_per_company in (1, 2):
        for compat, fit_score, _neg_idx, job, matched in scored_pile:
            if len(chosen) >= limit:
                break
            if not compat:
                continue
            jid = str(job.get("job_id") or "")
            tkey = _title_city_key(job)
            ckey = _company_key(job)
            if jid in seen_ids or (tkey[1] and tkey in seen_title_city):
                continue
            if ckey and shown_companies.get(ckey, 0) >= max_per_company:
                continue
            seen_ids.add(jid)
            if tkey[1]:
                seen_title_city.add(tkey)
            if ckey:
                shown_companies[ckey] = shown_companies.get(ckey, 0) + 1
            chosen.append(to_synthetic_match_row(job, overlap_score=fit_score, matched_skills=matched))
        if len(chosen) >= limit:
            return chosen

    # Tier 3: Strictly 1-per-company Verified MNC Top Openings.
    scored_mnc = _score_bucket(mnc_jobs)
    for _compat, fit_score, _neg_idx, job, matched in scored_mnc:
        if len(chosen) >= limit:
            break
        jid = str(job.get("job_id") or "")
        tkey = _title_city_key(job)
        ckey = _company_key(job)
        if jid in seen_ids or (tkey[1] and tkey in seen_title_city):
            continue
        if ckey and shown_companies.get(ckey, 0) >= 1:
            continue
        seen_ids.add(jid)
        if tkey[1]:
            seen_title_city.add(tkey)
        if ckey:
            shown_companies[ckey] = 1
        chosen.append(to_synthetic_match_row(job, overlap_score=fit_score, matched_skills=matched))

    return chosen
