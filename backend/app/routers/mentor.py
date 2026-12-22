"""POST /mentor/converse — one Myro, whichever screen you are on.

Replaced the shape of `/jobs/intent-chat`, not its behaviour. The old route
was deleted 2026-12-03, once nothing called it.

`surface` selects the task framing and which proposals are possible — never the
personality. One voice, four jobs (see myro_voice, mentor).

`/converse` only proposes. `/commit` is the one route that saves what a person
confirmed on a card, and it costs nothing itself (DECISIONS ENG8, #79 A1).
"""
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from supabase import Client

from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.repositories.career_reservoir import CareerReservoirRepository
from app.repositories.cv import CVVersionsRepository
from app.repositories.job_tracks import JobTracksRepository
from app.repositories.search_queries import SearchQueriesRepository
from app.repositories.user_memory import UserMemoryRepository
from app.repositories.users import UsersRepository
from app.services import mentor, mentor_commit, mentor_learn, press
from app.services.mentor_proposals import MentorActionProposal
from app.services.llm_provider import LLMProvider, get_interactive_provider

router = APIRouter(prefix="/mentor", tags=["mentor"])


class MentorMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class MentorConverseRequest(BaseModel):
    # The five surfaces of MYRO_MENTOR's seam (`market` joined with #79). An unknown value is a 422 rather
    # than a silent fallback — a surface Myro does not know is a surface whose
    # proposals it cannot reason about.
    surface: Literal["cv", "skills", "job_intent", "prep", "market"]
    messages: list[MentorMessage] = Field(min_length=1, max_length=20)
    # The job this conversation is about, when opened on one: its counted turns
    # are presses on that job's pass (DECISIONS ENG8). None off a job.
    job_id: str | None = None
    # "catch_up" is the CV catch-up interview a starter chip opens: one question a
    # turn, edits proposed as cards. Pricing is the same press as any chat.
    mode: Literal["chat", "catch_up"] = "chat"


class MentorFilterDiff(BaseModel):
    add_roles: list[str] = Field(default_factory=list)
    remove_roles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    seniority: str | None = None
    work_mode: str | None = None
    salary: str | None = None
    deal_breakers: list[str] = Field(default_factory=list)
    career_goal: str | None = None
    superpower: str | None = None


class MentorConverseResponse(BaseModel):
    reply: str
    # Present only on surfaces with a typed accept path. `null` everywhere else,
    # so a client never has to guess whether a proposal is actionable.
    proposed_diff: MentorFilterDiff | None = None
    # Tap-to-apply cards, at most three, each one valid right now. Never saved
    # until the client posts one back to /mentor/commit.
    action_proposals: list[MentorActionProposal] = Field(default_factory=list)
    # Present when this turn was charged (see `charges_turn`); null otherwise.
    new_coin_balance: int | None = None


#: One price buys this many messages (#68 §3, Shivam 2026-12-02).
MESSAGES_PER_PRICE = 10


def charges_turn(messages: list[dict[str, str]]) -> bool:
    """Message 1 of a conversation is a press, then every 11th: one per 10.
    Off a job a press costs 50; on a job it counts on the job's pass.

    The client sends the whole conversation each turn (`myro-chat.tsx`), so the
    person's turn number is the count of their messages in it.
    """
    turn = sum(1 for m in messages if m.get("role") == "user")
    return turn % MESSAGES_PER_PRICE == 1


class MentorChip(BaseModel):
    key: str
    label: str
    # What a tap sends to /converse as message #1 — and so what starts ENG8.
    prompt: str


class MentorOpenerResponse(BaseModel):
    headline: str
    stale_cv: bool
    chips: list[MentorChip]


@router.get("/opener", response_model=MentorOpenerResponse)
async def opener(principal: Principal = Depends(get_principal)) -> MentorOpenerResponse:
    """The drawer's first screen. 0 coins, 0 LLM calls (#79 A7): it never calls
    `press.admit`, so opening Myro costs nothing until a chip is tapped."""
    return MentorOpenerResponse(
        **await run_in_threadpool(mentor.opener, get_supabase_admin(), principal.id)
    )


@router.post("/converse", response_model=MentorConverseResponse)
async def converse(
    body: MentorConverseRequest,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    provider: LLMProvider = Depends(get_interactive_provider),
) -> MentorConverseResponse:
    db = get_supabase_admin()
    messages = [m.model_dump() for m in body.messages]
    turn_text = mentor.last_user_turn(messages)
    ticket = await press.admit(principal.id, "mentor_chat", job_id=body.job_id) if charges_turn(messages) else None

    turn = await mentor.converse(
        db, principal.id, body.surface, messages, provider,
        job_id=body.job_id, catch_up=body.mode == "catch_up",
    )
    balance = (await press.settle(ticket)).balance if ticket is not None and turn.answered else None

    if turn_text:
        # Best-effort, both off the reply. The query log feeds the batch
        # distiller; the learner takes what this turn says about them now.
        SearchQueriesRepository(db).log(
            surface=f"mentor:{body.surface}", query=turn_text, user_id=principal.id
        )
        background_tasks.add_task(
            mentor_learn.learn_from_turn, principal.id, turn_text, body.surface
        )

    return MentorConverseResponse(
        reply=turn.reply,
        proposed_diff=MentorFilterDiff(**turn.proposals) if turn.proposals else None,
        action_proposals=turn.actions,
        new_coin_balance=balance,
    )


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
    the role a CV edit names and the CV's own shape are decided by the modules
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
