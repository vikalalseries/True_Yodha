"""Public facade for the Job Refresh seam. See CONTEXT.md "Job Refresh"."""

from __future__ import annotations

from datetime import date

from fastapi import HTTPException, status

from app.repositories.jobs import JobsRepository
from app.security import ServiceUnavailable
from app.services.job_refresh import _dispatch
from app.services.job_refresh.types import SEARCH_UNAVAILABLE, RefreshState, RefreshTicket
from app.services.matching import judgment_meter


class JobRefresh:
    """Job Refresh seam — every refresh surface (web, mobile, future scheduler)
    starts and polls through these two methods. No cooldown.
    """

    @staticmethod
    async def start(
        user_id: str,
        repo: JobsRepository,
        batch_week: date,
    ) -> RefreshTicket:
        """Kick off compute and return a ticket. Raises 400 on 0 coins (#68 P4).

        Match Run no longer takes a flat upfront charge — every verdict written
        during the run is metered at 1 coin through `judgment_meter` (floor 0).
        If the person has 0 coins, refuse upfront so the ₹199 door opens.

        If Redis is configured and no Job Runner is alive, refuse before touching
        anything — a search that cannot start must not start a ticket.
        """
        if _dispatch.cannot_run():
            raise ServiceUnavailable(SEARCH_UNAVAILABLE)
        judgment_meter.assert_can_judge(user_id)
        excluded_job_ids = repo.get_existing_match_job_ids(user_id)
        return await _dispatch.dispatch(
            user_id=user_id,
            batch_week=batch_week,
            excluded_job_ids=excluded_job_ids,
        )

    @staticmethod
    async def abandon_stranded(user_id: str, ticket_id: str, queued_for: float) -> RefreshState | None:
        """Fail a queued ticket whose Job Runner disappeared. None = keep waiting."""
        return await _dispatch.abandon_stranded(user_id, ticket_id, queued_for)

    @staticmethod
    async def status_or_none(user_id: str, ticket_id: str) -> RefreshState | None:
        """`status` without the 404. For callers asking "is this run still
        live?" — an expired ticket is an answer there, not an error, and
        raising one to catch it makes absence look like a failure."""
        return _dispatch.read_state(user_id, ticket_id)

    @staticmethod
    async def status(user_id: str, ticket_id: str) -> RefreshState:
        """Read the latest state for the given ticket. 404 if unknown."""
        state = _dispatch.read_state(user_id, ticket_id)
        if state is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Refresh ticket not found or expired.",
            )
        return state
