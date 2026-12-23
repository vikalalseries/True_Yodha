"""POST /mentor/converse — one Myro, whichever screen you are on.

Replaced the shape of `/jobs/intent-chat`, not its behaviour. The old route
was deleted 2026-12-03, once nothing called it.

`surface` selects the task framing and which proposals are possible — never the
personality. One voice, four jobs (see myro_voice, mentor).
"""
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends
from supabase import Client
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.repositories.search_queries import SearchQueriesRepository
from app.services import mentor, mentor_learn, press
from app.services.llm_provider import LLMProvider, get_click_provider

router = APIRouter(prefix="/mentor", tags=["mentor"])


class MentorMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class MentorConverseRequest(BaseModel):
    # The four surfaces of MYRO_MENTOR's seam. An unknown value is a 422 rather
    # than a silent fallback — a surface Myro does not know is a surface whose
    # proposals it cannot reason about.
    surface: Literal["cv", "skills", "job_intent", "prep"]
    messages: list[MentorMessage] = Field(min_length=1, max_length=20)
    # The job this conversation is about, when opened on one: its counted turns
    # are presses on that job's pass (DECISIONS ENG8). None off a job.
    job_id: str | None = None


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
async def opener(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> MentorOpenerResponse:
    """The drawer's first screen. 0 coins, 0 LLM calls (#79 A7): it never calls
    `press.admit`, so opening Myro costs nothing until a chip is tapped. Every
    read is the caller's own profile, CV and tracks, through their token
    (DECISIONS OQ2)."""
    return MentorOpenerResponse(
        **await run_in_threadpool(mentor.opener, db, principal.id)
    )


@router.post("/converse", response_model=MentorConverseResponse)
async def converse(
    body: MentorConverseRequest,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    provider: LLMProvider = Depends(get_click_provider),
) -> MentorConverseResponse:
    db = get_supabase_admin()
    messages = [m.model_dump() for m in body.messages]
    turn_text = mentor.last_user_turn(messages)
    ticket = await press.admit(principal.id, "mentor_chat", job_id=body.job_id) if charges_turn(messages) else None

    turn = await mentor.converse(db, principal.id, body.surface, messages, provider, job_id=body.job_id)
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
        new_coin_balance=balance,
    )
