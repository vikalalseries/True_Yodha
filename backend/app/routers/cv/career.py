"""Career Story Reservoir endpoints — dump in, profile out, project per job.

  POST  /cv/reservoir/ingest          files (PDF/DOCX/TXT/MD/CSV/ZIP) + pasted
                                      text → inflow entries → durable story_ingest
  GET   /cv/reservoir/profile         roles → stories → pointers (+ inflow status)
  PATCH /cv/reservoir/stories/{id}    curate: archive / edit title/narrative/skills
  POST  /cv/reservoir/project         stories → tailored deterministic CV Version

LinkedIn export zips/CSVs are rendered to career text deterministically and flow
through the same extraction path. Extraction auto-accepts (curate-after policy,
2026-07-11); archive-not-delete.
"""
from __future__ import annotations

import logging
import zipfile
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from supabase import Client
from pydantic import BaseModel, Field

from app.deps import CurrentUser, get_current_user, get_user_db
from app.repositories.career_reservoir import (
    CareerReservoirRepository,
    get_career_reservoir_repository,
)
from app.repositories.connections import ConnectionsRepository, get_token_connections_repository
from app.repositories.cv import CVVersionsRepository, CVVersionWriteSpec, get_token_cv_repository
from app.repositories.cv_dump import CvDumpRepository, get_cv_dump_repository
from app.repositories.jobs import JobsRepository, get_token_jobs_repository
from app.services import (
    career_projection,
    career_reservoir,
    cv_compose,
    forward_pass,
    jd_coverage,
    job_history,
    press,
    role_dedup,
)
from app.services import inferred_description
from app.services.llm_provider import get_click_provider
from app.services.connections_import import looks_like_connections_csv, parse_connections_csv
from app.services.cv_structured_shape import has_content
from app.services.reservoir_intake import (
    MAX_FILE_BYTES,
    extract_file_text,
    is_linkedin_noise,
    is_recommendations_given,
    read_linkedin_zip,
)

router = APIRouter()

logger = logging.getLogger("myro.cv.career")

_MAX_FILES = 15
_MIN_CHARS = 80          # CVUP4-style scanned/empty guard


# ── ingest ───────────────────────────────────────────────────────────────────

class IngestedEntry(BaseModel):
    id: str
    filename: str | None = None
    kind: str
    chars: int


class SkippedFile(BaseModel):
    filename: str
    reason: str


class IngestResponse(BaseModel):
    entries: list[IngestedEntry]
    skipped: list[SkippedFile]
    connections_saved: int = 0


@router.post("/reservoir/ingest", response_model=IngestResponse)
async def ingest_dump(
    files: list[UploadFile] = File(default=[]),
    text: str | None = Form(default=None),
    user: CurrentUser = Depends(get_current_user),
    dump_repo: CvDumpRepository = Depends(get_cv_dump_repository),
    conn_repo: ConnectionsRepository = Depends(get_token_connections_repository),
) -> IngestResponse:
    if len(files) > _MAX_FILES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"Max {_MAX_FILES} files per dump.")

    entries: list[IngestedEntry] = []
    skipped: list[SkippedFile] = []
    connections: dict[tuple, dict] = {}

    def _collect_connections(rows: list[dict]) -> None:
        for r in rows:
            connections[(r.get("full_name"), r.get("company"), r.get("position"))] = r

    for f in files:
        name = f.filename or "file"
        raw = await f.read()
        if len(raw) > MAX_FILE_BYTES:
            skipped.append(SkippedFile(filename=name, reason="Over 8MB"))
            continue
        lower = name.lower()
        if lower.endswith(".csv"):
            if is_linkedin_noise(name):
                skipped.append(SkippedFile(filename=name, reason="LinkedIn telemetry — no career signal"))
                continue
            if is_recommendations_given(name):
                skipped.append(SkippedFile(filename=name, reason="Recommendations you wrote about others"))
                continue
            if looks_like_connections_csv(raw):
                _collect_connections(parse_connections_csv(raw))
                continue
        if lower.endswith(".zip"):
            try:
                zip_text, used, zip_conns = read_linkedin_zip(raw)
            except zipfile.BadZipFile:
                skipped.append(SkippedFile(filename=name, reason="Not a readable zip"))
                continue
            _collect_connections(zip_conns)
            if not used:
                if not zip_conns:
                    skipped.append(SkippedFile(filename=name, reason="No LinkedIn CSVs found in the zip"))
                continue
            file_text, kind = zip_text, "linkedin"
        else:
            try:
                file_text, kind = extract_file_text(name, raw)
            except ValueError as exc:
                skipped.append(SkippedFile(filename=name, reason=str(exc)))
                continue
        if len("".join(file_text.split())) < _MIN_CHARS:
            skipped.append(SkippedFile(filename=name, reason="No readable text"))
            continue
        row = dump_repo.add(
            user.id, file_text, source="reservoir_dump",
            kind=kind, payload={"filename": name},
        )
        entry_id = str(row.get("id") or "")
        if entry_id:
            entries.append(IngestedEntry(id=entry_id, filename=name, kind=kind, chars=len(file_text)))

    pasted = (text or "").strip()
    if pasted:
        if len("".join(pasted.split())) < _MIN_CHARS:
            skipped.append(SkippedFile(filename="pasted text", reason="Too short to extract from"))
        else:
            row = dump_repo.add(
                user.id, pasted, source="reservoir_dump",
                kind="file", payload={"filename": None},
            )
            entry_id = str(row.get("id") or "")
            if entry_id:
                entries.append(IngestedEntry(id=entry_id, filename=None, kind="file", chars=len(pasted)))

    connections_saved = 0
    if connections:
        connections_saved = conn_repo.replace_all(user.id, list(connections.values()))

    if not entries and not skipped and not connections_saved:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nothing to ingest — add files or text.")

    for e in entries:
        career_reservoir.enqueue_ingest(user.id, e.id)

    return IngestResponse(entries=entries, skipped=skipped, connections_saved=connections_saved)


