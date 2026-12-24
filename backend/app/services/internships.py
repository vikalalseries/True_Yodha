"""Paid internships: corpus intern roles plus listings posted on Myro.

Career-page internships still apply on the company portal. Hosted internships
(`listing_venue=myro`) apply in-app. Unpaid hosted listings are refused.

A hosted post is held (`hosted_review=pending`, `is_active` false) until a
person at Myro clears it, so a fake internship never reaches a seeker. Every
live read already leaves an inactive row out; clearing is the one flip.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from app.repositories.live_list import internship_rank_rows, internship_rows, internship_rows_by_id
from app.services import direction
from app.services.concurrent_reads import run_concurrently
from app.services.job_importer import company_industry
from app.services.listing_liveness import live_only
from app.services.listing_time import CARD_COLUMNS, HOSTED_COLUMNS, verdict as listing_time
from app.services.matching.role_card import RoleSet, one_per_role, passed_by

_INTERN_TITLE = re.compile(r"\bintern(?:ship)?\b", re.I)
_SELECT = (
    "job_id, job_title, company_name, job_description, industry, apply_url, "
    "location, location_city, location_country, location_mode, locations, "
    "role_family, seniority_level, min_years_experience, max_years_experience, "
    f"main_skills, {HOSTED_COLUMNS}, {CARD_COLUMNS}"
)
HOSTED_SELECT = f"{_SELECT}, hosted_review, hosted_reviewed_at, created_by_user_id"
REVIEW_DECISIONS = {"clear": "cleared", "refuse": "refused"}


class UnpaidInternshipError(ValueError):
    """Hosted internships must pay a stipend."""


def is_intern_job(row: dict[str, Any]) -> bool:
    if (row.get("employment_kind") or "") == "internship":
        return True
    if (row.get("seniority_level") or "").lower() == "intern":
        return True
    if int(row.get("stipend_low_inr") or 0) > 0 or int(row.get("stipend_high_inr") or 0) > 0:
        return True
    return bool(_INTERN_TITLE.search(str(row.get("job_title") or "")))


def require_paid(low: int | None, high: int | None) -> int:
    stipend = int(low or 0)
    if stipend <= 0:
        stipend = int(high or 0)
    if stipend <= 0:
        raise UnpaidInternshipError("Paid internships only")
    return stipend


def hosted_job_id() -> str:
    return f"myro_{uuid.uuid4().hex[:16]}"


def hosted_job_row(
    user_id: str, body: dict[str, Any], *, now: datetime, industry: str
) -> dict[str, Any]:
    kind = str(body.get("employment_kind") or "internship")
    if kind not in {"internship", "full_time"}:
        raise ValueError("employment_kind must be internship or full_time")
    if kind == "internship":
        low = require_paid(body.get("stipend_low_inr"), body.get("stipend_high_inr"))
        high = int(body.get("stipend_high_inr") or low)
        if high < low:
            high = low
        months = int(body.get("duration_months") or 0)
        if months < 1:
            raise ValueError("duration_months must be at least 1")
        seniority = "intern"
        ppo = bool(body.get("ppo"))
        years_from = None
        years_to = None
    else:
        # A stipend on a job would make the card read as an internship.
        low = None
        high = None
        months = None
        seniority = None
        ppo = None
        # The years decide who the job reaches (private.hosted_fit). 0 is a
        # fresher; no answer is refused rather than read as 0.
        if body.get("min_years_experience") is None:
            raise ValueError("min_years_experience is required for a job")
        years_from = int(body["min_years_experience"])
        if years_from < 0:
            raise ValueError("min_years_experience cannot be negative")
        raw_to = body.get("max_years_experience")
        years_to = None if raw_to is None else max(int(raw_to), years_from)
    title = str(body.get("job_title") or "").strip()
    company = str(body.get("company_name") or "").strip()
    description = str(body.get("job_description") or "").strip()
    if len(title) < 3 or len(company) < 2 or len(description) < 20:
        raise ValueError("company, title and description are required")
    mode = str(body.get("location_mode") or "onsite")
    if mode not in {"onsite", "hybrid", "remote"}:
        raise ValueError("location_mode must be onsite, hybrid or remote")
    skills = [str(s).strip() for s in (body.get("skills") or []) if str(s).strip()]
    stamp = now.isoformat()
    marker = int(now.strftime("%Y%m%d"))
    return {
        "job_id": hosted_job_id(),
        "job_title": title,
        "company_name": company,
        "industry": industry,
        "location": (str(body.get("location") or "").strip() or None),
        "location_mode": mode,
        "job_description": description,
        "main_skills": skills[:12],
        "first_seen": marker,
        "last_seen": marker,
        "batch_date": marker,
        "ingestion_source": "myro_hosted",
        "quality_status": "user_confirmed",
        "created_by_user_id": user_id,
        "listing_venue": "myro",
        "employment_kind": kind,
        "seniority_level": seniority,
        "stipend_low_inr": low,
        "stipend_high_inr": high,
        "duration_months": months,
        "ppo": ppo,
        "min_years_experience": years_from,
        "max_years_experience": years_to,
        "listing_confidence": "active",
        # Held until a person at Myro clears it (review_hosted).
        "is_active": False,
        "hosted_review": "pending",
        "last_verified_live_at": stamp,
        "last_conclusive_verification_at": stamp,
        "apply_url": None,
        "source_platform": "myro",
    }


def hosted_fields(job: dict[str, Any]) -> dict[str, Any]:
    venue = job.get("listing_venue") or "career_page"
    kind = job.get("employment_kind") or "full_time"
    return {
        "listing_venue": venue if venue in {"career_page", "myro"} else "career_page",
        "employment_kind": kind if kind in {"full_time", "internship"} else "full_time",
        "stipend_low_inr": job.get("stipend_low_inr"),
        "stipend_high_inr": job.get("stipend_high_inr"),
        "duration_months": job.get("duration_months"),
        "ppo": job.get("ppo"),
        "hosted_review": job.get("hosted_review"),
    }


def intern_card(row: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    when = listing_time(row, now=now)
    skills = [str(s).strip() for s in (row.get("main_skills") or []) if str(s).strip()]
    return {
        "job_id": str(row.get("job_id") or ""),
        "job_title": row.get("job_title") or "Internship",
        "company_name": row.get("company_name"),
        "job_description": row.get("job_description"),
        "location": row.get("location"),
        "location_city": row.get("location_city"),
        "location_country": row.get("location_country"),
        "location_mode": row.get("location_mode"),
        "locations": list(row.get("locations") or []),
        "role_family": row.get("role_family"),
        "seniority_level": row.get("seniority_level") or ("intern" if is_intern_job(row) else None),
        "min_years_experience": row.get("min_years_experience"),
        "max_years_experience": row.get("max_years_experience"),
        "source_url": row.get("apply_url"),
        **when.card(),
        "is_active": bool(row.get("is_active", True)),
        "openings": row.get("openings"),
        "skills": skills[:8],
        "matched_skills": [],
        "matched_skill_count": 0,
        "target_role_match": 0,
        **hosted_fields(row),
    }


def list_internships(
    db: Any, *, venue: str | None = None, user_id: str | None = None, limit: int = 60
) -> list[dict[str, Any]]:
    """Signed out: newest first. Signed in: without the roles they passed on,
    and the Internships list is ordered for them (`_ranked`)."""
    if user_id and venue != "myro":
        return _ranked(db, user_id, limit)
    passed = passed_by(db, user_id) if user_id else RoleSet()
    now = datetime.now(timezone.utc)
    # Myro Supported (venue="myro") is every Myro opening, jobs included. The
    # Internships list is internships only: a Myro job lives on Jobs, while
    # Myro Supported internships lead under Internships (newest-first within each group).
    rows = [
        row
        for row in internship_rows(db, venue=venue, limit=limit)
        if (venue == "myro" or is_intern_job(row)) and not passed.covers(row)
    ]
    if venue != "myro":
        rows.sort(key=lambda row: (row.get("listing_venue") or "") == "myro", reverse=True)
    return [intern_card(row, now=now) for row in rows]


def _ranked(db: Any, user_id: str, limit: int) -> list[dict[str, Any]]:
    """Every open internship, ordered before the cut: most of their skills
    first, then their target role, then newest. It orders and never filters: a
    role open in several cities is one card, for its best opening (#82)."""
    read = run_concurrently(
        {
            "rows": lambda: internship_rank_rows(db),
            "person": lambda: _skills_and_families(db, user_id),
            "passed": lambda: passed_by(db, user_id),
        },
        label="internships.ranked",
    )
    names, families = read["person"]
    open_rows = [
        row for row in read["rows"]
        if is_intern_job(row) and not read["passed"].covers(row)
    ]
    # Stable, and the rows arrive newest first, so a tie stays newest first.
    # Myro Supported internships lead under Internships (they never appear on Jobs),
    # ordered by skill overlap, then target role, then newest.
    open_rows.sort(
        key=lambda row: (
            (row.get("listing_venue") or "") == "myro",
            len(_matched(row, names)),
            _in_families(row, families),
        ),
        reverse=True,
    )
    # A post hosted on Myro is its poster's own, so it is never merged away.
    cards = one_per_role(open_rows, job=lambda row: {} if row.get("listing_venue") == "myro" else row)
    ids = [str(row["job_id"]) for row in cards[:limit]]
    full = {str(row["job_id"]): row for row in internship_rows_by_id(db, ids)}
    now = datetime.now(timezone.utc)
    return [_card_for(full[job_id], names, families, now=now) for job_id in ids if job_id in full]


def _skills_and_families(db: Any, user_id: str) -> tuple[set[str], set[str]]:
    # Imported here: the jobs repository imports this module's `hosted_fields`.
    from app.repositories.jobs import JobsRepository

    repo = JobsRepository(db, db)
    names: set[str] = set()
    for row in repo.get_user_skills_with_taxonomy(user_id):
        name = str((row.get("skills") or {}).get("display_name") or "").strip().lower()
        # A posting names the skill with or without the part in brackets, the
        # same two names `hosted_internships_for` matches on.
        names.update(n for n in (name, name.split("(")[0].strip()) if n)
    families = direction.of(repo.get_list_columns(user_id)).families
    return names, {family.casefold() for family in families}


def _matched(row: dict[str, Any], names: set[str]) -> list[str]:
    skills = (str(s).strip() for s in (row.get("main_skills") or []))
    return list(dict.fromkeys(s for s in skills if s.lower() in names))


def _in_families(row: dict[str, Any], families: set[str]) -> bool:
    return str(row.get("role_family") or "").casefold() in families


def _card_for(
    row: dict[str, Any], names: set[str], families: set[str], *, now: datetime
) -> dict[str, Any]:
    matched = _matched(row, names)
    # Matched skills lead, so the eight a card shows are the ones it counts.
    rest = [s for s in (str(s).strip() for s in (row.get("main_skills") or [])) if s and s not in matched]
    return {
        **intern_card(row, now=now),
        "skills": (matched + rest)[:8],
        "matched_skills": matched[:8],
        "matched_skill_count": len(matched[:8]),
        "target_role_match": int(_in_families(row, families)),
    }


def get_internship(db: Any, job_id: str) -> dict[str, Any] | None:
    rows = (
        live_only(db.table("jobs").select(_SELECT).eq("job_id", job_id))
        .limit(1)
        .execute()
        .data
        or []
    )
    if not rows:
        return None
    card = intern_card(rows[0], now=datetime.now(timezone.utc))
    if card["listing_venue"] != "myro" and not is_intern_job(rows[0]):
        return None
    return card


def insert_hosted(db: Any, user_id: str, body: dict[str, Any]) -> dict[str, Any]:
    industry = company_industry(db, str(body.get("company_name") or ""))
    row = hosted_job_row(user_id, body, now=datetime.now(timezone.utc), industry=industry)
    inserted = db.table("jobs").insert(row).execute().data or []
    saved = inserted[0] if inserted else row
    return intern_card(saved, now=datetime.now(timezone.utc))


def pending_reviews(db: Any, limit: int = 50) -> list[dict[str, Any]]:
    """Hosted posts waiting for a person at Myro, oldest first."""
    rows = (
        db.table("jobs")
        .select(HOSTED_SELECT)
        .eq("hosted_review", "pending")
        .order("first_seen")
        .limit(limit)
        .execute()
        .data
        or []
    )
    now = datetime.now(timezone.utc)
    return [{**intern_card(row, now=now), "poster_id": row.get("created_by_user_id")} for row in rows]


def review_hosted(db: Any, job_id: str, decision: str) -> dict[str, Any] | None:
    """Clear or refuse a held post. Only a pending post moves; returns None
    when there is no pending post with this id (already decided, or not hosted)."""
    state = REVIEW_DECISIONS[decision]
    now = datetime.now(timezone.utc)
    patch: dict[str, Any] = {"hosted_review": state, "hosted_reviewed_at": now.isoformat()}
    if state == "cleared":
        patch |= {"is_active": True, "last_verified_live_at": now.isoformat()}
    rows = (
        db.table("jobs")
        .update(patch)
        .eq("job_id", job_id)
        .eq("listing_venue", "myro")
        .eq("hosted_review", "pending")
        .execute()
        .data
        or []
    )
    if not rows:
        return None
    return {**intern_card(rows[0], now=now), "poster_id": rows[0].get("created_by_user_id")}


def internships_for(db: Any, user_id: str) -> dict[str, Any]:
    """Every live paid internship hosted on Myro, for the band above their
    judged Jobs list, plus how many are live in all. A card leaves when they
    apply or skip it, not when they only save it.

    Fit orders the band rather than filtering it: the ones they fit by
    `private.hosted_fit` (the definition behind the recruiter's "N people on
    Myro match") first, then skill overlap, then newest. These are not judged
    jobs: the list below stays judge-only (`/jobs/feed`), which is why they are
    a band and not rows in it.
    """
    out = db.rpc("hosted_internships_for", {"p_user_id": user_id}).execute().data or {}
    now = datetime.now(timezone.utc)
    cards = []
    for row in out.get("jobs") or []:
        matched = [str(s) for s in (row.get("matched_skills") or []) if s]
        cards.append({**intern_card(row, now=now), "matched_skills": matched, "matched_skill_count": len(matched)})
    return {"total": int(out.get("total") or 0), "jobs": cards}
