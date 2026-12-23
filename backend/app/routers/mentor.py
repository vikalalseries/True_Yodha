"""POST /mentor/commit — save one confirmed Mentor action card (#79 MA2).

Conversation moved to the standalone `career-agent` service (2026-12-24), so
`POST /mentor/converse` and `GET /mentor/opener` had zero callers and were
retired. `/commit` stays as the single, token-scoped write seam (DECISIONS OQ2)
through which `career-agent` applies confirmed CV, target, company-follow, and
job-track edits without duplicating domain rules.
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from supabase import Client

from app.deps import Principal, get_principal, get_user_db
from app.repositories.career_reservoir import CareerReservoirRepository
from app.repositories.cv import CVVersionsRepository
from app.repositories.job_tracks import JobTracksRepository
from app.repositories.user_memory import UserMemoryRepository
from app.repositories.users import UsersRepository
from app.services import mentor_commit
from app.services.mentor_proposals import MentorActionProposal

router = APIRouter(prefix="/mentor", tags=["mentor"])


class MentorCommitRequest(BaseModel):
    proposal: MentorActionProposal


class MentorCommitResponse(BaseModel):
    applied: bool
    summary: str
    new_coin_balance: int | None = None
    invalidated_scopes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


@router.post("/commit", response_model=MentorCommitResponse)
async def commit(
    body: MentorCommitRequest,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> MentorCommitResponse:
    """Save one card the person tapped Apply on. 0 coins, no model.

    The card is re-checked here rather than trusted: the gate on a second search,
    the role a CV edit names, and the CV's own shape are decided by the modules
    that own them (see `mentor_commit`)."""
    seams = mentor_commit.Seams(
        users_repo=UsersRepository(db),
        cv_repo=CVVersionsRepository(db),
        tracks_repo=JobTracksRepository(db),
        reservoir_repo=CareerReservoirRepository(db),
        memory_repo=UserMemoryRepository(db),
        schedule=background_tasks.add_task,
    )
    try:
        result = await run_in_threadpool(mentor_commit.commit, body.proposal, principal.id, seams)
    except mentor_commit.CommitError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    return MentorCommitResponse(**result.__dict__)
