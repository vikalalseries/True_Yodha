"""The role door: live jobs for a role, before anyone has a CV in Myro.

The first screen after a partner sign-in used to be a CV upload and nothing
else. 23 of the 53 Finlatics arrivals in the 30 days to 2026-12-23 saw it and
left without picking a file; converters uploaded a median 34s after arriving,
so the leavers most likely had no CV to hand. The partner's page had promised
them jobs. This module is what that screen now opens on: a role, and the live
jobs for it, each one a door into the upload.

ONE definition of the roles the door offers and the title phrases each one
matches. The Finlatics page states open-role counts read with the same
phrases (scripts/role_door_counts.py), so the page and the door cannot
disagree about how many jobs a role has.

The list is the same for every person who picks a role, so it is cached per
role: a cold read of the title index measured 0.5-1.3s on 2026-12-23, warm
~40ms, and nobody should pay the cold read twice in half an hour.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.repositories.jobs import JobsRepository
from app.services import shared_cache


@dataclass(frozen=True)
class DoorRole:
    slug: str
    label: str
    #: A title must contain one of these as written (case-insensitive).
    phrases: tuple[str, ...]


ROLES: tuple[DoorRole, ...] = (
    DoorRole("business-analyst", "Business Analyst", ("business analyst", "business analysis")),
    DoorRole("data-analyst", "Data Analyst", ("data analyst", "analytics analyst", "data scientist", "data science")),
    DoorRole("product-manager", "Product Manager", ("product manager", "product owner", "product analyst", "product management")),
    DoorRole(
        "financial-analyst",
        "Financial Analyst",
        ("financial analyst", "finance analyst", "fp&a", "credit analyst", "risk analyst", "investment analyst"),
    ),
    DoorRole("investment-banking", "Investment Banking", ("investment bank", "m&a", "corporate finance")),
    DoorRole("research-analyst", "Research Analyst", ("research analyst", "market research", "insights analyst", "equity research")),
)
_BY_SLUG = {role.slug: role for role in ROLES}

#: How many jobs one response carries. The screen shows a few and a "Show more".
PAGE = 24
#: The read's own ceiling (search_live_jobs caps p_limit at 500). A count at
#: the ceiling is "500+", never a number we did not read.
WINDOW = 500
#: A typed role reads `live_job_search`'s own window, which is smaller.
_SEARCH_WINDOW = 120
#: A company's jobs after this many are moved below everyone else's first ones,
#: so one bank hiring 116 product managers does not fill the screen.
_PER_COMPANY = 2
_CACHE_TTL_SECONDS = 1800
_CACHE_STALE_SECONDS = 1800
#: Bump when the cached payload's shape or a role's phrases change.
_CACHE_VERSION = 3

# A partner names its programme in its own words ("Product Management using
# AI", "Business Analyst with Excel"). Read it by the words that decide the
# role, most specific first: "Business Analyst & Data Science" is a business
# analyst programme, so its phrase is checked before "data science".
_PROGRAMME_RULES: tuple[tuple[str, str], ...] = (
    ("market research", "research-analyst"),
    ("equity research", "research-analyst"),
    ("investment bank", "investment-banking"),
    ("product", "product-manager"),
    ("business analy", "business-analyst"),
    ("data", "data-analyst"),
    ("machine learning", "data-analyst"),
    ("financ", "financial-analyst"),
    ("derivative", "financial-analyst"),
)


def role(slug: str | None) -> DoorRole | None:
    return _BY_SLUG.get(slug or "")


def role_for_programme(programme: str | None) -> DoorRole | None:
    """The door role a partner's programme points at, or None (a Full Stack
    programme has no role here; the person picks one)."""
    text = re.sub(r"\s+", " ", (programme or "").casefold()).strip()
    if not text:
        return None
    for needle, slug in _PROGRAMME_RULES:
        if needle in text:
            return _BY_SLUG[slug]
    return None


def spread_companies(rows: list[dict[str, Any]], *, per_company: int = _PER_COMPANY) -> list[dict[str, Any]]:
    """Newest first, but no company more than `per_company` times before every
    other company has had its turn. Stable: within a tier the input order holds."""
    seen: dict[str, int] = {}
    tiered: list[tuple[int, int, dict[str, Any]]] = []
    for index, row in enumerate(rows):
        company = str(row.get("company_name") or "").casefold()
        nth = seen.get(company, 0)
        seen[company] = nth + 1
        tiered.append((nth // per_company, index, row))
    return [row for _, _, row in sorted(tiered, key=lambda item: (item[0], item[1]))]


def _card(row: dict[str, Any], link: str | None) -> dict[str, Any]:
    return {
        "job_id": str(row.get("job_id") or ""),
        "title": row.get("job_title") or "",
        "company": row.get("company_name"),
        "location_city": row.get("location_city"),
        "location_country": row.get("location_country"),
        "location_mode": row.get("location_mode"),
        "first_seen": row.get("first_seen"),
        "source_url": link,
    }


def described_first(rows: list[dict[str, Any]], described: set[str]) -> list[dict[str, Any]]:
    """Jobs whose company page carries a description before those that do not.

    A quarter of these roles' live jobs (212 of 810 on 2026-12-23) are a title
    and a "No JD provided" stub. They stay in the count, because they are
    open, but a first tailored CV built against a title alone is the weakest
    one Myro can write, so they come after every job that says what it wants.
    """
    return [row for row in rows if row["job_id"] in described] + [
        row for row in rows if row["job_id"] not in described
    ]


def _read(repo: JobsRepository, rows: list[dict[str, Any]], *, window: int) -> dict[str, Any]:
    live = [row for row in rows if row.get("job_id")]
    # Only the head can reach the screen, so only the head is checked.
    head = spread_companies(live)[: PAGE * 3]
    described = repo.ids_with_description([str(row["job_id"]) for row in head])
    return _page(repo, live, described_first(head, described)[:PAGE], window=window)


def _page(repo: JobsRepository, live: list[dict[str, Any]], shown: list[dict[str, Any]], *, window: int) -> dict[str, Any]:
    links = repo.apply_links([str(row["job_id"]) for row in shown])
    return {
        "total": len(live),
        "capped": len(live) >= window,
        "jobs": [_card(row, links.get(str(row["job_id"]))) for row in shown],
    }


def open_jobs(repo: JobsRepository, door_role: DoorRole) -> dict[str, Any]:
    """Live jobs for a door role, cached per role for everyone."""
    return shared_cache.get_or_compute(
        f"role_door:v{_CACHE_VERSION}:{door_role.slug}",
        lambda: _read(repo, repo.live_title_phrases(door_role.phrases, limit=WINDOW), window=WINDOW),
        ttl_seconds=_CACHE_TTL_SECONDS,
        stale_seconds=_CACHE_STALE_SECONDS,
    )


def search_jobs(repo: JobsRepository, query: str) -> dict[str, Any]:
    """A role the chips do not name, typed. Every word of it in the title, then
    any one (`live_job_search`'s own rungs), with its own short cache."""
    rows = repo.live_job_search(query, limit=_SEARCH_WINDOW)
    if not rows:
        rows = repo.live_job_search(query, any_word=True, limit=_SEARCH_WINDOW)
    return _read(repo, rows, window=_SEARCH_WINDOW)


def company_jobs(repo: JobsRepository, company: str, query: str) -> dict[str, Any]:
    """The live jobs at a company someone named, best match for `query` first.
    When nothing there matches the words, its newest jobs: the company was named,
    so another company's job is never the answer."""
    names = repo.search_companies(company, 1)
    if not names:
        return _page(repo, [], [], window=_SEARCH_WINDOW)
    rows = repo.live_at_company(names[0], query, limit=_SEARCH_WINDOW)
    if not rows and query:
        rows = repo.live_at_company(names[0], limit=_SEARCH_WINDOW)
    return _page(repo, rows, rows[:PAGE], window=_SEARCH_WINDOW)
