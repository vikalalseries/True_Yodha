from __future__ import annotations

import logging
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import Depends
from postgrest.exceptions import APIError
from supabase import Client

from app.database import get_supabase_admin, get_supabase_admin_batch
from app.db_safe import safe_read
from app.services.job_extract_backstop import is_valid_location
from app.deps import get_user_db
from app.repositories.candidate_jobs import fetch_candidate_jobs
from app.repositories.job_skills_read_model import fetch_all_rows, fetch_job_skill_rows, fetch_job_skill_rows_for_ids, group_job_skill_rows
from app.services import company_page_cache, job_importer, shared_cache, skill_floor
from app.services.background import debounce
from app.services.industry_grouping import canonical_industry
from app.services.job_history import attach_jobs
from app.services.landing_roles import (
    LANDING_ROLES_VERSION,
    LandingCuration,
    compile_landing_roles,
)
from app.services.listing_liveness import is_down, is_live, live_only
from app.services.internships import hosted_fields
from app.services.listing_time import CARD_COLUMNS, HOSTED_COLUMNS, SEED_COLUMN, day, marker, verdict as listing_time
from app.services.xp_policy import UPSKILLING_SET_SIZE
from app.services.job_eligibility import (
    career_band_for_job,
    career_band_for_profile,
    job_is_eligible,
    seniority_for_job,
    target_seniority_for_profile,
)
from app.services.location_normalizer import normalize_location
from app.services.matching.role_card import RoleSet, job_of, passed_by
from app.services.scoring import level_name
from app.services.skill_state import level_of
from app.services import direction

_log = logging.getLogger("app.repositories.jobs")

SKILL_DRILL_DEFAULT_PAGE_SIZE = 50
# .in_() serialises each id into the URL query string — cap batch size so a huge
# scrape's job_id list can't blow the PostgREST URL length limit (Backlog #36).
_SWEEP_IN_CHUNK_SIZE = 200
# `.in_()` serialises every id into the URL; PostgREST caps the query string.
# 200 ids x ~36 chars is already ~7KB, so the ladder chunks at the same width
# the job-skills read model uses.
_DEEPENING_IN_CHUNK = 200
_ANALYTICS_TTL = 7 * 24 * 3600  # 7 days — market analytics change slowly
_SEARCH_TTL = 24 * 3600          # 1 day — job listings stale tolerance
_COMPANY_SEARCH_TTL = 24 * 3600  # 1 day — scraped companies change with the job feed
_analytics_cache = shared_cache.SharedTTLMapping("jobs.analytics", ttl_seconds=_ANALYTICS_TTL)
_entity_skills_cache = shared_cache.SharedTTLMapping("jobs.entity_skills", ttl_seconds=_ANALYTICS_TTL)
_heatmap_cache = shared_cache.SharedTTLMapping("jobs.heatmap", ttl_seconds=_ANALYTICS_TTL)
_heatmap_row_cache = shared_cache.SharedTTLMapping("jobs.heatmap_row", ttl_seconds=_ANALYTICS_TTL)
_gap_signal_cache = shared_cache.SharedTTLMapping("jobs.gap_signal", ttl_seconds=30 * 60)
# fetch_indexable_companies moved to shared_cache (ARCHITECTURE_READ_PATH.md S3).
_PULSE_TTL = 30 * 60  # 30 min — gap-alert tracks daily scrape batches, not real-time
_INDEXABLE_TTL = 60 * 60  # 1 hour — matches the /companies page ISR window
_skill_name_to_id_cache = shared_cache.SharedTTLMapping(
    "jobs.skill_name_to_id", ttl_seconds=7 * 24 * 3600
)
_search_cache = shared_cache.SharedTTLMapping("jobs.search", ttl_seconds=_SEARCH_TTL)
# Rows `search_live_jobs` hands back per call. The public search keeps 60, so
# 120 leaves the ranking room; 400 cost 1,449ms against 83ms, all of it
# fetching full jobs rows (database/migrations/20261123140000_search_live_jobs.sql).
_LIVE_SEARCH_WINDOW = 120
# Below this many rows in the asked-for place, the public search relaxes the
# place rather than show a near-empty page — and tries any role word before that.
_MIN_PUBLIC_RESULTS = 3
_company_search_cache = shared_cache.SharedTTLMapping(
    "jobs.company_search", ttl_seconds=_COMPANY_SEARCH_TTL
)

_FEED_TS_TTL = 5 * 60  # 5 minutes — cheap guard against repeated MAX() queries
_FEED_TS_STALE = 60 * 60  # serve the last known marker for an hour rather than nothing

# Per-user CV skill keys — recomputed on every feed call before this cache.
_USER_SKILL_KEYS_TTL = 5 * 60  # 5 minutes — CV skills change only on edit/re-upload
_user_skill_keys_cache = shared_cache.SharedTTLMapping(
    "jobs.user_skill_keys", ttl_seconds=_USER_SKILL_KEYS_TTL
)

_COMPANY_SEARCH_RPC = "search_job_companies"


class CompanySearchUnavailable(RuntimeError):
    """Raised when the upstream company autocomplete read cannot be served."""


def _parse_iso_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso_day(value: Any) -> str | None:
    """A marker or ISO date as `YYYY-MM-DD`, or None when it is not a day."""
    found = day(value)
    return None if found is None else found.isoformat()


def _day_start(value: Any) -> datetime | None:
    """Midnight UTC of a marker or ISO date. None when it is not a day."""
    found = day(value)
    if found is None:
        return None
    return datetime(found.year, found.month, found.day, tzinfo=timezone.utc)


_ROLE_TOKEN_RE = re.compile(r"[a-z0-9+#]+")
# Seniority/structure words are stripped so a target role matches regardless of
# the level prefix on the posting ("Data Analyst" target ↔ "Senior Data Analyst").
_JOB_QUERY_GENERIC_WORDS = frozenset(
    {
        "job",
        "jobs",
        "opening",
        "openings",
        "opportunity",
        "opportunities",
        "position",
        "positions",
        "role",
        "roles",
    }
)


_GLOBAL_SEARCH_STOPWORDS = frozenset(
    {
        "want", "role", "roles", "job", "jobs", "looking", "look", "search",
        "find", "need", "openings", "opening", "in", "at", "for", "and", "or",
        "the", "a", "an", "to", "of", "with", "my", "me", "i", "post",
    }
)
_GLOBAL_SEARCH_ALIASES = {
    "gurugram": ["gurugram", "gurgaon"],
    "gurgaon": ["gurugram", "gurgaon"],
    "gurgoan": ["gurugram", "gurgaon"],
    "bengaluru": ["bengaluru", "bangalore"],
    "bangalore": ["bengaluru", "bangalore"],
}
_POST_MBA_TERMS = [
    "consultant",
    "strategy",
    "manager",
    "product",
    "growth",
    "operations",
    "program",
    "business",
    "development",
]


