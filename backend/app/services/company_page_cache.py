"""The public company page, served from the shared cache (ARCHITECTURE_READ_PATH.md §47).

`/companies/{name}` and the first page of `/companies/{name}/jobs` answer the
same question for every reader: what this company has open, and what people
said about it. They describe the corpus, not the caller, so they are Tier 0 by
the read contract (§2) and belong in `shared_cache`, not on the request path.

Measured 2026-12-22 10:00Z → 12-23 10:47Z: 3,356 renders of `/companies/*`
on the web, **~85% from named crawlers** (meta-webindexer alone 2,550). Each
render that missed Next's fetch cache paid two API hops. The web's fetch cache
lives on the container's disk and every web deploy empties it (20 deploys that
day), so the API took 1,586 roles reads and ~800 summary reads for 297
companies — about five a company, spaced hours apart. Each read is one hop at
the ~300ms floor (§24) plus the company's cold heap pages (first call ~100ms,
repeat ~2ms), and a crawl burst of eight pages at once ran 2–3.4s each:
`slow_200:slow_read:...fetch_company_jobs_page` (1,231 sightings), the
`capacity_queue` and `db_stall` rows named on company paths, and the 12-21
MoEngage read timeouts.

Fresh for a day (Shivam, 2026-12-23). The jobs behind the page are scraped
once a day, and crawlers come back to each company every four to five hours:
at an hour's freshness every return was one more database read, and only the
repeats within an hour were saved (12-22: 1,572 roles reads, 297 companies,
40 repeats within an hour); the rest just moved off the request path. For the
day after, a reader gets the last answer at once and one refresh runs behind
it; past two days the read is live. Redis survives a deploy; the web's disk
does not. The web page still re-renders hourly (`revalidate = 3600` on
`app/companies/[slug]/page.tsx`): a render that found the API down caches an
empty page, and an hour is the most that should stand. Each of those
re-renders is a cache hit here.

Page 1 only. It is the page the server renders and crawlers read; later pages
are a reader clicking through, rare enough to stay live, and caching them would
let one crawler mint a key per page.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.services import shared_cache

FRESH_SECONDS = 24 * 3600
STALE_SECONDS = 24 * 3600


def _identity(company_name: str) -> str:
    # Both reads match `lower(btrim(name))` in SQL (the roles RPC) or ILIKE
    # without wildcards (reviews), so a name's case and outer spaces are not a
    # different company. The response echoes the name the caller asked with;
    # nothing cached here carries it.
    return company_name.strip().lower()


def _roles_key(company_name: str, page_size: int) -> str:
    return f"company_page:roles:{_identity(company_name)}:{page_size}"


def _summary_key(company_name: str) -> str:
    return f"company_page:summary:{_identity(company_name)}"


def open_roles(
    company_name: str,
    *,
    page: int,
    page_size: int,
    read: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """The company's live roles for one page; page 1 from the shared cache."""
    if page != 1:
        return read()
    return shared_cache.get_or_compute(
        _roles_key(company_name, page_size),
        read,
        ttl_seconds=FRESH_SECONDS,
        stale_seconds=STALE_SECONDS,
    )


def summary(
    company_name: str, *, read: Callable[[], dict[str, Any] | None]
) -> dict[str, Any] | None:
    """Reviews and whether the company has a listing; None when it has neither."""
    return shared_cache.get_or_compute(
        _summary_key(company_name),
        read,
        ttl_seconds=FRESH_SECONDS,
        stale_seconds=STALE_SECONDS,
    )


def forget_summary(company_name: str) -> None:
    """A review was written: the next reader of this company sees it."""
    shared_cache.invalidate(_summary_key(company_name))
