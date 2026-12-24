from __future__ import annotations

from typing import Any

import pytest

from app.services import skill_floor, skill_floor_pipeline


@pytest.mark.asyncio
async def test_a_drain_claims_under_the_owner_its_job_carries(monkeypatch) -> None:
    db = object()
    drained: list[Any] = []

    monkeypatch.setattr(skill_floor_pipeline, "get_supabase_admin_batch", lambda: db)
    monkeypatch.setattr(
        skill_floor,
        "drain_skill_floor_queue",
        lambda actual, owner=None: drained.append((actual, owner))
        or {"jobs_seen": 12, "jobs_written": 10, "jobs_empty": 2},
    )

    await skill_floor_pipeline._drain_handler({"owner": "scrape:run-1"}, allow_retry=True)

    # The owner rides in the payload, so RQ's retry of this same job can take
    # back a batch it failed in without waiting out the lease.
    assert drained == [(db, "scrape:run-1")]


def _capture_enqueues(monkeypatch) -> list[dict[str, Any]]:
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        skill_floor_pipeline.background,
        "enqueue",
        lambda lane, job_type, **kwargs: captured.append(
            {"lane": lane, "job_type": job_type, **kwargs}
        ),
    )
    return captured


def test_enqueue_uses_the_long_running_bulk_lane(monkeypatch) -> None:
    captured = _capture_enqueues(monkeypatch)

    assert skill_floor_pipeline.enqueue_drain("feed-123") is True
    assert captured == [{
        "lane": "bulk",
        "job_type": "skill_floor_drain",
        "payload": {"owner": "scrape:feed-123"},
        "correlation_id": "scrape:feed-123",
        "job_timeout_seconds": skill_floor_pipeline.JOB_TIMEOUT_SECONDS,
        "retry_intervals": skill_floor_pipeline.RETRY_INTERVALS,
        "delay_seconds": None,
    }]


def test_a_worker_boot_restarts_the_drain_under_its_deployment(monkeypatch) -> None:
    """2026-11-02: nine restarts in 3h17m killed the drain for 12,780 new jobs, and
    nothing drained again until the next scrape landed 25 hours later."""
    captured = _capture_enqueues(monkeypatch)

    assert skill_floor_pipeline.enqueue_boot_drain("dep-1", "rep-a") is True
    assert captured == [{
        "lane": "bulk",
        "job_type": "skill_floor_drain",
        "payload": {"owner": "boot:dep-1:rep-a"},
        "correlation_id": "boot:dep-1:rep-a",
        "job_timeout_seconds": skill_floor_pipeline.JOB_TIMEOUT_SECONDS,
        "retry_intervals": skill_floor_pipeline.RETRY_INTERVALS,
        "delay_seconds": skill_floor_pipeline.BOOT_DRAIN_DELAY_SECONDS,
    }]


def test_a_boot_drain_waits_out_the_worker_it_replaces() -> None:
    """2026-12-24: the old worker took the new one's drain at 12:31:07, had its
    SIGTERM at 12:31:09 and was killed at 12:32:11. RQ retries no killed job, and
    12,424 jobs waited with nothing running."""
    assert skill_floor_pipeline.BOOT_DRAIN_DELAY_SECONDS > 2 * 62


def test_every_drain_owns_its_lease(monkeypatch) -> None:
    """2026-11-29: the 20:52 deploy's boot drain claimed 183 jobs with no owner,
    and its upsert hit 57014. `claimed_by = NULL` matches nothing, so RQ's retry
    seven seconds later found an empty claim and reported Job OK, and four more
    boot drains (21:07-21:09) met a lease that was fresh and not theirs. The jobs
    waited 48 minutes, for the 21:45 boot."""
    captured = _capture_enqueues(monkeypatch)

    skill_floor_pipeline.enqueue_boot_drain("dep-1", "rep-a")
    skill_floor_pipeline.enqueue_drain("feed-1")
    skill_floor_pipeline.enqueue_drain(None)
    skill_floor_pipeline.enqueue_drain(None)

    owners = [call["payload"]["owner"] for call in captured]
    assert all(owners)
    assert len(set(owners)) == len(owners)
    # The owner IS the RQ job id's key, so a retry of the job carries it.
    assert owners == [call["correlation_id"] for call in captured]


def test_each_replica_boots_a_drain_of_its_own(monkeypatch) -> None:
    """The worker runs two replicas, and each boot enqueued the same job id, so
    one boot drain ran twice at once (21:07:57 and 21:07:59 on 2026-11-29). Under
    one owner the two runs would take each other's batches and write each one
    twice; under two, the lease serves each batch to one of them."""
    captured = _capture_enqueues(monkeypatch)

    skill_floor_pipeline.enqueue_boot_drain("dep-1", "rep-a")
    skill_floor_pipeline.enqueue_boot_drain("dep-1", "rep-b")

    owners = [call["payload"]["owner"] for call in captured]
    assert owners == ["boot:dep-1:rep-a", "boot:dep-1:rep-b"]


def test_a_drain_outlasts_a_slow_database_before_it_gives_up() -> None:
    """Three retries inside 65 seconds end a drain while the database is still
    busy. Nobody waits on a drain, so its ladder runs past a slow stretch."""
    assert len(skill_floor_pipeline.RETRY_INTERVALS) >= 4
    assert sum(skill_floor_pipeline.RETRY_INTERVALS) >= 15 * 60


def test_a_worker_with_no_deployment_drains_nothing(monkeypatch) -> None:
    """A laptop worker reads the same database as prod; it must not start a drain."""
    calls: list[Any] = []
    monkeypatch.setattr(skill_floor_pipeline.background, "enqueue", lambda *a, **k: calls.append(a))

    assert skill_floor_pipeline.enqueue_boot_drain("", "") is False
    assert calls == []


@pytest.mark.asyncio
async def test_a_finished_drain_does_not_rescan_the_corpus(monkeypatch) -> None:
    """The post-drain gap count 57014'd under ingest load and marked a finished
    drain as crashed (2026-10-01). The empty claim that ends the loop is the proof."""
    monkeypatch.setattr(skill_floor_pipeline, "get_supabase_admin_batch", object)
    monkeypatch.setattr(
        skill_floor,
        "drain_skill_floor_queue",
        lambda _db, owner=None: {"jobs_seen": 0, "jobs_written": 0, "jobs_empty": 0},
    )

    def _no_count(_db: Any) -> skill_floor.FloorGap:
        raise AssertionError("the drain must not re-count the gap")

    monkeypatch.setattr(skill_floor, "count_missing_floor", _no_count)

    await skill_floor_pipeline._drain_handler({"owner": "scrape:run-2"}, allow_retry=True)
