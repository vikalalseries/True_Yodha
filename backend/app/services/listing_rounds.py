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
from app.services import ats_probe
from app.services.job_listing_verifier import (
    VerificationResult,
    VerificationTarget,
    provider_for_url,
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
#: Only Workday can be asked whether its board is still there. Any other board is
#: believed for this many closures in a round with no job open; more than that
#: looks like a board that moved. It must stay below the eight places the claim
#: gives a company, or it can never fire.
BELIEVED_UNASKED = 4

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


def run_round_safely(*, limit: int = ROUND_SIZE) -> dict[str, Any]:
    """BackgroundTasks entry point for `POST /internal/listings/check`.

    Starlette runs background tasks after `202 Accepted` has started; an
    unhandled exception there (such as a transient DB statement timeout on
    `claim_listings_to_check`) becomes `RuntimeError: Caught handled exception,
    but response already started` and pages as an unhandled 500. Log and return
    cleanly so the next ten-minute cron tick retries.
    """
    try:
        return run_round(limit=limit)
    except Exception as exc:  # noqa: BLE001 — after-response background task boundary
        log.exception("metric listing_rounds.failed exc=%s", type(exc).__name__)
        return {"error": type(exc).__name__}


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
    asked: list[tuple[VerificationTarget, VerificationResult]] = []
    refused = 0
    for position, target in enumerate(queue):
        if position:
            await asyncio.sleep(PAUSE_SECONDS)
        result = await verify_listing(target, client)
        asked.append((target, result))
        refused = refused + 1 if result.result in _UNANSWERED else 0
        if refused >= STOP_AFTER_REFUSALS:
            # The host turned us away. That says nothing about these jobs, and two
            # unanswered checks in a row hide one, so they are not reported.
            asked = asked[:-refused]
            log.warning("metric listing_rounds.host_refused host=%s asked=%d of=%d",
                        _host(target.apply_url), position + 1, len(queue))
            break
    return await _believe_closures(asked, client, refused=refused >= STOP_AFTER_REFUSALS)


async def _believe_closures(
    asked: list[tuple[VerificationTarget, VerificationResult]],
    client: httpx.AsyncClient,
    *,
    refused: bool,
) -> list[VerificationResult]:
    """A board's "closed" counts once the board has shown it is still there.

    A board that moved says "closed" for every job it had. Another job it calls
    open is proof it did not move, and so is an answer to "list anything at all".
    Without either, its closures are nothing learned.
    """
    boards: dict[str, list[tuple[VerificationTarget, VerificationResult]]] = defaultdict(list)
    for target, result in asked:
        boards[ats_probe.board_of(target.apply_url, result.provider)].append((target, result))
    unproven: set[str] = set()
    for board, answers in boards.items():
        closed = [target for target, result in answers if result.result == "closed"]
        if not closed or any(result.result == "seen_live" for _, result in answers):
            continue
        provider = provider_for_url(closed[0].apply_url)
        there = False
        if not refused:
            await asyncio.sleep(PAUSE_SECONDS)
            there = await ats_probe.board_is_there(closed[0].apply_url, provider, client)
        if there is None:
            there = len(closed) <= BELIEVED_UNASKED
        if not there:
            log.warning("metric listing_rounds.closures_withheld board=%s closed=%d",
                        board, len(closed))
            unproven.add(board)
    return [
        replace(result, result="source_failure")
        if result.result == "closed"
        and ats_probe.board_of(target.apply_url, result.provider) in unproven
        else result
        for target, result in asked
    ]