def _dedupe_lower(values: list[str], *, limit: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        text = value.strip().casefold()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _global_search_terms(query: str) -> list[str]:
    lowered = query.casefold()
    expanded: list[str] = []
    if (
        "post mba" in lowered
        or "post-mba" in lowered
        or "after mba" in lowered
        or "mba roles" in lowered
    ):
        expanded.extend(_POST_MBA_TERMS)
    tokens = [
        token for token in _ROLE_TOKEN_RE.findall(lowered.replace("&", " ai "))
        if len(token) > 1 and token not in _GLOBAL_SEARCH_STOPWORDS
    ]
    for token in tokens:
        if token == "mba":
            continue
        expanded.extend(_GLOBAL_SEARCH_ALIASES.get(token, [token]))
    if re.search(r"\bdata\b.*\bai\b|\bai\b.*\bdata\b|data\s*&\s*ai", lowered):
        expanded.extend(["data", "ai"])
    if re.search(r"\bsolution\b.*\bconsult", lowered):
        expanded.extend(["solution", "consultant"])
    if re.search(r"\bgtm\b|go[- ]to[- ]market", lowered):
        expanded.append("gtm")
    if "strategy" in lowered:
        expanded.append("strategy")
    return _dedupe_lower(expanded, limit=14)


def _global_search_location_terms(query: str) -> list[str]:
    lowered = query.casefold()
    expanded: list[str] = []
    for token in _ROLE_TOKEN_RE.findall(lowered):
        if token in _GLOBAL_SEARCH_ALIASES:
            expanded.extend(_GLOBAL_SEARCH_ALIASES[token])
    return _dedupe_lower(expanded, limit=6)


def _global_search_rank(row: dict[str, Any], terms: list[str]) -> int:
    title = str(row.get("job_title") or "").casefold()
    company = str(row.get("company_name") or "").casefold()
    role_domain = str(row.get("role_domain") or "").casefold()
    city = str(row.get("location_city") or "").casefold()
    country = str(row.get("location_country") or "").casefold()
    haystack = " ".join([title, company, role_domain, city, country])
    score = 0
    for term in terms:
        if term in title:
            score += 5
        if term in role_domain:
            score += 4
        if term in city or term in country:
            score += 3
        if term in company:
            score += 2
        if term in haystack:
            score += 1
    return score


def _live_search_rank(row: dict[str, Any], terms: list[str], phrase: str) -> int:
    """`_global_search_rank`, plus a title that holds the whole role, then every
    word of it. Without this every Mumbai row with "data" and "analyst"
    anywhere tied, and "Reference Data & Security Master Analyst" outranked
    "Data Analyst" on date alone."""
    title = str(row.get("job_title") or "").casefold()
    bonus = 0
    if phrase and phrase in title:
        bonus += 20
    if terms and all(term in title for term in terms):
        bonus += 10
    return _global_search_rank(row, terms) + bonus


def _global_search_location_match(row: dict[str, Any], location_terms: list[str]) -> bool:
    if not location_terms:
        return True
    city = str(row.get("location_city") or "").casefold()
    country = str(row.get("location_country") or "").casefold()
    return any(term in city or term in country for term in location_terms)


def _target_families(target_roles: list[str] | None) -> set[str]:
    """The role families the user is aiming at, as an exact-match set."""
    return {r.strip() for r in (target_roles or []) if r and r.strip()}


#: Weight of an on-direction job in the retrieval score. The same +6 used to be
#: added in SQL from `role_family` equality. It is earned only when
#: `direction_fit.grade` says the job asks for the direction. Recall — which
#: jobs the RPC may return — still uses the bucket.
_DIRECTION_RANK = 6


def _role_match_score(role_family: str | None, target_families: set[str]) -> int:
    """Whether this job is in one of the families the user is aiming at. 0 or 1.

    It used to ask whether every significant token of the family's NAME appeared
    in the job's title or role_domain. That is a string coincidence, not a fact,
    and the job already carries the fact: `role_family` is the column the user's
    target was resolved from. Measured on prod 2026-09-09 over 149 targeting
    users, the token rule fired 38,065 times, of which 36,346 — 95.5% — were on
    jobs in a DIFFERENT family, while it found 1,719 of the 113,750 jobs that
    genuinely were in the target family. A signal carrying 0.3 of "Best fit"
    ordering (0.6 for a user with no CV) was ~95% wrong in both directions.

    A job has exactly one family, so this is 0 or 1 — there is no denominator to
    divide by, and a user with three targets is not three times harder to please.
    """
    if not target_families or not role_family:
        return 0
    return 1 if role_family in target_families else 0


def get_feed_updated_at(db: Client) -> str | None:
    """ISO date of the newest row Myro received. Corpus-wide, cached 5 min.

    There is exactly ONE answer to this for the whole platform — it describes
    the corpus, not the caller — so it is Tier 0 by the read contract
    (ARCHITECTURE_READ_PATH.md §2) and belongs in the shared cache, not in a
    per-process dict that every replica fills separately.

    The read is `newest_job_receipt` (migration 20261102121500). Asked as a
    PostgREST sort on `jobs`, the caller's row policy cannot use the
    ingested_at index — the same plan that made the new-inventory count 8s
    and a 503. A missing function or a failed read costs the line, never
    the response.
    """
    def newest_receipt() -> str | None:
        result = db.rpc("newest_job_receipt", {}).execute()
        value = result.data
        if isinstance(value, list):
            value = value[0] if value else None
            if isinstance(value, dict):
                value = next(iter(value.values()), None)
        if not value:
            return None
        received = listing_time(
            {"ingested_at": value}, now=datetime.now(timezone.utc)
        ).received_at
        return None if received is None else received.date().isoformat()

    try:
        return shared_cache.get_or_compute(
            "jobs.feed_updated_at",
            newest_receipt,
            ttl_seconds=_FEED_TS_TTL,
            stale_seconds=_FEED_TS_STALE,
        )
    except Exception as exc:  # noqa: BLE001 — see docstring
        _log.warning("metric feed_updated_at.read_failed exc=%s", exc.__class__.__name__)
        return None


def count_jobs_ingested_after(db: Client, since: datetime) -> int:
    """Count live jobs that LANDED in our DB after ``since``.

    `ingested_at` (DB-owned, DEFAULT now()) is the only honest "new to us" signal.
    The old `first_seen` YYYYMMDD marker is stamped by the scraper from its run-date
    folder, so a batch imported the day after its run carries a marker already in the
    past — invisible to a `first_seen > <last-match date>` compare forever, not just
    late. Timestamps also keep intra-day order, which a date int cannot.
    """
    result = (
        db.table("jobs")
        .select("job_id", count="exact")
        .eq("is_active", True)
        .gt("ingested_at", since.isoformat())
        .limit(1)
        .execute()
    )
    return int(result.count or 0)
SKILL_DRILL_MAX_PAGE_SIZE = 100
ENTITY_SKILL_LIMIT = 20


def _sorted_counter_items(counter: Counter[str]) -> list[tuple[str, int]]:
    return sorted(counter.items(), key=lambda item: (-item[1], item[0].lower(), item[0]))


def _dominant(counter: Counter[str] | None) -> str | None:
    """Most-common value in a counter, ties broken alphabetically. None if empty."""
    if not counter:
        return None
    return _sorted_counter_items(counter)[0][0]


def _bounded_page(page: int) -> int:
    return max(page, 1)


def _bounded_page_size(page_size: int) -> int:
    return max(1, min(page_size, SKILL_DRILL_MAX_PAGE_SIZE))


def _bounded_company_search_limit(limit: int) -> int:
    return max(1, min(limit, 20))


def _norm_filter(value: str | None) -> str | None:
    """Trim to a real value, or None.

    A word that means "we did not find one" is not a value. `is_valid_location`
    rejects the whole placeholder set, so a row the scraper wrote as "Unknown"
    or "N/A" leaves this repository as absent rather than printing on a card as
    the job's location — which is what 17 rows did until 20260905090000. The
    importer no longer writes them; this is the read-side half, for rows written
    by anything else.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned if is_valid_location(cleaned) else None


def _location_match_values(value: str | None, *, kind: Literal["city", "country"]) -> set[str]:
    cleaned = _norm_filter(value)
    if not cleaned:
        return set()
    parsed = normalize_location(cleaned)
    canonical = parsed.location_city if kind == "city" else parsed.location_country
    values = {cleaned.lower()}
    if canonical:
        values.add(canonical.lower())
    return values


def _place_patterns(value: str | None, *, kind: Literal["city", "country"]) -> list[str] | None:
    """Every spelling of a place for `search_live_jobs` to prefilter on: what
    `_location_match_values` accepts plus the search aliases, so "Bengaluru"
    also reaches rows still filed as "Bangalore". The prefilter only has to
    be a superset; `_matches_location_filters` still decides each row."""
    values = _location_match_values(value, kind=kind)
    for known in list(values):
        values.update(_GLOBAL_SEARCH_ALIASES.get(known, []))
    return sorted(values) or None


def _cache_key(
    role_domain: str | None,
    location_city: str | None,
    location_country: str | None,
    location_mode: str | None,
) -> tuple[str | None, str | None, str | None, str | None]:
    return (
        _norm_filter(role_domain),
        _norm_filter(location_city),
        _norm_filter(location_country),
        _norm_filter(location_mode),
    )


def _hydrate_location_fields(row: dict[str, Any]) -> None:
    city = _norm_filter(row.get("location_city"))
    country = _norm_filter(row.get("location_country"))
    mode = _norm_filter(row.get("location_mode"))
    quality = _norm_filter(row.get("location_quality"))
    raw = _norm_filter(row.get("location_raw"))
    location = _norm_filter(row.get("location"))

    if city and country and location is None:
        location = f"{city}, {country}"
    if city is not None and country is not None and quality is not None and mode is not None and location is not None:
        row["location_city"] = city
        row["location_country"] = country
        row["location_mode"] = mode
        row["location_quality"] = quality
        row["location_raw"] = raw
        row["location"] = location
        return

    parsed = normalize_location(location or raw)
    row["location"] = location or parsed.location
    row["location_raw"] = raw or parsed.location_raw
    row["location_city"] = city or parsed.location_city
    row["location_country"] = country or parsed.location_country
    row["location_mode"] = mode or parsed.location_mode
    row["location_quality"] = quality or parsed.location_quality


def _match_week(value: Any) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return date.min


def _match_stack_sort_key(row: dict[str, Any]) -> tuple[date, datetime, int]:
    try:
        rank_value = int(row.get("llm_rank") or 9999)
    except (TypeError, ValueError):
        rank_value = 9999
    return (
        _match_week(row.get("batch_week")),
        _parse_iso_dt(row.get("computed_at")) or datetime.min.replace(tzinfo=timezone.utc),
        -rank_value,
    )


def _matches_location_filters(
    row: dict[str, Any],
    *,
    location_city: str | None,
    location_country: str | None,
    location_mode: str | None,
) -> bool:
    city_filter = _norm_filter(location_city)
    country_filter = _norm_filter(location_country)
    mode_filter = _norm_filter(location_mode)

    city = _norm_filter(row.get("location_city"))
    country = _norm_filter(row.get("location_country"))
    mode = _norm_filter(row.get("location_mode"))

    if city_filter:
        city_filters = _location_match_values(city_filter, kind="city")
        row_cities = _location_match_values(city, kind="city")
        for raw_city in row.get("locations") or []:
            row_cities.update(_location_match_values(raw_city, kind="city"))
        # Multi-location rows (firecrawl #6) carry their cities in locations[]
        # even when the scalar location_city is NULL — match either.
        if city_filters.isdisjoint(row_cities):
            return False
    if country_filter:
        country_filters = _location_match_values(country_filter, kind="country")
        row_countries = _location_match_values(country, kind="country")
        if country_filters.isdisjoint(row_countries):
            return False
    if mode_filter and (mode or "").lower() != mode_filter.lower():
        return False
    return True


class MarketAnalyticsCompiler:
    """Compiles raw market rows into deterministic analytics payloads."""

    def compile(
        self,
        rows: list[dict[str, Any]],
        *,
        now: datetime | None = None,
        landing: LandingCuration | None = None,
    ) -> dict[str, Any]:
        """`landing` is passed only by the snapshot write, the one place the
        landing's role chips are built; filtered live compiles skip that work."""
        company_counts: Counter[str] = Counter()
        industry_counts: Counter[str] = Counter()
        role_counts: Counter[str] = Counter()
        family_counts: Counter[str] = Counter()
        family_companies: dict[str, set[str]] = {}
        location_city_counts: Counter[str] = Counter()
        location_country_counts: Counter[str] = Counter()
        location_mode_counts: Counter[str] = Counter()
        skill_counts: Counter[str] = Counter()
        company_skill_counters: dict[str, Counter[str]] = {}
        industry_skill_counters: dict[str, Counter[str]] = {}
        industry_role_counters: dict[str, Counter[str]] = {}
        batch_dates: list[int] = []
        company_last_seen: dict[str, datetime] = {}
        company_first_created: dict[str, datetime] = {}
        company_velocity_bins: dict[str, list[int]] = {}
        company_country_counters: dict[str, Counter[str]] = {}
        company_industry_counters: dict[str, Counter[str]] = {}
        now_utc = now if now is not None else datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        else:
            now_utc = now_utc.astimezone(timezone.utc)
        bin_floor = (now_utc - timedelta(days=13)).replace(hour=0, minute=0, second=0, microsecond=0)
        today_floor = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
        one_hr_floor = now_utc - timedelta(hours=1)
        seven_d_floor = now_utc - timedelta(days=7)
        total_jobs_today = 0
        jobs_added_1h = 0

        for row in rows:
            company = (row.get("company_name") or "").strip()
            industry = canonical_industry(row.get("industry"), row.get("industry_group"))
            role = (row.get("role_domain") or "").strip()
            family = (row.get("role_family") or "").strip()
            location_city = (row.get("location_city") or "").strip()
            location_country = (row.get("location_country") or "").strip()
            location_mode = (row.get("location_mode") or "").strip()
            skills = [skill.strip() for skill in (row.get("main_skills") or []) if skill]

            created_at_dt = _day_start(row.get("first_seen"))

            if company:
                company_counts[company] += 1
                company_skill_counters.setdefault(company, Counter()).update(skills)
                if location_country:
                    company_country_counters.setdefault(company, Counter())[location_country] += 1
                if industry:
                    company_industry_counters.setdefault(company, Counter())[industry] += 1
                if created_at_dt is not None:
                    prev = company_last_seen.get(company)
                    if prev is None or created_at_dt > prev:
                        company_last_seen[company] = created_at_dt
                    prev_first = company_first_created.get(company)
                    if prev_first is None or created_at_dt < prev_first:
                        company_first_created[company] = created_at_dt
                    bins = company_velocity_bins.setdefault(company, [0] * 14)
                    delta_days = (created_at_dt - bin_floor).days
                    if 0 <= delta_days < 14:
                        bins[delta_days] += 1
            received_at = listing_time(row, now=now_utc).received_at
            if received_at is not None and received_at >= one_hr_floor:
                jobs_added_1h += 1
            if created_at_dt is not None and created_at_dt >= today_floor:
                total_jobs_today += 1
            if industry:
                industry_counts[industry] += 1
                industry_skill_counters.setdefault(industry, Counter()).update(skills)
                if role:
                    industry_role_counters.setdefault(industry, Counter())[role] += 1
            if role:
                role_counts[role] += 1
            if family:
                family_counts[family] += 1
                if company:
                    family_companies.setdefault(family, set()).add(company)
            if location_city:
                location_city_counts[location_city] += 1
            if location_country:
                location_country_counts[location_country] += 1
            if location_mode:
                location_mode_counts[location_mode] += 1
            if row.get("batch_date"):
                batch_dates.append(row["batch_date"])
            skill_counts.update(skills)

        company_skill_counts = {
            company: _sorted_counter_items(counter)[:ENTITY_SKILL_LIMIT]
            for company, counter in company_skill_counters.items()
        }
        industry_skill_counts = {
            industry: _sorted_counter_items(counter)[:ENTITY_SKILL_LIMIT]
            for industry, counter in industry_skill_counters.items()
        }
        industry_roles = {
            industry: _sorted_counter_items(counter)[:10]
            for industry, counter in industry_role_counters.items()
        }
        company_skills = {
            company: [skill for skill, _ in items]
            for company, items in company_skill_counts.items()
        }
        industry_skills = {
            industry: [skill for skill, _ in items]
            for industry, items in industry_skill_counts.items()
        }

        companies_added_7d = sum(
            1 for first in company_first_created.values() if first >= seven_d_floor
        )
        company_enrichment = {
            name: {
                "last_seen_at": company_last_seen[name].isoformat()
                    if name in company_last_seen else None,
                "velocity_bins": company_velocity_bins.get(name),
                "country": _dominant(company_country_counters.get(name)),
                "industry": _dominant(company_industry_counters.get(name)),
            }
            for name in company_counts
        }
        payload: dict[str, Any] = {
            "total_jobs": len(rows),
            "total_companies": len(company_counts),
            "total_industries": len(industry_counts),
            "latest_batch": str(max(batch_dates)) if batch_dates else None,
            "total_jobs_today": total_jobs_today,
            "jobs_added_1h": jobs_added_1h,
            "companies_added_7d": companies_added_7d,
            "by_company": _sorted_counter_items(company_counts),
            "by_company_enrichment": company_enrichment,
            "by_industry": _sorted_counter_items(industry_counts),
            "by_role": _sorted_counter_items(role_counts),
            "by_location_city": _sorted_counter_items(location_city_counts),
            "by_location_country": _sorted_counter_items(location_country_counts),
            "by_location_mode": _sorted_counter_items(location_mode_counts),
            "top_skills": _sorted_counter_items(skill_counts)[:20],
            "company_skills": company_skills,
            "industry_skills": industry_skills,
            "company_skill_counts": company_skill_counts,
            "industry_skill_counts": industry_skill_counts,
            # Tier-0 role-family view for /intel. Each count comes from the same
            # current job rows as by_industry, so the UI never guesses which
            # kinds of roles an industry is hiring for.
            "industry_roles": industry_roles,
            # Corpus families (`jobs.role_family`), the key /market sends as
            # `cluster`. Kept on the snapshot so that request does not page the
            # family's role_domain: Sales & Marketing alone is 13,890 jobs.
            "by_family": [
                {
                    "name": name,
                    "jobs": count,
                    "companies": len(family_companies.get(name, ())),
                }
                for name, count in family_counts.most_common()
            ],
        }
        if landing is not None:
            # Every family the landing offers, chips and search alike, with
            # their open-jobs and skills chapters (spec #66 L1, L2b), so
            # `/public/landing-roles` and `/public/landing-role` are slices of this row.
            payload["landing_roles"] = compile_landing_roles(rows, curation=landing)
            payload["landing_roles_version"] = LANDING_ROLES_VERSION
        return payload



class JobsRepository:
    def __init__(self, db: Client, admin_db: Client | None = None) -> None:
        self._db = db
        self._admin_db = admin_db or db  # reference-data reads bypass user-token RLS
        self._analytics_compiler = MarketAnalyticsCompiler()

    @property
    def client(self) -> Client:
        return self._db

    # ── imported-job write (mixed ownership) ────────────────────────────────────

    def _existing_first_seen(self, job_id: str) -> int | None:
        rows = (
            self._admin_db.table("jobs")
            .select("first_seen")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        ).data or []
        return (rows[0] or {}).get("first_seen") if rows else None

    def save_imported_job(self, user_id: str, body: Any) -> dict[str, Any]:
        """Persist an extension-imported job, routing each table to its RLS context.

        ``jobs``, ``job_skills`` and ``job_skill_candidates`` are
        community/scraper-owned — written with the service-role client
        (``_admin_db``), which bypasses RLS. The ``job_applications`` row is
        user-owned, so it (and the read-back) go through the user-token client
        (``_db``) where the "own applications" policy applies.
        """
        industry = job_importer.company_industry(self._admin_db, body.company_name)
        plan = job_importer.build_imported_job(user_id, body, industry=industry)

        job_row = plan["job_row"]
        prior_first_seen = self._existing_first_seen(plan["job_id"])
        if prior_first_seen is not None:
            # Re-importing a listing is a new sighting, not a new discovery.
            # The crawler marker may move; first_seen must not, or the upsert
            # would keep resetting the corpus's own "when did this appear".
            job_row = {**job_row, "first_seen": prior_first_seen}

        self._admin_db.table("jobs").upsert(
            job_row, on_conflict="job_id"
        ).execute()

        # Ordered after the `jobs` upsert on purpose: job_skills.job_id is a FK,
        # and the role_family trigger fires off this write. Routed through
        # `skill_floor` because it is the one writer of job_skills — the import
        # path is simply its first caller.
        skill_floor.write_skill_floor(
            self._admin_db,
            plan["job_id"],
            plan["skill_rows"],
            evidence_source=plan["skill_source"],
        )

        if plan["candidate_rows"]:
            self._admin_db.table("job_skill_candidates").upsert(
                plan["candidate_rows"], on_conflict="job_id,normalized_label,skill_type"
            ).execute()

        self._db.table("job_applications").upsert(
            plan["application_row"], on_conflict="user_id,job_id"
        ).execute()

        result = (
            self._db.table("job_applications")
            .select("*")
            .eq("user_id", user_id)
            .eq("job_id", plan["job_id"])
            .single()
            .execute()
        )
        row = result.data or {}
        if row:
            attach_jobs([row], self._db, "job_title, company_name, job_description")
        return job_importer.shape_application_response(
            row, plan["job_id"], body, plan["status"]
        )

    def update_imported_job_details(
        self, user_id: str, job_id: str, *, title: str | None, company: str | None
    ) -> dict[str, Any] | None:
        """Correct a user's OWN imported job's role/company (parse fixes).

        Ownership is proven with the user-token client (the "own applications"
        RLS policy); the ``jobs`` write goes through the admin client because
        ``jobs`` is community/scraper-owned — same split as ``save_imported_job``.
        Returns the updated {job_title, company_name}, or ``None`` when the caller
        has no application for this job (not theirs to edit).
        """
        owned = (
            self._db.table("job_applications")
            .select("job_id")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        )
        if not (owned.data or []):
            return None

        updates: dict[str, Any] = {}
        if title is not None:
            updates["job_title"] = title
        if company is not None:
            updates["company_name"] = company
        if updates:
            self._admin_db.table("jobs").update(updates).eq("job_id", job_id).execute()

        current = (
            self._admin_db.table("jobs")
            .select("job_title, company_name")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        )
        row = (current.data or [{}])[0]
        return {"job_title": row.get("job_title") or "", "company_name": row.get("company_name")}

    # ── public / global data ───────────────────────────────────────────────────

    def fetch_analytics_rows(
        self,
        role_domain: str | None = None,
        *,
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
    ) -> list[dict[str, Any]]:
        def _role_filter(query: Any) -> Any:
            return query.eq("role_domain", role_domain)

        query_builder = _role_filter if role_domain else None

        jobs = fetch_all_rows(
            self._db,
            table="jobs",
            columns=(
                "job_id, company_name, industry, industry_group, role_domain, role_family, batch_date, "
                "location, location_raw, location_city, location_country, location_mode, location_quality, locations, location_states, "
                "main_skills, seniority_level, first_seen, ingested_at, is_active, listing_confidence"
            ),
            query_builder=query_builder,
        )

        for job in jobs:
            _hydrate_location_fields(job)

        return [
            job
            for job in jobs
            if _matches_location_filters(
                job,
                location_city=location_city,
                location_country=location_country,
                location_mode=location_mode,
            )
        ]

    def live_family_skill_rows(self, family: str) -> list[dict[str, Any]]:
        """One role family's live listings, level and named skills only: the
        landing's within-reach index (spec #66 L7, `landing_reach`). Walks
        `idx_jobs_live_role_family` by job_id, one family at a time."""
        return fetch_all_rows(
            self._admin_db,
            table="jobs",
            columns="seniority_level, main_skills",
            query_builder=lambda query: live_only(query).eq("role_family", family),
        )

    def compile_market_analytics(
        self,
        role_domain: str | None = None,
        *,
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
    ) -> dict[str, Any]:
        now = time.monotonic()
        cache_key = _cache_key(role_domain, location_city, location_country, location_mode)
        cached = _analytics_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _ANALYTICS_TTL:
            return cached[1]
        # Snapshot fast-path: unfiltered reads serve the precomputed payload
        # written by the scraper finalisation hook. Filtered reads fall through
        # to live compile.
        if role_domain is None and location_city is None and location_country is None and location_mode is None:
            snapshot = self._read_snapshot_payload()
            if snapshot is not None:
                _analytics_cache[cache_key] = (now, snapshot)
                return snapshot
        rows = self.fetch_analytics_rows(
            role_domain=role_domain,
            location_city=location_city,
            location_country=location_country,
            location_mode=location_mode,
        )
        payload = self._analytics_compiler.compile(rows)
        _analytics_cache[cache_key] = (now, payload)
        return payload

    def _landing_curation(self) -> LandingCuration:
        """The two editorial lists the landing's role chips obey, read at refresh
        time only: residual family buckets (`role_family_labels.is_catch_all`,
        ~340 rows) and strings that are not skills (`skill_demand_skill_deny`)."""
        families = (
            self._admin_db.table("role_family_labels")
            .select("family")
            .eq("is_catch_all", True)
            .execute()
            .data
            or []
        )
        denied = (
            self._admin_db.table("skill_demand_skill_deny")
            .select("skills(taxonomy_key)")
            .execute()
            .data
            or []
        )
        return LandingCuration(
            catch_all=frozenset(str(row["family"]) for row in families if row.get("family")),
            skill_deny=frozenset(
                str(row["skills"]["taxonomy_key"])
                for row in denied
                if isinstance(row.get("skills"), dict) and row["skills"].get("taxonomy_key")
            ),
        )

    def _read_snapshot_payload(self) -> dict[str, Any] | None:
        try:
            result = self._admin_db.table("market_analytics_snapshot").select("payload").eq("id", 1).limit(1).execute()
        except APIError:
            return None
        rows = result.data or []
        if not rows:
            return None
        payload = rows[0].get("payload")
        return payload if isinstance(payload, dict) else None

    def _jobs_source_marker(self) -> dict[str, Any]:
        """Cheap change-detection signal for the jobs table: row count + the
        newest crawler marker the importer wrote. Two index-backed queries
        (no full scan, no compile) — the dirty-guard the daily cron runs
        before deciding whether to recompile. The not-null filter is required
        because ``ORDER BY ... DESC`` is NULLS FIRST in Postgres, which would
        otherwise surface a null row over the real max.
        """
        count_result = (
            self._admin_db.table("jobs").select("job_id", count="exact").limit(1).execute()
        )
        marker_result = (
            self._admin_db.table("jobs")
            .select(SEED_COLUMN)
            .not_.is_(SEED_COLUMN, "null")
            .order(SEED_COLUMN, desc=True)
            .limit(1)
            .execute()
        )
        rows = marker_result.data or []
        batch_marker = rows[0].get(SEED_COLUMN) if rows else None
        return {"job_count": int(count_result.count or 0), "batch_marker": batch_marker}

    def _read_snapshot_marker(self) -> dict[str, Any] | None:
        try:
            result = (
                self._admin_db.table("market_analytics_snapshot")
                .select("source_job_count, source_last_seen, payload")
                .eq("id", 1)
                .limit(1)
                .execute()
            )
        except APIError:
            return None
        rows = result.data or []
        if not rows:
            return None
        payload = rows[0].get("payload")
        return {
            "job_count": rows[0].get("source_job_count"),
            "batch_marker": rows[0].get("source_last_seen"),
            "has_industry_roles": isinstance(payload, dict)
            and isinstance(payload.get("industry_roles"), dict),
            "has_landing_roles": isinstance(payload, dict)
            and isinstance(payload.get("landing_roles"), list)
            and payload.get("landing_roles_version") == LANDING_ROLES_VERSION,
        }

    def refresh_analytics_snapshot_if_stale(self, *, refreshed_by: str = "cron") -> dict[str, Any]:
        """Recompile the snapshot ONLY when the jobs table changed since the last
        refresh. The daily cron calls this; the expensive compile (full jobs scan)
        runs at most once per scraper batch (scrapes land continuously, by
        company/industry/location), idle spans cost two cheap marker queries.
        Returns refreshed=False with the existing totals on a skip.
        """
        current = self._jobs_source_marker()
        stored = self._read_snapshot_marker()
        if (
            stored is not None
            and stored.get("job_count") == current["job_count"]
            and stored.get("batch_marker") == current["batch_marker"]
            and stored.get("has_industry_roles") is True
            and stored.get("has_landing_roles") is True
        ):
            existing = self._read_snapshot_payload() or {}
            return {
                "refreshed": False,
                "total_jobs": int(existing.get("total_jobs") or 0),
                "total_companies": int(existing.get("total_companies") or 0),
            }
        result = self.persist_analytics_snapshot(refreshed_by=refreshed_by, marker=current)
        return {"refreshed": True, **result}

    def persist_analytics_snapshot(
        self, *, refreshed_by: str = "system", marker: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Recompile the unfiltered analytics payload and write it to the snapshot table.

        Called by the admin refresh endpoint after a scraper batch finalises, and by
        the dirty-guarded daily refresh. Bypasses the in-process cache so the snapshot
        always reflects current DB state. ``marker`` (count + batch marker) is persisted
        alongside so the next dirty-guard can detect a no-op.
        """
        rows = self.fetch_analytics_rows()
        payload = self._analytics_compiler.compile(rows, landing=self._landing_curation())
        if marker is None:
            marker = self._jobs_source_marker()
        self._admin_db.table("market_analytics_snapshot").upsert(
            {
                "id": 1,
                "payload": payload,
                "refreshed_at": datetime.now(timezone.utc).isoformat(),
                "refreshed_by": refreshed_by,
                "source_job_count": marker.get("job_count"),
                "source_last_seen": marker.get("batch_marker"),
            },
            on_conflict="id",
        ).execute()
        # Invalidate in-process cache across all filter combos so next read hits snapshot
        _analytics_cache.clear()
        return {"total_jobs": payload["total_jobs"], "total_companies": payload["total_companies"]}

    def fetch_entity_skills(
        self,
        entity_name: str,
        entity_type: str,
        *,
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
    ) -> list[dict[str, Any]]:
        now = time.monotonic()
        cache_key = (
            entity_name,
            entity_type,
            _norm_filter(location_city),
            _norm_filter(location_country),
            _norm_filter(location_mode),
        )
        cached = _entity_skills_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _ANALYTICS_TTL:
            return cached[1]

        def _entity_filter(query: Any) -> Any:
            if entity_type == "company":
                return query.eq("company_name", entity_name)
            return query.eq("industry_group", entity_name)

        entity_jobs = fetch_all_rows(
            self._db,
            table="jobs",
            columns="job_id, location_city, location_country, location_mode, location_quality",
            query_builder=_entity_filter,
        )
        for job in entity_jobs:
            _hydrate_location_fields(job)
        job_ids = [
            job["job_id"]
            for job in entity_jobs
            if _matches_location_filters(
                job,
                location_city=location_city,
                location_country=location_country,
                location_mode=location_mode,
            )
        ]
        if not job_ids:
            _entity_skills_cache[cache_key] = (now, [])
            return []

        skill_rows = fetch_job_skill_rows(
            self._db,
            columns="job_id, skills(taxonomy_key, display_name)",
            job_ids=job_ids,
        )
        skill_counter: Counter[str] = Counter()
        for row in skill_rows:
            skill = row.get("skills") or {}
            key = (skill.get("display_name") or skill.get("taxonomy_key") or "").strip()
            if key:
                skill_counter[key] += 1

        result = [{"skill": s, "count": c} for s, c in skill_counter.most_common(ENTITY_SKILL_LIMIT)]
        _entity_skills_cache[cache_key] = (now, result)
        return result

    def fetch_skill_heatmap(
        self,
        companies: list[str],
        skills: list[str],
    ) -> dict[str, dict[str, int]]:
        """Return exact job counts for (company × skill) intersections.

        Bypasses ENTITY_SKILL_LIMIT so niche user skills are not dropped.
        """
        matrix: dict[str, dict[str, int]] = {c: {s: 0 for s in skills} for c in companies}
        if not companies or not skills:
            return matrix

        cache_key = (frozenset(companies), frozenset(skills))
        now = time.monotonic()
        cached = _heatmap_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _ANALYTICS_TTL:
            return cached[1]

        job_rows = fetch_all_rows(
            self._db,
            table="jobs",
            columns="job_id, company_name",
            query_builder=lambda q: q.in_("company_name", companies),
        )
        job_company: dict[str, str] = {
            r["job_id"]: r["company_name"]
            for r in job_rows
            if r.get("job_id") and r.get("company_name")
        }
        if not job_company:
            return matrix

        skill_rows = fetch_job_skill_rows_for_ids(
            self._db,
            list(job_company.keys()),
            columns="job_id, skills(taxonomy_key, display_name)",
        )
        skill_lower_map = {s.strip().lower(): s for s in skills}
        for row in skill_rows:
            job_id = row.get("job_id")
            skill_data = row.get("skills") or {}
            company = job_company.get(job_id)
            if not company:
                continue
            key = (skill_data.get("display_name") or skill_data.get("taxonomy_key") or "").strip().lower()
            canonical = skill_lower_map.get(key)
            if canonical:
                matrix[company][canonical] += 1

        _heatmap_cache[cache_key] = (time.monotonic(), matrix)
        return matrix

    def fetch_new_role_skill_counts(
        self,
        companies: list[str],
        skills: list[str],
    ) -> dict[str, dict[str, int]]:
        """New-this-week (company × skill) role counts — the gap-alert signal (S3).

        Same (company × skill) matrix as fetch_skill_heatmap but restricted to
        jobs whose first_seen is within the last 7 days — the honest 'posted N new
        {skill} roles this week' number behind the /intel gap-alert strip. Cached
        _PULSE_TTL (tracks the same daily-scrape cadence as pulse).
        """
        matrix: dict[str, dict[str, int]] = {c: {s: 0 for s in skills} for c in companies}
        if not companies or not skills:
            return matrix

        cache_key = (frozenset(companies), frozenset(skills))
        now = time.monotonic()
        cached = _gap_signal_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _PULSE_TTL:
            return cached[1]

        week_marker = marker(datetime.now(timezone.utc).date() - timedelta(days=7))
        job_rows = fetch_all_rows(
            self._db,
            table="jobs",
            columns="job_id, company_name",
            query_builder=lambda q: q.in_("company_name", companies).gte("first_seen", week_marker),
        )
        job_company: dict[str, str] = {
            r["job_id"]: r["company_name"]
            for r in job_rows
            if r.get("job_id") and r.get("company_name")
        }
        if not job_company:
            _gap_signal_cache[cache_key] = (time.monotonic(), matrix)
            return matrix

        skill_rows = fetch_job_skill_rows_for_ids(
            self._db,
            list(job_company.keys()),
            columns="job_id, skills(taxonomy_key, display_name)",
        )
        skill_lower_map = {s.strip().lower(): s for s in skills}
        for row in skill_rows:
            job_id = row.get("job_id")
            skill_data = row.get("skills") or {}
            company = job_company.get(job_id)
            if not company:
                continue
            key = (skill_data.get("display_name") or skill_data.get("taxonomy_key") or "").strip().lower()
            canonical = skill_lower_map.get(key)
            if canonical:
                matrix[company][canonical] += 1

        _gap_signal_cache[cache_key] = (time.monotonic(), matrix)
        return matrix

    def fetch_indexable_companies(self) -> list[dict[str, Any]]:
        """Companies whose /companies/{name} page renders real content — i.e.
        has >=1 job passing the SAME live filter the detail page uses
        (``is_active AND listing_confidence='active'``). This is the SEO-indexing
        allowlist: the sitemap emits only these, and the detail page noindexes
        itself when it falls out (see app/companies/[slug]/page.tsx). A company
        with only delisted/unverified rows is a thin shell Google crawls then
        drops as "Crawled - currently not indexed" — omitting it protects crawl
        budget for the pages that earn indexing.

        ONE grouped read (``indexable_companies`` RPC). Shared across every
        replica via `shared_cache` (ARCHITECTURE_READ_PATH.md S3) — fresh for
        `_INDEXABLE_TTL`, then served stale immediately for another
        `_INDEXABLE_TTL` while ONE replica refreshes in the background, so a
        TTL expiry is never a stampede of every replica recomputing at once.

        It used to page every matching row out at 1,000 per request and count
        them here — 11,208 rows in 12 OFFSET round trips to produce 185. OFFSET
        re-scans what it skips, so the last page cost 1,343 ms on its own and
        the endpoint spiked to 9-12s; the GROUP BY answered in ~350 ms.

        The GROUP BY was still a full scan of the `jobs` heap — measured
        2026-08-25 at **706ms / 12,654 buffers as service_role** and
        **3,257ms / 13,054 as anon**, to produce 232 rows. That is 45% of a
        224MB `shared_buffers` per call, and it is what the correlated
        multi-route windows on 20 and 24 August were queued behind
        (ARCHITECTURE_READ_PATH.md S16). Caching a heap scan does not stop the
        heap scan, it only makes it less frequent — which is why the alert
        range was 2,870-9,590ms rather than constant.

        Migration `20260825110000` moved it to the `company_directory` Tier-0
        snapshot: **1.28ms / 493 buffers**, same 232 rows in the same order.
        Grouping/ordering live in the function and match what this loop did.
        A cold miss with no stale value to fall back on propagates APIError to
        the caller, same as before this cache moved to shared_cache.
        """

        def _compute() -> list[dict[str, Any]]:
            rows = self._admin_db.rpc("indexable_companies", {}).execute().data or []
            return [
                {"name": name, "active_count": int(r.get("active_count") or 0)}
                for r in rows
                if (name := (r.get("name") or "").strip())
            ]

        # A stale entry is returned by shared_cache before this can raise. With
        # no last-known-good value, propagate the cold-cache failure so the
        # public route can identify it as unavailable rather than inventing an
        # empty directory.
        return shared_cache.get_or_compute(
            "indexable_companies",
            _compute,
            ttl_seconds=_INDEXABLE_TTL,
            stale_seconds=_INDEXABLE_TTL,
        )

    def fetch_skill_heatmap_row(
        self,
        company: str,
        skills: list[str],
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
    ) -> dict[str, int]:
        """Single-company heatmap row. Filters by skill_id at DB level — avoids fetching all skills.

        Replaces the multi-company fetch_skill_heatmap for per-row incremental loading.
        Runs ~10-50× faster on first hit; subsequent hits are memory-cached.
        """
        result: dict[str, int] = {s: 0 for s in skills}
        if not company or not skills:
            return result

        cache_key = (company, frozenset(skills), location_city, location_country, location_mode)
        now = time.monotonic()
        cached = _heatmap_row_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _ANALYTICS_TTL:
            return cached[1]

        # Resolve display_names → skill IDs (module-level permanent cache; skills table is static).
        uncached_names = [s for s in skills if s.lower() not in _skill_name_to_id_cache]
        if uncached_names:
            rows = self._db.table("skills").select("id, display_name").in_("display_name", uncached_names).execute()
            for row in (rows.data or []):
                if row.get("id") and row.get("display_name"):
                    _skill_name_to_id_cache[row["display_name"].lower()] = int(row["id"])

        skill_id_to_name: dict[int, str] = {
            _skill_name_to_id_cache[s.lower()]: s
            for s in skills
            if s.lower() in _skill_name_to_id_cache
        }
        if not skill_id_to_name:
            _heatmap_row_cache[cache_key] = (time.monotonic(), result)
            return result

        skill_id_list = list(skill_id_to_name.keys())

        # Fetch job_ids for this company, with optional location filters.
        def _job_query(q):  # type: ignore[return]
            q = q.eq("company_name", company)
            if location_city:
                q = q.eq("location_city", location_city)
            if location_country:
                q = q.eq("location_country", location_country)
            if location_mode:
                q = q.eq("location_mode", location_mode)
            return q

        job_rows = fetch_all_rows(
            self._db,
            table="jobs",
            columns="job_id",
            query_builder=_job_query,
        )
        job_ids = [r["job_id"] for r in job_rows if r.get("job_id")]
        if not job_ids:
            _heatmap_row_cache[cache_key] = (time.monotonic(), result)
            return result

        # Query job_skills with BOTH job_id and skill_id filters — returns only the 8 relevant skills.
        _CHUNK = 200
        for i in range(0, len(job_ids), _CHUNK):
            chunk = job_ids[i:i + _CHUNK]
            rows = (
                self._db.table("job_skills")
                .select("skill_id")
                .in_("job_id", chunk)
                .in_("skill_id", skill_id_list)
                .execute()
            )
            for row in (rows.data or []):
                sid = row.get("skill_id")
                if sid is not None:
                    name = skill_id_to_name.get(int(sid))
                    if name:
                        result[name] = result.get(name, 0) + 1

        _heatmap_row_cache[cache_key] = (time.monotonic(), result)
        return result

    def list_jobs_at_company(
        self, company: str, *, limit: int = 6, location_country: str | None = None,
    ) -> list[dict[str, Any]]:
        """Latest N live roles at a company.

        Public-surface read for the /intel Open Roles panel. No skill filter
        (use search_jobs_by_filters for skill-scoped reads). When a country filter
        is active on /intel, scope here too so both panels agree. 24h cache keyed
        on (company, country, limit) — reuses _search_cache shape, sentinel skill ''.

        Live only, and walked through `idx_jobs_live_company_first_seen`. It had
        neither: the panel titled "Open roles" listed closed ones, and a LIMIT
        with no index behind its ORDER BY still sorts every row the company
        has — 17,844 for Axis Bank, 10.6s, past the 8s PostgREST timeout
        (`capacity_503:upstream.read_timeout`, 2026-10-01).
        """
        company_name = (company or "").strip()
        if not company_name:
            return []
        country = _norm_filter(location_country)
        scoped_limit = max(1, min(50, int(limit)))
        cache_key = (company_name, "", None, country, None, None, 1, scoped_limit)
        now = time.monotonic()
        cached = _search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _SEARCH_TTL:
            return list(cached[1]["rows"])
        try:
            query = live_only(
                self._admin_db
                .table("jobs")
                .select(
                    "job_id, job_title, company_name, location, location_raw, "
                    "location_city, location_country, location_mode, location_quality, "
                    "date_posted, first_seen"
                )
                .eq("company_name", company_name)
            )
            if country:
                query = query.eq("location_country", country)
            result = (
                query
                .order("first_seen", desc=True)
                .limit(scoped_limit)
                .execute()
            )
        except APIError:
            return list(cached[1]["rows"]) if cached else []
        rows = result.data or []
        for row in rows:
            _hydrate_location_fields(row)
        _search_cache[cache_key] = (now, {"rows": rows})
        return rows

    def list_top_companies_at(
        self,
        *,
        industry: str | None = None,
        city: str | None = None,
        limit: int = 8,
        sort_by: Literal["roles", "discovered"] = "roles",
    ) -> list[dict[str, Any]]:
        """Top companies hiring within an industry group or a city.

        Powers the /intel Industries/Cities right panel (Q1=B) and the Jobs rail's
        Company Signals. The grouping happens in the DB (`top_companies_at`), and
        it has to: this used to select every job row for the scope and count them
        here, which meant no liveness filter, no `.limit()`, and therefore an
        answer assembled from PostgREST's silent 1,000-row page. Bengaluru holds
        22,336 rows, so the panel reported a 4.5% sample as the market — Accenture
        as 144 open roles against a real 1,051, Adobe as 12 against 101 — and the
        page is physical heap order, so the numbers moved on their own whenever
        the verifier sweep rewrote rows. **The scope travels as the scope; the
        count comes back counted.**

        24h in-process cache keyed on (kind, value, sort, limit). Mirrors the
        list_jobs_at_company read pattern (admin_db, APIError → cached/[]).
        """
        if industry:
            kind, value = "industry", _norm_filter(industry)
        else:
            # Canonicalize the freeform city label the same way the feed/movers do
            # (normalize_location). The user's saved label
            # ("Bangalore") must hit the canonical DB city ("Bengaluru") or this
            # exact-match eq returns 0 and trending silently empties.
            raw_city = _norm_filter(city)
            kind, value = "city", (normalize_location(raw_city).location_city or raw_city) if raw_city else None
        if not value:
            return []
        scoped_limit = max(1, min(20, int(limit)))
        # The function still matches the retired crawler token. Callers say
        # discovered; the argument is that token so the order does not change.
        order = SEED_COLUMN if sort_by == "discovered" else "roles"
        cache_key = (f"__companies_at_{kind}_{order}__", value, None, None, None, None, 1, scoped_limit)
        now = time.monotonic()
        cached = _search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _SEARCH_TTL:
            return list(cached[1]["rows"])
        try:
            from app.repositories.live_list import top_companies

            counted = top_companies(
                self._admin_db, kind=kind, value=value, limit=scoped_limit, sort=order,
            )
        except APIError:
            return list(cached[1]["rows"]) if cached else []

        rows: list[dict[str, Any]] = []
        for r in counted:
            company = (r.get("company_name") or "").strip()
            if not company:
                continue
            seen_dt = _day_start(r.get("max_seen"))
            rows.append({
                "company_name": company,
                "open_count": int(r.get("open_count") or 0),
                "location_country": (r.get("location_country") or "").strip() or None,
                "last_seen_at": seen_dt.isoformat() if seen_dt is not None else None,
            })
        _search_cache[cache_key] = (now, {"rows": rows})
        return rows

    def global_job_search(self, q: str, *, limit: int = 12) -> list[dict[str, Any]]:
        """Intent-aware public search across real job rows.

        Public ⌘K/live-data surface. Natural user phrases such as
        "post MBA roles in Gurugram" are expanded into a small set of role and
        location terms, then ranked locally from real rows. This keeps the
        surface forgiving without fabricating any jobs.
        """
        term = " ".join((q or "").split())
        if len(term) < 2:
            return []
        scoped_limit = max(1, min(50, int(limit)))
        cache_key = ("__global__", term.lower(), None, None, None, None, 1, scoped_limit)
        now = time.monotonic()
        cached = _search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < 60:
            return list(cached[1]["rows"])
        terms = _global_search_terms(term) or [term.casefold()]
        location_terms = _global_search_location_terms(term)
        location_term_set = set(location_terms)
        role_terms = [search_term for search_term in terms if search_term not in location_term_set]
        # Matching runs against `job_search_index` — the same five fields
        # concatenated into one narrow row — then joins back to `jobs` by PK for
        # only the surviving window. The previous shape was a five-column ILIKE
        # OR over `jobs` itself, which had to fetch every match (16,364 rows /
        # 10,840 heap blocks of a 563MB table for "engineer") purely to sort by
        # first_seen and keep 96. Measured on prod: 4,284ms -> 177ms, and rare
        # terms 12,415ms -> 22ms. The candidate window is unchanged — the newest
        # N matches — and `_global_search_rank` below still does the ranking.
        try:
            result = self._admin_db.rpc(
                "search_jobs_global",
                {"p_terms": terms, "p_limit": max(scoped_limit * 8, 50)},
            ).execute()
        except APIError:
            return list(cached[1]["rows"]) if cached else []
        candidate_rows = [
            row for row in (result.data or [])
            if _global_search_rank(row, terms) > 0
        ]
        if location_terms:
            location_rows = [
                row for row in candidate_rows
                if _global_search_location_match(row, location_terms)
                and (not role_terms or _global_search_rank(row, role_terms) > 0)
            ]
            rows = location_rows or [
                row for row in candidate_rows
                if not role_terms or _global_search_rank(row, role_terms) > 0
            ]
        else:
            rows = candidate_rows
        rows = sorted(
            rows,
            key=lambda row: (
                _global_search_rank(row, terms),
                str(row.get("first_seen") or ""),
            ),
            reverse=True,
        )[:scoped_limit]
        for row in rows:
            _hydrate_location_fields(row)
        _search_cache[cache_key] = (now, {"rows": rows})
        return rows

    def live_job_search(
        self,
        role: str,
        *,
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
        any_word: bool = False,
        limit: int = _LIVE_SEARCH_WINDOW // 2,
    ) -> list[dict[str, Any]]:
        """Live roles for a role in a place, best-ranked first (`search_live_jobs`).

        Not `global_job_search`: that takes the newest matches of ANY word
        nationally, and a place filtered after that window misses the place —
        "data analyst" + Mumbai read four days of national rows and found none
        while Mumbai had five live ones. Here the place, the mode and liveness
        are in SQL ahead of the window, and every role word must match unless
        `any_word`. A title holding the whole role ranks first.
        """
        role_term = " ".join((role or "").split())
        terms = _global_search_terms(role_term) if len(role_term) >= 2 else []
        if not terms:
            return []
        bounded = max(1, min(_LIVE_SEARCH_WINDOW, int(limit)))
        mode = _norm_filter(location_mode)
        cache_key = (
            "__live__", role_term.lower(), _norm_filter(location_city),
            _norm_filter(location_country), mode, any_word, 1, bounded,
        )
        now = time.monotonic()
        cached = _search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < 60:
            return list(cached[1]["rows"])
        rows = self._admin_db.rpc(
            "search_live_jobs",
            {
                "p_terms": terms,
                "p_cities": _place_patterns(location_city, kind="city"),
                # With a city named, "india" would match nearly every row and buy
                # no selectivity (Bengaluru 83ms → 699ms with it); the country is
                # still checked exactly by `_matches_location_filters`.
                "p_countries": None if location_city else _place_patterns(location_country, kind="country"),
                "p_mode": mode,
                "p_match_all": not any_word,
                "p_limit": _LIVE_SEARCH_WINDOW,
            },
        ).execute().data or []
        phrase = role_term.casefold()
        ranked = sorted(
            rows,
            key=lambda row: (_live_search_rank(row, terms, phrase), str(row.get("first_seen") or "")),
            reverse=True,
        )[:bounded]
        for row in ranked:
            _hydrate_location_fields(row)
        _search_cache[cache_key] = (now, {"rows": ranked})
        return ranked

    def live_title_phrases(self, phrases: tuple[str, ...], *, limit: int = 500) -> list[dict[str, Any]]:
        """Live jobs whose title holds any ONE of `phrases` whole (the role door).

        Not `live_job_search`: that splits a role into words and wants all of
        them, so "product manager" also finds "Manager, Product Marketing". A
        door role is a list of phrases a title must contain as written. Newest
        first; the caller decides the order a person sees.
        """
        terms = [" ".join(p.split()) for p in phrases if p and p.strip()]
        if not terms:
            return []
        rows = self._admin_db.rpc(
            "search_live_jobs",
            {
                "p_terms": terms,
                "p_cities": None,
                "p_countries": None,
                "p_mode": None,
                "p_match_all": False,
                "p_limit": max(1, min(500, int(limit))),
            },
        ).execute().data or []
        for row in rows:
            _hydrate_location_fields(row)
        return sorted(rows, key=lambda row: int(row.get("first_seen") or 0), reverse=True)

    def live_at_company(self, company: str, words: str = "", *, limit: int = 60) -> list[dict[str, Any]]:
        """One company's live jobs, the ones matching more of `words` first (`search_company_jobs`).

        `company` is a name as `search_companies` returns it. `live_job_search`
        cannot answer this: it reads titles, so a company's name is a title word
        there and brings back other companies. No match for the words is an empty
        list, never the company's other jobs: the caller says which it is showing.
        """
        name = (company or "").strip()
        if not name:
            return []
        terms = [term for term in _global_search_terms(words or "") if term not in name.casefold()]
        rows = self._admin_db.rpc(
            "search_company_jobs", {"p_company": name, "p_terms": terms or None, "p_limit": limit}
        ).execute().data or []
        for row in rows:
            _hydrate_location_fields(row)
        return rows

    def ids_with_description(self, job_ids: list[str]) -> set[str]:
        """Which of these listings carry a description (`job_search_index.has_jd`,
        the `listing_description` rule). By id, so it reads only what is asked."""
        if not job_ids:
            return set()
        rows = (
            self._admin_db.table("job_search_index")
            .select("job_id")
            .in_("job_id", job_ids)
            .eq("has_jd", True)
            .execute()
        ).data or []
        return {str(row["job_id"]) for row in rows}

    def apply_links(self, job_ids: list[str]) -> dict[str, str]:
        """The company's own page for each of these listings that has one."""
        if not job_ids:
            return {}
        rows = (
            self._admin_db.table("jobs").select("job_id, apply_url").in_("job_id", job_ids).execute()
        ).data or []
        return {str(row["job_id"]): row["apply_url"] for row in rows if str(row.get("apply_url") or "").startswith("http")}

    def public_job_query(
        self,
        *,
        role: str,
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        """Public NL job search (#33 job-gen) and the MCP's `myro_search_jobs`
        → REAL live openings only.

        A ladder that keeps the role before the place and the place before a
        loose read of the role: every role word in the place; every word
        anywhere (relaxed "location"); any one word in the place; any one word
        anywhere. Each rung adds only rows the rungs above did not find, below
        them, and the ladder stops at three rows (#33 Q3 thin-market) — so the
        one Morgan Stanley "Investment Banking Analyst" in Mumbai stays first
        instead of being replaced by 60 newer Mumbai banking rows.
        `_matches_location_filters` decides each row's place exactly. Never
        fabricates — every returned card is a real `jobs` row.
        """
        place = {
            "location_city": location_city,
            "location_country": location_country,
            "location_mode": location_mode,
        }
        has_loc = any(place.values())
        # (any one word?, in the place?)
        rungs = (
            [(False, True), (False, False), (True, True), (True, False)]
            if has_loc
            else [(False, False), (True, False)]
        )
        chosen: list[dict[str, Any]] = []
        seen: set[str] = set()
        relaxed: list[str] = []
        for any_word, in_place in rungs:
            found = self.live_job_search(role, any_word=any_word, **(place if in_place else {}))
            if in_place:
                found = [r for r in found if _matches_location_filters(r, **place)]
            new = [r for r in found if r["job_id"] not in seen]
            if new and has_loc and not in_place:
                relaxed = ["location"]
            chosen += new
            seen.update(r["job_id"] for r in new)
            if len(chosen) >= _MIN_PUBLIC_RESULTS:
                break

        bounded = max(1, min(24, int(limit)))
        return {
            "rows": chosen[:bounded],
            "total": len(chosen),
            "relaxed": relaxed,
        }

    def search_companies(self, q: str, limit: int = 10) -> list[str]:
        search_term = " ".join(q.split())
        if not search_term:
            return []

        scoped_limit = _bounded_company_search_limit(limit)
        cache_key = (search_term.lower(), scoped_limit)
        now = time.monotonic()
        cached = _company_search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _COMPANY_SEARCH_TTL:
            return list(cached[1])

        try:
            result = self._db.rpc(
                _COMPANY_SEARCH_RPC,
                {"search_term": search_term, "result_limit": scoped_limit},
            ).execute()
        except APIError as exc:
            if cached is not None:
                return list(cached[1])
            raise CompanySearchUnavailable("company search unavailable") from exc

        seen: set[str] = set()
        companies: list[str] = []
        for row in result.data or []:
            name = (row.get("company_name") or "").strip()
            if name and name not in seen:
                seen.add(name)
                companies.append(name)
                if len(companies) >= scoped_limit:
                    break
        _company_search_cache[cache_key] = (now, companies)
        return companies

    def search_jobs_by_filters(
        self,
        company: str,
        skill: str,
        *,
        role_domain: str | None = None,
        location_city: str | None = None,
        location_country: str | None = None,
        location_mode: str | None = None,
        page: int = 1,
        page_size: int = SKILL_DRILL_DEFAULT_PAGE_SIZE,
    ) -> dict[str, Any]:
        scoped_page = _bounded_page(page)
        scoped_page_size = _bounded_page_size(page_size)
        skill_lower = skill.strip().lower()

        cache_key = (company, skill_lower, role_domain, location_city, location_country, location_mode, scoped_page, scoped_page_size)
        now = time.monotonic()
        cached = _search_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _SEARCH_TTL:
            return cached[1]

        def _query_builder(query: Any) -> Any:
            query = query.eq("company_name", company)
            if role_domain:
                query = query.eq("role_domain", role_domain)
            return query

        rows = fetch_all_rows(
            self._db,
            table="jobs",
            columns=(
                "job_id, job_title, company_name, job_description, "
                "location, location_raw, location_city, location_country, location_mode, location_quality, locations, location_states"
            ),
            query_builder=_query_builder,
        )

        if not rows:
            return {
                "rows": [],
                "available_total": 0,
                "returned_total": 0,
                "page": scoped_page,
                "page_size": scoped_page_size,
                "has_next_page": False,
            }

        for row in rows:
            _hydrate_location_fields(row)

        filtered_rows = rows
        if skill_lower:
            candidate_ids = {row["job_id"] for row in rows}
            # Use chunked path (not RPC) so display_name is available.
            # Entity skills panel shows display_name; match against both fields for resilience.
            sk_rows = fetch_job_skill_rows_for_ids(
                self._db,
                list(candidate_ids),
                columns="job_id, skills(taxonomy_key, display_name)",
            )
            matching_ids = {
                row["job_id"]
                for row in sk_rows
                if skill_lower in (
                    ((row.get("skills") or {}).get("taxonomy_key") or "").strip().lower(),
                    ((row.get("skills") or {}).get("display_name") or "").strip().lower(),
                )
            }
            filtered_rows = [row for row in rows if row["job_id"] in matching_ids]

        filtered_rows = [
            row
            for row in filtered_rows
            if _matches_location_filters(
                row,
                location_city=location_city,
                location_country=location_country,
                location_mode=location_mode,
            )
        ]
        filtered_rows = sorted(filtered_rows, key=lambda row: str(row.get("job_id") or ""))
        available_total = len(filtered_rows)
        start = (scoped_page - 1) * scoped_page_size
        end = start + scoped_page_size
        page_rows = filtered_rows[start:end] if start < available_total else []
        returned_total = len(page_rows)

        result = {
            "rows": page_rows,
            "available_total": available_total,
            "returned_total": returned_total,
            "page": scoped_page,
            "page_size": scoped_page_size,
            "has_next_page": (start + returned_total) < available_total,
        }
        _search_cache[cache_key] = (time.monotonic(), result)
        return result

    # ── authed /market browse feed ──────────────────────────────────────────────

    _FEED_COLUMNS = (
        # J0 card truth only. The full JD averages several KB and is fetched by
        # the detail endpoint after explicit user intent; pulling it for the
        # 500-row personal candidate pool dominated feed transfer and JSON
        # decoding, then saturated every other read during a browsing burst.
        "job_id, job_title, company_name, role_key, openings, "
        "location, location_raw, location_city, location_country, location_mode, location_quality, locations, location_states, "
        "role_domain, career_band, industry, industry_group, apply_url, "
        "seniority_level, min_years_experience, max_years_experience, "
        f"main_skills, role_family, {HOSTED_COLUMNS}, {CARD_COLUMNS}"
    )

    @staticmethod
    def _feed_shape_row(
        row: dict[str, Any],
        user_skill_keys: set[str] | None,
        target_families: set[str] | None = None,
    ) -> dict[str, Any]:
        _hydrate_location_fields(row)
        raw_skills = [s.strip() for s in (row.get("main_skills") or []) if s and s.strip()]
        skills = raw_skills[:5]
        # Which of THIS job's skills the user's CV covers — by display name, so the
        # card can mark each chip ✓matched / ✗missing (T3-1). The frontend derives
        # "missing" as the shown skills not in this set; we keep the count too for
        # the fit pill.
        matched_skills: list[str] = []
        if user_skill_keys:
            matched_skills = [s for s in raw_skills if s.lower() in user_skill_keys]
        matched = len(matched_skills)
        role_match = _role_match_score(row.get("role_family"), target_families or set())
        when = listing_time(row, now=datetime.now(timezone.utc))
        return {
            "job_id": row.get("job_id"),
            "job_title": row.get("job_title") or "",
            "company_name": row.get("company_name"),
            "job_description": row.get("job_description"),
            "location": row.get("location"),
            "location_city": row.get("location_city"),
            "location_country": row.get("location_country"),
            "location_mode": row.get("location_mode"),
            "location_quality": row.get("location_quality"),
            "locations": [c for c in (row.get("locations") or []) if c and c.strip()],
            "role_domain": row.get("role_domain"),
            # The family the user's own target roles are expressed in, so the
            # role chips on /market can narrow the list they are looking at.
            "role_family": row.get("role_family"),
            "career_band": career_band_for_job(row) or None,
            "seniority_level": seniority_for_job(row) or None,
            "min_years_experience": row.get("min_years_experience"),
            "max_years_experience": row.get("max_years_experience"),
            "industry": row.get("industry_group") or row.get("industry"),
            "source_url": row.get("apply_url"),
            **when.card(),
            "is_active": bool(row.get("is_active", True)),
            "listing_confidence": row.get("listing_confidence"),
            "last_verified_live_at": row.get("last_verified_live_at"),
            "skills": skills,
            "matched_skills": matched_skills,
            "matched_skill_count": matched,
            "target_role_match": role_match,
            **hosted_fields(row),
        }

    #: How many jobs `shortlist_jobs` returns by default. Partner alerts read it.
    #: The authed /market list is `matching/published_list` and has no cap.
    SHORTLIST_SIZE = 40

    def shortlist_jobs(
        self,
        user_id: str,
        *,
        skill_keys: set[str] | None = None,
        target_roles: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Deterministic retrieval: the jobs this person should see, no LLM.

        Partner alerts ride it. The authed /market list does not — since
        2026-09-26 it is what the career-ops judge kept (`published_list`).

        Replaced `feed_jobs`, which sampled 500 rows ordered by a date 88% of the
        corpus shared and filtered them for the user afterwards. One user's whole
        feed measured 34 jobs out of 38,824 and her Match Quality recall was 0%.
        `candidates_for_user` filters the WHOLE corpus per user first and ranks
        what survives; the measurements are in ARCHITECTURE_READ_PATH §20.

        Two reads: the RPC decides WHICH jobs, then one `in_` fetches the card
        columns for the forty it named. The RPC also drops what the user already
        saved or skipped, so no exclusion set crosses the wire.

        The RPC's score is skill overlap and freshness. The direction term is
        applied here, from `direction_fit.grade` on `main_skills` already on
        those rows, against the direction vocabulary already on the labels
        snapshot. `on_direction` on the card is that grade. The RPC's own
        `on_direction` column is null on purpose — it used to be
        `role_family` equality, which is recall, not a verdict.

        Each row carries WHY it is here — `on_direction`, `matched_skill_count`,
        `checked_recently` — because a list of forty that cannot say why is
        indistinguishable from a list of forty that was not chosen.
        """
        size = self.SHORTLIST_SIZE if limit is None else max(0, limit)
        if size == 0:
            return []
        try:
            picks = (
                self._db.rpc(
                    "candidates_for_user",
                    {"p_user_id": user_id, "p_limit": size},
                ).execute()
            ).data or []
        except APIError:
            _log.warning("metric shortlist.rpc_failed user=%s", user_id)
            return []
        if not picks:
            return []

        by_pick = {str(p["job_id"]): p for p in picks if p.get("job_id")}
        order = [str(p["job_id"]) for p in picks if p.get("job_id")]
        try:
            rows = (
                self._db.table("jobs")
                .select(self._FEED_COLUMNS)
                .in_("job_id", order)
                .execute()
            ).data or []
        except APIError:
            _log.warning("metric shortlist.cards_failed user=%s", user_id)
            return []

        families = _target_families(target_roles)
        by_row = {str(row.get("job_id")): row for row in rows if row.get("job_id")}
        graded = self._grade_shortlist(list(by_row.values()), families)
        shaped: dict[str, dict[str, Any]] = {}
        # Score descending, and the RPC's own order on a tie. The `in_` fetch
        # has no ORDER BY; dropping the index would replace the retrieval order
        # with whatever order the table read happened to return.
        ranked: list[tuple[float, int, str]] = []
        for index, jid in enumerate(order):
            row = by_row.get(jid)
            if row is None:
                continue
            card = self._feed_shape_row(row, skill_keys, families)
            pick = by_pick.get(jid) or {}
            fit = graded.get(jid)
            card["on_direction"] = bool(fit is not None and fit.is_on_direction)
            card["level_stated"] = bool(pick.get("level_stated"))
            card["checked_recently"] = bool(pick.get("checked_recently"))
            shaped[jid] = card
            score = float(pick.get("score") or 0)
            boost = _DIRECTION_RANK if card["on_direction"] else 0
            ranked.append((-(score + boost), index, jid))
        ranked.sort()
        return [shaped[jid] for _, _, jid in ranked]

    def _grade_shortlist(
        self, rows: list[dict[str, Any]], families: set[str]
    ) -> dict[str, Any]:
        """Grade the rows already fetched. Empty when the direction cannot be read.

        An unreadable vocabulary grades every job unknown, which leaves the
        RPC's order untouched and tags nothing. Losing the direction is a worse
        answer than raising on the one read a user waits on.
        """
        from app.repositories.role_families import RoleFamiliesRepository
        from app.services.matching import direction_fit

        names = sorted(families)
        if not names or not rows:
            return {}
        try:
            core = RoleFamiliesRepository(self._db).core_skills(names)
        except APIError:
            _log.warning("metric shortlist.direction_vocabulary_failed")
            return {}
        return direction_fit.grade_all(
            rows, direction_fit.vocabulary(core, names), skills_key="main_skills"
        )

    def user_skill_keys(self, user_id: str) -> set[str]:
        """Lowercased taxonomy_key + display_name set for the user's CV skills.

        Cached per user on a short TTL: every feed call needs this set, but CV
        skills only change on edit/re-upload, so the user_skills round-trip is
        pure waste on repeat browses.
        """
        now = time.monotonic()
        cached = _user_skill_keys_cache.get(user_id)
        if cached is not None and (now - cached[0]) < _USER_SKILL_KEYS_TTL:
            return set(cached[1])
        keys: set[str] = set()
        for row in self.get_user_skills_with_taxonomy(user_id):
            sk = row.get("skills") or {}
            for field in ("taxonomy_key", "display_name"):
                val = (sk.get(field) or "").strip().lower()
                if val:
                    keys.add(val)
        _user_skill_keys_cache[user_id] = (now, sorted(keys))
        return keys

    def get_feed_context(self) -> dict[str, Any]:
        """All current-user state required before the J0 feed query, in one RPC."""
        result = self._db.rpc("current_user_feed_context", {}).execute()
        data = result.data or {}
        if isinstance(data, list):
            data = data[0] if data else {}
        profile = data.get("eligibility_profile") or {}
        return {
            "skill_keys": {
                str(value) for value in (data.get("skill_keys") or []) if value
            },
            "target_roles": data.get("target_roles") or [],
            "dismissed": data.get("dismissed_job_ids") or [],
            "saved": data.get("saved_job_ids") or [],
            "location_prefs": data.get("target_locations") or [],
            "location_countries": data.get("target_location_countries") or [],
            "eligibility": {
                "target_career_band": career_band_for_profile(profile) or None,
                "explored_career_bands": profile.get("explored_career_bands") or [],
                "target_seniority": target_seniority_for_profile(profile),
            },
        }

    def record_recommendation_exposures(
        self,
        user_id: str,
        rows: list[dict[str, Any]],
        *,
        surface: str,
    ) -> int:
        """Best-effort ledger of jobs returned on a recommendation surface."""
        if surface not in {
            "dashboard", "market", "collections", "agent_pick",
            "notification", "other",
        }:
            raise ValueError(f"Unsupported recommendation surface: {surface}")
        payload: list[dict[str, Any]] = []
        for position, row in enumerate(rows, start=1):
            job = row.get("jobs") or row
            if not is_live(job):
                continue
            job_id = str(row.get("job_id") or job.get("job_id") or "")
            if not job_id:
                continue
            match_id = row.get("id")
            payload.append(
                {
                    "user_id": user_id,
                    "job_id": job_id,
                    "surface": surface,
                    "confidence_at_show": "active",
                    "verified_live_at": job.get("last_verified_live_at"),
                    "match_id": match_id if isinstance(match_id, int) else None,
                    "metadata": {"position": position},
                }
            )
        if not payload:
            return 0
        # A reload or a multi-replica cache miss can return the same page many
        # times together. One exposure window is enough to preserve "shown"
        # truth and verifier priority; duplicate inserts only multiply writes
        # and trigger work after the response. Sort ids so page-order jitter
        # does not defeat the claim.
        exposure_key = ":".join(
            ["job_exposure", user_id, surface]
            + sorted(row["job_id"] for row in payload)
        )
        if not debounce.claim(exposure_key, ttl_seconds=60):
            return 0
        try:
            self._admin_db.table("job_recommendation_exposures").insert(
                payload
            ).execute()
        except APIError as exc:
            _log.warning("metric job_exposure.write_failed rows=%d error=%s", len(payload), exc)
            return 0
        return len(payload)

    def passed_on_cleared_at(self, user_id: str) -> str | None:
        """When this user last asked to see their passed-on directions again."""
        row = safe_read(
            self._db.table("user_profiles")
            .select("passed_on_cleared_at")
            .eq("id", user_id)
            .maybe_single(),
            default=None,
            context="passed_on_cleared_at",
        )
        return (row or {}).get("passed_on_cleared_at")

    def passed_on_directions(self, user_id: str) -> list[str]:
        """What the pick gate last stopped choosing for this user. One read by
        primary key; the rule that produced it lives in `matching/passed_on`."""
        row = safe_read(
            self._db.table("user_profiles")
            .select("passed_on_directions")
            .eq("id", user_id)
            .maybe_single(),
            default=None,
            context="passed_on_directions",
        )
        return [str(f) for f in ((row or {}).get("passed_on_directions") or [])]

    def set_passed_on_directions(self, user_id: str, families: list[str]) -> None:
        """Record what the pick gate stopped choosing, for the band to name.

        Written by the pick regen alone — the same single-writer rule the other
        derived stamps on this row follow.
        """
        self._db.table("user_profiles").update(
            {"passed_on_directions": families}
        ).eq("id", user_id).execute()

    def clear_passed_on(self, user_id: str) -> None:
        """"Show these again": move the counting window, keep the evidence."""
        self._db.table("user_profiles").update(
            {
                "passed_on_cleared_at": datetime.now(timezone.utc).isoformat(),
                "passed_on_directions": [],
            }
        ).eq("id", user_id).execute()

    def recent_personal_feedback_job_ids(
        self, user_id: str, *, reason_code: str, days: int, limit: int = 200, since: str | None = None
    ) -> list[str]:
        """Jobs this user rejected for one personal reason, newest first.

        Indexed by `idx_job_feedback_events_user_created`. Capped: PostgREST
        truncates a page SILENTLY at 1000 rows, so the bound is stated here
        rather than discovered as a wrong count later — and 200 skips in 90 days
        is already far past the point where the answer stops moving.
        """
        window_start = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        floor = max(window_start, since) if since else window_start
        rows = (
            self._db.table("job_feedback_events")
            .select("job_id, created_at")
            .eq("user_id", user_id)
            .eq("feedback_kind", "personal")
            .eq("reason_code", reason_code)
            .gte("created_at", floor)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
            .data
            or []
        )
        seen: list[str] = []
        for row in rows:
            job_id = str(row.get("job_id") or "")
            if job_id and job_id not in seen:
                seen.append(job_id)
        return seen

    def main_skills_by_ids(self, job_ids: list[str]) -> dict[str, list[str]]:
        """job_id → the skills the listing names. Two columns, nothing else.

        `get_jobs_by_ids` is the full metadata read and rides hot paths; widening
        it to carry an array for one caller would put that payload on every one
        of them.
        """
        if not job_ids:
            return {}
        rows = (
            self._db.table("jobs")
            .select("job_id, main_skills")
            .in_("job_id", job_ids)
            .execute()
            .data
            or []
        )
        return {
            str(row["job_id"]): [str(s) for s in (row.get("main_skills") or [])]
            for row in rows
            if row.get("job_id")
        }

    def user_target_location_countries(self, user_id: str) -> list[str]:
        result = (
            self._db.table("user_profiles")
            .select("target_location_countries")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        return direction.countries((result.data if result else None) or {})

    # ── user skills / demand ───────────────────────────────────────────────────

    def get_user_skills_with_taxonomy(self, user_id: str) -> list[dict[str, Any]]:
        result = (
            self._db.table("user_skills")
            .select("matched_level, skills(taxonomy_key, display_name)")
            .eq("user_id", user_id)
            .execute()
        )
        return result.data or []

    def get_user_skill_demand_snapshot(self, user_id: str) -> list[dict[str, Any]]:
        """
        Return levelled CV + assessed skills with their market demand.

        A quiz clear writes ``skill_assessed_level``; it deliberately does not
        mutate ``user_skills`` or the Main CV. Including that independently
        proven level here makes the existing Skills Refresh proposal able to
        offer an explicit, reviewable CV update after a clear. Scenario and
        observed skills remain outside the numeric demand/ladder rail.

        Shape:
          [
            {
              "skill": "<taxonomy_key>",
              "display_name": "<display_name>",
              "current_level": <int>,
              "proficiency_title": "<title>",
              "job_count_30d": <int>,
              "weighted_demand": <int>,
            },
          ]
        """
        rows = (
            self._db.table("user_skills")
            .select("matched_level, skills(id, taxonomy_key, display_name, practice_mode)")
            .eq("user_id", user_id)
            .execute()
        ).data or []

        assessed_rows = (
            self._db.table("skill_assessed_level")
            .select(
                "assessed_level, "
                "skills(id, taxonomy_key, display_name, practice_mode)"
            )
            .eq("user_id", user_id)
            .execute()
        ).data or []

        # Each skill's two evidence levels, then ONE answer through `level_of`
        # (CONTEXT → Skill Level). This was a hand copy of the rule.
        skills_by_id: dict[int, dict[str, Any]] = {}
        cv_levels: dict[int, int] = {}
        proven_levels: dict[int, int] = {}
        for source, rows_in, column in (
            (cv_levels, rows, "matched_level"),
            (proven_levels, assessed_rows, "assessed_level"),
        ):
            for row in rows_in:
                skill = row.get("skills") or {}
                if (skill.get("practice_mode") or "levelled") != "levelled":
                    continue
                try:
                    skill_id = int(skill.get("id"))
                    value = int(row.get(column) or 0)
                except (TypeError, ValueError):
                    continue
                if not (skill.get("taxonomy_key") or "").strip():
                    continue
                skills_by_id[skill_id] = skill
                source[skill_id] = value

        user_skills_by_id: dict[int, dict[str, Any]] = {}
        for skill_id, skill in skills_by_id.items():
            if skill_id not in cv_levels and proven_levels.get(skill_id, 0) < 1:
                continue
            level, _evidence = level_of(cv_levels.get(skill_id), proven_levels.get(skill_id))
            taxonomy_key = skill["taxonomy_key"].strip()
            user_skills_by_id[skill_id] = {
                "skill": taxonomy_key,
                "display_name": (skill.get("display_name") or taxonomy_key).strip() or taxonomy_key,
                "current_level": level,
                "proficiency_title": level_name(level),
            }

        if not user_skills_by_id:
            return []

        skill_ids = list(user_skills_by_id.keys())
        job_count, weighted_demand = self._job_demand_counts(skill_ids)

        return [
            {
                **skill_meta,
                "job_count_30d": job_count.get(skill_id, 0),
                "weighted_demand": weighted_demand.get(skill_id, 0),
            }
            for skill_id, skill_meta in user_skills_by_id.items()
        ]

    def _job_demand_counts(self, skill_ids: list[int]) -> tuple[dict[int, int], dict[int, int]]:
        """(job_count, weighted_demand) per skill_id via the indexed GROUP BY RPC.

        Never falls back to `fetch_all_rows` over `job_skills`: a statement
        timeout on Micro must fail fast into the 503 handler instead of turning
        into a multi-page PostgREST retry storm that stalls the whole database.
        """
        if not skill_ids:
            return {}, {}
        result = self._db.rpc(
            "count_job_demand_for_skills", {"p_skill_ids": skill_ids}
        ).execute()
        rows = result.data or []
        job_count = {int(r["skill_id"]): int(r["job_count"]) for r in rows}
        weighted = {int(r["skill_id"]): int(r["weighted_demand"]) for r in rows}
        return job_count, weighted

    def get_all_jobs_skills(self) -> list[dict[str, Any]]:
        """Returns job skills from the FK-enforced job_skills join table."""
        return group_job_skill_rows(fetch_job_skill_rows(self._db))

    def candidate_jobs_for_skills(
        self,
        skill_keys: list[str],
        *,
        target_location_countries: list[str] | None = None,
        require_fresh: bool = True,
    ) -> list[dict[str, Any]]:
        """Eligibility-column rows for skill-overlapping jobs.

        One body-encoded RPC. Location and freshness are applied in SQL with
        the same rules the role list uses; `job_is_eligible` still runs in
        Python over these rows.
        """
        return fetch_candidate_jobs(
            self._db,
            skill_keys,
            countries=target_location_countries,
            require_fresh=require_fresh,
        )

    def get_candidate_job_ids_for_skills(
        self,
        skill_keys: list[str],
        *,
        target_location_countries: list[str] | None = None,
        require_fresh: bool = True,
    ) -> list[str]:
        """Job_ids that have at least one skill in skill_keys, filtered by target
        location and (by default) verifier-owned recommendation eligibility.

        target_location_countries: if non-empty, only jobs in one of those
        countries (or remote/hybrid with no country set) are returned. None or
        empty means no location filter.

        require_fresh: compatibility name for the trust gate. When True
        (default), only verifier-active listings reach the pool. A crawler
        marker's age is deliberately ignored. Set False only for callers
        that deliberately want the full history.
        """
        return [
            str(row["job_id"])
            for row in self.candidate_jobs_for_skills(
                skill_keys,
                target_location_countries=target_location_countries,
                require_fresh=require_fresh,
            )
            if row.get("job_id")
        ]

    def filter_job_ids_for_eligibility(
        self,
        job_ids: list[str],
        *,
        profile: dict[str, Any],
        include_stretch: bool = False,
        jobs: list[dict[str, Any]],
    ) -> list[str]:
        """Keep candidate IDs that may enter the Match Run's ranking pool.

        Level is the same rule `/market` applies. `job_is_eligible` admits by
        `stated_range_admits`: the employer's stated `[min, max]` overlaps the
        person's span, and the seniority tag is read only when both bounds are
        null. Held to the SQL by `test_stated_level.py`. Do not invert this by
        having `candidates_for_user` call the Python — a title word overruling
        a stated "2-6 years" is what dropped every NPCI payments role.

        The Match Quality gate measures `/market`, not this pool. A regression
        here does not move that gate.

        `jobs` is the eligibility-column rows already loaded for this pool
        (from `candidate_jobs_for_skills`). Passing ids into `get_jobs_by_ids`
        is how a 6,000-job Match Run threw; this method never refetches.
        """
        if not job_ids:
            return []
        allowed = {
            str(job["job_id"])
            for job in jobs
            if job.get("job_id")
            and job_is_eligible(profile, job, include_stretch=include_stretch)
        }
        return [job_id for job_id in job_ids if job_id in allowed]

    def get_all_job_skill_rows(self, *, job_ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Raw job_skills JOIN skills rows for the matcher. No grouping."""
        return fetch_job_skill_rows(self._db, job_ids=job_ids)

    def get_job_description(self, job_id: str) -> str | None:
        """The full job_description for ONE job, and nothing else.

        Deliberately narrow: list payloads carry only a bounded snippet
        (`_shared.MATCH_JD_SNIPPET_CHARS`) because the full text averages 3,734
        chars and was 59.8% of the /jobs/matches payload. This is the on-demand
        other half, read only when a user actually opens the JD panel. Returns
        None for a missing job so the caller can 404 rather than render "".
        """
        rows = safe_read(
            self._db.table("jobs").select("job_description").eq("job_id", job_id).limit(1),
            default=[],
            context="get_job_description",
        )
        if not rows:
            return None
        return rows[0].get("job_description") or ""

    def get_feed_row(self, job_id: str) -> dict[str, Any] | None:
        """One listing in the shape a list reads it: live, or the person's own."""
        rows = (
            self._db.table("jobs").select(self._FEED_COLUMNS).eq("job_id", job_id).limit(1).execute()
        ).data or []
        for row in rows:
            _hydrate_location_fields(row)
            return row
        return None

    def role_openings(self, job_id: str, user_id: str) -> list[dict[str, Any]]:
        """One listing per place this job's role is open in, most openings first
        (`public.role_openings`). As of the last index rebuild, like the card's
        count, so a listing here may have closed since."""
        return self._admin_db.rpc(
            "role_openings", {"p_job_id": job_id, "p_user_id": user_id}
        ).execute().data or []

    def get_jobs_by_ids(self, job_ids: list[str]) -> list[dict[str, Any]]:
        """Fetch job metadata for a specific list of job_ids."""
        if not job_ids:
            return []
        rows = (
            self._db.table("jobs")
            .select(
                "job_id, job_title, job_description, company_name, industry, "
                "location, location_raw, location_city, location_country, location_mode, location_quality, apply_url"
                ", role_domain, role_family, career_band, seniority_level, min_years_experience, max_years_experience"
            )
            .in_("job_id", job_ids)
            .execute()
        ).data or []
        for row in rows:
            _hydrate_location_fields(row)
        return rows

    def get_job_card(self, job_id: str) -> dict[str, Any] | None:
        """One job's title, company and location. No description: a Mentor that
        only needs to say "this job" must not pull the whole posting."""
        rows = (
            self._db.table("jobs")
            .select("job_id, job_title, company_name, location")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        ).data or []
        return rows[0] if rows else None

    def listings_for_link(self, job_ids: list[str]) -> list[dict[str, Any]]:
        """Live listings among a pasted link's candidate ids (job_link_reader).

        A primary-key lookup — the corpus carries the ATS requisition id as
        `job_id` — so a pasted link never scans `jobs`. Fail-soft to [] so a
        slow read sends the link on to the page instead of failing the paste.
        """
        if not job_ids:
            return []
        return safe_read(
            live_only(
                self._db.table("jobs")
                .select("job_id, job_title, company_name, location, job_description, apply_url")
                .in_("job_id", job_ids)
            ),
            default=[],
            context="listings_for_link",
        ) or []

    def get_user_target_roles(self, user_id: str) -> list[str]:
        """The families this person's search scopes on — `direction.of`, not the
        raw column.

        It read `target_roles` straight off the row, which is how a blank scope
        reached `fetch_aspiration_skills` as `[]` and the aspiration half of the
        run quietly became market-demand guesswork. Same question, same answer
        as `/users/me` and `TargetingBrief.direction()`.
        """
        from app.services.direction import of

        data = safe_read(
            self._db.table("user_profiles")
            .select("target_roles,target_role_titles")
            .eq("id", user_id)
            .maybe_single(),
            default=None,
            context="user_target_roles",
        )
        return list(of(data or {}).families)

    def get_user_eligibility_preferences(self, user_id: str) -> dict[str, Any]:
        """Profile-backed Career Band and seniority gates for feed/ranking.

        A target band written by onboarding is preferred. Existing candidates are
        derived from their durable role titles until their next profile save;
        unknown profiles stay unclassified instead of receiving cross-band work.
        """
        data = safe_read(
            self._db.table("user_profiles")
            .select(
                "target_role_titles,target_roles,target_seniority,"
                "target_career_band,explored_career_bands"
            )
            .eq("id", user_id)
            .maybe_single(),
            default=None,
            context="user_eligibility_preferences",
        ) or {}
        return {
            "target_career_band": career_band_for_profile(data) or None,
            "explored_career_bands": data.get("explored_career_bands") or [],
            "target_seniority": target_seniority_for_profile(data),
        }

    # ── job matches ────────────────────────────────────────────────────────────

    def get_feed_updated_at(self) -> str | None:
        return get_feed_updated_at(self._db)

    def count_new_jobs_since(self, since: datetime) -> int:
        return count_jobs_ingested_after(self._db, since)

    def match_freshness_inputs(self, user_id: str) -> dict[str, Any]:
        """The four profile columns **Match Freshness** compares — one PK read.

        Deliberately its own reader rather than a general profile fetch: this is
        on `/jobs/matches`, and a `select("*")` there would pull the whole
        targeting row (and its memory-blind temptations, see the Targeting Brief)
        onto a path that needs two timestamps and a direction. Fails soft to `{}`,
        which Match Freshness reads as `no_direction` — the state that changes
        nothing, because a read we could not make is not a verdict about a user.
        """
        rows = safe_read(
            self._db.table("user_profiles")
            .select("target_updated_at,last_match_run_at,target_role_titles")
            .eq("id", user_id)
            .limit(1),
            default=[],
            context="match_freshness_inputs",
        )
        return rows[0] if rows else {}

    def last_match_run_at(self, user_id: str) -> datetime | None:
        """When this user last RAN a match — the baseline for "new since your last
        search". None = never ran one (no baseline → nothing is "new" yet).

        Read from `user_profiles.last_match_run_at`, which only `match_run` writes.
        NOT from `MAX(user_job_matches.computed_at)`: that table is also written by
        `on_demand.ensure_job_eval` and the feed warmer, so browsing the feed used
        to silently reset the baseline and retire the announcement (QA: 7,112 → 0
        on a page load). Falls back to the old MAX for rows the backfill missed —
        wrong in the same old way, but never "everything is new", and it self-heals
        on the user's first run.
        """
        rows = safe_read(
            self._db.table("user_profiles").select("last_match_run_at").eq("id", user_id).limit(1),
            default=[],
            context="last_match_run_at",
        )
        marker = _parse_iso_dt(rows[0].get("last_match_run_at")) if rows else None
        if marker is not None:
            return marker

        legacy = (
            self._db.table("user_job_matches")
            .select("computed_at")
            .eq("user_id", user_id)
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
        ).data or []
        return _parse_iso_dt(legacy[0].get("computed_at")) if legacy else None

    def mark_match_run(
        self,
        user_id: str,
        when: datetime | None = None,
        *,
        context_key: str | None = None,
    ) -> bool:
        """Stamp the run marker. One writer (`match_run.run_match`) — that is the
        whole point of the column; widen this and the baseline rots again.

        `context_key` records WHICH direction the run covered. Without it the only
        available question was "did any run finish since the direction last
        changed", and a yes was read as "this direction was searched and the market
        had nothing" — the false-empty that told 162 users their stack of real
        matches was an empty market. Omitted (None) leaves the stored key untouched:
        a path that computed nothing must not claim to have covered anything.

        Returns whether a row was actually stamped. Match Freshness reads this
        column to answer "did a run land for the direction this user holds now",
        so a silent no-op (an id matching no row) leaves that question answered
        wrongly and forever. The caller decides what a miss is worth — `run_match`
        logs it and leaves the repair to the forward pass, because re-raising
        would re-run a full LLM compute to fix a one-column update."""
        patch: dict[str, Any] = {"last_match_run_at": (when or datetime.now(timezone.utc)).isoformat()}
        if context_key is not None:
            patch["last_match_context_hash"] = context_key
        result = self._db.table("user_profiles").update(patch).eq("id", user_id).execute()
        return bool(getattr(result, "data", None))

    def has_computed_matches(self, user_id: str) -> bool:
        """Cheap existence check — has this user EVER had a match computed?

        Backlog #36 (de-weekly): distinguishes "never matched" (must always
        compute) from "matched, nothing new since" (safe to skip) — the two
        cases `count_new_jobs_for_user` alone can't tell apart (it returns 0
        for both a never-matched user and a fully-caught-up one).
        """
        rows = (
            self._db.table("user_job_matches")
            .select("job_id")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        ).data or []
        return bool(rows)

    def count_new_jobs_for_user(self, user_id: str) -> int:
        """Live jobs that landed since this user's last match compute.

        Server-authoritative — the one definition behind the /matches signal, the
        login notification, and the charge waiver. 0 for never-matched users (no
        baseline → nothing is "new"). Never trust a client-supplied "free" flag.

        One RPC deliberately owns marker fallback and counting. The previous
        implementation made two dependent network round trips (three for a
        profile without a marker), so it could not be hidden inside the
        /jobs/matches read wave even when the other sections were fast.
        """
        result = self._db.rpc(
            "count_new_jobs_for_user",
            {"p_user_id": user_id},
        ).execute()
        value = result.data
        if isinstance(value, list):
            value = value[0] if value else 0
            if isinstance(value, dict):
                value = next(iter(value.values()), 0)
        return int(value or 0)

    def get_new_job_ids_since(self, since: datetime) -> list[str]:
        """Job ids that landed after `since` — the deterministic candidate set for
        an admin sweep (Backlog #36). Same `ingested_at` truth as the counts."""
        rows = fetch_all_rows(
            self._db,
            table="jobs",
            columns="job_id",
            query_builder=lambda q: q.eq("is_active", True).gt("ingested_at", since.isoformat()),
        )
        return [r["job_id"] for r in rows if r.get("job_id")]

    def get_affected_user_ids(self, job_ids: list[str], *, limit: int) -> list[str]:
        """Deterministic pre-filter (Backlog #36 N4): users whose CV skills
        overlap ANY of the given (newly-scraped) job_ids, priority-ordered —
        users who follow one of the new jobs' companies (the scrape likely ran
        FOR them) come first, everyone else after — capped at `limit`.

        This is the cheap SQL gate that turns "every user" into "the few
        genuinely affected", before any LLM eval is queued. Bounded by `limit`
        so a hot-company scrape can't blow the shared LLM budget in one sweep.

        Reads the WHOLE batch in `_SWEEP_IN_CHUNK_SIZE` chunks — the chunk is a
        URL-length limit on one `in_()` call, never a sample of the batch. It used
        to slice `job_ids[:200]`, so a 30k-row landing resolved its audience (and
        its follow-priority) from an arbitrary 0.7% of itself, silently.
        """
        if not job_ids or limit <= 0:
            return []

        chunks = [
            job_ids[i : i + _SWEEP_IN_CHUNK_SIZE]
            for i in range(0, len(job_ids), _SWEEP_IN_CHUNK_SIZE)
        ]

        skill_ids: list[int] = []
        seen_skills: set[int] = set()
        for chunk in chunks:
            for row in fetch_all_rows(
                self._db,
                table="job_skills",
                columns="skill_id",
                query_builder=lambda q, c=chunk: q.in_("job_id", c),
            ):
                sid = row.get("skill_id")
                if sid is not None and sid not in seen_skills:
                    seen_skills.add(sid)
                    skill_ids.append(sid)
        if not skill_ids:
            return []

        us_rows = fetch_all_rows(
            self._db,
            table="user_skills",
            columns="user_id",
            query_builder=lambda q: q.in_("skill_id", skill_ids),
        )
        affected = list({r["user_id"] for r in us_rows if r.get("user_id")})
        if not affected:
            return []

        companies_seen: set[str] = set()
        for chunk in chunks:
            company_rows = (
                self._db.table("jobs")
                .select("company_name")
                .in_("job_id", chunk)
                .execute()
            ).data or []
            companies_seen.update(r["company_name"] for r in company_rows if r.get("company_name"))
        companies = list(companies_seen)
        power_ids: set[str] = set()
        if companies:
            follow_rows = (
                self._db.table("followed_companies")
                .select("user_id")
                .in_("company_name", companies)
                .in_("user_id", affected)
                .execute()
            ).data or []
            power_ids = {r["user_id"] for r in follow_rows if r.get("user_id")}

        ordered = sorted(affected, key=lambda uid: uid not in power_ids)  # power users first
        return ordered[:limit]

    def get_dismissed_job_card_ids(self, user_id: str) -> list[str]:
        result = (
            self._db.table("user_dismissed_job_cards")
            .select("job_id")
            .eq("user_id", user_id)
            .execute()
        )
        return [str(r["job_id"]) for r in (result.data or []) if r.get("job_id")]

    def get_passed(self, user_id: str) -> RoleSet:
        """The roles this person passed on, and the single listings they
        dismissed. What a list hides; `get_dismissed_job_card_ids` is the jobs."""
        return passed_by(self._db, user_id)

    def get_dismissed_jobs(self, user_id: str) -> list[dict[str, Any]]:
        dismissed = (
            self._db.table("user_dismissed_job_cards")
            .select("job_id,dismissed_at")
            .eq("user_id", user_id)
            .order("dismissed_at", desc=True)
            .execute()
        ).data or []
        job_ids = [str(row["job_id"]) for row in dismissed if row.get("job_id")]
        jobs_by_id = {str(row["job_id"]): row for row in self.get_jobs_by_ids(job_ids)}
        return [
            {
                "job_id": job_id,
                "job_title": jobs_by_id.get(job_id, {}).get("job_title") or "Unavailable role",
                "company_name": jobs_by_id.get(job_id, {}).get("company_name"),
                "location": jobs_by_id.get(job_id, {}).get("location"),
                "dismissed_at": row.get("dismissed_at"),
            }
            for row in dismissed
            if (job_id := str(row.get("job_id") or ""))
        ]

    def get_existing_match_job_ids(self, user_id: str, batch_week: date | None = None) -> list[str]:
        def scoped(query: Any) -> Any:
            query = query.eq("user_id", user_id)
            if batch_week is not None:
                query = query.eq("batch_week", str(batch_week))
            return query

        # Paged for the same reason as the stack: past 1,000 rows a single read
        # drops the rest, and a run would judge again what it had already judged.
        rows = fetch_all_rows(
            self._db, table="user_job_matches", columns="job_id", query_builder=scoped,
        )
        ids = [str(r["job_id"]) for r in rows if r.get("job_id")]
        if batch_week is None:
            ids.extend(self.get_dismissed_job_card_ids(user_id))
        return list(dict.fromkeys(ids))

    def get_user_match_stack(
        self, user_id: str, *, passed: RoleSet | None = None
    ) -> list[dict[str, Any]]:
        """Return the user's durable match stack, newest refresh rows first.

        Matches are permanent per-(user,job) evals (Backlog #36 de-weekly;
        migration 20260710) — one row per job, upserted in place on re-eval, not
        a per-week snapshot. Read every retained row, sort newest-first, keep the
        latest per job. (The de-dupe here is belt-and-suspenders now the unique
        index is (user_id, job_id); it also absorbs any legacy multi-week rows
        that predate the migration.)

        ``passed`` lets a caller that reads the person's passes in the same wave
        hand in an empty set and apply them itself, instead of paying a second
        round trip here (ARCHITECTURE_READ_PATH.md S4-followup). Omitted, this
        reads them, and a role passed on in one city is gone in every city.
        """
        # Paged. PostgREST answers at most 1,000 rows, and on 2026-10-13 seven
        # people held more — every one of them active that month — so 1,397 of
        # their verdicts were never read and those jobs never reached /market,
        # Collections or the Picks gate. The walk pages on `id`: it is unique, so
        # no row lands on two pages or on none.
        rows = fetch_all_rows(
            self._db,
            table="user_job_matches",
            columns=(
                "id, job_id, overlap_score, llm_rank, llm_explanation, "
                "batch_week, computed_at, matched_skills, "
                "is_recommended, baseline_version_id, target_context_hash, eval_context_hash, "
                "seniority_compatibility, "
                "track_id, "
                "overall_score, fit_score, criteria, grade, recommendation, application_angle, summary, "
                "role_fit, comp_fit, growth_fit, culture_fit, risk_score, strengths, concerns, "
                "archetype, legitimacy_tier, legitimacy_reason, "
                "level_strategy, personalization, star_pointers, pick_reason, "
                "ctc_low_lpa, ctc_high_lpa, ctc_basis, "
                # `role_key` and `openings` are functions of the row, which the
                # database answers (#82): which role this is, and how many are open.
                "jobs(job_title, role_key, openings, company_name, industry, location, location_raw, location_city, "
                "location_country, location_mode, location_quality, locations, location_states, apply_url, "
                "job_summary, job_description, "
                "date_posted, seniority_level, work_mode, min_years_experience, max_years_experience, "
                # `main_skills` is what `direction_fit` grades the pick gate on. One array
                # on a select this read already makes, so the grade costs no round trip.
                f"main_skills, {HOSTED_COLUMNS}, {CARD_COLUMNS})"
            ),
            query_builder=lambda q: q.eq("user_id", user_id),
        )
        if passed is None:
            passed = self.get_passed(user_id)
        rows.sort(key=_match_stack_sort_key, reverse=True)

        stack: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            job_id = str(row.get("job_id") or "")
            if not job_id or job_id in seen or passed.covers(job_of(row)):
                continue
            seen.add(job_id)
            job = row.get("jobs") or {}
            if not is_live(job):
                continue
            _hydrate_location_fields(job)
            stack.append(row)
        return stack

    # Feed badge subset vs the full drawer eval — one method, two column sets.
    _MATCH_EVAL_BADGE_COLS = (
        "job_id, batch_week, computed_at, llm_rank, overlap_score, "
        # Which of the user's searches found this row. NULL = track 1 = the
        # profile, which is every row for the 83% who have one search. On the
        # BADGE subset because the feed groups by it, and the feed reads the
        # light one.
        "track_id, "
        "overall_score, fit_score, criteria, grade, recommendation, "
        "archetype, legitimacy_tier, legitimacy_reason, seniority_compatibility, "
        # The skip gates compare this to decide whether a cached verdict is still
        # the answer. Carried on the badge subset (not just `full`) because the
        # feed warmer reads the light one.
        "eval_context_hash, eval_outcome, "
        # With `eval_context_hash`, what Verdict Currency reads to tell a stale
        # verdict from one judged for another direction (the Agent Picks read).
        # One short line per warmed card. The full read already carried it;
        # the feed's light read is the one the card uses.
        "target_context_hash, pick_reason"
    )
    _MATCH_EVAL_FULL_COLS = (
        _MATCH_EVAL_BADGE_COLS
        + ", summary, application_angle, role_fit, comp_fit, growth_fit, "
        "culture_fit, risk_score, strengths, concerns, "
        "level_strategy, personalization, star_pointers, "
        # A cached verdict is re-persisted by the next run (`ranking.rank` merges
        # it into `evaluations`); leave these out and that write blanks them.
        "ctc_low_lpa, ctc_high_lpa, ctc_basis, breaks"
    )

    def get_cached_match_evals(
        self, user_id: str, job_ids: list[str], *, full: bool = False
    ) -> dict[str, dict[str, Any]]:
        """Newest cached brain eval per job for this user (Consolidation D).

        The feed/search read side JOINs this so a card shows the grade / verdict /
        legitimacy the Matching Brain already produced on a prior refresh — no LLM
        call at read time. Default returns the light badge subset (cheap for a whole
        feed page); ``full=True`` adds the summary / 5-axis / strengths columns the
        drawer needs for one job. A job with no cached row is absent from the map.
        """
        clean = [str(j) for j in job_ids if j]
        if not clean:
            return {}
        result = (
            self._db.table("user_job_matches")
            .select(self._MATCH_EVAL_FULL_COLS if full else self._MATCH_EVAL_BADGE_COLS)
            .eq("user_id", user_id)
            .in_("job_id", clean)
            .execute()
        )
        rows = list(result.data or [])
        rows.sort(key=_match_stack_sort_key, reverse=True)  # newest refresh first
        evals: dict[str, dict[str, Any]] = {}
        for row in rows:
            jid = str(row.get("job_id") or "")
            if jid and jid not in evals:
                evals[jid] = row
        return evals

    def upsert_single_match_eval(self, user_id: str, row: dict[str, Any]) -> None:
        """Admin upsert of ONE on-demand match row (Consolidation D rank_one).

        Uses the admin client so a token-scoped read repo can still persist the
        brain result (RLS on user_job_matches is owner-select; writes are service
        paths). Same conflict key as the batch persister — one row per user/job,
        permanent (Backlog #36 de-weekly; migration 20260710)."""
        self._admin_db.table("user_job_matches").upsert(
            row, on_conflict="user_id,job_id"
        ).execute()

    def pass_on_role(self, job_id: str) -> None:
        """The person passed on this card: the role goes, in every city. Stamped
        with the role now, because the listing is deleted later. The caller is
        the token's own user (`public.pass_on_role`)."""
        self._db.rpc("pass_on_role", {"p_job_id": job_id}).execute()

    def dismiss_dashboard_job_card(self, user_id: str, job_id: str) -> None:
        """Hide this one listing: they reported its link dead. The role's other
        openings stay, which is what a person with a dead link needs."""
        self._db.table("user_dismissed_job_cards").upsert(
            {"user_id": user_id, "job_id": job_id},
            on_conflict="user_id,job_id",
        ).execute()

    def undismiss_job_card(self, user_id: str, job_id: str) -> None:
        """Undo a dismissal (market-feed Skip 'Undo'). Reuses the canonical
        rejection table — one rejection signal across feed + dashboard."""
        (
            self._db.table("user_dismissed_job_cards")
            .delete()
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .execute()
        )

    def clear_recommendations(self, user_id: str) -> None:
        """Remove promotion status before a new CV/target context is ranked."""
        (
            self._admin_db.table("user_job_matches")
            .update({"is_recommended": False})
            .eq("user_id", user_id)
            .eq("is_recommended", True)
            .execute()
        )

    def get_saved_job_ids(self, user_id: str) -> list[str]:
        """job_ids the user has saved (any application row exists). Feed excludes
        these so the draining queue only shows undecided roles (S3: every saved
        job is an intended application)."""
        result = (
            self._db.table("job_applications")
            .select("job_id")
            .eq("user_id", user_id)
            .execute()
        )
        return [str(r["job_id"]) for r in (result.data or []) if r.get("job_id")]

    @property
    def admin_db(self) -> Client:
        """Service-role Supabase client for worker-only reads/writes (e.g. Pile build)."""
        return self._admin_db

    def get_cached_pile(
        self, user_id: str, *, track_id: int | None = None
    ) -> dict[str, Any] | None:
        """One PK lookup on `public.user_piles` (#75 T4). Zero scans on HTTP read."""
        from app.repositories.user_piles import UserPilesRepository

        return UserPilesRepository(self._db).get(user_id, track_id=track_id)

    def invalidate_cached_pile(
        self, user_id: str, *, track_id: int | None = None, all_tracks: bool = False
    ) -> None:
        """Drop the cached Pile row(s) after a direction/filter/CV/follow change."""
        from app.repositories.user_piles import UserPilesRepository

        UserPilesRepository(self._db).delete(
            user_id, track_id=track_id, all_tracks=all_tracks
        )

    def get_followed_company_names(self, user_id: str) -> set[str]:
        """Company names the user follows, read without crossing into the users
        repository. The /market pile reads these companies first (#72 M0,
        `matching.pile`)."""
        result = (
            self._db.table("followed_companies")
            .select("company_name")
            .eq("user_id", user_id)
            .execute()
        )
        return {
            (r.get("company_name") or "").strip()
            for r in (result.data or [])
            if (r.get("company_name") or "").strip()
        }

    def discover_deterministic_feed(
        self,
        user_id: str,
        profile: dict[str, Any],
        the_pile: Any,
        *,
        exclude: RoleSet,
        include_non_followed: bool = True,
        limit: int = 18,
        user_skills: set[str] | None = None,
        followed_names_loaded: bool = False,
    ) -> list[dict[str, Any]]:
        """$0-LLM deterministic /market discovery rows across:
        (1) Followed Companies -> (2) Deterministic Pile -> (3) 1-per-company Verified MNCs.

        Bounded to <=3 concurrent sections via `run_concurrently` (READ_CONTRACT_MAX_SECTIONS)
        and reuses the 15-min shared MNC pool outside the wave when warm.
        """
        from app.services.concurrent_reads import run_concurrently
        from app.services.matching import deterministic_feed

        if limit <= 0:
            return []

        base_excluded = exclude.job_ids
        pile_companies = getattr(the_pile, "companies", None) or ()
        extra_followed = (
            ()
            if (pile_companies or followed_names_loaded)
            else self.get_followed_company_names(user_id)
        )
        followed_names = sorted({*pile_companies, *extra_followed})
        target_families = [
            str(f).strip()
            for f in (profile.get("target_roles") or [])
            if str(f).strip()
        ]

        pile_followed_ids = [
            str(jid)
            for jid in (getattr(the_pile, "followed", None) or [])
            if str(jid) and str(jid) not in base_excluded
        ][:30]
        pile_rest_ids = (
            [
                str(jid)
                for jid in (getattr(the_pile, "rest", None) or [])
                if str(jid) and str(jid) not in base_excluded
            ][:35]
            if include_non_followed
            else []
        )
        pile_rank_by_id: dict[str, int] = {
            jid: idx for idx, jid in enumerate([*pile_followed_ids, *pile_rest_ids])
        }

        def _read_user_context() -> tuple[RoleSet, set[str]]:
            skills = set(user_skills) if user_skills is not None else self.user_skill_keys(user_id)
            return self.get_passed(user_id), skills

        def _read_pile_and_followed() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            combined_ids = list(dict.fromkeys([*pile_followed_ids, *pile_rest_ids]))
            by_id: dict[str, dict[str, Any]] = {}
            if combined_ids:
                try:
                    rows = (
                        live_only(self._admin_db.table("jobs").select(self._FEED_COLUMNS))
                        .in_("job_id", combined_ids)
                        .execute()
                    ).data or []
                except APIError:
                    rows = []
                for row in rows:
                    _hydrate_location_fields(row)
                    if row.get("job_id"):
                        by_id[str(row["job_id"])] = row

            f_jobs = [by_id[jid] for jid in pile_followed_ids if jid in by_id]
            p_jobs = [by_id[jid] for jid in pile_rest_ids if jid in by_id]

            if followed_names and len(f_jobs) < 6:
                try:
                    recent_followed = (
                        live_only(self._admin_db.table("jobs").select(self._FEED_COLUMNS))
                        .in_("company_name", followed_names[:15])
                        .order("first_seen", desc=True)
                        .limit(35)
                        .execute()
                    ).data or []
                    for r in recent_followed:
                        _hydrate_location_fields(r)
                    f_jobs.extend(recent_followed)
                except APIError:
                    pass

            if include_non_followed and not p_jobs and target_families:
                try:
                    fam_rows = (
                        live_only(self._admin_db.table("jobs").select(self._FEED_COLUMNS))
                        .in_("role_family", target_families[:5])
                        .order("first_seen", desc=True)
                        .limit(40)
                        .execute()
                    ).data or []
                    for r in fam_rows:
                        _hydrate_location_fields(r)
                    p_jobs = fam_rows
                except APIError:
                    p_jobs = []
            return f_jobs, p_jobs

        cached_mnc = deterministic_feed.get_cached_mnc_pool() if include_non_followed else []

        def _read_mnc_pool() -> list[dict[str, Any]]:
            fetched_mnc: list[dict[str, Any]] = []
            try:
                fetched_mnc = (
                    live_only(self._admin_db.table("jobs").select(self._FEED_COLUMNS))
                    .eq("location_country", "India")
                    .in_("role_family", list(deterministic_feed.COHORT_FAMILIES))
                    .order("first_seen", desc=True)
                    .limit(120)
                    .execute()
                ).data or []
            except APIError:
                fetched_mnc = []
            distinct_cos = {
                str(r.get("company_name") or "").strip().casefold()
                for r in fetched_mnc
                if r.get("company_name")
            }
            if len(distinct_cos) < 12:
                try:
                    broad_mnc = (
                        live_only(self._admin_db.table("jobs").select(self._FEED_COLUMNS))
                        .order("first_seen", desc=True)
                        .limit(80)
                        .execute()
                    ).data or []
                    fetched_mnc.extend(broad_mnc)
                except APIError:
                    pass
            for r in fetched_mnc:
                _hydrate_location_fields(r)
            deterministic_feed.set_cached_mnc_pool(fetched_mnc)
            return fetched_mnc

        sections: dict[str, Any] = {
            "user_context": _read_user_context,
            "pile_and_followed": _read_pile_and_followed,
        }
        if include_non_followed and cached_mnc is None:
            sections["mnc_pool"] = _read_mnc_pool

        wave = run_concurrently(sections, label="jobs.deterministic_feed")
        passed, skill_keys = wave["user_context"]
        followed_jobs, pile_jobs = wave["pile_and_followed"]
        mnc_jobs = wave["mnc_pool"] if "mnc_pool" in wave else (cached_mnc or [])

        return deterministic_feed.select_three_tier_rows(
            followed_jobs=followed_jobs,
            pile_jobs=pile_jobs,
            mnc_jobs=mnc_jobs,
            profile=profile,
            user_skill_keys=skill_keys,
            pile_rank_by_id=pile_rank_by_id,
            exclude=exclude | passed,
            include_non_followed=include_non_followed,
            limit=limit,
        )

    def get_user_matches_for_week(
        self, user_id: str, batch_week: date
    ) -> list[dict[str, Any]]:
        result = (
            self._db.table("user_job_matches")
            .select(
                "id, job_id, overlap_score, llm_rank, llm_explanation, "
                "batch_week, computed_at, matched_skills, "
                "is_recommended, baseline_version_id, target_context_hash, seniority_compatibility, "
                "track_id, "
                "overall_score, fit_score, criteria, grade, recommendation, application_angle, summary, "
                "role_fit, comp_fit, growth_fit, culture_fit, risk_score, strengths, concerns, "
                "archetype, legitimacy_tier, legitimacy_reason, "
                "level_strategy, personalization, star_pointers, pick_reason, "
                "ctc_low_lpa, ctc_high_lpa, ctc_basis, "
                "jobs(job_title, company_name, industry, location, location_raw, location_city, "
                "location_country, location_mode, location_quality, locations, location_states, apply_url, job_description)"
            )
            .eq("user_id", user_id)
            .eq("batch_week", str(batch_week))
            .order("llm_rank")
            .execute()
        )
        rows = result.data or []
        for row in rows:
            if row.get("jobs"):
                _hydrate_location_fields(row["jobs"])
        return rows

    def get_current_credible_match(
        self,
        user_id: str,
        baseline_version_id: int,
        context_hash: str,
    ) -> dict[str, Any] | None:
        result = (
            self._db.table("user_job_matches")
            .select(
                "id, job_id, overall_score, grade, recommendation, summary, "
                "overlap_score, llm_rank, matched_skills, "
                "jobs(job_title, role_key, company_name, location, location_city, "
                "location_country, location_mode, location_states, apply_url)"
            )
            .eq("user_id", user_id)
            .eq("baseline_version_id", baseline_version_id)
            .eq("target_context_hash", context_hash)
            .eq("is_recommended", True)
            .order("llm_rank")
            .execute()
        )
        passed = self.get_passed(user_id)
        for row in result.data or []:
            if not passed.covers(job_of(row)):
                return row
        return None

    def get_match_explanation(
        self, user_id: str, job_id: str, batch_week: date
    ) -> str | None:
        """Cached LLM fit-rationale for this (user, job, week), if already analysed.

        Drives the idempotency of the streaming analyse endpoint — a non-null
        return means replay the cached text, never re-charge or re-call the LLM.
        """
        result = (
            self._db.table("user_job_matches")
            .select("llm_explanation")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .eq("batch_week", str(batch_week))
            .limit(1)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return None
        return (rows[0].get("llm_explanation") or "").strip() or None

    def upsert_job_match(self, user_id: str, job_id: str, data: dict[str, Any]) -> None:
        self._admin_db.table("user_job_matches").upsert(
            {"user_id": user_id, "job_id": job_id, **data},
            on_conflict="user_id,job_id",
        ).execute()

    # ── job_deepenings — per-(user, job, prompt_key) stores; keys in deepening_keys
    def get_deepening(self, user_id: str, job_id: str, prompt_key: str) -> str | None:
        result = (
            self._db.table("job_deepenings")
            .select("answer")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .eq("prompt_key", prompt_key)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        if not rows:
            return None
        return (rows[0].get("answer") or "").strip() or None

    def get_deepenings_for_jobs(
        self,
        user_id: str,
        job_ids: list[str],
        prompt_keys: tuple[str, ...],
    ) -> dict[str, dict[str, str]]:
        """{job_id: {prompt_key: answer}} for many jobs in ONE read.

        The prep ladder needs three prompt keys across every live room; per-job
        `get_deepening` calls would be 3N round trips for a rail that renders in
        one paint. Chunked because `.in_()` serialises every id into the URL and
        PostgREST caps that ([[feedback_query_scope_travels_as_scope]]).
        """
        out: dict[str, dict[str, str]] = {}
        if not job_ids or not prompt_keys:
            return out
        for start in range(0, len(job_ids), _DEEPENING_IN_CHUNK):
            chunk = job_ids[start : start + _DEEPENING_IN_CHUNK]
            rows = safe_read(
                self._db.table("job_deepenings")
                .select("job_id, prompt_key, answer")
                .eq("user_id", user_id)
                .in_("job_id", chunk)
                .in_("prompt_key", list(prompt_keys)),
                default=[],
                context="deepenings_for_jobs",
            )
            for row in rows or []:
                answer = (row.get("answer") or "").strip()
                if not answer:
                    continue
                job_id = str(row.get("job_id") or "")
                key = str(row.get("prompt_key") or "")
                if job_id and key:
                    out.setdefault(job_id, {})[key] = answer
        return out

    def get_prep_user_state(self) -> dict[str, Any]:
        """Everything the prep ladder needs about the USER, in one round trip.

        Skill levels held and stories already rehearsed come back together
        because they are the same question — what does this person carry into
        every room — and because a fourth concurrent section would spend a slot
        of the process-wide read budget for the whole wave's duration
        (ARCHITECTURE_READ_PATH.md §2).

        The function takes no argument and reads `auth.uid()` itself, so it can
        never be pointed at another user's rows.
        """
        payload = safe_read(
            self._db.rpc("prep_user_state", {}),
            default=None,
            context="prep_user_state",
        )
        if isinstance(payload, list):
            payload = payload[0] if payload else None
        if not isinstance(payload, dict):
            return {"skills": {}, "rehearsed": []}
        skills = payload.get("skills")
        rehearsed = payload.get("rehearsed")
        return {
            "skills": skills if isinstance(skills, dict) else {},
            "rehearsed": [str(x) for x in rehearsed] if isinstance(rehearsed, list) else [],
        }

    def set_story_rehearsed(self, story_id: str, rehearsed: bool) -> bool:
        """Mark one career story rehearsed, or clear it. Returns whether a row
        was actually written.

        Deliberately the TOKEN client: `career_stories` is RLS'd on
        `auth.uid() = user_id` for every command, with check, so a story that is
        not this user's simply matches no row. Using the admin client here would
        turn a story id into a write primitive against anyone's bank.
        """
        stamp = datetime.now(timezone.utc).isoformat() if rehearsed else None
        rows = safe_read(
            self._db.table("career_stories")
            .update({"rehearsed_at": stamp})
            .eq("id", story_id)
            .select("id"),
            default=[],
            context="set_story_rehearsed",
        )
        return bool(rows)

    def list_coverage_rows(self, user_id: str, prompt_key: str) -> list[dict[str, Any]]:
        """Every cached row this user holds under one prompt key, with its job.

        Used to stale the OTHER rooms' coverage when a story is banked. Reads
        with the token client — `job_deepenings` carries a select policy on
        `auth.uid() = user_id`.
        """
        return (
            safe_read(
                self._db.table("job_deepenings")
                .select("job_id, answer")
                .eq("user_id", user_id)
                .eq("prompt_key", prompt_key),
                default=[],
                context="coverage_rows",
            )
            or []
        )

    def get_application_rooms(self, user_id: str) -> list[dict[str, Any]]:
        """The prep ladder's rooms: `job_id`, `status`, `company`, `down`, `asks`.

        `asks` is what an unloaded listing asked, carried onto this person
        (migration 20261130150000); a saved job unloaded with its listing comes
        back with status `carried`.

        One round trip through `prep_rooms()` (migration 20261128130000), which
        joins each application to its listing in SQL — `job_applications` has
        no FK to `jobs`, so PostgREST cannot embed it. `down` is
        `listing_liveness.is_down`: a saved job on a closed listing has no room
        (ONE_PREP P5). The function reads `auth.uid()`, so `user_id` only names
        whose token this repository holds.
        """
        _ = user_id
        return (
            safe_read(
                self._db.rpc("prep_rooms", {}),
                default=[],
                context="application_rooms",
            )
            or []
        )

    def upsert_deepening(self, user_id: str, job_id: str, prompt_key: str, answer: str) -> None:
        self._admin_db.table("job_deepenings").upsert(
            {"user_id": user_id, "job_id": job_id, "prompt_key": prompt_key, "answer": answer},
            on_conflict="user_id,job_id,prompt_key",
        ).execute()

    def get_user_skill_rows(self, user_id: str) -> list[dict[str, Any]]:
        result = (
            self._db.table("user_skills")
            .select("matched_level, skills(taxonomy_key)")
            .eq("user_id", user_id)
            .execute()
        )
        return result.data or []

    def get_user_profile_targeting(self, user_id: str) -> dict[str, Any]:
        # On the paid Refresh hot path: a missing profile row (or the postgrest-py
        # 204 quirk) must degrade to empty targeting, never crash the pipeline and
        # trigger a refund. safe_read absorbs the benign "no row" case.
        # `years_experience` is the level span. Leave it out and every user
        # falls through to the band fallback; a test that builds the profile
        # dict by hand will still pass.
        data = safe_read(
            self._db.table("user_profiles")
            .select(
                "target_roles, "
                "target_locations, target_location_countries, "
                "target_role_titles, target_seniority, "
                "target_career_band, explored_career_bands, "
                "years_experience, "
                "deal_breakers"
            )
            .eq("id", user_id)
            .maybe_single(),
            default=None,
            context="user_profile_targeting",
        )
        profile = data or {}
        profile["cv_markdown"] = self.get_user_cv_markdown(user_id)
        return profile

    def get_list_columns(self, user_id: str) -> dict[str, Any]:
        """The profile columns the list's questions read, one PK read: whose
        verdict is this (Verdict Currency — the columns its keys hash, and the
        two `direction.of` reads), Admission (where they look, their years,
        bands), deal-breakers, and passed-on directions. Not
        `get_user_profile_targeting`: that one also reads the whole CV markdown,
        a second round trip and the heaviest payload on the row."""
        rows = safe_read(
            self._db.table("user_profiles")
            .select(
                "target_role_titles,target_roles,target_seniority,"
                "target_locations,target_location_countries,years_experience,"
                "target_career_band,explored_career_bands,deal_breakers,"
                "passed_on_directions"
            )
            .eq("id", user_id)
            .limit(1),
            default=[],
            context="direction_columns",
        )
        return rows[0] if rows else {}

    def get_latest_baseline_stamp(self, user_id: str) -> dict[str, Any] | None:
        """The latest Main CV's id and when it was written — one narrow read,
        for the Return door's grace (a CV younger than a run is still being read)."""
        rows = (
            self._db.table("cv_versions")
            .select("id, created_at")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        ).data or []
        return rows[0] if rows else None

    def has_verdict(self, user_id: str, *, baseline_version_id: int | None = None) -> bool:
        """Does any match row exist — on this CV, when one is named? An existence read."""
        query = self._db.table("user_job_matches").select("job_id").eq("user_id", user_id)
        if baseline_version_id is not None:
            query = query.eq("baseline_version_id", baseline_version_id)
        return bool(query.limit(1).execute().data)

    def get_shown_verdict_keys(self, user_id: str, *, floor: float) -> list[dict[str, Any]]:
        """Every verdict that cleared `floor` on a live listing, with the two keys
        Verdict Currency reads and what the list asks of a job (Admission, one
        card per role) — no card columns. What the Return door and the drain need
        to find the cards a person sees that are due a re-read."""
        rows = fetch_all_rows(
            self._db,
            table="user_job_matches",
            columns=(
                "job_id, overall_score, recommendation, legitimacy_tier, baseline_version_id, "
                "eval_context_hash, target_context_hash, "
                "jobs(is_active, listing_confidence, company_name, role_key, location, location_city, "
                "location_country, location_mode, location_states, min_years_experience, max_years_experience)"
            ),
            query_builder=lambda q: q.eq("user_id", user_id).gte("overall_score", floor),
        )
        return [row for row in rows if not is_down(row.get("jobs") or {})]

    def described_postings_like(self, job_id: str, limit: int) -> list[dict[str, Any]]:
        """Live postings of the same role that carry a description, the same
        company's first (`public.described_postings_like`): what a title-only
        job's tailoring is read from (`inferred_description`)."""
        rows = self._admin_db.rpc(
            "described_postings_like", {"p_job_id": job_id, "p_limit": limit}
        ).execute().data
        return list(rows or [])

    def get_inferred_description(self, job_id: str) -> dict[str, Any] | None:
        """The stored description Myro wrote for a title-only job, shared by
        everyone who tailors for it."""
        rows = (
            self._admin_db.table("job_inferred_descriptions")
            .select("description, source_job_ids, same_company")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        ).data or []
        return rows[0] if rows else None

    def save_inferred_description(
        self, job_id: str, description: str, source_job_ids: list[str], same_company: int,
    ) -> None:
        """Store it once. A second writer racing the first keeps the first."""
        self._admin_db.table("job_inferred_descriptions").upsert(
            {
                "job_id": job_id,
                "description": description,
                "source_job_ids": source_job_ids,
                "same_company": same_company,
            },
            on_conflict="job_id",
            ignore_duplicates=True,
        ).execute()

    def get_verdicts_read_without_text(self, user_id: str) -> list[dict[str, Any]]:
        """Verdicts on a live listing judged without its description
        (`verdict_currency.READ_WITHOUT_TEXT_MARK`), with the keys Verdict
        Currency reads. The Return door and the drain re-read them on the
        person's next visit. 1,100 live across 109 real people on 2026-12-11,
        median 3 a person, most 128."""
        from app.services.matching.verdict_currency import READ_WITHOUT_TEXT_MARK

        rows = fetch_all_rows(
            self._db,
            table="user_job_matches",
            columns=(
                "job_id, overall_score, recommendation, legitimacy_tier, baseline_version_id, "
                "eval_context_hash, target_context_hash, jobs(is_active, listing_confidence)"
            ),
            query_builder=lambda q: q.eq("user_id", user_id).like(
                "eval_context_hash", f"%{READ_WITHOUT_TEXT_MARK}%"
            ),
        )
        return [row for row in rows if not is_down(row.get("jobs") or {})]

    def mark_verdict_reread_owed(self, user_id: str, job_id: str, mark: str) -> None:
        """Append a re-read mark (`verdict_currency.READ_WITHOUT_TEXT_MARK`
        family) to this person's verdict on this job, once. No verdict, or one
        already marked, is left as it is."""
        from app.services.matching.verdict_currency import READ_WITHOUT_TEXT_MARK

        rows = (
            self._admin_db.table("user_job_matches")
            .select("eval_context_hash")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        key = str((rows[0] if rows else {}).get("eval_context_hash") or "")
        if not key or READ_WITHOUT_TEXT_MARK in key:
            return
        (
            self._admin_db.table("user_job_matches")
            .update({"eval_context_hash": key + mark})
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .eq("eval_context_hash", key)
            .execute()
        )

    def get_latest_baseline_id(self, user_id: str) -> int | None:
        result = (
            self._db.table("cv_versions")
            .select("id")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return int(rows[0]["id"]) if rows else None

    def get_user_cv_markdown(self, user_id: str) -> str:
        """Latest CV text for the Matching Brain prompt.

        Prefers the baseline upload (the user's general CV), newest version first;
        falls back to any version. Returns polished_text when present, else body_text,
        else "" so the prompt degrades gracefully.
        """
        def _newest(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
            return max(
                rows, key=lambda r: int(r.get("user_version_number") or 0), default=None
            )

        baselines = (
            self._db.table("cv_versions")
            .select("body_text, polished_text, user_version_number")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .execute()
        ).data or []
        row = _newest(baselines)
        if row is None:
            any_rows = (
                self._db.table("cv_versions")
                .select("body_text, polished_text, user_version_number")
                .eq("user_id", user_id)
                .execute()
            ).data or []
            row = _newest(any_rows)
        if not row:
            return ""
        return (row.get("polished_text") or row.get("body_text") or "").strip()

    def get_baseline_cv_markdown(self, user_id: str, baseline_version_id: int) -> str:
        """CV text for one baseline, so a ranking finishes on the CV it started with."""
        result = (
            self._db.table("cv_versions")
            .select("body_text, polished_text")
            .eq("user_id", user_id)
            .eq("id", baseline_version_id)
            .limit(1)
            .execute()
        )
        row = (result.data or [None])[0]
        if not row:
            return ""
        return (row.get("polished_text") or row.get("body_text") or "").strip()

    # ── applications ───────────────────────────────────────────────────────────

    def get_user_application_pages(self, user_id: str) -> list[dict[str, Any]]:
        """Every application row with only what page identity and staging read.

        The extension asks "which of my jobs is this page?" on every popup open,
        so this is the lean twin of `get_user_applications`: no JD, no card
        columns — URLs, the title/company it names, and liveness.
        """
        rows = (
            self._db.table("job_applications")
            .select("id, job_id, status, source, notes, created_at, applied_at")
            .eq("user_id", user_id)
            .execute()
        ).data or []
        attach_jobs(
            rows,
            self._db,
            "job_title, company_name, apply_url, source_url, is_active, listing_confidence, "
            "date_posted, first_seen, last_verified_live_at",
        )
        return rows

    def get_user_applications(self, user_id: str) -> list[dict[str, Any]]:
        # NOTE: job_applications carries no FK to jobs (20260711c retirement
        # migration) — attach_jobs joins in Python instead of a PostgREST embed.
        # Pull the card-render columns so a tracked job renders the full FeedCard
        # (chips/location/meta), not just title/company. Mirrors the match-stack join.
        result = (
            self._db.table("job_applications")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .execute()
        )
        rows = result.data or []
        attach_jobs(
            rows,
            self._db,
            "job_title, company_name, job_description, main_skills, "
            "job_summary, apply_url, location, location_raw, location_city, "
            "location_country, location_mode, location_quality, locations, location_states, "
            "date_posted, seniority_level, work_mode, role_domain, "
            "min_years_experience, max_years_experience, "
            # Liveness is server-joined for the Collection Record: the
            # client batch that used to answer it caps at 100 ids sorted
            # lexically, so a client-side `closed` is capped by alphabet.
            f"{HOSTED_COLUMNS}, {CARD_COLUMNS}",
        )
        for row in rows:
            if row.get("jobs"):
                _hydrate_location_fields(row["jobs"])
        return rows

    def upsert_application(
        self, user_id: str, job_id: str, updates: dict[str, Any]
    ) -> None:
        self._db.table("job_applications").upsert(
            {"user_id": user_id, "job_id": job_id, **updates},
            on_conflict="user_id,job_id",
        ).execute()

    def update_application_interview_date(
        self, user_id: str, job_id: str, interview_on: date | None
    ) -> bool:
        """Update interview_on for a user's application (W1). Returns True if row was updated."""
        res = (
            self._db.table("job_applications")
            .update({"interview_on": interview_on.isoformat() if interview_on else None})
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .execute()
        )
        return bool(res.data)

    def get_application_with_job(
        self, user_id: str, job_id: str
    ) -> dict[str, Any] | None:
        # NOTE: job_applications carries no FK to jobs (20260711c retirement
        # migration) — attach_jobs joins in Python instead of a PostgREST embed.
        row = safe_read(
            self._db.table("job_applications")
            .select("*")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .maybe_single(),
            default=None,
            context="application_with_job",
        )
        if not row:
            return None
        attach_jobs([row], self._db, "job_title, company_name, job_description")
        return row

    def get_application_job_snapshot(
        self, user_id: str, job_id: str
    ) -> dict[str, Any] | None:
        """The JD copied onto this user's application — not a live feed lookup.

        Marketplace RLS hides closed listings from ``get_jobs_by_ids``. Prep
        still needs the document they started against. Empty JSON is None.
        """
        row = safe_read(
            self._db.table("job_applications")
            .select("job_snapshot")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .maybe_single(),
            default=None,
            context="application_job_snapshot",
        )
        snapshot = (row or {}).get("job_snapshot")
        if isinstance(snapshot, dict) and snapshot:
            return dict(snapshot)
        return None

    def dismiss_saved_job(self, user_id: str, job_id: str) -> bool:
        """Remove saved intent + record Not Interested in one RLS-scoped RPC.

        The database function derives ownership from ``auth.uid()``. ``user_id``
        remains in this repository interface so callers cannot accidentally lose
        the principal boundary, but it is deliberately never sent to PostgREST.
        """
        _ = user_id
        try:
            self._db.rpc("dismiss_saved_job", {"p_job_id": job_id}).execute()
        except APIError as exc:
            if exc.code == "P0002":
                return False
            raise
        return True

    def restore_saved_job(self, user_id: str, job_id: str) -> bool:
        """Undo a saved-job dismissal through the caller's RLS-scoped client."""
        _ = user_id
        try:
            self._db.rpc("restore_saved_job", {"p_job_id": job_id}).execute()
        except APIError as exc:
            if exc.code == "P0002":
                return False
            raise
        return True

    def record_apply_intent(
        self,
        user_id: str,
        job_id: str,
        intent: dict[str, str],
    ) -> None:
        """Persist an outbound attempt without claiming the user submitted."""
        _ = user_id
        self._db.rpc(
            "record_job_apply_intent",
            {
                "p_job_id": job_id,
                "p_client_event_id": intent["client_event_id"],
                "p_surface": intent["surface"],
                "p_destination_type": intent["destination_type"],
            },
        ).execute()

    def get_pending_apply_intent_job_ids(
        self, user_id: str, *, older_than: datetime, newer_than: datetime
    ) -> set[str]:
        """Jobs this user clicked Apply on and never answered for.

        An intent is not an application (CONTEXT.md → Collection Record: never
        advance a stage on the user's behalf). It is a question the surface owes
        them. Prod had 15 intents and 0 that ever became `applied`, because the
        only ask was an inline band rendered 1.2s after the click — on a card the
        user had already tabbed away from.

        Answered clicks are not asked again (`answered_at`), and a click older
        than `newer_than` has expired: `Not yet` used to clear only the local
        cache, so the same question returned on every load and was learned as
        noise — 29 clicks, 1 answer (2026-09-28).

        Scoped by `user_id` in the query, not by RLS alone: through the service
        client a worker holds, an RLS-only read returned every person's clicks.

        A click on a listing that has since closed is never asked about
        (`listing_closed_at`, stamped by the close): the person hears that it
        closed, not "did you submit?". The click itself is kept as what they did.
        """
        rows = safe_read(
            self._db.table("job_apply_intents")
            .select("job_id")
            .eq("user_id", user_id)
            .is_("answered_at", "null")
            .is_("listing_closed_at", "null")
            .gte("clicked_at", newer_than.isoformat())
            .lte("clicked_at", older_than.isoformat()),
            default=[],
            context="pending_apply_intents",
        )
        return {str(r["job_id"]) for r in (rows or []) if r.get("job_id")}

    def answer_apply_intents(self, user_id: str, job_id: str) -> None:
        """Stop asking "did you submit?" about this job. Every answer lands here:
        Yes, Not yet, and Couldn't apply. RLS scopes the update to the caller's
        rows, and the column grant lets it touch `answered_at` only."""
        self._db.table("job_apply_intents").update(
            {"answered_at": datetime.now(timezone.utc).isoformat()}
        ).eq("user_id", user_id).eq("job_id", job_id).is_("answered_at", "null").execute()

    def mark_first_offer_if_unset(self, user_id: str, timestamp_iso: str) -> bool:
        # Q6: set first_offer_at exactly once per user. Returns True only when this
        # call was the one that wrote it (drives the one-time sparkle on the tracker card).
        # user_profiles PK is `id`, not `user_id`.
        existing = safe_read(
            self._db.table("user_profiles")
            .select("first_offer_at")
            .eq("id", user_id)
            .maybe_single(),
            default=None,
            context="first_offer_at",
        )
        if existing and existing.get("first_offer_at"):
            return False
        self._db.table("user_profiles").update(
            {"first_offer_at": timestamp_iso}
        ).eq("id", user_id).execute()
        return True

    def insert_application_review(
        self,
        *,
        job_application_id: int,
        user_id: str,
        company_name: str,
        star_rating: int,
        last_stage: str,
        outcome: str,
        written_note: str | None,
    ) -> dict[str, Any]:
        try:
            result = (
                self._db.table("application_reviews")
                .insert({
                    "job_application_id": job_application_id,
                    "user_id": user_id,
                    "company_name": company_name,
                    "star_rating": star_rating,
                    "last_stage": last_stage,
                    "outcome": outcome,
                    "written_note": written_note,
                })
                .execute()
            )
        except Exception as exc:
            if "unique" in str(exc).lower():
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail="Review already submitted for this application")
            raise
        # The company page is served from the shared cache for an hour; the
        # person who just wrote this review reads it there next.
        company_page_cache.forget_summary(company_name)
        return (result.data or [{}])[0]

    # ── skill gap ──────────────────────────────────────────────────────────────

    def get_job_skills(self, job_id: str) -> dict[str, Any] | None:
        meta = safe_read(
            self._db.table("jobs")
            .select("job_id, job_title, company_name, job_description, main_skills, side_skills")
            .eq("job_id", job_id)
            .maybe_single(),
            default=None,
            context="job_skills_meta",
        )
        if not meta:
            return None

        rows = (
            self._admin_db.table("job_skills")
            .select(
                "is_primary, required_level, "
                "skills(taxonomy_key, practice_mode, skill_kind)"
            )
            .eq("job_id", job_id)
            .execute()
        ).data or []

        skills: list[dict[str, Any]] = []
        for row in rows:
            skill = row.get("skills") or {}
            key = (skill.get("taxonomy_key") or "").strip()
            if not key:
                continue
            is_primary = bool(row.get("is_primary"))
            required_level = row.get("required_level") or (4 if is_primary else 2)
            skills.append({
                "taxonomy_key": key,
                "is_primary": is_primary,
                "required_level": required_level,
                "practice_mode": skill.get("practice_mode"),
                "skill_kind": skill.get("skill_kind"),
            })

        # Extension-added jobs never get canonical job_skills rows (the scraper
        # pipeline writes those). Fall back to the taxonomy-validated main/side
        # skills the extension stored, so the Tailor match isn't a phantom 0%.
        if not skills:
            skills = self._synth_skills_from_text(meta)
            keys = [skill["taxonomy_key"] for skill in skills]
            if keys:
                mode_result = (
                    self._admin_db.table("skills")
                    .select("taxonomy_key, practice_mode, skill_kind")
                    .in_("taxonomy_key", keys)
                    .execute()
                )
                mode_data = getattr(mode_result, "data", None)
                mode_rows = mode_data if isinstance(mode_data, list) else []
                modes = {
                    str(row.get("taxonomy_key") or "").lower(): row
                    for row in mode_rows
                }
                for skill in skills:
                    mode = modes.get(skill["taxonomy_key"].lower()) or {}
                    skill["practice_mode"] = mode.get("practice_mode")
                    skill["skill_kind"] = mode.get("skill_kind")

        return {**meta, "skills": skills}

    @staticmethod
    def _synth_skills_from_text(meta: dict[str, Any]) -> list[dict[str, Any]]:
        """Build skill-gap entries from a job's `main_skills`/`side_skills` text
        arrays (already taxonomy keys, per the importer). Mirrors the default
        required-levels used for canonical rows (primary 4, secondary 2)."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for is_primary, col in ((True, "main_skills"), (False, "side_skills")):
            for raw in meta.get(col) or []:
                key = (raw or "").strip()
                if not key or key.lower() in seen:
                    continue
                seen.add(key.lower())
                out.append({
                    "taxonomy_key": key,
                    "is_primary": is_primary,
                    "required_level": 4 if is_primary else 2,
                })
        return out

    def get_user_skill_map(self, user_id: str) -> dict[str, int]:
        result = (
            self._db.table("user_skills")
            .select("matched_level, skills(taxonomy_key)")
            .eq("user_id", user_id)
            .execute()
        )
        return {
            row["skills"]["taxonomy_key"].lower(): row["matched_level"]
            for row in (result.data or [])
            if row.get("skills") and row["skills"].get("taxonomy_key")
        }

    def get_gap_skill_context(
        self, user_id: str, taxonomy_keys: list[str]
    ) -> dict[str, dict[str, Any]]:
        """For the gap-plan session: resolve each job-skill key → its display name
        and the user's PRACTICE-proven level (skill_assessed_level), which the
        planner uses for the flywheel upgrade offer. Keyed by taxonomy_key.

        Also resolves `ladder_max_level` — the highest level /practice can
        actually serve for this skill — so the gap session never offers a
        practice CTA it cannot honour. Six skills of 9,721 have one, so for
        almost every gap the honest answer is "not yet".

        Job skills include ones the user has never had on their CV, so we resolve
        names off the global `skills` table, not `user_skills`.

        The ladder read goes through `_admin_db`: `skill_questions` carries the
        answer key and is RLS-closed to `authenticated`, so a token-scoped call
        returns zero rows and every skill would read "no ladder" — a wrong answer
        with no error. Only the aggregate crosses the boundary, never a question.
        """
        keys = [k for k in {k.strip() for k in taxonomy_keys} if k]
        if not keys:
            return {}

        skill_rows = (
            self._db.table("skills")
            .select("id, taxonomy_key, display_name")
            .in_("taxonomy_key", keys)
            .execute()
        ).data or []

        id_to_key: dict[int, str] = {}
        context: dict[str, dict[str, Any]] = {}
        for row in skill_rows:
            key = (row.get("taxonomy_key") or "").strip()
            sid = row.get("id")
            if not key or sid is None:
                continue
            id_to_key[int(sid)] = key
            context[key] = {
                "display_name": (row.get("display_name") or key).strip() or key,
                "assessed_level": 0,
                "ladder_max_level": 0,
            }

        if id_to_key:
            assessed_rows = (
                self._db.table("skill_assessed_level")
                .select("skill_id, assessed_level")
                .eq("user_id", user_id)
                .in_("skill_id", list(id_to_key.keys()))
                .execute()
            ).data or []
            for row in assessed_rows:
                key = id_to_key.get(int(row["skill_id"]))
                if key:
                    context[key]["assessed_level"] = int(row.get("assessed_level") or 0)

            # Counted in the DB, never paged: 15 gap skills against ~250 questions
            # each is 3,750 rows into PostgREST's silent 1,000-row cap, and the
            # truncation would read as "no ladder" for whatever fell off the end.
            try:
                ladder_rows = self._admin_db.rpc(
                    "servable_ladder_max_level",
                    {"p_skill_ids": list(id_to_key.keys()), "p_set_size": UPSKILLING_SET_SIZE},
                ).execute().data or []
            except APIError:
                _log.warning(
                    "metric gap_plan.ladder_lookup_failed skills=%d", len(id_to_key),
                )
                ladder_rows = []
            for row in ladder_rows:
                key = id_to_key.get(int(row["skill_id"]))
                if key:
                    context[key]["ladder_max_level"] = int(row.get("max_level") or 0)

        return context

    def resolve_role_domain_for_clusters(self, clusters: list[str]) -> str | None:
        """Map L2 taxonomy cluster names → best matching jobs.role_domain.

        Uses the taxonomy chain: clusters → skills.l2_cluster → job_skills → jobs.role_domain.
        Samples up to 100 jobs to find the dominant domain (avoids URL-length explosion).
        """
        if not clusters:
            return None

        # skills table has l2_cluster (denormalized from taxonomy) — small result, fine URL
        skills_result = (
            self._db.table("skills")
            .select("id")
            .in_("l2_cluster", clusters)
            .execute()
        )
        skill_ids = [row["id"] for row in (skills_result.data or [])]
        if not skill_ids:
            return None

        # skill_ids are integers — short URL even for 200 skills
        js_result = (
            self._db.table("job_skills")
            .select("job_id")
            .in_("skill_id", skill_ids)
            .limit(200)
            .execute()
        )
        job_ids_sample = list({row["job_id"] for row in (js_result.data or [])})[:100]
        if not job_ids_sample:
            return None

        # 100 UUIDs × 37 chars = ~3,700 chars — within PostgREST URL limits
        jobs_result = (
            self._db.table("jobs")
            .select("role_domain")
            .in_("job_id", job_ids_sample)
            .not_.is_("role_domain", "null")
            .execute()
        )
        role_counts: Counter[str] = Counter()
        for row in (jobs_result.data or []):
            domain = (row.get("role_domain") or "").strip()
            if domain:
                role_counts[domain] += 1

        return role_counts.most_common(1)[0][0] if role_counts else None


    def fetch_company_jobs_page(
        self,
        company_name: str,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """All jobs for a company, paginated, with primary skills per job.

        Pagination lives at the DB seam: the page window and the company total
        come back in one round-trip (the feed idiom). A big company (Accenture
        ~2.7k rows) costs one 50-row fetch, not a full-table pull sorted+sliced
        in Python — the last read-path latency residual of backlog #21.

        Goes through the `company_open_roles_page` RPC rather than PostgREST
        because the fast plan needs `lower(company_name) =` in the query and
        PostgREST cannot express it. The `.ilike()` this replaced was the
        platform's **#1 database consumer** — 5,694 calls, mean 1,268ms, 7,222
        seconds total, `max_exec_time` pinned at the 8s statement_timeout, i.e.
        being killed mid-scan. `~~*` cannot use the btree on `company_name`, so
        with `ORDER BY job_id LIMIT 50` the planner walked `jobs_pkey` expecting
        to fill the limit early (estimated 1,620 matches, actual 4) and filtered
        76,545 rows: 44,517ms over 75,346 buffers. Through the RPC and
        `idx_jobs_lower_company_active_jobid`: 4.5ms over 5 buffers.

        **That 4.5ms was measured as `service_role` and was never true for a
        real caller.** Re-measured 2026-08-25 as the roles the app uses, on the
        same 50-row page:

            service_role      152ms /  1,337 buffers
            anon            3,673ms / 13,068 buffers
            authenticated   6,208ms / 13,070 buffers

        13,070 buffers is the whole jobs heap (100MB ~ 12,800 blocks) for 50
        rows: `idx_jobs_lower_company_active_jobid` is PARTIAL on
        `is_active AND listing_confidence='active'`, and the jobs RLS policy
        reaches that branch only through an `OR`, so the planner fell back to a
        BitmapOr and rechecked every candidate from the heap. Playbook trap 5.

        Migration `20260825090000` marks the function SECURITY DEFINER — safe
        because its WHERE clause IS the policy's public branch, proved by
        byte-identical result sets for a user who owns created jobs and for
        `anon` across 9 companies. After: **5.4ms / 1,341 buffers authed**.

        No call site ever passed a wildcard — `.ilike()` here was case-insensitive
        EXACT match, which `lower(x) = lower(y)` reproduces exactly.

        **2026-10-03: the count was the cost, and the skills were a second hop.**
        `count(*) over ()` read every matching row to number fifty: Axis Bank
        (14,259 live) took 10,480ms for a page whose index scan is 14.8ms. The
        total now comes from `company_directory`, primary skills ride in the same
        call, and the route makes one Supabase hop instead of two: 228ms.
        """
        start = max(0, (page - 1)) * page_size
        # One round trip (#82 R5): roles grouped by `job_search_index.role_key`
        # with each role's opening count, primary skills, total live openings,
        # and distinct role count (`company_roles_page`, 20261224232000). One
        # row more than the page answers "is there a next page" directly.
        rows = (
            self._db.rpc(
                "company_roles_page",
                {"p_company": company_name, "p_limit": page_size + 1, "p_offset": start},
            ).execute()
        ).data or []
        fetched = [dict(r) for r in rows if r.get("job_id")]
        has_next = len(fetched) > page_size
        page_rows = fetched[:page_size]
        min_floor = start + len(page_rows) + (1 if has_next else 0)
        snapshot_total = int(page_rows[0].get("total_count") or 0) if page_rows else 0
        # A company that arrived after the last directory refresh still counts
        # the roles it is showing; the page is never larger than its own total.
        total = max(snapshot_total, min_floor)
        raw_role_total = page_rows[0].get("role_total") if page_rows else None
        role_total = (
            max(int(raw_role_total), min_floor)
            if raw_role_total is not None
            else total
        )
        for row in page_rows:
            _hydrate_location_fields(row)

        return {
            "company_name": company_name,
            "total": total,
            "role_total": role_total,
            "jobs": [
                {
                    "job_id": r["job_id"],
                    "title": r.get("job_title") or "Untitled role",
                    "location": r.get("location"),
                    "location_city": r.get("location_city"),
                    "location_country": r.get("location_country"),
                    "location_mode": r.get("location_mode"),
                    "primary_skills": list(r.get("primary_skills") or []),
                    "openings": max(1, int(r.get("openings") or 1)),
                }
                for r in page_rows
            ],
            "page": page,
            "page_size": page_size,
            "has_next": has_next,
        }


def get_public_jobs_repository() -> JobsRepository:
    # Public endpoints have no JWT — admin client reads global reference data.
    return JobsRepository(get_supabase_admin())


def get_token_jobs_repository(db: Client = Depends(get_user_db)) -> JobsRepository:
    return JobsRepository(db, admin_db=get_supabase_admin())


def get_admin_jobs_repository() -> JobsRepository:
    """Admin factory — worker / ops only. Not for user-facing routes.

    Uses the batch PostgREST client (120s). The Match Run's candidate-pool read
    is corpus work; the 8s web deadline timed out a Direction-save run in
    12s (2026-09-17) and RQ reported Job OK because the caller swallowed it.
    """
    return JobsRepository(get_supabase_admin_batch())
