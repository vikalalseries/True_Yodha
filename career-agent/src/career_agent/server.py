"""The agent over HTTP. Every route takes the person's own Myro login as a bearer token.

    GET  /today       the question worth answering now (free, no model)
    GET  /due         whether today's question is still waiting (free, local journal only)
    POST /practice    mark an answer
    POST /ask         a question to the agent, streamed: doing..., then reply + cards
    POST /tap         the person pressed a Card
    GET  /scoreboard  counts only, for `AGENT_OWNERS`

Open to everyone signed in to Myro (ADR 0004). `AGENT_OPEN_TO=paid` locks it to people who
bought a pack and to `AGENT_INVITED`; the rest get 403, and Myro offers them the pack.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from importlib import resources
from typing import Annotated, Any, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from career_agent import agent
from career_agent.coach import MIN_WORDS, Coach, TooShort, UnknownQuestion
from career_agent.journal import Journal
from career_agent.model import LadderModel, Model, ModelDown, lanes
from career_agent.myro import Myro, MyroError

logger = logging.getLogger("career_agent")

INDIA = timezone(timedelta(hours=5, minutes=30))
#: How long a person's reads are reused. Opening the page then asking something is one visit,
#: and reading it all again cost 4 of the first live answer's 17 seconds.
_VISIT_SECONDS = 90
_BUSY = "Myro is busy right now. Try again in a minute."
#: Practice answers and questions, together, per person. Each costs 1 to 5 model calls.
_DAILY_USES = 30


class Said(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class Ask(BaseModel):
    messages: list[Said] = Field(min_length=1, max_length=40)
    #: The job on their screen, so "this job" means something.
    job_id: str | None = Field(default=None, max_length=200)


class Practice(BaseModel):
    question: str = Field(min_length=1, max_length=40)
    answer: str = Field(min_length=1, max_length=4000)


class Tap(BaseModel):
    """Only cards that change something in Myro. The rest just open a page."""

    kind: Literal[
        "save_job",
        "set_stage",
        "follow_company",
        "remember",
        "save_story",
        "update_targets",
        "manage_track",
        "edit_master_cv",
    ]
    title: str | None = Field(default=None, max_length=120)
    summary: str | None = Field(default=None, max_length=220)
    payload: dict[str, Any] | None = None
    job_id: str | None = Field(default=None, max_length=200)
    stage: Literal["applied", "interviewing", "rejected", "offer", "ghosted"] | None = None
    #: The day of the interview, with stage "interviewing".
    on: date | None = None
    company: str | None = Field(default=None, max_length=200)
    fact: str | None = Field(default=None, max_length=300)
    requirement: str | None = Field(default=None, max_length=400)
    answer: str | None = Field(default=None, max_length=4000)


@dataclass(frozen=True)
class Signed:
    """A person whose login Myro itself accepted."""

    person: str
    myro: Myro


async def _signed(request: Request, authorization: Annotated[str, Header()] = "") -> Signed:
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "Sign in to Myro first.")
    return await _visit(request.app.state, token)


Anyone = Annotated[Signed, Depends(_signed)]


async def _let_in(request: Request, me: Anyone) -> Signed:
    if request.app.state.open or me.person in request.app.state.invited or await me.myro.has_pack():
        return me
    raise HTTPException(403, "Myro Mentor comes with the Apply Pack.")


Me = Annotated[Signed, Depends(_let_in)]


async def _spending(request: Request, me: Me) -> Signed:
    if request.app.state.journal.spend(me.person, _day(), request.app.state.daily_uses):
        return me
    raise HTTPException(429, "That is all for today. Come back tomorrow.")


Spending = Annotated[Signed, Depends(_spending)]


def create_app(
    env: Mapping[str, str] | None = None,
    *,
    model: Model | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """`model` and `transport` stand in for the two outside worlds in tests."""
    env = os.environ if env is None else env
    dev = env.get("AGENT_ENV", "dev") != "production"

    @asynccontextmanager
    async def life(app: FastAPI) -> AsyncIterator[None]:
        async with (
            httpx.AsyncClient(
                base_url=env.get("MYRO_API_URL", "https://api.himyro.com"), timeout=30, transport=transport
            ) as myro_client,
            httpx.AsyncClient() as model_client,
        ):
            app.state.client = myro_client
            app.state.model = model or LadderModel(model_client, lanes(env))
            app.state.coach = Coach(app.state.journal, app.state.model)
            yield

    app = FastAPI(title="Myro career agent", lifespan=life, docs_url="/docs" if dev else None)
    app.state.journal = Journal(env.get("AGENT_DB", ":memory:"))
    app.state.visits = {}
    app.state.open = env.get("AGENT_OPEN_TO", "everyone") == "everyone"
    app.state.invited = {p.strip() for p in env.get("AGENT_INVITED", "").split(",") if p.strip()}
    app.state.owners = {p.strip() for p in env.get("AGENT_OWNERS", "").split(",") if p.strip()}
    app.state.daily_uses = int(env.get("AGENT_DAILY_USES", _DAILY_USES))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in env.get("AGENT_ORIGINS", "").split(",") if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(MyroError)
    async def _myro_said_no(_: Request, exc: MyroError) -> JSONResponse:
        return JSONResponse({"detail": exc.say}, exc.status)

    @app.exception_handler(ModelDown)
    async def _no_model(_: Request, __: ModelDown) -> JSONResponse:
        return JSONResponse({"detail": _BUSY}, 503)

    @app.get("/today")
    async def today(
        me: Me, another: bool = False, job_id: Annotated[str | None, Query(max_length=200)] = None
    ) -> dict[str, Any]:
        return await app.state.coach.today(me.myro, me.person, _day(), another=another, job_id=job_id)

    @app.get("/due")
    async def due(me: Me) -> dict[str, Any]:
        return app.state.coach.due(me.person, _day())

    @app.post("/practice")
    async def practice(body: Practice, me: Spending) -> dict[str, Any]:
        try:
            got = await app.state.coach.review(me.myro, me.person, body.question, body.answer, _day())
        except TooShort:
            raise HTTPException(422, f"Say a little more: at least {MIN_WORDS} words.") from None
        except UnknownQuestion:
            raise HTTPException(404, "That question has moved on. Reload for today's.") from None
        if got["moved_room"]:
            _forget(app.state, me)
        return got

    @app.post("/ask")
    async def ask(body: Ask, me: Spending) -> StreamingResponse:
        messages = [m.model_dump() for m in body.messages]

        async def lines() -> AsyncIterator[str]:
            try:
                async for event in agent.answer(
                    me.myro, app.state.model, messages, job_id=body.job_id, today=_day()
                ):
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            except ModelDown:
                yield json.dumps({"error": _BUSY}) + "\n"
            except MyroError as exc:
                yield json.dumps({"error": exc.say}) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/tap")
    async def tap(body: Tap, me: Me) -> dict[str, str]:
        _forget(app.state, me)
        match body:
            case Tap(kind="save_job", job_id=str(job_id)):
                await me.myro.save_job(job_id)
                return {"done": "Saved"}
            case Tap(kind="set_stage", job_id=str(job_id), stage=str(stage)):
                await me.myro.set_stage(job_id, stage, body.on.isoformat() if body.on else None)
                return {"done": "Recorded"}
            case Tap(kind="follow_company", company=str(company)):
                await me.myro.follow(company)
                return {"done": "Following"}
            case Tap(kind="remember", fact=str(fact)):
                await me.myro.remember(fact)
                return {"done": "Remembered"}
            case Tap(kind="save_story", requirement=str(requirement), answer=str(answer)):
                await me.myro.save_story(body.job_id, requirement, answer)
                return {"done": "Story saved"}
            case Tap(
                kind="update_targets" | "manage_track" | "edit_master_cv",
                payload=dict(payload),
            ) if payload:
                done = await me.myro.commit(
                    body.kind,
                    body.title or body.kind.replace("_", " ").capitalize(),
                    payload,
                    body.summary or "",
                )
                return {"done": done}
        raise HTTPException(422, "That button is missing something.")

    @app.get("/scoreboard")
    async def scoreboard(me: Anyone) -> dict[str, int]:
        if not dev and me.person not in app.state.owners:
            raise HTTPException(404)
        return app.state.journal.scoreboard(_day())

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    if dev:
        _dev_page(app, env)
    return app


async def _visit(state: Any, token: str) -> Signed:
    """The person behind a login. Their id is read from it only after Myro has accepted it:
    the id inside a token proves nothing by itself."""
    now = time.monotonic()
    for old in [k for k, (_, until) in state.visits.items() if until <= now]:
        del state.visits[old]
    key = hashlib.sha256(token.encode()).hexdigest()
    if key in state.visits:
        return state.visits[key][0]
    myro = Myro(state.client, token)
    await myro.balance()
    try:
        middle = token.split(".")[1]
        person = str(json.loads(base64.urlsafe_b64decode(middle + "=" * (-len(middle) % 4)))["sub"])
    except (IndexError, KeyError, ValueError):
        raise HTTPException(401, "Sign in to Myro first.") from None
    state.visits[key] = (Signed(person, myro), now + _VISIT_SECONDS)
    return state.visits[key][0]


def _forget(state: Any, me: Signed) -> None:
    """They changed something: the next read must see it."""
    for key in [k for k, (known, _) in state.visits.items() if known is me]:
        del state.visits[key]


def _day() -> date:
    return datetime.now(INDIA).date()


def _dev_page(app: FastAPI, env: Mapping[str, str]) -> None:
    """A page to try the agent on, signed in as the QA account. Never mounted in production."""

    @app.get("/", response_class=HTMLResponse)
    async def page() -> str:
        return resources.files("career_agent").joinpath("page.html").read_text()

    @app.post("/dev/session")
    async def session(request: Request) -> dict[str, str]:
        if request.client is None or request.client.host not in ("127.0.0.1", "::1"):
            raise HTTPException(404)
        email, password = env.get("MYRO_TEST_EMAIL"), env.get("MYRO_TEST_PASSWORD")
        if not email or not password:
            raise HTTPException(503, "No QA account set.")
        got = await app.state.client.post("/auth/login", json={"email": email, "password": password})
        if got.status_code != 200:
            raise HTTPException(502, "The QA account could not sign in.")
        return {"token": got.json()["access_token"]}
