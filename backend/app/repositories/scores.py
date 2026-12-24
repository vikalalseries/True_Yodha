from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, TypeVar

from fastapi import Depends
from postgrest.exceptions import APIError
from supabase import Client

from app.database import get_supabase_admin, server_writer
from app.deps import get_user_db
from app.repositories.job_skills_read_model import fetch_all_rows, fetch_job_skill_rows, group_job_skill_rows
from app.services import shared_cache

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Transient upstream errors (Cloudflare 1101 / PostgREST 5xx) → retry. Bug-class
# errors (4xx, query shape, auth) → never retry. Classification keeps blind
# retry from masking real logic errors.
_RETRYABLE_HTTP_PREFIXES = ("5", "PGRST5")

# Budget for one `in.(…)` filter, in bytes of key text.
#
# Deliberately a BYTE budget and not a key count: what broke was URL length, and
# taxonomy keys vary from "SQL" to "Certified Information Systems Security
# Professional (CISSP)". A flat count of 200 is ~4 KB of short keys but ~10 KB of
# long ones — still over the limit for exactly the vocabulary that overflows first.
# 6 KB leaves headroom under the smallest URI limit in the path (~8 KB at the edge)
# for the base URL, the select list and percent-encoding.
_KEY_FILTER_BYTE_BUDGET = 6_000


def _key_chunks(keys: list[str]) -> list[list[str]]:
    """Split keys into `in.(…)`-sized groups by byte cost, never by count.

    Cost per key is its length plus 3 — the comma and the pair of quotes PostgREST
    adds around any value containing a space, comma or paren, which is most of the
    taxonomy. A single key over budget still ships alone; dropping it would be a
    silent hole in the demand map.
    """
    chunks: list[list[str]] = []
    current: list[str] = []
    used = 0
    for key in keys:
        cost = len(key) + 3
        if current and used + cost > _KEY_FILTER_BYTE_BUDGET:
            chunks.append(current)
            current, used = [], 0
        current.append(key)
        used += cost
    if current:
        chunks.append(current)
    return chunks


def _is_transient(exc: BaseException) -> bool:
    """True iff the exception looks like a transient upstream blip worth retrying.

    Covers:
      - postgrest.exceptions.APIError with 5xx http code OR PGRST5xx code
      - generic network errors that don't expose status (ConnectionError, TimeoutError)
    Excludes:
      - APIError with 4xx (auth, query shape, RLS)
      - any other Exception subclass — real bugs should not be retried
    """
    if isinstance(exc, APIError):
        code = str(getattr(exc, "code", "") or "")
        return any(code.startswith(prefix) for prefix in _RETRYABLE_HTTP_PREFIXES)
    return isinstance(exc, (ConnectionError, TimeoutError))


def _retry_supabase(fn: Callable[[], T], *, attempts: int = 3, base_delay: float = 0.25) -> T:
    """Exponential backoff retry around a Supabase read, classified by `_is_transient`.

    Default: 3 attempts → 250ms + 500ms backoffs (worst case ~750ms latency cost).
    Single-source-of-truth for transient-blip handling on PostgREST reads. Callers
    stay dumb (Ousterhout deep-module: retry is part of the repo's contract).
    """
    last_exc: BaseException | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except BaseException as exc:
            last_exc = exc
            if not _is_transient(exc) or attempt == attempts - 1:
                raise
            delay = base_delay * (2 ** attempt)
            logger.warning(
                "metric supabase.retry attempt=%d/%d delay_ms=%d exc=%s",
                attempt + 1, attempts, int(delay * 1000), exc.__class__.__name__,
            )
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


@dataclass(frozen=True)
class ScoreRecomputeInputs:
    skill_level_map: dict[str, int]
    target_roles: list[str]
    target_seniority: str = ""


