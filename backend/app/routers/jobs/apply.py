import logging
from typing import Any
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, status
from supabase import Client

from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.repositories.cv import CVVersionsRepository, get_token_cv_repository
from app.repositories.jobs import JobsRepository, get_token_jobs_repository
from app.security import redact_sensitive_text
from app.schemas import (
    APPLICATION_STATUSES,
    ApplyIntentRequest,
    ApplicationInterviewUpdateRequest,
    ApplicationResponse,
    ApplicationStatusUpdate,
    JobFileExtractResponse,
    JobImportPreviewRequest,
    JobImportPreviewResponse,
    JobImportRequest,
    JobImportedDetailsResponse,
    JobImportedDetailsUpdate,
    JobLivenessResponse,
    MatchEval,
    JobTextExtractRequest,
    JobUrlExtractRequest,
)
from app.services import application_yes, job_link_reader, job_liveness, jobs_workflow, xp_service
from app.services.collections import PENDING_INTENT_AFTER, PENDING_INTENT_FOR
from app.services.job_extract_backstop import backfill_fields, is_valid_company, is_valid_role
from app.services.cv_parser import extract_raw_text
from app.services.job_file_parser import (
    MAX_FILE_BYTES,
    MIN_TEXT_CHARS,
    JobFileParseError,
    detect_file_kind,
    extract_job_from_image,
    extract_job_from_text,
)
from app.services.llm_provider import get_click_provider, get_vision_provider
from app.services.matching import on_demand
from app.services.xp_policy import ADD_JOB_REWARD_XP

from app.services.job_projection import cv_badge_from_row, to_application

_log = logging.getLogger(__name__)

router = APIRouter()