# ── profile ──────────────────────────────────────────────────────────────────

class Phrasing(BaseModel):
    """One way this achievement has been written. The canonical one leads."""
    id: str
    text: str
    is_canonical: bool = False


class ProfileStory(BaseModel):
    id: str
    kind: str
    title: str
    narrative: dict[str, str] = Field(default_factory=dict)
    metrics: list[dict[str, str]] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    status: str = "active"
    pointer: str = ""
    variant_count: int = 0
    phrasings: list[Phrasing] = Field(default_factory=list)


class ProfileRole(BaseModel):
    id: str
    company: str
    title: str
    location: str = ""
    date_label: str = ""
    kind: str = "work"
    stories: list[ProfileStory]


class StoryQuestion(BaseModel):
    """One bullet's open question — the same object the job room asks (#13 L3)."""
    story_id: str
    title: str
    role_label: str = ""
    pointer: str = ""
    kinds: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    prompt: str = ""


class ProfileView(BaseModel):
    roles: list[ProfileRole]
    highlights: list[ProfileStory]
    competencies: list[str]
    story_count: int
    pending_inflows: int
    #: The standing completion queue. Capped for payload weight; the totals
    #: beside it are the honest count, and the list refills as it is worked.
    questions: list[StoryQuestion] = Field(default_factory=list)
    questions_total: int = 0
    questions_set_aside: int = 0
    #: The two asks overlap — a bullet can be missing both — so both are counted
    #: here and neither may be derived from the other.
    missing_number: int = 0
    missing_story: int = 0


@router.get("/reservoir/profile", response_model=ProfileView)
def reservoir_profile(
    user: CurrentUser = Depends(get_current_user),
    repo: CareerReservoirRepository = Depends(get_career_reservoir_repository),
    db: Client = Depends(get_user_db),
) -> ProfileView:
    # Opening Stories brings an unbanked baseline CV into the reservoir lazily
    # (claim-gated, enqueue-only).
    forward_pass.on_cv_read(user.id, db=db)
    forward_pass.on_story_reservoir_needed(user.id, db=db)
    career_reservoir.retry_stale_ingests(repo, user.id)  # heal dead ingest jobs
    roles = repo.list_roles(user.id)
    career_reservoir.maybe_enqueue_role_dedup(user.id, roles)  # lazy #38 sweep
    stories = repo.list_stories(user.id)
    pointers = repo.story_pointers(user.id, [str(s["id"]) for s in stories])
    inflow = repo.ingest_status(user.id)
    view = career_reservoir.build_profile_view(
        roles, stories, pointers,
        pending_inflows=inflow["pending"],
        # A question whose answer is already in the ingest must not be asked
        # again while it lands — "never asked twice" (#13 L3) has to survive a
        # page reload, so it is resolved from the ledger, not from the client.
        awaiting_upgrade=inflow["awaiting_upgrade"],
    )
    # Duplicate questions and receipts live in the review space (ADR-0023),
    # which shows the story and role queues together: GET /cv/reservoir/review.
    return ProfileView(**view)


