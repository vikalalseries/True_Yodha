"""Ask companies about the jobs nobody has confirmed lately.

A company's list confirms what it shows. Workday shows 2,000 of Accenture's
32,597 India jobs, a crashed import shows nothing, and a refused board shows
nothing for weeks. Those jobs can only be confirmed one at a time.

The 15-minute sweep retired on 2026-12-13 asked about every job. This asks only
about the ones a list has not confirmed for 10 days, and the ones nothing ever
confirmed, which stay hidden until something does. pg_cron calls it every ten
minutes; the claim gives one company at most eight places.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Any
from urllib.parse import urlparse

import httpx

from app.database import get_supabase_admin_batch
from app.repositories.job_listing_verification import ListingVerificationRepository
from app.services.job_listing_verifier import (
    VerificationResult,
    VerificationTarget,
    verify_listing,
)

log = logging.getLogger(__name__)

ROUND_SIZE = 120
#: One request at a time to a host, this far apart.
PAUSE_SECONDS = 3.0
#: Hosts asked side by side.
HOSTS_AT_ONCE = 6
#: A host that refuses this many in a row is left alone until the next round.
STOP_AFTER_REFUSALS = 3
#: Nearly everything closed at once on one host is a board that moved, not a
#: hiring freeze: Workday's search answers `total: 0` for a renamed site too.
MASS_CLOSURE_MIN = 10
MASS_CLOSURE_SHARE = 0.8

_TIMEOUT = httpx.Timeout(10.0)
_UNANSWERED = frozenset({"blocked", "timeout"})
_running = threading.Lock()


def run_round(*, limit: int = ROUND_SIZE) -> dict[str, Any]:
    """One round. Returns its counts, which are also its heartbeat."""
    if not _running.acquire(blocking=False):
        return {"skipped": "already running"}
    try:
        repo = ListingVerificationRepository(get_supabase_admin_batch())
        targets = [_target(row) for row in repo.claim_due(limit=limit)]
        results = asyncio.run(_ask_all(targets)) if targets else []
        results = withhold_mass_closures(results)
        for result in results:
            repo.record(result)
        counts = dict(Counter(result.result for result in results))
        summary = {"claimed": len(targets), "asked": len(results), "results": counts}
        repo.note_round(summary)
        log.warning("metric listing_rounds.ran claimed=%d asked=%d results=%s",
                    len(targets), len(results), counts)
        return summary
    finally:
        _running.release()


def _target(row: dict[str, Any]) -> VerificationTarget:
    return VerificationTarget(
        job_id=str(row["job_id"]),
        apply_url=str(row.get("apply_url") or ""),
        job_title=str(row.get("job_title") or ""),
        current_confidence=str(row.get("listing_confidence") or "uncertain"),
    )


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


async def _ask_all(targets: list[VerificationTarget]) -> list[VerificationResult]:
    by_host: dict[str, list[VerificationTarget]] = defaultdict(list)
    for target in targets:
        by_host[_host(target.apply_url)].append(target)
    slots = asyncio.Semaphore(HOSTS_AT_ONCE)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        async def one_host(queue: list[VerificationTarget]) -> list[VerificationResult]:
            async with slots:
                return await _ask_host(queue, client)

        answered = await asyncio.gather(*(one_host(queue) for queue in by_host.values()))
    return [result for results in answered for result in results]


async def _ask_host(
    queue: list[VerificationTarget], client: httpx.AsyncClient
) -> list[VerificationResult]:
    results: list[VerificationResult] = []
    refused = 0
    for position, target in enumerate(queue):
        if position:
            await asyncio.sleep(PAUSE_SECONDS)
        result = await verify_listing(target, client)
        results.append(result)
        refused = refused + 1 if result.result in _UNANSWERED else 0
        if refused >= STOP_AFTER_REFUSALS:
            # The host turned us away. That says nothing about these jobs, and two
            # unanswered checks in a row hide one, so they are not reported.
            results = results[:-refused]
            log.warning("metric listing_rounds.host_refused host=%s asked=%d of=%d",
                        _host(target.apply_url), position + 1, len(queue))
            break
    return results


def withhold_mass_closures(results: list[VerificationResult]) -> list[VerificationResult]:
    """Turn a host's closures into nothing learned when it closed nearly all of them."""
    by_host: dict[str, list[VerificationResult]] = defaultdict(list)
    for result in results:
        if result.result in {"seen_live", "closed"}:
            by_host[_host(result.final_url or "")].append(result)
    suspect = set()
    for host, verdicts in by_host.items():
        closed = sum(1 for verdict in verdicts if verdict.result == "closed")
        if len(verdicts) >= MASS_CLOSURE_MIN and closed / len(verdicts) >= MASS_CLOSURE_SHARE:
            log.warning("metric listing_rounds.mass_closure_withheld host=%s closed=%d of=%d",
                        host, closed, len(verdicts))
            suspect.add(host)
    return [
        replace(result, result="source_failure")
        if result.result == "closed" and _host(result.final_url or "") in suspect
        else result
        for result in results
    ]
