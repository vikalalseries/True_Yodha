"""Durable Stage A execution after a scraper batch lands.

The scraper owns source publication; True_Yodha owns ``job_skills``.  The
existing scrape-landed webhook is the hand-off between those owners, and this
handler keeps the actual extraction off the web request.  Stage A is entirely
deterministic: it reads the local taxonomy and makes no model/provider call.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from app.database import get_supabase_admin_batch
from app.services import background, skill_floor

logger = logging.getLogger(__name__)

JOB_TYPE = "skill_floor_drain"
JOB_TIMEOUT_SECONDS = 2 * 60 * 60
# RQ's default ladder (5s, 15s, 45s) gives up inside 65 seconds, while the
# database is often still busy: a drain shares Micro with every other heavy
# job. Nobody is waiting on a drain, so its retries run on for ~21 minutes.
# Each one takes its failed batch straight back, because it holds the lease.
RETRY_INTERVALS: tuple[int, ...] = (5, 60, 300, 900)


#: A worker boots while the one it replaces still takes jobs. On 2026-12-24 the old
#: one took the new one's drain two seconds before its SIGTERM and was killed 62
#: seconds later, so 12,424 jobs waited with nothing running. Past that, the drain
#: can only land on a worker that stays.
BOOT_DRAIN_DELAY_SECONDS = 180


def _enqueue(correlation_id: str, *, delay_seconds: int | None = None) -> None:
    """Queue one drain whose lease owner is its own RQ job id.

    RQ's retry re-runs the same payload, so a retry claims under the owner the
    failed attempt held, and `claim_skill_floor_lease` serves that owner its
    unsettled batch at once. A drain with no owner cannot get its batch back:
    `claimed_by = NULL` matches nothing. On 2026-11-29 a boot drain's upsert hit
    57014, its retry found an empty claim and reported Job OK, and 183 jobs
    waited 48 minutes for the next deploy.
    """
    background.enqueue(
        background.LANE_BULK,
        JOB_TYPE,
        payload={"owner": correlation_id},
        correlation_id=correlation_id,
        # Stage A spends zero model seconds, but each 100-job batch still needs
        # a claim, a resolve, an upsert and a settle. A multi-thousand-job
        # scrape can take longer than the generic 15-minute user-job timeout.
        # A timeout kill or a failed batch is retried by RQ under the same
        # owner. A deploy kill is not retried: `enqueue_boot_drain` covers that.
        job_timeout_seconds=JOB_TIMEOUT_SECONDS,
        retry_intervals=RETRY_INTERVALS,
        delay_seconds=delay_seconds,
    )


def enqueue_drain(run_id: str | None) -> bool:
    """Queue one idempotent Stage A drain for a published scraper run."""
    _enqueue(f"scrape:{run_id or uuid.uuid4().hex}")
    logger.info("metric skill_floor.enqueued run_id=%s", run_id or "unknown")
    return True


def enqueue_boot_drain(deployment_id: str, replica_id: str) -> bool:
    """Queue a drain when a worker boots, so a deploy cannot strand Stage A.

    A deploy SIGTERMs the drain in flight, and RQ never retries a job killed
    that way. On 2026-11-02 nine restarts in 3h17m killed the drain for 12,780
    new jobs, and nothing drained again until the next scrape landed 25 hours
    later; 10-27's jobs waited a week. Every deploy is a boot, so the boot
    restarts the drain. Two drains at once are safe — the lease serves each
    batch to one of them — and with no work a drain is one empty claim.

    The worker runs two replicas and each one boots, so each gets a drain of
    its own: one job id would run twice at once under one owner, and each run
    would take the other's batches and write them twice. Railway sets
    ``RAILWAY_REPLICA_ID`` on every replica.

    Only a Railway deployment drains: a laptop worker reads the same database.
    """
    if not deployment_id:
        return False
    _enqueue(
        f"boot:{deployment_id}:{replica_id}" if replica_id else f"boot:{deployment_id}",
        delay_seconds=BOOT_DRAIN_DELAY_SECONDS,
    )
    logger.warning("metric skill_floor.boot_drain_enqueued deployment=%s", deployment_id)
    return True


@background.handler(JOB_TYPE)
async def _drain_handler(payload: dict[str, Any], allow_retry: bool) -> None:
    """Drain every unleased floor. The empty claim that ends the loop is the proof.

    It used to re-count the gap afterwards and retry if anything was left. That
    count is a 1.5s scan that 57014'd under ingest load and turned a finished
    drain into a crashed one (2026-10-01), and with leases it would also count a
    concurrent drain's in-flight batch as "left". The six-hourly heartbeat owns
    the stall question; a drain owns only its own work.
    """
    db = get_supabase_admin_batch()
    owner = payload.get("owner")
    result = await asyncio.to_thread(skill_floor.drain_skill_floor_queue, db, owner=owner)
    logger.info(
        "metric skill_floor.pipeline_done owner=%s seen=%d written=%d empty=%d",
        owner or "unknown",
        result["jobs_seen"],
        result["jobs_written"],
        result["jobs_empty"],
    )
