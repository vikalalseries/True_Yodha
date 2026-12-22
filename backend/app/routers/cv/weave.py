"""Tailor with Mentor — the weave endpoints (Lane C v2, grill locks 2026-07-16).

  POST /cv/weave/interview   the option-driven interview over unproven asks (free)
  POST /cv/weave/answer      bank a gap answer as a story; ONE thin-answer probe (free)
  POST /cv/weave             run the weave — up to 50 coins, charged on delivery only
  GET  /cv/weave/{job_id}    replay a purchased proposal (free)
  POST /cv/weave/apply       write accepted roles as the job-tailored version (free)

Money: the weave run is the only charged step (L6) — 50, preflight-funded,
charged after a deliverable proposal exists and only when it reworks at least
one role (FD5, 2026-10-22); unique ledger ref per run so an explicit re-weave
charges again while a cached replay never does.

The proposal caches in job_deepenings (reach-pack/prep-brief contract). Apply
verifies the proposal's source fingerprint against the paper it was written
against — the Job Document when one exists, otherwise the master.
"""
from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.deps import CurrentUser, get_current_user
from app.repositories.career_reservoir import (
    CareerReservoirRepository,
    get_career_reservoir_repository,
)
from app.repositories.career_profile import CareerProfileRepository, get_career_profile_repository
from app.repositories.cv import CVVersionsRepository, CVVersionWriteSpec, get_token_cv_repository
from app.repositories.cv_dump import CvDumpRepository, get_cv_dump_repository
from app.repositories.jobs import JobsRepository, get_token_jobs_repository
from app.security import ServiceUnavailable
from app.services import (
    career_reservoir,
    concurrent_reads,
    core_loop,
    cv_compose,
    cv_weave,
    cv_weave_cache,
    cv_weave_interview,
    jd_brief,
    jd_coverage,
    job_history,
    paid_run,
    press,
    xp_service,
)
from app.services import inferred_description
from app.services.llm_provider import get_click_provider
from app.services.matching.paper_facts import proof_sets
from app.schemas.career_profile import CareerProfile
from app.services import cv_claims
from app.services.cv_role_guard import drop_invented
from app.services.cv_structured_shape import has_content

logger = logging.getLogger(__name__)

router = APIRouter()


# ── wire models ────────────────────────────────────────────────────────────────

class WeaveOption(BaseModel):
    kind: str
    label: str
    detail: str = ""
    story_id: str | None = None
    #: What this story's bullet is still missing (#13 L3) — the same ask the
    #: Stories completion queue carries, so the two places are one question.
    asks: list[str] = Field(default_factory=list)
    proven: bool = False
    recommended: bool = False


class WeaveQuestion(BaseModel):
    requirement: str
    status: str
    options: list[WeaveOption]


class WeaveClaimOption(BaseModel):
    id: str
    label: str


class WeaveClaim(BaseModel):
    """A claim on the CV only its owner can settle (`cv_claims`), asked once."""
    key: str
    kind: str
    subject: str
    company: str
    line: str
    question: str
    options: list[WeaveClaimOption]


class WeaveClaimRequest(BaseModel):
    key: str = Field(max_length=40)
    answer: str = Field(max_length=40)


class WeaveClaimResponse(BaseModel):
    key: str
    answer: str


class WeaveInterviewRequest(BaseModel):
    job_id: str


class WeaveInterviewResponse(BaseModel):
    questions: list[WeaveQuestion]
    #: Claims on the CV not yet settled, asked before the JD questions.
    claims: list[WeaveClaim] = Field(default_factory=list)
    requirements_total: int
    #: How many asks this JD leaves unproven — the TRUE count, which can exceed
    #: `len(questions)`: the interview is capped (cv_weave_interview.MAX_QUESTIONS)
    #: and the rest still reach the weave through the requirements digest.
    unproven: int


class WeaveAnswerRequest(BaseModel):
    requirement: str = Field(max_length=400)
    answer: str = Field(min_length=1, max_length=4000)
    job_id: str | None = None
    final: bool = False


class WeaveAnswerResponse(BaseModel):
    follow_up: str | None = None
    entry_id: str | None = None