class MergeVerdictRequest(BaseModel):
    role_a: str
    role_b: str
    verdict: str = Field(pattern="^(merged|keep_separate)$")


class MergeVerdictResponse(BaseModel):
    verdict: str


@router.post("/reservoir/roles/merge-verdict", response_model=MergeVerdictResponse)
def role_merge_verdict(
    body: MergeVerdictRequest,
    user: CurrentUser = Depends(get_current_user),
    repo: CareerReservoirRepository = Depends(get_career_reservoir_repository),
    db: Any = Depends(get_user_db),
) -> MergeVerdictResponse:
    """The user rules on a proposed same-role pair (Stories-tab merge card).
    A human ruling is LAW — the judge never re-litigates a decided pair."""
    roles = {str(r["id"]): r for r in repo.list_roles(user.id)}
    a, b = roles.get(body.role_a), roles.get(body.role_b)
    if not a or not b:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found.")
    if body.verdict == "merged":
        counts: dict[str, int] = {}
        for s in repo.list_stories(user.id):
            rid = str(s.get("role_id") or "")
            if rid:
                counts[rid] = counts.get(rid, 0) + 1
        keep, dup = role_dedup.pick_keep(a, b, counts)
        role_dedup.apply_fold(db, user.id, keep, dup)
    repo.record_merge_verdict(user.id, body.role_a, body.role_b, body.verdict, "user")
    return MergeVerdictResponse(verdict=body.verdict)


# ── curation ─────────────────────────────────────────────────────────────────

class StoryPatch(BaseModel):
    status: str | None = Field(default=None, pattern="^(active|archived)$")
    title: str | None = None
    narrative: dict[str, str] | None = None
    skills: list[str] | None = None


@router.patch("/reservoir/stories/{story_id}", response_model=ProfileStory)
def patch_story(
    story_id: str,
    body: StoryPatch,
    user: CurrentUser = Depends(get_current_user),
    repo: CareerReservoirRepository = Depends(get_career_reservoir_repository),
) -> ProfileStory:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nothing to update.")
    row = repo.update_story(user.id, story_id, updates)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Story not found.")
    pointers = repo.story_pointers(user.id, [story_id])
    canonical = next((p for p in pointers if p.get("is_canonical")), pointers[0] if pointers else None)
    return ProfileStory(
        id=str(row["id"]),
        kind=row.get("kind") or "project",
        title=row.get("title") or "",
        narrative=row.get("narrative") or {},
        metrics=row.get("metrics") or [],
        skills=row.get("skills") or [],
        status=row.get("status") or "active",
        pointer=(canonical or {}).get("text") or "",
        variant_count=len(pointers),
    )


# ── projection ───────────────────────────────────────────────────────────────

class ProjectRequest(BaseModel):
    job_id: str


class ProjectResponse(BaseModel):
    version_id: int
    included: int
    parked: int
    #: Present when this projection moved the balance (it opened the job's pass), else null.
    new_coin_balance: int | None = None


