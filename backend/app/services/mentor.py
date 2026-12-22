"""mentor — the one call for "Myro talking to a user and learning from it".

MYRO_MENTOR's seam, and slice 4. Everything that speaks routes through here.

    converse(user_id, surface, messages) -> MentorTurn
    MentorTurn = { reply, proposals, learned }

WHY THIS EXISTS RATHER THAN A SECOND CHAT ROUTE

`/jobs/intent-chat` (deleted 2026-12-03) was shaped like the one thing it did:
it returned a filter diff. That shape is why the CV screen has never been able to
have a Myro on it — the endpoint could only ever help with a search. Widening it
in place would have made "job intent" the name of the general case forever.

WHAT "ONE THREAD" TURNED OUT TO MEAN (grilled 2026-08-15)

Not a transcript. Facts and stories already cross sessions through semantic
recall — what did NOT travel was that each surface retrieved its own subset, in
its own order, into its own prompt. So the thread is the CONTEXT, assembled once
here and identical everywhere, and the alternative was a new table holding
someone's career anxieties verbatim, with retention and deletion to match, to
buy a quoting ability that recall already approximates.

The consequence to hold: Myro knows what you told it, not what it said back. It
can say "you led the payments migration"; it cannot say "as I mentioned on
Tuesday". That is a deliberate trade, not a gap to fix later without deciding
again.

TWO KINDS OF PROPOSAL

`proposals` is the search `FilterDiff`, and only `job_intent` has an accept path
for it. `actions` are the typed cards of #79 (targets, followed companies, job
tracks, the master CV, a pointer to a screen), valid on every surface because
the person taps Apply on the card itself. Neither writes here: converse only
proposes, and `mentor_commit` saves what a person confirms. Targeting re-ranks a
market whose verdicts cache permanently, so it moves only when the user means it
to — lock 5.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from app.services import mentor_proposals
from app.services.llm_provider import LLMProvider

logger = logging.getLogger(__name__)

Surface = Literal["cv", "skills", "job_intent", "prep", "market"]

# Only this surface has a typed proposal today. Named as a set rather than an
# `if surface == …` so adding one is a decision made in one visible place.
_PROPOSING_SURFACES: frozenset[str] = frozenset({"job_intent"})

_RECALL_FACTS = 5
_RECALL_STORIES = 3


@dataclass(frozen=True)
class MentorTurn:
    reply: str
    proposals: dict[str, Any] | None = None
    # Validated `mentor_proposals` cards, at most three, each one appliable now.
    actions: list[Any] = field(default_factory=list)
    learned: list[dict[str, str]] = field(default_factory=list)
    # True when the model wrote the reply; False for the canned fallback.
    answered: bool = False


async def context(
    db: Any, user_id: str, turn_text: str, *, job_id: str | None = None
) -> dict[str, Any]:
    """What Myro knows, assembled once, identical on every surface.

    The profile columns, the facts and stories nearest THIS turn, and the
    `journey`: followed companies, tracks, a non-PII summary of the master CV and
    the deterministic freshness diagnostic (see `mentor_journey`). Every
    retrieval here is fail-soft by construction — a memory outage degrades the
    reply, it never fails the turn, because the user is mid-conversation and a
    thinner answer beats an error.
    """
    from app.repositories.users import UsersRepository
    from app.services import memory_recall, memory_semantic, mentor_journey

    profile = await asyncio.to_thread(_profile, db, user_id, UsersRepository)

    async def _facts() -> None:
        try:
            hits = await memory_semantic.retrieve(user_id, turn_text, k=_RECALL_FACTS)
            if hits:
                profile["known_facts"] = [h.text for h in hits]
        except Exception as exc:  # noqa: BLE001 — recall is enrichment, never the turn
            logger.info("mentor.context: fact recall unavailable reason=%s", exc.__class__.__name__)

    async def _stories() -> None:
        try:
            story_hits = await memory_recall.recall_stories(user_id, turn_text, k=_RECALL_STORIES)
            if story_hits:
                profile["known_stories"] = [
                    " — ".join(p for p in (h.title, h.result) if p) for h in story_hits
                ]
        except Exception as exc:  # noqa: BLE001
            logger.info("mentor.context: story recall unavailable reason=%s", exc.__class__.__name__)

    async def _journey() -> None:
        try:
            profile["journey"] = await asyncio.to_thread(
                mentor_journey.gather, db, user_id, profile, job_id=job_id
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("mentor.context: journey unavailable reason=%s", exc.__class__.__name__)

    await asyncio.gather(_facts(), _stories(), _journey())
    return profile


def _profile(db: Any, user_id: str, repo_cls: Any) -> dict[str, Any]:
    try:
        return dict(repo_cls(db).get_profile(user_id) or {})
    except Exception as exc:  # noqa: BLE001
        logger.info("mentor.context: profile unavailable reason=%s", exc.__class__.__name__)
        return {}


def opener(db: Any, user_id: str) -> dict[str, Any]:
    """The free first screen of the drawer: `{headline, stale_cv, chips}`.

    No model call and no coins — ENG8 starts only when the person taps a chip or
    sends a message (#79 A7). Sync on purpose: it is pure reads, so the route
    hands it to a threadpool.
    """
    from app.repositories.users import UsersRepository
    from app.services import mentor_journey

    profile = _profile(db, user_id, UsersRepository)
    try:
        journey = mentor_journey.gather(db, user_id, profile)
    except Exception as exc:  # noqa: BLE001
        logger.info("mentor.opener: journey unavailable reason=%s", exc.__class__.__name__)
        journey = {}
    return mentor_journey.opener(journey, profile)


def last_user_turn(messages: list[dict[str, str]]) -> str:
    """The turn Myro is answering — what recall is aimed at and what the learner
    reads. Empty string when a caller sends only assistant turns, which retrieval
    treats as "no query" rather than erroring."""
    return next((m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"), "")


async def converse(
    db: Any,
    user_id: str,
    surface: str,
    messages: list[dict[str, str]],
    provider: LLMProvider,
    *,
    extract: bool = False,
    job_id: str | None = None,
    catch_up: bool = False,
) -> MentorTurn:
    """One turn, on any surface. Proposals only where the surface has a typed one.

    Does NOT write. Learning is scheduled by the caller off the response path —
    the user is waiting on this reply, and a fact is not worth a slower answer.

    `extract=True` is the pre-flight after they have already said what they want:
    named claims become proposal rows, the reply is never a question. Mentor
    chat leaves this off — it still interviews.

    `catch_up=True` is the CV catch-up interview: one question a turn, bullets
    grounded in the user's own stories and the playbook, edits proposed as cards.
    """
    from app.services import intent_chat_service

    turn_text = last_user_turn(messages)
    profile = await context(db, user_id, turn_text, job_id=job_id)

    mode = "extract" if extract else ("catch_up" if catch_up else "interview")
    extras: dict[str, Any] = {}
    if catch_up:
        extras["grounding"] = await _grounding(user_id, turn_text)
    result = await intent_chat_service.converse(profile, messages, provider, mode=mode, **extras)
    reply = result.get("reply") or ""

    # A model that proposes on a surface with no accept path would put a change
    # on screen the user cannot action. Drop it rather than render a dead button.
    diff = result.get("proposed_diff") if surface in _PROPOSING_SURFACES else None
    if result.get("proposed_diff") and surface not in _PROPOSING_SURFACES:
        logger.info("metric mentor.proposal_dropped surface=%s", surface)

    actions = [] if extract else mentor_proposals.validate(
        result.get("action_proposals"), journey=profile.get("journey"), profile=profile
    )
    return MentorTurn(
        reply=reply, proposals=diff or None, actions=actions, answered=bool(result.get("answered")),
    )


async def _grounding(user_id: str, query: str) -> str:
    """The playbook rules and the user's own stories a catch-up bullet is built
    from. Fail-soft: an interview with no grounding still asks its question."""
    from app.services import mentor_grounding

    try:
        return (await mentor_grounding.assemble(query, user_id=user_id, shelf="cv")).prompt_block()
    except Exception as exc:  # noqa: BLE001 — grounding is leverage, never the turn
        logger.info("mentor.grounding unavailable reason=%s", exc.__class__.__name__)
        return ""


__all__ = ["MentorTurn", "Surface", "context", "converse", "last_user_turn", "opener"]