class WeaveBullet(BaseModel):
    text: str
    from_lines: list[str] = Field(default_factory=list)
    story_titles: list[str] = Field(default_factory=list)
    used_answer: bool = False


class WeaveRole(BaseModel):
    role_index: int
    section: str = "experience"
    section_index: int | None = None
    role: str
    company: str
    changed: bool
    guarded: bool = False
    #: What a Take would actually do: "trim" (lines dropped, nothing reworded)
    #: or "rewrite". "none" never reaches a card.
    edit_kind: str = "none"
    why: str = ""
    bullets: list[WeaveBullet]
    dropped_lines: list[str] = Field(default_factory=list)


class WeaveProposal(BaseModel):
    fingerprint: str
    scope_key: str = ""
    summary: str | None = None
    skills_line: str | None = None
    #: The one reason this job's hiring manager would pass, and the candidate's
    #: honest answer to it ("the person who…"). Empty when the pitch failed a guard.
    doubt: str = ""
    pitch: str = ""
    roles: list[WeaveRole]
    changed_roles: int
    requirements_total: int
    asks_unproven: int
    computed_at: str = ""


class WeaveAnswerIn(BaseModel):
    requirement: str = ""
    text: str = ""


class WeaveRunRequest(BaseModel):
    job_id: str
    answers: list[WeaveAnswerIn] = Field(default_factory=list)
    refresh: bool = False
    force: bool = False
    selected_roles: list[int] | None = None
    selected_projects: list[int] | None = None
    include_summary: bool = True
    include_skills_line: bool = True


class WeaveRunResponse(BaseModel):
    proposal: WeaveProposal
    cached: bool = False
    stale: bool = False
    #: Coins this run charged: the job's pass price when it opened one, else 0.
    cost: int = 0
    new_coin_balance: int | None = None


class WeaveGetResponse(BaseModel):
    purchased: bool
    proposal: WeaveProposal | None = None
    stale: bool = False
    applied: bool = False
    accepted_roles: list[int] = Field(default_factory=list)
    decided_roles: list[int] = Field(default_factory=list)
    extras_decided: bool = False
    extras_accepted: bool = False
    #: A run for this job is working now. A client that stopped waiting on the
    #: POST reads this until the proposal lands or the run ends without one.
    weaving: bool = False


class WeaveApplyRequest(BaseModel):
    job_id: str
    accepted_roles: list[int] = Field(default_factory=list)
    decided_roles: list[int] | None = None
    # Default FALSE, both: silence must decide nothing. A CV-wide line lands
    # only when the user was shown it and said yes.
    accept_summary: bool = False
    accept_skills_line: bool = False
    edited_summary: str | None = None
    edited_skills_line: str | None = None
    role_index: int | None = None
    # "extras" decides the CV-wide summary / skills line — its own card in the
    # stepper, never a passenger on a role's Keep/Take (ADR-0016).
    action: Literal["take", "keep", "undo", "extras"] | None = None
    original_pointers: list[int] = Field(default_factory=list)
    edited_bullets: dict[int, str] = Field(default_factory=dict)
    kept_dropped: list[int] = Field(default_factory=list)
    role_overrides: dict[int, dict] | None = None
    hidden_items: list[str] | None = None


class WeaveApplyResponse(BaseModel):
    version_id: int


# ── shared plumbing ────────────────────────────────────────────────────────────