@router.post("/{job_id}/apply-intents", status_code=status.HTTP_204_NO_CONTENT)
def record_apply_intent(
    job_id: str,
    body: ApplyIntentRequest,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> None:
    repo.record_apply_intent(
        principal.id,
        job_id,
        {
            "client_event_id": str(body.client_event_id),
            "surface": body.surface,
            "destination_type": body.destination_type,
        },
    )
    # A click is at least a save. Without a row the "did you submit?" question
    # had nowhere to live: a job opened from Search and never saved was asked
    # about on no surface at all. Saved claims nothing about submitting.
    if not repo.get_application_with_job(principal.id, job_id):
        repo.upsert_application(
            principal.id, job_id, {"status": "saved", "source": "user_discovery"}
        )
    # An apply is the strongest liveness signal we get for free: someone is
    # about to spend real effort on this listing. Re-verify it out of band so the
    # corpus learns from intent, without adding latency to the click.
    background_tasks.add_task(_verify_after_intent, job_id)


async def _verify_after_intent(job_id: str) -> None:
    try:
        await job_liveness.check_liveness(get_supabase_admin(), job_id)
    except Exception:  # noqa: BLE001 — best-effort; the apply already happened
        _log.warning("metric job_liveness.intent_check_failed job_id=%s", job_id, exc_info=True)


@router.get("/{job_id}/liveness", response_model=JobLivenessResponse)
async def get_job_liveness(
    job_id: str,
    force: bool = False,
    principal: Principal = Depends(get_principal),
) -> JobLivenessResponse:
    """Is this listing still live? Checked now if the last verdict is stale.

    The intent gate: called when a user opens or is about to act on a job, so a
    ghost listing is caught at the one moment it would cost them effort. Cached
    ~6h, so repeated opens in a session cost one fetch.
    """
    verdict = await job_liveness.check_liveness(
        get_supabase_admin(), job_id, force=force
    )
    if verdict is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return JobLivenessResponse(
        job_id=verdict.job_id,
        state=verdict.state,
        checked_at=verdict.checked_at,
        verified_live_at=verdict.verified_live_at,
        from_cache=verdict.from_cache,
    )


@router.get("/{job_id}/similar-open")
def get_similar_open(
    job_id: str,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> dict[str, Any]:
    """Up to three open roles like this one, for when it is gone: shown by every
    Apply surface once the listing closed or the person reported the link gone.
    No roles and no cluster means Myro could not say what the role was."""
    from app.services import similar_open

    return similar_open.for_job(get_supabase_admin(), principal.id, job_id, own=db) or {
        "roles": [], "cluster": None,
    }


@router.get("/applications", response_model=list[ApplicationResponse])
def get_applications(
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
) -> list[ApplicationResponse]:
    """Tracker list. Each row carries `cv_badge` for its Company CV Thread head.

    Threads are derived (CONTEXT.md → Company CV Thread). One batched read across
    all distinct companies on this page avoids the N+1 per-card fetch.
    """
    from app.services.concurrent_reads import run_concurrently

    rows = repo.get_user_applications(principal.id)
    if not rows:
        return []
    companies = [(row.get("jobs") or {}).get("company_name") for row in rows]
    job_ids = [str(row.get("job_id") or "") for row in rows]
    now = datetime.now(timezone.utc)
    # Five independent enrichment reads fan out in one wave instead of five
    # serial round trips (also speeds up GET /home/bootstrap, R1).
    enriched = run_concurrently(
        {
            "latest_by_company": lambda: cv_repo.latest_for_thread_batch(
                principal.id,
                [c for c in companies if c],
            ),
            "tailored": lambda: cv_repo.latest_for_jobs(principal.id, job_ids=job_ids),
            "match_evals": lambda: repo.get_cached_match_evals(principal.id, job_ids),
            "skill_keys": lambda: repo.user_skill_keys(principal.id),
            "pending": lambda: repo.get_pending_apply_intent_job_ids(
                principal.id,
                older_than=now - PENDING_INTENT_AFTER,
                newer_than=now - PENDING_INTENT_FOR,
            ),
        },
        label="jobs.applications.enrich",
    )
    latest_by_company = enriched["latest_by_company"]
    tailored = enriched["tailored"]
    match_evals = enriched["match_evals"]
    skill_keys = enriched["skill_keys"]
    pending = enriched["pending"]
    out: list[ApplicationResponse] = []
    for row in rows:
        company = (row.get("jobs") or {}).get("company_name")
        match_row = match_evals.get(str(row.get("job_id") or ""))
        own_cv = tailored.get(str(row.get("job_id") or ""))
        out.append(
            to_application(
                row,
                cv_badge_from_row(latest_by_company.get(company)),
                skill_keys,
                MatchEval.model_validate(match_row).match_score if match_row else None,
                pending_apply=(
                    str(row.get("job_id") or "") in pending
                    and str(row.get("status") or "saved") == "saved"
                ),
                tailored_version=int(own_cv.get("user_version_number") or 0) if own_cv else None,
            )
        )
    return out


@router.post("/{job_id}/apply-intents/answer", status_code=status.HTTP_204_NO_CONTENT)
def answer_apply_intent(
    job_id: str,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> None:
    """"Not yet" or "Couldn't apply": the question is answered and stops.
    "Yes" goes through `PUT /applications/{job_id}`, which answers it too."""
    repo.answer_apply_intents(principal.id, job_id)


@router.post("/import/preview", response_model=JobImportPreviewResponse)
async def preview_job_import(
    body: JobImportPreviewRequest,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> JobImportPreviewResponse:
    if not body.job_description.strip():
        raise HTTPException(status_code=422, detail="Job description is required.")
    # Hybrid extraction: fill/validate role/company/location server-side when the
    # client flagged a weak field, so the preview the user confirms is clean.
    filled = await backfill_fields(
        role_name=body.role_name,
        company_name=body.company_name,
        location=body.location,
        job_description=body.job_description,
        json_ld=body.json_ld,
        needs_backstop=body.needs_backstop,
    )
    preview = jobs_workflow.preview_imported_job(repo, body)
    preview.update({k: v for k, v in filled.items() if v})
    preview.update(jobs_workflow.preview_fit(repo, principal.id, preview))
    return JobImportPreviewResponse(**preview)


@router.post("/import/extract-file", response_model=JobFileExtractResponse)
async def extract_job_file(
    file: UploadFile = File(...),
    principal: Principal = Depends(get_principal),
) -> JobFileExtractResponse:
    """Parse an uploaded job posting (PDF / DOCX / screenshot) into tracker fields.

    Free — no XP charge. PDF/DOCX reuse the CV text extractor; images go through
    a vision LLM. The reward is granted later, on POST /import (the save).
    """
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="File too large — keep it under 8 MB.")

    kind = detect_file_kind(file.content_type, file.filename, data)
    try:
        if kind in ("pdf", "docx"):
            raw_text = extract_raw_text(data, kind)
            if len(raw_text.strip()) < MIN_TEXT_CHARS:
                raise HTTPException(
                    status_code=422,
                    detail="No readable text in that file. If it's a scan, upload it as an image instead.",
                )
            parsed = await extract_job_from_text(raw_text, get_click_provider())
        elif kind == "image":
            parsed = await extract_job_from_image(data, file.content_type or "image/png", get_vision_provider())
        else:
            raise HTTPException(status_code=422, detail="Unsupported file — upload a PDF, Word doc, or an image.")
    except JobFileParseError as exc:
        raise HTTPException(status_code=422, detail=redact_sensitive_text(exc)) from exc

    return JobFileExtractResponse(**parsed)


@router.post("/import/extract-url", response_model=JobFileExtractResponse)
async def extract_job_url(
    body: JobUrlExtractRequest,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> JobFileExtractResponse:
    """Read a public job-posting link into tracker fields — Myro's corpus first,
    then the page's JobPosting, then a model (`job_link_reader`).

    Free — no XP charge, same as extract-file. SSRF-guarded: only public http(s)
    hosts are fetched, re-validated on every redirect hop. The reward is granted
    later, on POST /import (the save). `listing_job_id` names the live listing
    when the link is one Myro holds, so the save keeps that listing.
    """
    if not body.url.strip():
        raise HTTPException(status_code=422, detail="Paste a job posting link first.")
    try:
        parsed, _source = await job_link_reader.read_link(body.url, repo, get_click_provider())
    except JobFileParseError as exc:
        raise HTTPException(status_code=422, detail=redact_sensitive_text(exc)) from exc
    return JobFileExtractResponse(**parsed)


@router.post("/import/extract-text", response_model=JobFileExtractResponse)
async def extract_job_text(
    body: JobTextExtractRequest,
    principal: Principal = Depends(get_principal),
) -> JobFileExtractResponse:
    """Read a pasted job description into tracker fields: the way past a link a
    job board will not let us read. Free, same as extract-file. The reward is
    granted later, on POST /import (the save).
    """
    text = body.text.strip()
    if len(text) < MIN_TEXT_CHARS:
        raise HTTPException(status_code=422, detail="Paste the whole job description.")
    try:
        parsed = await extract_job_from_text(text, get_click_provider())
    except JobFileParseError as exc:
        raise HTTPException(status_code=422, detail=redact_sensitive_text(exc)) from exc
    return JobFileExtractResponse(**parsed)


@router.post("/import", response_model=ApplicationResponse)
async def import_job(
    body: JobImportRequest,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> ApplicationResponse:
    if not body.role_name.strip() or not body.job_description.strip():
        raise HTTPException(status_code=422, detail="Role name and job description are required.")
    # A link that was a live listing saves that listing; one that has since
    # closed imports its text like any other paste.
    saved = (
        jobs_workflow.save_linked_listing(
            repo, principal.id, body.listing_job_id, body.status,
            door=body.source_platform == "onboarding",
        )
        if body.listing_job_id else None
    ) or jobs_workflow.save_imported_job(repo, principal.id, body)
    job_id = str(saved["job_id"])
    if saved.get("status") in application_yes.SENT_STAGES:
        # Applied elsewhere and logged here is still their Yes (CONTEXT →
        # Application Yes). Its first Yes opens the judge with everything else.
        yes = application_yes.say_yes(
            repo, background_tasks,
            user_id=principal.id, job_id=job_id, door=application_yes.DOOR_LOGGED,
        )
        saved["applied_at"] = yes.applied_at
    else:
        # A job saved anywhere gets the Matching Brain's verdict (CONTEXT →
        # rank_one: "opened/saved anywhere"). Only the /market drawer used to
        # ask, so a job saved with the extension or pasted was never judged —
        # and an application to an unjudged job can never count as qualified.
        # Claim + enqueue only, after the response: the save never waits on a model.
        background_tasks.add_task(on_demand.open_job_eval, repo, principal.id, job_id)

    # +XP for tracking a job. Idempotent per application id (reward_xp scans the
    # ledger), so a retried save never double-credits. A reward failure must not
    # fail the save — the job is already persisted.
    try:
        new_balance = await xp_service.reward(
            principal.id,
            ADD_JOB_REWARD_XP,
            "add_job",
            "Added a job to the tracker",
            ref_table="job_applications",
            ref_id=str(saved.get("id")),
        )
        saved["coins_earned"] = ADD_JOB_REWARD_XP
        saved["coin_balance"] = new_balance
    except Exception as exc:  # noqa: BLE001 — reward is best-effort, save already committed
        _log.warning("add_job reward failed for user=%s id=%s: %s", principal.id, saved.get("id"), exc)

    return ApplicationResponse(**saved)


@router.patch("/applications/{job_id}/imported-details", response_model=JobImportedDetailsResponse)
def update_imported_job_details(
    job_id: str,
    body: JobImportedDetailsUpdate,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> JobImportedDetailsResponse:
    """Fix a mis-parsed role/company on an imported job (the extractor sometimes
    reads a page tagline as the role). Only extension imports are editable —
    scraped ``jobs`` rows are scraper-owned and shared."""
    if not job_id.startswith("ext_"):
        raise HTTPException(status_code=422, detail="Only imported jobs can be edited here.")
    title = body.title.strip() if body.title is not None else None
    company = body.company.strip() if body.company is not None else None
    if title is None and company is None:
        raise HTTPException(status_code=422, detail="Nothing to update.")
    if title is not None and not is_valid_role(title):
        raise HTTPException(status_code=422, detail="That role title looks invalid.")
    if company is not None and not is_valid_company(company):
        raise HTTPException(status_code=422, detail="That company name looks invalid.")

    updated = repo.update_imported_job_details(principal.id, job_id, title=title, company=company)
    if updated is None:
        raise HTTPException(status_code=404, detail="Imported job not found.")
    return JobImportedDetailsResponse(
        job_id=job_id, job_title=updated["job_title"], company=updated.get("company_name")
    )


@router.put("/applications/{job_id}", response_model=ApplicationResponse)
def update_application(
    job_id: str,
    body: ApplicationStatusUpdate,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> ApplicationResponse:
    if body.status not in APPLICATION_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid status: {body.status}")

    now = datetime.now(timezone.utc).isoformat()
    user_id = principal.id

    fields: dict = {}
    if body.notes is not None:
        fields["notes"] = body.notes
    if body.company_response is not None:
        fields["company_response"] = body.company_response
    if body.status in {"interviewing", "rejected", "offer"}:
        fields["response_at"] = now
    if body.status == "offer":
        fields["offer_received_at"] = now
    if body.status in {"ghosted", "rejected"}:
        fields["closed_at"] = now
    if body.followed_up:
        fields["followed_up_at"] = now

    # The stage, the Yes it implies, and everything a first Yes entails —
    # CONTEXT → Application Yes. The surface is the door the answer came through.
    moved = application_yes.move(
        repo, background_tasks,
        user_id=user_id, job_id=job_id, stage=body.status, door=body.surface, fields=fields,
    )

    # Q6: first-ever offer per user — set first_offer_at once on the user profile.
    is_first_offer = False
    if body.status == "offer" and moved.prior_status != "offer":
        is_first_offer = repo.mark_first_offer_if_unset(user_id, now)

    data = repo.get_application_with_job(user_id, job_id)
    if not data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    response = to_application(data)
    response.is_first_offer = is_first_offer
    return response


@router.put("/applications/{job_id}/interview", response_model=ApplicationResponse)
def update_application_interview(
    job_id: str,
    body: ApplicationInterviewUpdateRequest | None = None,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> ApplicationResponse:
    """W1 · Interview date on application.

    404 if the user has no such application; 422 if the interview date is in the past.
    Pass {"interview_on": "YYYY-MM-DD"} or {"interview_on": null} to set or clear.
    """
    user_id = principal.id
    interview_on = body.interview_on if body else None
    if interview_on is not None:
        today = datetime.now(timezone.utc).date()
        if interview_on < today:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Interview date cannot be in the past.",
            )

    data = repo.get_application_with_job(user_id, job_id)
    if not data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")

    repo.update_application_interview_date(user_id, job_id, interview_on)
    updated = repo.get_application_with_job(user_id, job_id)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found.")
    return to_application(updated)


@router.post("/save/{job_id}", response_model=ApplicationResponse, status_code=status.HTTP_201_CREATED)
def save_discovered_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> ApplicationResponse:
    user_id = principal.id
    repo.upsert_application(user_id, job_id, {"status": "saved", "source": "user_discovery"})
    data = repo.get_application_with_job(user_id, job_id)
    if not data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return to_application(data)


@router.delete("/tracker/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_tracker_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> None:
    if not repo.dismiss_saved_job(principal.id, job_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only saved jobs can be removed from Collections.",
        )


@router.post("/tracker/{job_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
def restore_tracker_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> None:
    if not repo.restore_saved_job(principal.id, job_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This saved-job dismissal can no longer be undone.",
        )
