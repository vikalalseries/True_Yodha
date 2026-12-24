"""The One Deep Pile module (#75 §6, ADR-0027, #72 M0).

One place answers "which jobs, in what order" for every reader of the Pile:
the drain (`feed_warm.run_feed_warm`), the list (`published_list.assemble`),
the Return door (`list_reread`), and Match Run (`jobs_workflow` +
`candidate_pool`).

- **One opening per role (#82):** a role posted in several cities is in the Pile
  once, as the opening that stands for it (`_one_opening_each`). A role the
  person passed on is not in it.
- **Followed companies first (#72 M0, Decision 6):** live jobs at followed
  companies matching the direction's Title Filter lead the Pile (capped per
  company by `FOLLOWED_PER_COMPANY`) and are judged even when the list is full.
- **Title Filter + Title Scan (#75 T1–T2):** every live title in country/level
  scope is read against the direction's `TitleFilter` (`positive`, `negative`,
  `seniority_boost`) via `public.title_scan(...)` in a worker — never on an
  HTTP read path.
- **Reciprocal-Rank Fusion (#75 T3, Decision 5):** `rest` combines Title rank
  and `MeaningAdapter` rank (`pile_order.fuse_ranks`), cached in
  `public.user_piles` (#75 T4) for instant `/market` reads (~1 ms).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import logging
from typing import Any

from app.services import direction, onboarding_service
from app.services.job_eligibility import person_year_span
from app.services.matching import role_card, title_filter
from app.services.matching.title_filter import TitleFilter

logger = logging.getLogger(__name__)

#: Cached Pile freshness window (seconds). `job_search_index`, which it is built
#: from, is rebuilt after each publish and at least daily.
PILE_CACHE_TTL_SECONDS = 3600

#: Most jobs any one followed company puts at the front of the pile. The rest of
#: its jobs stay in the ordinary pile at their fused rank.
FOLLOWED_PER_COMPANY = 10

#: Most jobs in the ordinary pile, by title rank, counted after the person's cities
#: and one per role. Nobody is read past it, and every /market load carries the ids.
PILE_LIMIT = 1000


@dataclass(frozen=True)
class Pile:
    #: At followed companies; read first, and even when the list is full.
    followed: list[str]
    #: The ordinary pile, ordered by fused Title + Meaning rank, without followed.
    rest: list[str]
    #: The company names the person follows, as stored. A card at one of them
    #: says so (`published_list._card`).
    companies: frozenset[str]

    @property
    def ids(self) -> list[str]:
        return self.followed + self.rest


def _ids(raw: list[Any] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for job_id in raw or []:
        text = str(job_id or "")
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


# ── Deep Pile seam (#75 T2–T4) ───────────────────────────────────────────────

_TITLE_SCAN_RPC = "title_scan_rows"


@dataclass(frozen=True)
class TitleScanHit:
    job_id: str
    company_name: str
    title_score: float
    hit_count: int
    boosted: bool
    has_jd: bool
    last_verified_live_at: str | None
    role_key: str | None = None
    title_rank: int = 0


@dataclass(frozen=True)
class PileCursor:
    """Bookmark into one cached Pile snapshot (`pile_id` keyed to direction +
    filter + eval context) at 0-based `offset`."""

    pile_id: str
    offset: int = 0


@dataclass(frozen=True)
class PilePage:
    ids: tuple[str, ...]
    followed_ids: tuple[str, ...]
    next_cursor: PileCursor | None
    at_end: bool
    total: int


@dataclass(frozen=True)
class PileSummary:
    pile_id: str
    total: int
    followed_total: int
    read: int
    pending: int
    followed_unread: int
    ready: bool
    at_end: bool


@dataclass(frozen=True)
class CachedPile:
    """One materialized Pile snapshot stored in `public.user_piles` (#75 T4).

    Carries the same `followed` / `rest` / `companies` / `ids` attributes as
    `Pile`, plus `pile_id` and `built_at` so callers can detect staleness and
    page deterministically.
    """

    pile_id: str
    followed: list[str]
    rest: list[str]
    companies: frozenset[str]
    built_at: str | None = None

    @property
    def ids(self) -> list[str]:
        return self.followed + self.rest

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "CachedPile":
        return cls(
            pile_id=str(row.get("pile_id") or ""),
            followed=_ids(row.get("followed_ids")),
            rest=_ids(row.get("rest_ids")),
            companies=frozenset(_clean_list(row.get("followed_companies"))),
            built_at=str(row["built_at"]) if row.get("built_at") is not None else None,
        )


def _clean_list(values: list[str] | tuple[str, ...] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        text = str(raw or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def rank_title_hits(hits: list[TitleScanHit]) -> list[TitleScanHit]:
    """Deterministic title ordering: weighted phrase score, seniority boost,
    real description over title-only, freshness, then job_id ascending."""
    ordered = sorted(hits, key=lambda h: h.job_id)
    ordered.sort(
        key=lambda h: (
            float(h.title_score),
            1 if h.boosted else 0,
            1 if h.has_jd else 0,
            h.last_verified_live_at or "",
        ),
        reverse=True,
    )
    return [replace(h, title_rank=idx) for idx, h in enumerate(ordered, start=1)]


def scan_titles(
    db: Any,
    tf: TitleFilter,
    *,
    countries: list[str] | None = None,
    year_span: tuple[float, float] | None = None,
    prefer: list[str] | None = None,
) -> list[TitleScanHit]:
    """Run `public.title_scan` over every live title in scope (worker-only).

    Never called on an HTTP read path: the drain builds and caches the ordered
    pile, and `/market` reads the cache. `title_scan_rows` returns the whole scan
    as one value: the API cuts any function's rows at 1,000.

    The scan returns one job per company, role and place. `prefer` names the jobs
    this person was already judged on: where one of them is a copy of the role,
    it is the copy returned, so the role is not judged again (#82).
    """
    pos = _clean_list(tf.positive)
    if not pos:
        return []
    params: dict[str, Any] = {
        "p_positive": pos,
        "p_negative": _clean_list(tf.negative),
        "p_boost": _clean_list(tf.seniority_boost),
        "p_countries": [c.lower() for c in _clean_list(countries)],
    }
    if year_span is not None:
        lo, hi = year_span
        params["p_year_hi"] = hi
        params["p_centre"] = (lo + hi) / 2.0
    if prefer:
        params["p_prefer"] = prefer

    rows = db.rpc(_TITLE_SCAN_RPC, params).execute().data or []
    hits: list[TitleScanHit] = []
    seen: set[str] = set()
    for row in rows:
        jid = str(row.get("job_id") or "")
        if not jid or jid in seen:
            continue
        seen.add(jid)
        hits.append(
            TitleScanHit(
                job_id=jid,
                company_name=str(row.get("company_name") or ""),
                title_score=float(row.get("title_score") or 0.0),
                hit_count=int(row.get("hit_count") or 0),
                boosted=bool(row.get("boosted")),
                has_jd=bool(row.get("has_jd")),
                last_verified_live_at=(
                    str(row["last_verified_live_at"])
                    if row.get("last_verified_live_at") is not None
                    else None
                ),
                role_key=row.get("role_key"),
            )
        )
    return rank_title_hits(hits)


def _judged_job_ids(db: Any, user_id: str) -> list[str]:
    from app.repositories.job_skills_read_model import fetch_all_rows

    rows = fetch_all_rows(
        db,
        table="user_job_matches",
        columns="id, job_id",
        query_builder=lambda q: q.eq("user_id", user_id),
    )
    return sorted({str(row["job_id"]) for row in rows if row.get("job_id")})


def scan_for_profile(
    db: Any, tf: TitleFilter, profile: dict[str, Any], *, prefer: list[str] | None = None
) -> list[TitleScanHit]:
    """Every live title in this person's countries and years, no silent count cap."""
    return scan_titles(
        db,
        tf,
        countries=profile.get("target_location_countries") or None,
        year_span=person_year_span(profile),
        prefer=prefer,
    )


def _one_opening_each(
    hits: list[TitleScanHit], *, judged: list[str], passed: role_card.RoleSet
) -> list[TitleScanHit]:
    """One opening per role, of the ones in this person's cities, without the
    roles they passed on. The opening already judged for them stands for its role,
    so the role is not judged again; then one with a description, then the last
    confirmed."""
    known = set(judged)
    by_standing = sorted((h for h in hits if not passed.covers(vars(h))), key=lambda h: h.job_id)
    by_standing.sort(
        key=lambda h: (h.job_id in known, h.has_jd, h.last_verified_live_at or ""), reverse=True
    )
    return rank_title_hits(role_card.one_per_role(by_standing, job=vars))


def _followed_first(
    hits: list[TitleScanHit], companies: list[str]
) -> tuple[list[TitleScanHit], list[TitleScanHit]]:
    """The best few at each company they follow, then everything else."""
    names = set(companies)
    taken: Counter[str] = Counter()
    lead: list[TitleScanHit] = []
    for hit in hits:
        if hit.company_name in names and taken[hit.company_name] < FOLLOWED_PER_COMPANY:
            taken[hit.company_name] += 1
            lead.append(hit)
    lead_ids = {h.job_id for h in lead}
    return rank_title_hits(lead), rank_title_hits([h for h in hits if h.job_id not in lead_ids])


def _filter_admitted(
    db: Any,
    profile: dict[str, Any],
    hits: list[TitleScanHit],
) -> list[TitleScanHit]:
    """Keep only hits this person's Admission gate (location + level + liveness)
    can actually show on `/market`.

    `public.title_scan` scopes by country and rough years; without this filter,
    `user_piles` fills with out-of-city jobs (e.g. 52%+ Hyderabad/Gurugram rows
    for a Mumbai/Bengaluru user) and `feed_warm` spends LLM calls and coins
    judging jobs that `published_list` immediately hides. Fail-soft when the
    caller's fake DB has no `jobs` rows (unit tests)."""
    if not hits or not direction.locations(profile) or not hasattr(db, "table"):
        return hits
    from app.services.matching import admission

    meta_by_id: dict[str, dict[str, Any]] = {}
    ids = [h.job_id for h in hits]
    try:
        for start in range(0, len(ids), 150):
            chunk = ids[start : start + 150]
            rows = (
                db.table("jobs")
                .select(
                    "job_id, location_city, location, location_country, location_mode, "
                    "location_states, min_years_experience, max_years_experience, "
                    "seniority_level, is_active, quarantined_at, retired_at"
                )
                .in_("job_id", chunk)
                .execute()
                .data
                or []
            )
            for row in rows:
                jid = str(row.get("job_id") or "")
                if jid:
                    meta_by_id[jid] = row
    except Exception as exc:  # noqa: BLE001 — fail-soft if metadata read hiccups
        logger.warning("metric pile.admission_filter_skipped reason=%s", exc.__class__.__name__)
        return hits

    if not meta_by_id:
        return hits
    kept = [
        h
        for h in hits
        if (meta := meta_by_id.get(h.job_id)) is None or admission.admit(profile, meta).admitted
    ]
    return rank_title_hits(kept)


def pile_key(
    profile: dict[str, Any],
    tf: TitleFilter,
    followed_companies: list[str] | set[str] | frozenset[str] | None = None,
) -> str:
    """Deterministic `pile_id` bound to eval context + TitleFilter + followed companies."""
    countries = sorted(c.lower() for c in _clean_list(profile.get("target_location_countries")))
    locations = sorted(c.lower() for c in _clean_list(profile.get("target_locations")))
    span = person_year_span(profile)
    payload = json.dumps(
        {
            "eval_ctx": onboarding_service.eval_context_key(profile),
            "filter": tf.filter_hash,
            "followed": sorted(_clean_list(list(followed_companies or []))),
            "countries": countries,
            "locations": locations,
            "span": [span[0], span[1]] if span is not None else None,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _age_seconds(stamp: str | None, now: datetime) -> float:
    if not stamp:
        return float("inf")
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return float("inf")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (now - parsed).total_seconds()


def is_fresh(
    cached: CachedPile | None,
    *,
    expected_pile_id: str | None = None,
    max_age_seconds: int = PILE_CACHE_TTL_SECONDS,
    now: datetime | None = None,
) -> bool:
    """Whether a cached Pile snapshot is still current for this direction/filter/TTL."""
    if cached is None or not cached.pile_id:
        return False
    if expected_pile_id and cached.pile_id != expected_pile_id:
        return False
    age = _age_seconds(cached.built_at, now or datetime.now(timezone.utc))
    return age <= max_age_seconds


def load_cached(
    db: Any,
    user_id: str,
    *,
    expected_pile_id: str | None = None,
    track_id: int | None = None,
    max_age_seconds: int | None = None,
) -> CachedPile | None:
    """Instant PK read of the cached Pile (`public.user_piles`). Zero scans."""
    from app.repositories.user_piles import UserPilesRepository

    row = UserPilesRepository(db).get(user_id, track_id=track_id)
    if not row:
        return None
    cached = CachedPile.from_row(row)
    if expected_pile_id and cached.pile_id != expected_pile_id:
        return None
    if max_age_seconds is not None and not is_fresh(cached, max_age_seconds=max_age_seconds):
        return None
    return cached


def page(
    cached: CachedPile,
    cursor: PileCursor | None = None,
    size: int = 15,
) -> PilePage:
    """Slice one deterministic page out of a cached Pile snapshot."""
    ids = cached.ids
    total = len(ids)
    offset = 0
    if cursor is not None and cursor.pile_id == cached.pile_id and cursor.offset > 0:
        offset = min(cursor.offset, total)
    limit = max(1, int(size))
    chunk = tuple(ids[offset : offset + limit])
    followed_set = set(cached.followed)
    chunk_followed = tuple(jid for jid in chunk if jid in followed_set)
    next_offset = offset + len(chunk)
    at_end = next_offset >= total
    next_cursor = None if at_end else PileCursor(pile_id=cached.pile_id, offset=next_offset)
    return PilePage(
        ids=chunk,
        followed_ids=chunk_followed,
        next_cursor=next_cursor,
        at_end=at_end,
        total=total,
    )


def summary(
    cached: CachedPile | None,
    judged_ids: set[str],
    *,
    ready: bool | None = None,
) -> PileSummary:
    """Summarize pile progress against the person's current judged verdicts."""
    if cached is None:
        return PileSummary(
            pile_id="",
            total=0,
            followed_total=0,
            read=0,
            pending=0,
            followed_unread=0,
            ready=bool(ready) if ready is not None else False,
            at_end=False,
        )
    all_ids = cached.ids
    read_count = sum(1 for jid in all_ids if jid in judged_ids)
    pending_count = max(0, len(all_ids) - read_count)
    followed_unread = sum(1 for jid in cached.followed if jid not in judged_ids)
    is_ready = True if ready is None else bool(ready)
    return PileSummary(
        pile_id=cached.pile_id,
        total=len(all_ids),
        followed_total=len(cached.followed),
        read=read_count,
        pending=pending_count,
        followed_unread=followed_unread,
        ready=is_ready,
        at_end=is_ready and pending_count == 0,
    )


def invalidate(
    db: Any,
    user_id: str,
    *,
    track_id: int | None = None,
    all_tracks: bool = False,
) -> None:
    """Drop cached Pile row(s) after direction, filter, CV, or follow edits."""
    if db is None or not hasattr(db, "table"):
        return
    from app.repositories.user_piles import UserPilesRepository

    try:
        UserPilesRepository(db).delete(user_id, track_id=track_id, all_tracks=all_tracks)
    except Exception as exc:  # noqa: BLE001 — invalidation must never break a user write
        logger.warning("metric pile.invalidate_failed user=%s reason=%s", user_id, exc.__class__.__name__)


async def build(
    db: Any,
    user_id: str,
    profile: dict[str, Any],
    *,
    followed_companies: list[str] | set[str] | frozenset[str] | None = None,
    tf: TitleFilter | None = None,
    track_id: int | None = None,
    adapter: Any | None = None,
) -> CachedPile:
    """Worker-only full Pile build: TitleFilter -> title_scan -> MeaningAdapter
    -> RRF fusion -> write `public.user_piles`. Never called on an HTTP read."""
    from app.repositories.title_filters import TitleFiltersRepository
    from app.repositories.user_piles import UserPilesRepository
    from app.services.matching import meaning_adapter, pile_order

    names = sorted(_clean_list(list(followed_companies or [])))
    aim = direction.of(profile)
    if not aim.is_set:
        empty = CachedPile(
            pile_id="",
            followed=[],
            rest=[],
            companies=frozenset(names),
            built_at=datetime.now(timezone.utc).isoformat(),
        )
        return empty

    active_tf = tf
    if active_tf is None:
        resolved, tf_status = title_filter.resolve_for_user(
            TitleFiltersRepository(db), user_id, profile, track_id=track_id
        )
        if tf_status == "drafting":
            drafted = await title_filter.run_draft(db, user_id, track_id=track_id)
            active_tf = drafted if (drafted and drafted.positive) else resolved
        else:
            active_tf = resolved

    judged = _judged_job_ids(db, user_id)
    hits = _filter_admitted(db, profile, scan_for_profile(db, active_tf, profile, prefer=judged))
    hits = _one_opening_each(hits, judged=judged, passed=role_card.passed_by(db, user_id))
    followed_hits, rest_hits = _followed_first(hits, names)
    rest_hits = rest_hits[:PILE_LIMIT]
    meaning = adapter if adapter is not None else meaning_adapter.default_adapter()
    meaning_ranks = meaning.rank_candidates(db, profile, rest_hits) if rest_hits else {}
    fused_rest = pile_order.fuse_ranks(rest_hits, meaning_ranks)

    followed_ids = [h.job_id for h in followed_hits]
    rest_ids = [h.job_id for h in fused_rest]
    pid = pile_key(profile, active_tf, names)
    row = UserPilesRepository(db).upsert(
        user_id,
        pile_id=pid,
        followed_ids=followed_ids,
        rest_ids=rest_ids,
        followed_companies=names,
        track_id=track_id,
    )
    logger.info(
        "metric pile.built user=%s track=%s pile_id=%s followed=%d rest=%d vectorized=%d",
        user_id, track_id or 0, pid, len(followed_ids), len(rest_ids), len(meaning_ranks),
    )
    return CachedPile.from_row(row)


async def ensure_for_worker(
    repo: Any,
    user_id: str,
    profile: dict[str, Any],
    *,
    track_id: int | None = None,
    adapter: Any | None = None,
) -> CachedPile | Pile:
    """Return a fresh cached Pile for a worker (`feed_warm`, Match Run),
    building and caching it when missing, stale, or invalidated."""
    aim = direction.of(profile)
    names = (
        sorted(repo.get_followed_company_names(user_id))
        if hasattr(repo, "get_followed_company_names")
        else []
    )
    if not aim.is_set:
        return CachedPile(pile_id="", followed=[], rest=[], companies=frozenset(names))

    admin_db = getattr(repo, "admin_db", None)
    if admin_db is None or not hasattr(admin_db, "rpc"):
        if hasattr(repo, "get_cached_pile"):
            row = repo.get_cached_pile(user_id, track_id=track_id)
            if row:
                return CachedPile.from_row(row)
        return CachedPile(pile_id="", followed=[], rest=[], companies=frozenset(names))

    from app.repositories.title_filters import TitleFiltersRepository

    resolved_tf, tf_status = title_filter.resolve_for_user(
        TitleFiltersRepository(admin_db), user_id, profile, track_id=track_id
    )
    if tf_status == "ready":
        expected = pile_key(profile, resolved_tf, names)
        cached = load_cached(
            admin_db,
            user_id,
            expected_pile_id=expected,
            track_id=track_id,
            max_age_seconds=PILE_CACHE_TTL_SECONDS,
        )
        if cached is not None:
            return cached
        return await build(
            admin_db,
            user_id,
            profile,
            followed_companies=names,
            tf=resolved_tf,
            track_id=track_id,
            adapter=adapter,
        )

    return await build(
        admin_db,
        user_id,
        profile,
        followed_companies=names,
        track_id=track_id,
        adapter=adapter,
    )
