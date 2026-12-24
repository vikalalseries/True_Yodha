"""The Collection Record's one read.

CONTEXT.md → Collection Record. This replaces three client round trips
(`/jobs/applications`, `/jobs/matches`, `/jobs/pulses`) plus the partition each
of two skins derived from them.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from app.deps import Principal, get_principal
from app.repositories.cv import CVVersionsRepository, get_token_cv_repository
from app.repositories.jobs import JobsRepository, get_token_jobs_repository
from app.schemas import CollectionResponse, PageEntryResponse, PageLookupRequest
from app.services.collections import (
    PENDING_INTENT_AFTER,
    PENDING_INTENT_FOR,
    applications_on_page,
    entry_for_page,
    resolve_collection,
)
from app.services import jobs_workflow
from app.services.matching import admission, match_freshness, verdict_currency
from app.services.matching.role_card import RoleSet, job_of
from app.services.concurrent_reads import run_concurrently

from app.services.job_projection import last_monday

router = APIRouter()


@router.get("/collections", response_model=CollectionResponse)
def get_collection(
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
) -> CollectionResponse:
    """One entry per job, one stage each, plus the counts and the landing stage.

    All six independent reads run in ONE concurrent wave — `get_user_match_stack`
    filters dismissed rows in Python rather than SQL, so passing an empty `passed`
    lets the heaviest query and `verdict_currency.list_profile` start at t=0ms
    instead of waiting behind a separate first wave (R1).
    """
    uid = principal.id
    now = datetime.now(timezone.utc)
    reads = run_concurrently(
        {
            "applications": lambda: repo.get_user_applications(uid),
            "passed": lambda: repo.get_passed(uid),
            "tailored": lambda: cv_repo.latest_for_jobs(uid),
            "pending": lambda: (
                repo.get_pending_apply_intent_job_ids(
                    uid,
                    older_than=now - PENDING_INTENT_AFTER,
                    newer_than=now - PENDING_INTENT_FOR,
                ),
                match_freshness.state(repo.match_freshness_inputs(uid)),
            ),
            "match_rows": lambda: repo.get_user_match_stack(uid, passed=RoleSet()),
            "profile": lambda: verdict_currency.list_profile(repo, uid),
        },
        label="jobs.collections",
    )
    passed: RoleSet = reads["passed"] or RoleSet()
    applications = reads["applications"] or []
    saved = {str(row.get("job_id")) for row in applications}
    # A pass covers the role in every city, except an opening they saved.
    match_rows = [
        row for row in (reads["match_rows"] or [])
        if str(row.get("job_id") or "") not in passed.job_ids
        and (str(row.get("job_id")) in saved or not passed.covers(job_of(row)))
    ]
    profile = reads["profile"]
    currency = verdict_currency.for_profile(profile)
    pending, freshness = reads["pending"] or (set(), "not_asked")
    return resolve_collection(
        applications=applications,
        # An untouched match is on their worklist only when the /market list would
        # show it: judged for this CV and direction, and admitted where and at
        # what level they look now. A saved job stays theirs, whatever it was
        # judged for.
        match_rows=[
            row for row in match_rows
            if str(row.get("job_id")) in saved
            or (currency.of(row) != "foreign" and admission.admit(profile, row.get("jobs") or {}, row).admitted)
        ],
        dismissed_job_ids=set(passed.job_ids),
        tailored_by_job=reads["tailored"] or {},
        pending_intent_job_ids=pending or set(),
        batch_week=last_monday(),
        match_health=jobs_workflow.compute_match_health(
            repo, uid, match_rows, freshness=freshness
        ),
    )


@router.post("/collections/page", response_model=PageEntryResponse)
def get_page_entry(
    body: PageLookupRequest,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
    cv_repo: CVVersionsRepository = Depends(get_token_cv_repository),
) -> PageEntryResponse:
    """The Collection entry for the page the user is on, or none.

    The extension's first read on open. Searches only this user's own
    applications (an Apply click is at least a save, so every job they went to
    apply to from Myro is there) and stages the match with the same resolver as
    `GET /jobs/collections`. A POST because the page URL is the input.
    """
    uid = principal.id
    on_page = applications_on_page(body.url, repo.get_user_application_pages(uid))
    if not on_page:
        return PageEntryResponse(entry=None)
    now = datetime.now(timezone.utc)
    job_ids = [str(row["job_id"]) for row in on_page]
    return PageEntryResponse(
        entry=entry_for_page(
            applications=on_page,
            tailored_by_job=cv_repo.latest_for_jobs(uid, job_ids=job_ids),
            pending_intent_job_ids=repo.get_pending_apply_intent_job_ids(
                uid,
                older_than=now - PENDING_INTENT_AFTER,
                newer_than=now - PENDING_INTENT_FOR,
            ),
            batch_week=last_monday(),
        )
    )

