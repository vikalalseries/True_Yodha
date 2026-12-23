from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, TypeVar

from postgrest.exceptions import APIError
from supabase import Client

from app.services.job_listing_verifier import (
    VerificationResult,
)

log = logging.getLogger(__name__)

_T = TypeVar("_T")

# Supabase's edge/data-api layer intermittently 500s (Cloudflare "1101 Worker
# threw exception" — an HTML body, not a PostgREST JSON error), unrelated to
# query content. A single blip must not crash this best-effort cron sweep. Retry
# only genuinely transient failures (5xx / dropped transport); re-raise 4xx so
# real bugs (bad column, RLS, malformed filter) still surface loudly.
_TRANSIENT_STATUS = {"500", "502", "503", "504"}

#: What each verdict is evidence of. A verdict not named here is not evidence.
_EVIDENCE_KIND = {
    "seen_live": "checked_open",
    "closed": "checked_closed",
    "redirected": "check_doubtful",
    "wrong_role": "check_doubtful",
    "blocked": "check_unanswered",
    "timeout": "check_unanswered",
}


def _is_transient(err: Exception) -> bool:
    if isinstance(err, APIError):
        code = str(getattr(err, "code", "") or "")
        message = str(getattr(err, "message", "") or "")
        return code in _TRANSIENT_STATUS or "Worker threw exception" in message
    # httpcore / httpx transport failures (idle-drop, server disconnect) surface
    # by name across versions; match defensively without a hard import.
    return type(err).__name__ in {
        "RemoteProtocolError",
        "ConnectError",
        "ReadError",
        "WriteError",
        "PoolTimeout",
        "ConnectTimeout",
        "ReadTimeout",
    }


def _with_retry(build: Callable[[], _T], *, attempts: int = 3, base_delay: float = 0.75) -> _T:
    """Execute a Supabase call, retrying transient upstream failures with backoff.

    ``build`` must construct AND execute the query on each call — a consumed
    PostgREST builder cannot be re-executed, so the whole chain is rebuilt per
    attempt.
    """
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return build()
        except Exception as err:  # noqa: BLE001 — classified immediately below
            if not _is_transient(err) or attempt == attempts - 1:
                raise
            last = err
            log.warning(
                "metric job_verifier.retry attempt=%d/%d err=%s",
                attempt + 1, attempts, err,
            )
            time.sleep(base_delay * (2 ** attempt))
    raise last  # pragma: no cover — loop always returns or raises


class ListingVerificationRepository:
    """Service-role adapter: which listings to check, and what a check found."""

    def __init__(
        self,
        db: Client,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.db = db
        self.now = now

    def snapshot(self, job_id: str) -> dict[str, Any] | None:
        """Current verification state of one listing — the intent-gate read.

        Keyed by job_id rather than claimed from the queue: an on-intent check
        jumps the queue for the one listing a user is about to act on.
        """
        rows = _with_retry(
            lambda: self.db.table("jobs")
            .select(
                "job_id,job_title,apply_url,listing_confidence,"
                "last_verified_live_at,last_verification_attempt_at,retired_at,"
                "last_conclusive_verification_at"
            )
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        ).data or []
        return rows[0] if rows else None

    def claim_due(self, *, limit: int) -> list[dict[str, Any]]:
        """The listings longest without a confirmation, claimed as they are read."""
        return _with_retry(
            lambda: self.db.rpc("claim_listings_to_check", {"p_limit": limit}).execute()
        ).data or []

    def note_round(self, result: dict[str, Any]) -> None:
        """The check round's heartbeat, read by `listing_upkeep_health`."""
        _with_retry(
            lambda: self.db.table("listing_upkeep").upsert(
                {"step": "check_round", "ran_at": self.now().isoformat(), "result": result},
                on_conflict="step",
            ).execute()
        )

    def mark_attempted(self, job_id: str) -> None:
        """Stamp an out-of-band (intent-gate) check so it also ages the queue."""
        _with_retry(
            lambda: self.db.table("jobs")
            .update({"last_verification_attempt_at": self.now().isoformat()})
            .eq("job_id", job_id)
            .execute()
        )

    def record(self, result: VerificationResult) -> None:
        """Say what this check found. `record_listing_evidence` decides the rest.

        A check that learned nothing says nothing. `error` is almost entirely
        `page_loaded_without_role_evidence`, an HTTP 200 on a client-rendered ATS
        our fetch cannot read: our parser, not their listing. `unroutable` is an
        apply URL that could never have addressed the job. `source_failure` is a
        closure withheld because one host closed nearly everything at once.
        """
        log.info(
            "metric listing.observe observer=verifier job_id=%s result=%s "
            "strength=%s provider=%s",
            result.job_id, result.result, result.strength, result.provider,
        )
        kind = _EVIDENCE_KIND.get(result.result)
        if kind is None:
            return
        reason = {
            "seen_live": "verifier_live",
            "closed": "verifier_closed" if result.strength == "strong" else "verifier_unconfirmed_closed",
            "blocked": "verifier_unreachable",
            "timeout": "verifier_unreachable",
        }.get(result.result, f"verifier_{result.result}")
        params = {
            "p_kind": kind,
            "p_job_ids": [result.job_id],
            "p_observed_at": self.now().isoformat(),
            "p_reason": f"{result.provider}_{reason}",
            "p_detail": {
                **result.evidence,
                "provider": result.provider,
                "status_code": result.status_code,
                "final_url": result.final_url,
                "result": result.result,
                "strength": result.strength,
                "version": "provider_http_v1",
            },
        }
        _with_retry(lambda: self.db.rpc("record_listing_evidence", params).execute())
