"""services/followed_company_alerts.py — bell alerts for followed companies (W4).

46 people explicitly followed companies asking Myro to tell them when new roles
land. Before W4 (`specs/ARCHITECTURE_ONE_MAIN_BUTTON.md` §8), nothing wrote a
bell row for those follows — the bell only announced the generic corpus-wide
`"N new roles to search"` count.

Model (matches `services/new_inventory.py`):
  * Runs off the read path via `BackgroundTasks`, beside
    `new_inventory.announce_for_user` on the user's visit (`GET /jobs/matches`).
  * Cheapest gate first: reads `followed_companies` first so the ~96% of users
    with no follows exit after one indexed lookup.
  * Counts LIVE roles (`listing_liveness.live_only`) at each followed company
    whose DB landing time (`jobs.ingested_at`) post-dates this user's last
    match compute (`user_profiles.last_match_run_at`, falling back to
    `MAX(user_job_matches.computed_at)`, matching `count_new_jobs_for_user`).
  * One `user_notifications` row per `(user_id, kind, source_id)` updated in
    place via `idx_user_notifications_source` — never stacked. Obeys the
    "New matches" toggle (`bell.MATCH_KINDS`) and opens `/companies/{slug}`.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from supabase import Client

from app.database import get_supabase_admin
from app.services.listing_liveness import live_only

logger = logging.getLogger(__name__)

KIND = "followed_company_roles"
DEBOUNCE_HOURS = 24
_MAX_SMALLINT = 32_767
_BODY = "New live roles since your last search."

__all__ = [
    "KIND",
    "DEBOUNCE_HOURS",
    "source_key",
    "company_action_url",
    "sync_for_user",
    "announce_for_user",
    "resolve_for_user",
]


def _normalize_company(company_name: str) -> str:
    return " ".join(str(company_name or "").split())


def source_key(company_name: str) -> str:
    """Stable per-company key for `idx_user_notifications_source`."""
    clean = _normalize_company(company_name)
    return f"company:{clean.casefold()}" if clean else ""


def company_action_url(company_name: str) -> str:
    """Deep-link to the company's live roles page (`/companies/[slug]`)."""
    clean = _normalize_company(company_name)
    if not clean:
        return "/companies"
    return f"/companies/{quote(clean, safe='')}"


def _title(company_name: str, count: int) -> str:
    return f"{company_name} posted {count:,} new role{'s' if count != 1 else ''}"


def _parse_iso_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _last_match_run_at(db: Client, user_id: str) -> datetime | None:
    """Same baseline as `count_new_jobs_for_user` and `JobsRepository.last_match_run_at`."""
    profile_rows = (
        db.table("user_profiles")
        .select("last_match_run_at")
        .eq("id", user_id)
        .limit(1)
        .execute()
    ).data or []
    marker = _parse_iso_dt(profile_rows[0].get("last_match_run_at")) if profile_rows else None
    if marker is not None:
        return marker

    legacy = (
        db.table("user_job_matches")
        .select("computed_at")
        .eq("user_id", user_id)
        .order("computed_at", desc=True)
        .limit(1)
        .execute()
    ).data or []
    return _parse_iso_dt(legacy[0].get("computed_at")) if legacy else None


def _followed_company_names(db: Client, user_id: str) -> list[str]:
    rows = (
        db.table("followed_companies")
        .select("company_name")
        .eq("user_id", user_id)
        .execute()
    ).data or []
    seen: set[str] = set()
    names: list[str] = []
    for row in rows:
        clean = _normalize_company(row.get("company_name") or "")
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            names.append(clean)
    return names


def _count_live_new_roles(db: Client, company_name: str, since_iso: str) -> int:
    """Exact count of live roles at one company since `since_iso`.

    Uses `count="exact"` with `limit(1)` so PostgREST's 1,000-row cap never
    truncates large employers (e.g. Accenture, Axis Bank) while returning at
    most one minimal row over the wire and riding `idx_jobs_live_company_first_seen`.
    """
    result = (
        live_only(db.table("jobs").select("job_id", count="exact"))
        .eq("company_name", company_name)
        .gt("ingested_at", since_iso)
        .limit(1)
        .execute()
    )
    if result.count is not None:
        return int(result.count)
    return len(result.data or [])


def _existing_rows_by_source(db: Client, user_id: str) -> dict[str, dict[str, Any]]:
    rows = (
        db.table("user_notifications")
        .select("id, source_id, title, action_url, match_count, read_at")
        .eq("user_id", user_id)
        .eq("kind", KIND)
        .execute()
    ).data or []
    by_source: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("source_id") or "")
        if key:
            by_source[key] = row
    return by_source