@dataclass(frozen=True)
class RoleFamilyMarket:
    """What the user's chosen families demand — target level AND ranking weight.

    Both halves come from one pass over one job set, so a gap can never be
    targeted by one market and weighted by another (which is what happened while
    the target came from the family scope and the weight came from the whole
    corpus). Empty on either an unset target or a read failure; callers treat
    empty as "no role-backed market" and say so in the copy.
    """

    aspiration: dict[str, int]
    demand: dict[str, int]

    @property
    def is_empty(self) -> bool:
        return not self.aspiration and not self.demand

    @classmethod
    def empty(cls) -> "RoleFamilyMarket":
        return cls(aspiration={}, demand={})


class ScoresRepository:
    def __init__(self, db: Client):
        self._db = db

    @property
    def client(self) -> Client:
        return self._db

    def get_mirror_score(self, user_id: str) -> dict[str, Any] | None:
        result = (
            self._db.table("mirror_scores")
            .select("*")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        if result is None:
            return None
        return result.data or None

    def get_user_skill_for_key(self, user_id: str, taxonomy_key: str) -> dict[str, Any] | None:
        """Single user_skills row + joined display_name for one taxonomy_key.

        Used by the skill-edit router to recover `evidence_text` before the
        bullet locator runs. Returns None when the user does not hold the skill.
        """
        result = (
            self._db.table("user_skills")
            .select("evidence_text, skills(taxonomy_key, display_name)")
            .eq("user_id", user_id)
            .execute()
        )
        for row in result.data or []:
            skill = row.get("skills") or {}
            if skill.get("taxonomy_key") == taxonomy_key:
                return {
                    "evidence_text": row.get("evidence_text"),
                    "display_name":  skill.get("display_name"),
                    "taxonomy_key":  taxonomy_key,
                }
        return None

    def get_skill_id_for_key(self, taxonomy_key: str) -> int | None:
        """skills.id for one taxonomy_key, or None when it is not in the catalog."""
        result = (
            self._db.table("skills")
            .select("id")
            .eq("taxonomy_key", taxonomy_key)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return int(rows[0]["id"]) if rows else None

    def get_skill_ids_for_keys(self, taxonomy_keys: list[str]) -> dict[str, int]:
        """{taxonomy_key: skills.id} for the keys in the catalog, in one read."""
        if not taxonomy_keys:
            return {}
        result = (
            self._db.table("skills")
            .select("id, taxonomy_key")
            .in_("taxonomy_key", list(dict.fromkeys(taxonomy_keys)))
            .execute()
        )
        return {
            str(row["taxonomy_key"]): int(row["id"])
            for row in result.data or []
            if row.get("taxonomy_key") and row.get("id") is not None
        }

    def get_user_skill_row(self, user_id: str, skill_id: int) -> dict[str, Any] | None:
        """One raw user_skills row: what skill correction stashes before a removal."""
        result = (
            self._db.table("user_skills")
            .select("matched_level, source, evidence_text")
            .eq("user_id", user_id)
            .eq("skill_id", skill_id)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return rows[0] if rows else None

    def delete_user_skill(self, user_id: str, skill_id: int) -> None:
        server_writer(self._db).table("user_skills").delete().eq("user_id", user_id).eq(
            "skill_id", skill_id
        ).execute()

    def get_display_names_for_keys(self, taxonomy_keys: list[str]) -> dict[str, str]:
        """{taxonomy_key: display_name} for keys already in the catalog.

        One batched read, so a candidate list can be labelled without a
        per-skill round trip. Keys absent from the catalog are simply missing
        from the result — callers fall back to the key, which is also what
        ``ensure_skill_in_db`` would store for them on publish.
        """
        if not taxonomy_keys:
            return {}
        result = (
            self._db.table("skills")
            .select("taxonomy_key, display_name")
            .in_("taxonomy_key", taxonomy_keys)
            .execute()
        )
        return {
            row["taxonomy_key"]: row.get("display_name") or row["taxonomy_key"]
            for row in result.data or []
        }

    def get_user_skill_level_map(self, user_id: str) -> dict[str, int]:
        result = (
            self._db.table("user_skills")
            .select("matched_level, evidence_text, skills(taxonomy_key)")
            .eq("user_id", user_id)
            .execute()
        )
        return {
            row["skills"]["taxonomy_key"]: int(row["matched_level"])
            for row in result.data or []
            if row.get("skills") and row["skills"].get("taxonomy_key")
        }

    def get_user_proven_level_map(self, user_id: str) -> dict[str, int]:
        """Levels the user CLEARED in practice, keyed like the CV map.

        The twin of `get_user_skill_level_map`, and deliberately a separate read:
        the two stores answer different questions — one is what the CV evidences,
        the other what a quiz proved — and `skill_state.level_of` is the only
        place allowed to combine them. Fusing them here would put the rule in a
        repository, where the next caller could not see it.
        """
        result = (
            self._db.table("skill_assessed_level")
            .select("assessed_level, skills(taxonomy_key)")
            .eq("user_id", user_id)
            .execute()
        )
        return {
            row["skills"]["taxonomy_key"]: int(row["assessed_level"] or 0)
            for row in result.data or []
            if row.get("skills") and row["skills"].get("taxonomy_key")
        }

    def get_target_roles(self, user_id: str) -> list[str]:
        result = (
            self._db.table("user_profiles")
            .select("target_roles")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        roles = ((result.data if result else {}) or {}).get("target_roles") or []
        return [str(role).strip() for role in roles if str(role).strip()]

    def get_target_seniority(self, user_id: str) -> str:
        """Raw target_seniority string for band-relative scoring ('' when unset).

        Normalization (aliases, 'any'/null → entry) happens in the scoring
        orchestrator via job_eligibility.target_seniority_for_profile.
        """
        result = (
            self._db.table("user_profiles")
            .select("target_seniority")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        value = ((result.data if result else {}) or {}).get("target_seniority")
        return str(value).strip() if value else ""

    def get_recompute_inputs(self, user_id: str) -> ScoreRecomputeInputs:
        return ScoreRecomputeInputs(
            skill_level_map=self.get_user_skill_level_map(user_id),
            target_roles=self.get_target_roles(user_id),
            target_seniority=self.get_target_seniority(user_id),
        )

    def skill_closeness_map(self, taxonomy_keys: list[str]) -> dict[str, float]:
        """What live jobs ask for ALONGSIDE the skills this person already has.

        One read, 6.0ms measured as `authenticated` on prod (112 neighbour rows
        for a 15-skill caller, index-only throughout). Keyed on taxonomy_key so
        the caller passes only names it already holds — the function takes no
        user id, which is why it can stay SECURITY INVOKER and never becomes an
        oracle.

        Returns {} on failure, deliberately: closeness only ever lifts a gap up
        the list, so losing it costs the ordering nothing that demand and gap
        were not already deciding.
        """
        if not taxonomy_keys:
            return {}
        try:
            rows = (
                self._db.rpc(
                    "skill_closeness_for", {"p_taxonomy_keys": taxonomy_keys}
                ).execute().data
                or []
            )
        except Exception as exc:
            logger.error(
                "metric closeness.read_failed skills=%d reason=%s fallback_used=true",
                len(taxonomy_keys), exc.__class__.__name__,
            )
            return {}
        return {
            str(row["taxonomy_key"]): float(row.get("closeness") or 0.0)
            for row in rows
            if row.get("taxonomy_key")
        }

    def family_demand_rows(
        self, families: list[str], *, seniority: str | None = None
    ) -> list[dict[str, Any]]:
        """Raw demand counts for a family scope, from the Family Profile snapshot.

        Counts only. The rule that turns them into a target level lives in
        `scoring.demand_rule`, so the repository cannot become a second place
        that decides what the market wants.

        Replaces `role_family_market_skills` (4,311ms) and
        `role_family_band_market_skills` (2,833ms, three per Career Path load).
        Both rebuilt per request an aggregate the ingest refresh already holds;
        measured warm against the snapshot, 69ms and 9ms. `seniority` None reads
        the whole family, a band name reads that band — counts sum either way,
        which is why the snapshot stores counts and not shares.

        Cached in `shared_cache` for 1h fresh / 1h stale (same cadence as
        `cron:role-families`): for multi-family scopes (`Banking Services`,
        `General Finance`, `Business Operations`), the uncached SQL join against
        `skills` measured 1,012 ms on Micro and opened `slow_200:slow_read`
        Notices on `/skills/role-standing`.
        """
        cleaned = sorted({f.strip() for f in families if f and f.strip()})
        if not cleaned:
            return []
        band = (seniority or "").strip() or None
        key = f"role_family_demand:v1:{band or 'all'}:{'|'.join(cleaned)}"
        rows = shared_cache.get_or_compute(
            key,
            lambda: (
                self._db.rpc(
                    "role_family_demand",
                    {"p_families": cleaned, "p_seniority": band},
                ).execute().data
                or []
            ),
            ttl_seconds=3600,
            stale_seconds=3600,
        )
        return list(rows)

    def list_market_skill_rows(self) -> list[dict[str, Any]]:
        """Returns job skills from the FK-enforced job_skills join table."""
        return group_job_skill_rows(fetch_job_skill_rows(self._db))

    def get_skill_demand_for_keys(self, taxonomy_keys: set[str]) -> dict[str, int]:
        """Weighted market demand, corpus-wide, for a bounded set of taxonomy keys.

        The pre-target path: a user who has confirmed skills but not yet chosen a
        direction has no family scope to measure against, so demand here is the
        open market. Once a direction exists, `get_role_family_market` supersedes
        this — same weighting, scoped to the families the user picked.

        Keys travel in the URL, so the request size grows with the key count. That
        is why this is chunked and not simply handed the whole set: a caller that
        passed a family's worth of keys (1,642 of them, 33.5 KB) produced a URL
        past the edge's limit and got back a non-JSON `Bad Request`, which the
        caller swallowed — every gap then weighed 0 with nothing on fire. Chunking
        makes the request size a function of the chunk, never of the input.
        """
        wanted = {key.strip() for key in taxonomy_keys if key and key.strip()}
        if not wanted:
            return {}

        chunks = _key_chunks(sorted(wanted))
        if len(chunks) > 1:
            logger.info(
                "metric scoring.demand_key_lookup_chunked keys=%d chunks=%d",
                len(wanted), len(chunks),
            )
        skill_rows: list[dict[str, Any]] = []
        for chunk in chunks:
            skill_rows.extend(_retry_supabase(lambda _chunk=chunk: (
                self._db.table("skills")
                .select("id, taxonomy_key")
                .in_("taxonomy_key", _chunk)
                .execute()
            ).data or []))

        id_to_key: dict[int, str] = {}
        for row in skill_rows:
            try:
                skill_id = int(row.get("id"))
            except (TypeError, ValueError):
                continue
            key = (row.get("taxonomy_key") or "").strip()
            if key:
                id_to_key[skill_id] = key
        if not id_to_key:
            return {}

        skill_ids = sorted(id_to_key)
        rows = self._db.rpc(
            "count_job_demand_for_skills", {"p_skill_ids": skill_ids}
        ).execute().data or []

        demand: dict[str, int] = {}
        for row in rows:
            try:
                skill_id = int(row.get("skill_id"))
                weighted = int(row.get("weighted_demand") or 0)
            except (TypeError, ValueError):
                continue
            key = id_to_key.get(skill_id)
            if key:
                demand[key] = weighted
        return demand

    def upsert_user_skill_rows(
        self, rows: list[dict[str, Any]], *, cv_text: str = "",
    ) -> None:
        from app.services.cv_skill_evidence import rows_for_user_skills_write

        payload = rows_for_user_skills_write(rows, cv_text)
        if payload:
            server_writer(self._db).table("user_skills").upsert(
                payload, on_conflict="user_id,skill_id",
            ).execute()

    def mirror_score_exists(self, user_id: str) -> bool:
        result = (
            self._db.table("mirror_scores")
            .select("user_id")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        return bool(result and result.data)

    def update_mirror_score(self, user_id: str, payload: dict[str, Any]) -> None:
        server_writer(self._db).table("mirror_scores").update(payload).eq("user_id", user_id).execute()

    def insert_mirror_score(self, user_id: str, payload: dict[str, Any]) -> None:
        server_writer(self._db).table("mirror_scores").insert({"user_id": user_id, **payload}).execute()

    def update_percentile(self, user_id: str, percentile: float) -> None:
        server_writer(self._db).table("mirror_scores").update({"percentile": percentile}).eq(
            "user_id", user_id
        ).execute()

    def get_all_band_scores(self) -> list[tuple[str, float]]:
        """(raw target_seniority, weighted total) for every scored user.

        Peer comparison uses the current formula from stored domain_scores and
        domain_skill_counts — computed here, never written back. Rows with no
        domain_scores keep their stored total.
        """
        from app.services.scoring.formulas import compute_mirror_score

        scores = fetch_all_rows(
            self._db,
            table="mirror_scores",
            columns="user_id, total_score, domain_scores, domain_skill_counts",
        )
        profiles = fetch_all_rows(
            self._db,
            table="user_profiles",
            columns="id, target_seniority, is_test_account",
        )
        # Myro's own accounts are not peers. Dropped by id rather than filtered
        # in the read, because a profile missing from this map is ALSO a user
        # whose band is unknown — and those two must not collapse into the same
        # "" band, which is how a persona would end up ranked against entry.
        excluded = {p["id"] for p in profiles if p.get("id") and p.get("is_test_account")}
        seniority_by_id = {p["id"]: p.get("target_seniority") for p in profiles if p.get("id")}
        out: list[tuple[str, float]] = []
        for row in scores:
            uid = row.get("user_id")
            if uid is None or uid in excluded:
                continue
            domains = row.get("domain_scores") or {}
            counts = row.get("domain_skill_counts") or {}
            if isinstance(domains, dict) and domains:
                total = compute_mirror_score(
                    domains, counts if isinstance(counts, dict) else {},
                )
            elif row.get("total_score") is not None:
                total = float(row["total_score"])
            else:
                continue
            out.append((str(seniority_by_id.get(uid) or ""), total))
        return out

    def append_score_history(self, user_id: str, total_score: float) -> None:
        server_writer(self._db).table("mirror_score_history").insert(
            {
                "user_id": user_id,
                "total_score": total_score,
            }
        ).execute()

    def require_mirror_score(self, user_id: str) -> dict[str, Any]:
        result = self._db.table("mirror_scores").select("*").eq("user_id", user_id).single().execute()
        return result.data

    def get_score_change_30d(
        self, user_id: str, current_score: float, now: datetime | None = None
    ) -> float | None:
        """Score now minus newest mirror_score_history row >= 30 days old (W5).

        Ignore rows before 2026-09-20 (formula changed).
        Null when no such row exists or when delta rounds to 0.
        """
        if now is None:
            now = datetime.now(timezone.utc)
        cutoff_30d = (now - timedelta(days=30)).isoformat()
        min_cutoff = datetime(2026, 9, 20, 0, 0, 0, tzinfo=timezone.utc).isoformat()

        res = (
            self._db.table("mirror_score_history")
            .select("total_score, recorded_at")
            .eq("user_id", user_id)
            .lte("recorded_at", cutoff_30d)
            .gte("recorded_at", min_cutoff)
            .order("recorded_at", desc=True)
            .limit(1)
            .execute()
        )
        if not res or not res.data:
            return None

        old_score = float(res.data[0]["total_score"])
        diff = round(current_score - old_score, 1)
        if diff == 0.0:
            return None
        return diff


def get_token_scores_repository(db: Client = Depends(get_user_db)) -> ScoresRepository:
    # NOTE: list_market_skill_rows reads public.jobs.
    # Requires RLS to allow `authenticated` reads on jobs. Verify before deploying.
    return ScoresRepository(db)


def get_scores_repository(db: Client = Depends(get_supabase_admin)) -> ScoresRepository:
    """Admin factory — internal/ops use only (e.g. backfill scripts). Not for user routes."""
    return ScoresRepository(db)