def _job_or_404(jobs_repo: JobsRepository, user_id: str, job_id: str) -> dict:
    job = job_history.listing_document(jobs_repo, user_id, job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return job


def _baseline_or_409(cv_repo: CVVersionsRepository, user_id: str) -> dict:
    baseline = cv_repo.latest_baseline(user_id)
    if not baseline or not has_content(baseline.get("cv_structured")):
        raise HTTPException(status.HTTP_409_CONFLICT, "Upload a CV first.")
    return baseline


def _paper_structured(
    cv_repo: CVVersionsRepository, user_id: str, job_id: str, baseline: dict | None,
) -> dict:
    document = cv_repo.job_document(user_id, job_id)
    structured = (document or {}).get("cv_structured")
    if isinstance(structured, dict) and has_content(structured):
        return structured
    return (baseline or {}).get("cv_structured") or {}


def _paper_changed(
    current_fp: str, proposal_fp: str, cache: cv_weave_cache.WeaveCache,
) -> bool:
    """The paper moved, and this proposal has not already started landing.

    Takes rewrite the paper they land on. That is the landing, not a stale draft.
    """
    if cache.applied_version_id is not None or cache.decided_roles:
        return False
    return current_fp != proposal_fp


async def _coverage_rows(
    user_id: str,
    job_id: str,
    jd_text: str,
    jobs_repo: JobsRepository,
    cv_structured: dict,
) -> list[jd_coverage.CoverageItem]:
    """Cached coverage, else compute (stories ∪ CV bullets) + cache — same
    contract as /cv/jd-coverage and the prep room, so the panels never disagree."""
    result, _cached, _at = await jd_coverage.assess_for_job(
        user_id, job_id, jd_text, jobs_repo, cv_structured,
        get_click_provider(),
    )
    return result.requirements


async def _job_brief(
    user_id: str, job_id: str, jd_text: str, jobs_repo: JobsRepository,
) -> jd_brief.JobBrief | None:
    """The JD understood once, boilerplate stripped, cached per job.

    Read before write: a job already understood costs nothing. Fail-soft — a
    provider miss leaves the weave on the raw prose, which is what it had before
    this existed, so a bad minute never blocks a purchased weave.
    """
    cached = jd_brief.from_payload(
        jobs_repo.get_deepening(user_id, job_id, jd_brief.CACHE_PROMPT_KEY)
    )
    if cached is not None:
        return cached
    brief = await jd_brief.assess(jd_text, get_click_provider())
    if brief is not None:
        jobs_repo.upsert_deepening(
            user_id, job_id, jd_brief.CACHE_PROMPT_KEY, jd_brief.to_payload(brief),
        )
    return brief


def _load_cache(
    jobs_repo: JobsRepository, user_id: str, job_id: str,
) -> tuple[WeaveProposal, cv_weave_cache.WeaveCache] | None:
    loaded = cv_weave_cache.load(jobs_repo.get_deepening(user_id, job_id, cv_weave.CACHE_PROMPT_KEY))
    if loaded is None:
        return None
    try:
        return WeaveProposal(**loaded.proposal), loaded
    except (TypeError, ValueError):
        return None


def _cached_proposal(jobs_repo: JobsRepository, user_id: str, job_id: str) -> WeaveProposal | None:
    hit = _load_cache(jobs_repo, user_id, job_id)
    return None if hit is None else hit[0]


# ── endpoints ──────────────────────────────────────────────────────────────────

@router.post("/weave/interview", response_model=WeaveInterviewResponse)
async def weave_interview(
    body: WeaveInterviewRequest,
    user: CurrentUser = Depends(get_current_user),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
    reservoir_repo: CareerReservoirRepository = Depends(get_career_reservoir_repository),
    profiles: CareerProfileRepository = Depends(get_career_profile_repository),
) -> WeaveInterviewResponse:
    """The questions Mentor asks before weaving — only the asks the user's
    stories + CV could not prove, each with mined candidate answers (L7)."""
    job = _job_or_404(jobs_repo, user.id, body.job_id)
    baseline = _baseline_or_409(cv_repo, user.id)
    cv_structured = baseline.get("cv_structured") or {}

    # Self-heal embedding-less stories BEFORE mining — an unembedded story is
    # invisible to both coverage and the option miner (prod hole, 2026-07-16).
    await career_reservoir.backfill_missing_embeddings(reservoir_repo, user.id)

    words = await inferred_description.working_description(jobs_repo, job)
    rows = await _coverage_rows(user.id, body.job_id, words.text, jobs_repo, cv_structured)
    questions = await cv_weave_interview.build_interview(user.id, rows, cv_structured)
    profile, _ = profiles.get(user.id)
    claims = cv_claims.detect(cv_structured, profile.get("claims"))
    return WeaveInterviewResponse(
        claims=[WeaveClaim(**{**c.__dict__, "options": [WeaveClaimOption(**o) for o in c.options]}) for c in claims],
        questions=[
            WeaveQuestion(
                requirement=q.requirement, status=q.status,
                options=[WeaveOption(**o.__dict__) for o in q.options],
            )
            for q in questions
        ],
        requirements_total=len(rows),
        unproven=sum(1 for r in rows if r.status != "covered"),
    )


@router.post("/weave/claim", response_model=WeaveClaimResponse)
def settle_claim(
    body: WeaveClaimRequest,
    user: CurrentUser = Depends(get_current_user),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
    profiles: CareerProfileRepository = Depends(get_career_profile_repository),
) -> WeaveClaimResponse:
    """Keep one claim's answer in the career profile. The claim is read off the
    caller's own master CV by key, so only a claim the CV makes can be settled,
    and it is never asked again."""
    baseline = _baseline_or_409(cv_repo, user.id)
    question = cv_claims.find(baseline.get("cv_structured") or {}, body.key)
    if question is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That line is no longer on your CV.")
    profile, _ = profiles.get(user.id)
    try:
        claims = cv_claims.record(profile.get("claims"), question, body.answer)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Pick one of the answers shown.") from exc
    profiles.write(user.id, CareerProfile(**{**profile, "claims": claims}).model_dump(exclude_none=True))
    return WeaveClaimResponse(key=body.key, answer=body.answer)


@router.post("/weave/answer", response_model=WeaveAnswerResponse)
async def weave_answer(
    body: WeaveAnswerRequest,
    user: CurrentUser = Depends(get_current_user),
    dump_repo: CvDumpRepository = Depends(get_cv_dump_repository),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
) -> WeaveAnswerResponse:
    """Bank one interview answer as a reusable career story. A thin first
    answer gets exactly ONE pointed probe back (L4) — nothing is banked until
    the user answers it or skips (final=true)."""
    answer = body.answer.strip()
    if len("".join(answer.split())) < 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tell me a bit more so I can capture it.")
    if not body.final:
        follow_up = cv_weave_interview.follow_up_for(answer)
        if follow_up:
            return WeaveAnswerResponse(follow_up=follow_up)
    requirement = " ".join(body.requirement.split()).strip()
    framed = f"Career experience — {requirement}:\n{answer}" if requirement else f"Career experience:\n{answer}"
    # ONE read of the coverage row, for both the readers below. It used to be
    # fetched twice per answer with identical arguments — the same shape that
    # made `/jobs/matches` read its dismissed set twice (test_read_contract).
    coverage_raw = (
        jobs_repo.get_deepening(user.id, body.job_id, jd_coverage.CACHE_PROMPT_KEY)
        if body.job_id and requirement else None
    )
    # Which story was the user shown as evidence for this requirement? That is
    # the story their answer IMPROVES — resolved from our own cache, never from
    # the client. The ingest folds the new telling into it (see _ingest_entry).
    upgrades = jd_coverage.story_for_requirement(coverage_raw, requirement) if coverage_raw else None
    row = dump_repo.add(
        user.id, framed, source="jd_gap_answer",
        kind="answer", payload={
            "requirement": requirement or None, "job_id": body.job_id, "via": "weave",
            "upgrades_story_id": upgrades,
        },
    )
    entry_id = str(row.get("id") or "")
    if not entry_id:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not save your answer.")
    career_reservoir.enqueue_ingest(user.id, entry_id)
    # The judge rules the answer now: a proving answer flips its row so a later
    # interview never re-asks it; anything else re-judges once it is a story.
    if coverage_raw and body.job_id:
        await jd_coverage.settle_answer(
            jobs_repo, user.id, body.job_id, coverage_raw, requirement, answer,
            get_click_provider(),
        )
    return WeaveAnswerResponse(entry_id=entry_id)


@router.get("/weave/{job_id}", response_model=WeaveGetResponse)
def get_weave(
    job_id: str,
    user: CurrentUser = Depends(get_current_user),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
) -> WeaveGetResponse:
    """Replay a purchased proposal for free. `stale` flags a master that changed
    since the draft — the surface offers a re-run instead of a doomed apply.
    Keep/Take progress rides `accepted_roles` / `decided_roles` so a landed
    line survives abort. `weaving` is one Redis read: the claim a run holds."""
    weaving = paid_run.in_flight(user.id, job_id, cv_weave.CACHE_PROMPT_KEY)
    hit = _load_cache(jobs_repo, user.id, job_id)
    if hit is None:
        return WeaveGetResponse(purchased=False, weaving=weaving)
    proposal, cache = hit
    baseline = cv_repo.latest_baseline(user.id)
    current = cv_weave.source_fingerprint(_paper_structured(cv_repo, user.id, job_id, baseline))
    return WeaveGetResponse(
        purchased=True,
        proposal=proposal,
        stale=_paper_changed(current, proposal.fingerprint, cache),
        applied=cache.applied_version_id is not None or bool(cache.decided_roles),
        accepted_roles=list(cache.accepted_roles),
        decided_roles=list(cache.decided_roles),
        extras_decided=cache.extras_decided,
        extras_accepted=cache.extras_accepted,
        weaving=weaving,
    )


@router.post("/weave", response_model=WeaveRunResponse)
async def run_weave(
    body: WeaveRunRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
    profiles: CareerProfileRepository = Depends(get_career_profile_repository),
) -> WeaveRunResponse:
    """The weave: a press on the job's pass (DECISIONS ENG8), counted only after
    a deliverable proposal exists and only when it reworks a role
    (`cv_weave.reworks_experience`); a cached proposal replays free unless
    `refresh` explicitly re-runs.

    One run per (user, job) at a time (`paid_run`): a second POST while one
    is working gets a 409 and reads the cache through the GET instead of paying
    again."""
    job = _job_or_404(jobs_repo, user.id, body.job_id)
    baseline = _baseline_or_409(cv_repo, user.id)
    # The Job Document is the paper (ADR-0025). The master seeds it only when
    # this job has none yet.
    cv_structured = _paper_structured(cv_repo, user.id, body.job_id, baseline)
    current_fp = cv_weave.source_fingerprint(cv_structured)

    with paid_run.held(
        user.id, body.job_id, cv_weave.CACHE_PROMPT_KEY, "Mentor is still drafting this one.",
    ):
        return await _claimed_run(
            body, background_tasks, user, job, cv_structured, current_fp, jobs_repo,
            profiles.get(user.id)[0].get("claims"),
        )


def _request_scope(body: WeaveRunRequest) -> cv_weave.WeaveScope | None:
    if (
        body.selected_roles is None
        and body.selected_projects is None
        and body.include_summary
        and body.include_skills_line
    ):
        return None
    return cv_weave.WeaveScope(
        selected_roles=tuple(body.selected_roles) if body.selected_roles is not None else None,
        selected_projects=tuple(body.selected_projects) if body.selected_projects is not None else None,
        include_summary=body.include_summary,
        include_skills_line=body.include_skills_line,
    )


async def _claimed_run(
    body: WeaveRunRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser,
    job: dict,
    cv_structured: dict,
    current_fp: str,
    jobs_repo: JobsRepository,
    claims: dict | None = None,
) -> WeaveRunResponse:
    # Read under the claim: a run that finished a moment ago has written its
    # proposal, and a refresh against the paper + scope it was written for is the
    # same run asked twice (unless `force` explicitly asked for a fresh pass).
    scope = _request_scope(body)
    scope_key = cv_weave.scope_fingerprint(scope)
    hit = _load_cache(jobs_repo, user.id, body.job_id)
    if (
        hit is not None
        and not body.force
        and (hit[0].scope_key or "") == scope_key
        and (not body.refresh or hit[0].fingerprint == current_fp)
    ):
        cached, cache = hit
        balance = await xp_service.get_xp_balance(user.id)
        return WeaveRunResponse(
            proposal=cached, cached=True,
            stale=_paper_changed(current_fp, cached.fingerprint, cache),
            new_coin_balance=balance,
        )

    ticket = await press.admit(user.id, "cv_weave", job_id=body.job_id)

    jd_text = (await inferred_description.working_description(jobs_repo, job)).text
    answers = [
        {"requirement": a.requirement.strip(), "text": a.text.strip()}
        for a in body.answers if a.text.strip()
    ]

    async def _draft() -> dict | None:
        rows = await _coverage_rows(user.id, body.job_id, jd_text, jobs_repo, cv_structured)
        brief = await _job_brief(user.id, body.job_id, jd_text, jobs_repo)
        stories = await cv_weave_interview.gather_story_material(
            user.id, [r.requirement for r in rows] or [job.get("job_title") or ""],
        )
        return await cv_weave.weave(
            job_title=job.get("job_title") or "",
            company=job.get("company_name") or "",
            jd_text=jd_text,
            coverage_items=rows,
            cv_structured=cv_structured,
            stories=stories,
            answers=answers,
            brief=brief,
            scope=scope,
            claims=claims,
        )

    proposal = await paid_run.bounded(_draft(), user.id, body.job_id, cv_weave.CACHE_PROMPT_KEY)
    if proposal is None:
        raise ServiceUnavailable(
            "Couldn't draft your tailored CV right now. Try again shortly — you were not charged.",
        )

    cost = 0
    if cv_weave.reworks_experience(proposal):
        settled = await press.settle(ticket)
        cost = settled.coins
        new_balance = settled.balance if settled.balance is not None else await xp_service.get_xp_balance(user.id)
    else:
        logger.info("metric cv_weave.free_no_role_reworked user=%s job=%s", user.id, body.job_id)
        new_balance = await xp_service.get_xp_balance(user.id)

    proposal["computed_at"] = datetime.now(timezone.utc).isoformat()
    jobs_repo.upsert_deepening(
        user.id, body.job_id, cv_weave.CACHE_PROMPT_KEY, cv_weave_cache.dump(proposal),
    )
    background_tasks.add_task(core_loop.record_step, user.id, body.job_id, "weave_ran", "mentor")
    return WeaveRunResponse(proposal=WeaveProposal(**proposal), cost=cost, new_coin_balance=new_balance)


def _review_complete(proposal: WeaveProposal, decided: Collection[int], extras_decided: bool) -> bool:
    """Every card of the proposal has a decision: each changed role, and the
    CV-wide card when there is one (`lib/cv/weave-steps.ts` stepsRemaining)."""
    changed = {role.role_index for role in proposal.roles if role.changed}
    has_extras = bool(proposal.summary or proposal.skills_line)
    return changed <= set(decided) and (extras_decided or not has_extras)


@router.post("/weave/apply", response_model=WeaveApplyResponse)
def apply_weave(
    body: WeaveApplyRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
) -> WeaveApplyResponse:
    """Land Keep/Take on this job's working draft (Google Docs). The living
    master is untouched; free — the weave run already paid.

    This runs on a click the user is watching, so its three independent reads go
    out as ONE wave (read contract: 3 sections). The job row is NOT among them —
    it feeds only the document's title, which the document already carries, so it
    is read on the create path alone.

    The Take lands on this job's ONE document (ADR-0025) — whatever kind last
    wrote to it — never on a sibling minted from the master.
    """
    reads = concurrent_reads.run_concurrently(
        {
            "cache": lambda: _load_cache(jobs_repo, user.id, body.job_id),
            "baseline": lambda: _baseline_or_409(cv_repo, user.id),
            "draft": lambda: cv_repo.job_document(user.id, body.job_id),
            "coverage": lambda: jobs_repo.get_deepening(
                user.id, body.job_id, jd_coverage.CACHE_PROMPT_KEY,
            ),
        },
        label="cv.weave_apply",
    )
    hit = reads["cache"]
    if hit is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No tailored draft for this job yet.")
    proposal, _cache = hit
    baseline = reads["baseline"]
    draft = reads["draft"]
    master = baseline.get("cv_structured") or {}
    source = (draft.get("cv_structured") if draft else None) or master
    if _paper_changed(cv_weave.source_fingerprint(source), proposal.fingerprint, _cache):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Your CV changed since this draft was written — run Tailor with Mentor again.",
        )
    proofs = proof_sets(reads["coverage"])
    accepted = list(dict.fromkeys(body.accepted_roles))
    decided = list(dict.fromkeys(
        body.decided_roles if body.decided_roles is not None else body.accepted_roles
    ))
    extras_decided = _cache.extras_decided
    extras_accepted = _cache.extras_accepted
    if body.action == "extras":
        extras_decided = True
        extras_accepted = body.accept_summary or body.accept_skills_line
        composed = cv_weave.land_extras(
            source, proposal.model_dump(), action="take", master=master,
            accept_summary=body.accept_summary,
            accept_skills_line=body.accept_skills_line,
            edited_summary=body.edited_summary,
            edited_skills_line=body.edited_skills_line,
        )
    elif body.action == "undo" and body.role_index is None:
        # undo with no role is the extras card stepping back: the master's own
        # top-of-CV lines return and the card re-opens undecided.
        extras_decided = False
        extras_accepted = False
        composed = cv_weave.land_extras(
            source, proposal.model_dump(), action="undo", master=master,
        )
    elif body.action and body.role_index is not None:
        composed = cv_weave.land_role(
            source, proposal.model_dump(), body.role_index,
            action=body.action, master=master,
            original_indexes=body.original_pointers,
            edited_bullets=body.edited_bullets,
            kept_dropped=body.kept_dropped,
            proofs=proofs,
        )
    else:
        # Take all: every changed role and the CV-wide lines in one write. A
        # yes to the summary or skills line here is that card's decision too,
        # or the next visit would reopen a review the person already finished.
        if body.accept_summary or body.accept_skills_line:
            extras_decided = True
            extras_accepted = True
        composed = cv_weave.compose_weave(
            source, proposal.model_dump(), set(accepted),
            accept_summary=body.accept_summary,
            accept_skills_line=body.accept_skills_line,
            edited_summary=body.edited_summary,
            edited_skills_line=body.edited_skills_line,
            role_overrides=body.role_overrides,
            proofs=proofs,
        )
    composed = drop_invented(master, composed)
    explicit_hidden = list(dict.fromkeys(body.hidden_items)) if body.hidden_items is not None else None
    effective_hidden = (
        explicit_hidden
        if explicit_hidden is not None
        else ((draft or {}).get("hidden_items") if draft else (baseline.get("hidden_items") or []))
    )
    body_text = cv_compose.render_deterministic(composed, hidden_items=effective_hidden)
    if draft:
        # The draft already carries its title — naming it again would cost a
        # jobs read on every Keep/Take to rewrite the same string.
        draft_kwargs: dict = {"cv_structured": composed, "body_text": body_text}
        if explicit_hidden is not None:
            draft_kwargs["hidden_items"] = explicit_hidden
        version = cv_repo.update_job_draft(
            int(draft["id"]), user.id, **draft_kwargs,
        )
    else:
        job = _job_or_404(jobs_repo, user.id, body.job_id)
        title = f"Tailored with Mentor · {job.get('company_name') or job.get('job_title') or ''}".strip(" ·")
        version = cv_repo.create(user.id, CVVersionWriteSpec(
            kind="deterministic",
            job_id=body.job_id,
            parent_version_id=int(baseline["id"]),
            body_text=body_text,
            cv_structured=composed,
            hidden_items=list(effective_hidden or []),
            title=title,
        ))
    vid = int(version["id"])
    if not _review_complete(proposal, _cache.decided_roles, _cache.extras_decided) and \
            _review_complete(proposal, decided, extras_decided):
        background_tasks.add_task(
            core_loop.record_step, user.id, body.job_id, "review_done",
            "take_all" if body.action is None else "stepper",
        )
    jobs_repo.upsert_deepening(
        user.id, body.job_id, cv_weave.CACHE_PROMPT_KEY,
        cv_weave_cache.dump(
            proposal.model_dump(),
            applied_version_id=vid,
            accepted_roles=accepted,
            decided_roles=decided,
            extras_decided=extras_decided,
            extras_accepted=extras_accepted,
        ),
    )
    return WeaveApplyResponse(version_id=vid)
