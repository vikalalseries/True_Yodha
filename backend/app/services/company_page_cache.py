"""Public company pages, served from the shared cache (ARCHITECTURE_READ_PATH.md §47).

Cached: `/companies/{name}` (reviews, and whether the company has a listing)
and page 1 of `/companies/{name}/jobs`. Both are the same for every caller, so
they are Tier 0 by the read contract (§2).

How long: fresh for 24h, then served stale for 24h more while one background
refresh runs; after 48h the next read goes to the database. Jobs are scraped
once a day, so a day is as fresh as the data is.

Why Redis: about 85% of company-page traffic is crawlers, reading each company
about five times a day, hours apart. The web's own fetch cache lives on its
container disk and every web deploy empties it; Redis survives deploys.

Cleared early: a company's summary, when a review is written
(`forget_summary`). Nothing else clears an entry, so a job that closed today
can show until the next refresh.

Not cached: pages 2 and later. Readers rarely reach them, and caching them
would let one crawler create a key per page.

The web page re-renders hourly (`revalidate = 3600`) on purpose: a render that
finds the API down caches an empty page, and that must not stand for a day.
Each hourly re-render is a cache hit here.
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
    return f"company_page:roles:v2:{_identity(company_name)}:{page_size}"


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