def _should_reopen(
    existing: dict[str, Any],
    *,
    count: int,
    since: datetime,
    now: datetime,
) -> bool:
    """Decide whether a previously read/resolved row should reopen as unread.

    * `prev_count <= 0`: resolved by a match run or unfollow (`resolve_for_user`
      sets `match_count = 0` so the ~100ms clock skew between `mark_match_run`
      and `resolve_for_user` never swallows the next role).
    * `seen_at <= since`: a match run landed after the user saw this row, so
      the new count is genuinely from a fresh window.
    * Same match window (`seen_at > since` and `prev_count > 0`): never re-nag
      for the same count the user already clicked; only reopen once more roles
      have landed AND the 24h debounce window has passed.
    """
    prev_count = int(existing.get("match_count") or 0)
    if prev_count <= 0:
        return True

    seen_at = _parse_iso_dt(existing.get("read_at"))
    if seen_at is None or seen_at <= since:
        return True

    if count <= prev_count:
        return False

    return now - seen_at >= timedelta(hours=DEBOUNCE_HOURS)


def _mark_stale_read(
    db: Client,
    user_id: str,
    existing: dict[str, Any],
    now_iso: str,
) -> None:
    query = db.table("user_notifications").update({"read_at": now_iso, "match_count": 0})
    row_id = existing.get("id")
    if row_id is not None:
        query = query.eq("id", row_id)
    else:
        query = (
            query.eq("user_id", user_id)
            .eq("kind", KIND)
            .eq("source_id", existing["source_id"])
        )
    query.is_("read_at", "null").execute()


def sync_for_user(
    db: Client,
    user_id: str,
    *,
    now: datetime | None = None,
) -> int:
    """Project live post-search roles at followed companies into `user_notifications`.

    Returns the number of bell rows created or updated.
    """
    names = _followed_company_names(db, user_id)
    if not names:
        return 0

    since = _last_match_run_at(db, user_id)
    if since is None:
        return 0

    clock = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_iso = clock.isoformat()
    since_iso = since.astimezone(timezone.utc).isoformat()

    existing_by_source = _existing_rows_by_source(db, user_id)
    active_keys = {source_key(name) for name in names}

    # Retire any stale unread rows for companies the user no longer follows.
    for key, row in existing_by_source.items():
        if key not in active_keys and row.get("read_at") is None:
            _mark_stale_read(db, user_id, row, now_iso)

    changed = 0
    for company_name in names:
        key = source_key(company_name)
        count = _count_live_new_roles(db, company_name, since_iso)
        existing = existing_by_source.get(key)

        if count <= 0:
            if existing is not None and existing.get("read_at") is None:
                _mark_stale_read(db, user_id, existing, now_iso)
            continue

        stored_count = min(count, _MAX_SMALLINT)
        title = _title(company_name, count)
        action_url = company_action_url(company_name)

        if existing is not None:
            if existing.get("read_at") is None:
                if (
                    int(existing.get("match_count") or 0) == stored_count
                    and existing.get("title") == title
                    and existing.get("action_url") == action_url
                ):
                    continue
            elif not _should_reopen(existing, count=stored_count, since=since, now=clock):
                continue

        db.table("user_notifications").upsert(
            {
                "user_id": user_id,
                "kind": KIND,
                "source_id": key,
                "title": title,
                "body": _BODY,
                "action_url": action_url,
                "match_count": stored_count,
                "read_at": None,
                "created_at": now_iso,
            },
            on_conflict="user_id,kind,source_id",
        ).execute()
        changed += 1

    return changed


def announce_for_user(
    user_id: str,
    db: Client | None = None,
    *,
    now: datetime | None = None,
) -> int:
    """Best-effort background entrypoint beside `new_inventory.announce_for_user`.

    Runs off the read path so a database hiccup costs the bell row, never the
    user's feed.
    """
    try:
        client = db if db is not None else get_supabase_admin()
        changed = sync_for_user(client, user_id, now=now)
        if changed:
            logger.info(
                "metric followed_company_alerts.announced user=%s companies=%d",
                user_id,
                changed,
            )
        return changed
    except Exception as exc:  # noqa: BLE001 — off-read-path projection never raises
        logger.warning(
            "followed_company_alerts: announce failed user=%s: %s",
            user_id,
            exc,
        )
        return 0


def resolve_for_user(
    user_id: str,
    *,
    company_name: str | None = None,
    db: Client | None = None,
    now: datetime | None = None,
) -> None:
    """Retire unread followed-company alerts after a match search or unfollow."""
    try:
        client = db if db is not None else get_supabase_admin()
        now_iso = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        query = (
            client.table("user_notifications")
            .update({"read_at": now_iso, "match_count": 0})
            .eq("user_id", user_id)
            .eq("kind", KIND)
            .is_("read_at", "null")
        )
        if company_name is not None:
            key = source_key(company_name)
            if not key:
                return
            query = query.eq("source_id", key)
        query.execute()
    except Exception as exc:  # noqa: BLE001 — resolve is best-effort
        logger.warning(
            "followed_company_alerts: resolve failed user=%s company=%s: %s",
            user_id,
            company_name,
            exc,
        )