@router.post("/reservoir/project", response_model=ProjectResponse)
async def project_reservoir(
    body: ProjectRequest,
    user: CurrentUser = Depends(get_current_user),
    repo: CareerReservoirRepository = Depends(get_career_reservoir_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
) -> ProjectResponse:
    baseline = cv_repo.latest_baseline(user.id)
    if not baseline or not has_content(baseline.get("cv_structured")):
        raise HTTPException(status.HTTP_409_CONFLICT, "Upload a CV first.")

    job = job_history.listing_document(jobs_repo, user.id, body.job_id)
    if not job:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")

    roles = repo.list_roles(user.id)
    stories = repo.list_stories(user.id)
    if not stories:
        raise HTTPException(status.HTTP_409_CONFLICT, "No stories in your reservoir yet — dump your CVs first.")
    ticket = await press.admit(user.id, "project_rewrite", job_id=body.job_id)
    pointers = repo.story_pointers(user.id, [str(s["id"]) for s in stories])

    # Rank against the JD's REAL requirements (Lane C), not the scraped skill
    # taxonomy. Reuse the "Job fit" panel's cached parse when present (same
    # requirements the user already saw, no duplicate LLM spend); parse fresh on
    # the paid-first blocking lane otherwise. Only reached once the user actually
    # has stories to project — never burn a JD parse on an empty reservoir.
    requirements: list[str] = []
    proven_story_ids: set[str] = set()
    cached = jd_coverage.payload_to_result(
        jobs_repo.get_deepening(user.id, body.job_id, jd_coverage.CACHE_PROMPT_KEY)
    )
    if cached is not None:
        requirements = [i.requirement for i in cached[0].requirements]
        # The panel's verdicts say which stories prove a requirement; the
        # projection does not judge again.
        proven_story_ids = {
            i.story_id for i in cached[0].requirements
            if i.story_id and i.status in ("covered", "weak")
        }
    if not requirements:
        requirements = await jd_coverage.parse_requirements(
            (await inferred_description.working_description(jobs_repo, job)).text,
            get_click_provider(),
        )

    result = await career_projection.project_for_job(
        user_id=user.id, job=job, requirements=requirements, baseline=baseline,
        proven_story_ids=proven_story_ids,
        roles=roles, stories=stories, pointers=pointers,
        story_embeddings=repo.story_embeddings(user.id),
    )
    if not result["included_ids"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "No stories have pointers to project yet.")

    # Settled before the write, so no unpaid paper exists; refunded if the write
    # fails (the restructure keep's order, XP-DB4).
    settled = await press.settle(ticket)
    title = f"Reservoir projection · {job.get('company_name') or job.get('job_title') or ''}".strip(" ·")
    body_text = cv_compose.render_deterministic(result["cv_structured"])
    # One document per job (ADR-0025): a projection REPLACES this job's paper,
    # it does not file a rival copy beside it. Minting a sibling here is what
    # left users with three near-identical CVs for one job and no way to tell
    # which one the next Keep/Take would land on.
    document = cv_repo.job_document(user.id, body.job_id)
    try:
        if document is not None:
            version = cv_repo.update_job_draft(
                int(document["id"]), user.id,
                cv_structured=result["cv_structured"], body_text=body_text, title=title,
            )
        else:
            version = cv_repo.create(user.id, CVVersionWriteSpec(
                kind="deterministic",
                job_id=body.job_id,
                parent_version_id=int(baseline["id"]),
                body_text=body_text,
                cv_structured=result["cv_structured"],
                title=title,
            ))
    except Exception:
        await press.refund(settled, "write_failed")
        raise
    return ProjectResponse(
        version_id=int(version["id"]),
        included=len(result["included_ids"]),
        parked=len(result["parked_ids"]),
        new_coin_balance=settled.balance,
    )


# ── JD coverage (Lane C — the JD-interview loop) ───────────────────────────────

class JDCoverageRequest(BaseModel):
    job_id: str
    # Recompute even when a cached panel exists — used after a banked gap answer's
    # story lands. Default reads the cache so requirements stay stable per job.
    refresh: bool = False


class CoverageRow(BaseModel):
    requirement: str
    status: str  # covered | weak | gap
    story_id: str | None = None
    story_title: str = ""
    story_pointer: str = ""
    source: str = "story"  # story | cv


class JDCoverageResponse(BaseModel):
    requirements: list[CoverageRow]
    covered: int
    weak: int
    gap: int
    cached: bool = False
    computed_at: str = ""
    #: The company posted only a title: what it most likely asks, written by
    #: Myro from the role's described postings (`inferred_description`). None
    #: when the company posted a description.
    inferred_description: str | None = None
    #: Postings it was read from (0 = the title alone), and how many of them
    #: are the company's own.
    inferred_from: int = 0
    inferred_same_company: int = 0


@router.post("/jd-coverage", response_model=JDCoverageResponse)
async def jd_coverage_for_job(
    body: JDCoverageRequest,
    user: CurrentUser = Depends(get_current_user),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
) -> JDCoverageResponse:
    """"What this job wants" — LLM-parse the JD's real requirements, classify each
    against the user's career stories AND the CV's own lines (a line already on
    the CV must never read "Missing"). The panel that drives the tailoring
    interview AND the Preparations room. Cached per (user, job) in
    job_deepenings — stable requirements between visits; `refresh` recomputes."""
    job = job_history.listing_document(jobs_repo, user.id, body.job_id)
    # A job posted with only a title is tailored against what the company most
    # likely asks, read from the role's described postings (#74).
    words = (
        await inferred_description.working_description(jobs_repo, job)
        if job else inferred_description.WorkingDescription(text="")
    )
    jd_text = words.text

    def _respond(res: jd_coverage.CoverageResult, cached: bool, computed_at: str) -> JDCoverageResponse:
        return JDCoverageResponse(
            requirements=[
                CoverageRow(
                    requirement=i.requirement, status=i.status, story_id=i.story_id,
                    story_title=i.story_title, story_pointer=i.story_pointer,
                    source=i.source,
                )
                for i in res.requirements
            ],
            covered=res.covered, weak=res.weak, gap=res.gap,
            cached=cached, computed_at=computed_at,
            inferred_description=words.text if words.inferred else None,
            inferred_from=words.sources,
            inferred_same_company=words.same_company,
        )

    result, cached, computed_at = await jd_coverage.assess_for_job(
        user.id, body.job_id, jd_text,
        jobs_repo, (cv_repo.latest_baseline(user.id) or {}).get("cv_structured") or {},
        get_click_provider(),
        refresh=body.refresh,
    )
    if not result.requirements and job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return _respond(result, cached=cached, computed_at=computed_at)


class GapAnswerRequest(BaseModel):
    requirement: str = Field(max_length=400)
    answer: str = Field(min_length=1, max_length=4000)
    job_id: str | None = None


class GapAnswerResponse(BaseModel):
    entry_id: str


@router.post("/jd-coverage/answer", response_model=GapAnswerResponse)
async def jd_coverage_answer(
    body: GapAnswerRequest,
    user: CurrentUser = Depends(get_current_user),
    dump_repo: CvDumpRepository = Depends(get_cv_dump_repository),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
) -> GapAnswerResponse:
    """The mentor asked ONE question about a gap; the user's answer flows through
    the dump pipeline into a NEW career story — immediately reusable for this CV
    and banked for interview prep. Every tailoring session grows the reservoir."""
    answer = body.answer.strip()
    if len("".join(answer.split())) < 12:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Tell me a bit more so I can capture it.")
    requirement = " ".join(body.requirement.split()).strip()
    framed = f"Career experience — {requirement}:\n{answer}" if requirement else f"Career experience:\n{answer}"
    # The story shown as evidence for this requirement is the one this answer
    # improves — resolved from our own cache, never from the client.
    upgrades = jd_coverage.story_for_requirement(
        jobs_repo.get_deepening(user.id, body.job_id, jd_coverage.CACHE_PROMPT_KEY), requirement,
    ) if body.job_id and requirement else None
    row = dump_repo.add(
        user.id, framed, source="jd_gap_answer",
        kind="answer", payload={
            "requirement": requirement or None, "job_id": body.job_id,
            "upgrades_story_id": upgrades,
        },
    )
    entry_id = str(row.get("id") or "")
    if not entry_id:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not save your answer.")
    career_reservoir.enqueue_ingest(user.id, entry_id)
    # The judge rules the answer now: a proving answer flips its row so the
    # panel and any later interview never re-ask it; anything else re-judges
    # once it is a story.
    if body.job_id and requirement:
        await jd_coverage.settle_answer(
            jobs_repo, user.id, body.job_id,
            jobs_repo.get_deepening(user.id, body.job_id, jd_coverage.CACHE_PROMPT_KEY),
            requirement, answer, get_click_provider(),
        )
    _stale_other_rooms(jobs_repo, user.id, body.job_id)
    return GapAnswerResponse(entry_id=entry_id)


def _stale_other_rooms(jobs_repo: JobsRepository, user_id: str, job_id: str | None) -> None:
    """A story banked in ONE room changes what EVERY room can claim.

    Myro is one platform: the bank is the user's, and each room's coverage is a
    projection of it. Without this, answering a gap at Sanofi left 3M, Google
    and KPMG all still saying "gap" about the same requirement — forever,
    because nothing ever refreshed them. The module's own header has said
    "consumers refresh explicitly" since July; no consumer ever did.

    Flagged, not recomputed: re-matching every room here would spend the
    embedding lane on rooms the user may never open again, and the new story is
    not even embedded yet (ingest is enqueued). The flag is cheap, and the room
    re-matches itself the next time it is opened.

    Paid on the rare action (banking a story) so the frequent one (opening a
    room) stays free. Fail-soft: a stale flag that does not get written is a
    room that shows what it showed yesterday, never an error in the user's face
    at the moment they answered a question.
    """
    try:
        for row in jobs_repo.list_coverage_rows(user_id, jd_coverage.CACHE_PROMPT_KEY):
            other = str(row.get("job_id") or "")
            if not other or other == (job_id or ""):
                continue
            flagged = jd_coverage.mark_stale(row.get("answer"))
            if flagged:
                jobs_repo.upsert_deepening(
                    user_id, other, jd_coverage.CACHE_PROMPT_KEY, flagged
                )
    except Exception:  # noqa: BLE001 — never fail the answer the user just gave
        logger.warning("could not stale sibling coverage rows", exc_info=True)
