"""Durable orchestration for Tier-0 corpus refreshes — the HTTP rail.

The HTTP route only persists a request and acknowledges it. This service runs
after the response using the batch-sized Supabase client. State and leases live
in Postgres, so a Railway restart leaves visible work for the next cron retry.

Every call here is made as `authenticator`: 8s statement timeout, and
`safeupdate` refuses a DELETE without WHERE. Only `analytics` runs here. Every
other snapshot runs only in the database, on pg_cron through
`run_snapshot_sql_refresh`, which has no 8s line: role_families,
skill_closeness, company_pulse, ghost_index, sector_panel (migration
20261004100000), company_directory (20261010130000), public_provenance
(20261019090000), company_skill_demand (20261029130000), and skill_demand and
job_search (2026-12-23, read-path §50). A scraper finalize still marks all of
them pending; the next hourly cron run refreshes each one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from supabase import Client

from app.database import get_supabase_admin_batch
from app.repositories.jobs import JobsRepository

logger = logging.getLogger(__name__)

REFRESH_TASKS = ("analytics",)
# company_directory left this rail 2026-10-10 (13.6s against PostgREST's 8s
# line). skill_demand and job_search left it 2026-12-23: right after a scraper
# batch they ran past 8s and were cancelled, and that failure's backoff in
# `claim_snapshot_refresh` held off the pg_cron run that would have succeeded,
# so each batch reached them one to two hours late.
# A daily refresh comes due after 20h (`request_snapshot_refresh`), so 48h is a
# missed day plus most of another. The one staleness rule: the status route
# flags it, and the snapshot dead-man (`snapshot_health`) opens a Notice on it.
STALE_AFTER = timedelta(hours=48)


class SnapshotRefreshService:
    def __init__(
        self,
        db: Client,
        *,
        analytics_refresh: Callable[[str, bool], dict[str, Any]],
    ) -> None:
        self._db = db
        self._analytics_refresh = analytics_refresh

    def request(self, *, trigger: str, force: bool) -> list[str]:
        result = self._db.rpc(
            "request_snapshot_refresh",
            {"p_trigger": trigger, "p_force": force},
        ).execute()
        return [
            str(row["task"])
            for row in (result.data or [])
            if isinstance(row, dict) and row.get("task") in REFRESH_TASKS
        ]

    def process(self, tasks: list[str], *, trigger: str, force: bool) -> None:
        for task in REFRESH_TASKS:
            if task not in tasks or not self._claim(task, trigger):
                continue
            try:
                result = self._analytics_refresh(trigger, force)
            except Exception as exc:  # noqa: BLE001 — persist failure, continue siblings
                self._finish(task, success=False, error=str(exc))
                logger.exception(
                    "metric snapshot_refresh.failed task=%s trigger=%s", task, trigger
                )
                continue
            self._finish(task, success=True, result=result)
            logger.warning(
                "metric snapshot_refresh.succeeded task=%s trigger=%s", task, trigger
            )

    def status(self) -> list[dict[str, Any]]:
        rows = (
            self._db.table("snapshot_refresh_state")
            .select(
                "task,status,requested_at,requested_by,started_at,last_success_at,"
                "last_error_at,last_error,attempts,result,updated_at"
            )
            .order("task")
            .execute()
            .data
            or []
        )
        now = datetime.now(timezone.utc)
        for row in rows:
            row["stale"] = is_stale(row.get("last_success_at"), now)
        return rows

    def _claim(self, task: str, trigger: str) -> bool:
        result = self._db.rpc(
            "claim_snapshot_refresh",
            {"p_task": task, "p_trigger": trigger, "p_lease_seconds": 900},
        ).execute()
        value = result.data
        if isinstance(value, list):
            value = value[0] if value else False
        return bool(value)

    def _finish(
        self,
        task: str,
        *,
        success: bool,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        self._db.rpc(
            "finish_snapshot_refresh",
            {
                "p_task": task,
                "p_success": success,
                "p_result": result or {},
                "p_error": error,
            },
        ).execute()


def build_snapshot_refresh_service() -> SnapshotRefreshService:
    db = get_supabase_admin_batch()
    jobs = JobsRepository(db=db, admin_db=db)

    def refresh_analytics(trigger: str, force: bool) -> dict[str, Any]:
        if force:
            return jobs.persist_analytics_snapshot(refreshed_by=trigger)
        return jobs.refresh_analytics_snapshot_if_stale(refreshed_by=trigger)

    return SnapshotRefreshService(db, analytics_refresh=refresh_analytics)


def is_stale(last_success_at: Any, now: datetime) -> bool:
    """True when a task has not succeeded within STALE_AFTER — or ever."""
    succeeded = _parse_datetime(last_success_at)
    return succeeded is None or now - succeeded > STALE_AFTER


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
