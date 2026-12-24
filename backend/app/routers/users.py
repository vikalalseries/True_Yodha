import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from supabase import Client

from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.services.concurrent_reads import run_concurrently
from app.repositories.users import (
    UserSkillRecord,
    UsersRepository,
    get_token_users_repository,
)
from app.schemas import (
    AccountDeletionResponse,
    FollowCompanyRequest,
    FollowedCompaniesResponse,
    SkillCorrectionRequest,
    SkillCorrectionResponse,
    TitleFilterRedraftResponse,
    TitleFilterResponse,
    UpdateProfileRequest,
    UpdateProfileResponse,
    UpdateTitleFilterRequest,
    UserProfileResponse,
    UserSkillItem,
    UserSkillsByDomainResponse,
    WeeklyGoalResponse,
    WeeklyGoalUpdate,
)
from app.services import followed_companies, followed_company_alerts
from app.services import forward_pass, presence
from app.services.matching import match_freshness
from app.services import direction, skill_correction, targeting_write
from app.services.job_eligibility import (
    career_band_for_profile,
    reported_target_seniority,
)
from app.services.xp_service import grant_linkedin_profile_xp
from app.services.account_deletion import delete_account
from app.services.taxonomy_loader import lookup_by_name

router = APIRouter(prefix="/users", tags=["users"])
logger = logging.getLogger(__name__)


@router.get("/me", response_model=UserProfileResponse)
def get_me(
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> UserProfileResponse:
    # `/users/me` is fetched by the shell on EVERY authed page, and it was five
    # sequential reads: two cold provisioning checks, the profile, the baseline
    # state, and an upload-job lookup. Measured on prod 2026-09-06 at 2,853ms.
    #
    # The profile and the baseline are independent, so they run as one wave
    # rather than one after the other.
    reads = run_concurrently(
        {
            "profile": lambda: users_repo.get_profile(principal.id),
            # One read, two facts — see `baseline_state`.
            "baseline": (
                (lambda: users_repo.baseline_state(principal.id))
                if hasattr(users_repo, "baseline_state")
                else (lambda: (users_repo.has_baseline_cv(principal.id), False))
            ),
        },
        label="users.me",
    )
    profile = reads["profile"]
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found.")
    profile["target_career_band"] = profile.get("target_career_band") or career_band_for_profile(profile) or None
    profile["target_seniority"] = reported_target_seniority(profile)
    # Door the 23 people with a catch-all sitting first actually walk. String
    # check only for everyone else — this endpoint is on every authed page.
    # The shell reads this on every authed page: the person is here. Background
    # judging spends only while they are (services/presence.py).
    presence.mark(principal.id)
    forward_pass.on_profile_read(principal.id, profile)
    # Read AFTER the pass: it may have just enqueued the run, and the honest
    # answer is still "outstanding" until that run lands and stamps.
    profile["match_run_outstanding"] = match_freshness.is_outstanding(profile)
    # Computed AFTER the pass, for the same reason `match_run_outstanding` is:
    # a pass may have just restored a scope, and the honest answer is the one
    # that includes it. Pure and free — the profile is already in hand.
    profile["direction"] = direction.of(profile).to_dict()
    has_cv, skills_confirmed = reads["baseline"]
    profile["has_cv"] = has_cv
    profile["skills_confirmed"] = skills_confirmed
    profile["cv_readiness"] = "ready" if has_cv else "missing"
    profile["cv_upload_job_id"] = None
    profile["cv_upload_error_code"] = None

    # Only asked for when it can change the answer. Its result is read solely in
    # the `not has_cv` branch below, yet it was fetched on every call — a whole
    # round trip spent, on every authed page, for every user who HAS a CV.
    latest_job = (
        users_repo.latest_cv_upload_job(principal.id)
        if not has_cv and hasattr(users_repo, "latest_cv_upload_job")
        else None
    )
    if not has_cv and latest_job:
        status_value = str(latest_job.get("status") or "").strip().lower()
        profile["cv_upload_job_id"] = str(latest_job.get("id") or "") or None
        if status_value == "processing":
            profile["cv_readiness"] = "processing"
        elif status_value == "failed":
            profile["cv_readiness"] = "failed"
            profile["cv_upload_error_code"] = latest_job.get("error_code")

    return UserProfileResponse(**profile)


class ActiveWorkItemResponse(BaseModel):
    kind: str
    job_type: str
    title: str
    detail: str
    href: str
    done: int | None = None
    total: int | None = None
    latest: str | None = None
    ticket_id: str | None = None


class ActiveWorkResponse(BaseModel):
    items: list[ActiveWorkItemResponse]


@router.get("/me/active-work", response_model=ActiveWorkResponse)
def get_active_work(
    principal: Principal = Depends(get_principal),
) -> ActiveWorkResponse:
    """Active background work running for the signed-in user (0 Postgres queries)."""
    from app.services.background import active_work

    raw_items = active_work.list_for_user(principal.id)
    return ActiveWorkResponse(items=[ActiveWorkItemResponse(**item) for item in raw_items])


@router.delete("/me", response_model=AccountDeletionResponse)
async def delete_me(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> AccountDeletionResponse:
    try:
        await run_in_threadpool(delete_account, principal.id, db)
    except Exception as exc:
        logger.error("Account deletion failed stage=server reason=%s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Account deletion could not be completed. Please retry.",
        ) from exc
    return AccountDeletionResponse(deleted=True)


@router.get("/me/skills", response_model=UserSkillsByDomainResponse)
def get_my_skills(
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> UserSkillsByDomainResponse:
    """Returns the authenticated user's skills grouped by Lightcast taxonomy domain."""
    by_domain: dict[str, list[dict]] = {}   # L1 — for radar drill-down
    by_cluster: dict[str, list[dict]] = {}  # L2 — for CV page
    for record in users_repo.list_user_skill_records(principal.id):
        lc = lookup_by_name(record.key)
        item = {
            "key": record.key,
            "display_name": record.display_name,
            "level": record.level,
            "proficiency_title": record.proficiency_title,
            "description": record.description,
            "evidence_text": record.evidence_text,
        }
        l1 = (lc.l1_domain if lc else "") or "General"
        l2 = (lc.l2_cluster if lc else "") or "General"
        by_domain.setdefault(l1, []).append(item)
        by_cluster.setdefault(l2, []).append(item)

    for group in (by_domain, by_cluster):
        for key in group:
            group[key].sort(key=lambda x: x["level"], reverse=True)

    return UserSkillsByDomainResponse(by_domain=by_domain, by_cluster=by_cluster)


@router.get("/me/skills/removed", response_model=list[UserSkillItem])
def get_my_removed_skills(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> list[UserSkillRecord]:
    """The skills this user took off, each with what Restore would bring back."""
    return skill_correction.removed_skills(db, principal.id)


@router.post("/me/skills/correction", response_model=SkillCorrectionResponse)
async def correct_my_skill(
    payload: SkillCorrectionRequest,
    principal: Principal = Depends(get_principal),
) -> SkillCorrectionResponse:
    """Drop a wrongly-extracted skill, or restore one previously dropped.

    The same control the first-run confirmation offers, kept available forever —
    a bad extraction spotted in month three should not need a CV re-upload
    (backlog #6). Recomputes the score in-band so the caller can show the new
    number rather than promising it will update later.

    On the admin client, like the onboarding override routes: `authenticated` may
    only read `cv_skill_overrides`, and every query here is scoped to `principal.id`.
    """
    key = payload.skill_key.strip()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A skill is required.",
        )
    score = await run_in_threadpool(
        skill_correction.set_skill_included,
        get_supabase_admin(),
        principal.id,
        key,
        payload.included,
    )
    return SkillCorrectionResponse(
        skill_key=key,
        included=payload.included,
        total_score=float(score["total_score"]),
        skills_assessed=int(score.get("skills_assessed") or 0),
    )


def _linkedin_reward_is_due(before: dict | None, updates: dict) -> bool:
    if "linkedin_url" not in updates:
        return False
    if not str(updates.get("linkedin_url") or "").strip():
        return False
    if before and before.get("linkedin_coins_granted"):
        return False
    if before and str(before.get("linkedin_url") or "").strip():
        return False
    return True


@router.put("/me/profile", response_model=UpdateProfileResponse)
async def update_profile(
    body: UpdateProfileRequest,
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> UpdateProfileResponse:
    updates = body.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No fields to update.")
    user_id = principal.id
    before = users_repo.get_profile(user_id) or {}

    # Derivation + the lean's routing live in targeting_write — the ONE way a
    # targeting patch reaches storage, shared with the signed-off pre-flight
    # order (POST /preflight/run). Two derivations of the same input would put
    # two directions in the cache-forever brain verdicts for one user.
    should_grant_linkedin_xp = _linkedin_reward_is_due(before, updates)
    profile = targeting_write.apply(users_repo, user_id, updates)
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found.")
    profile["target_career_band"] = profile.get("target_career_band") or career_band_for_profile(profile) or None
    profile["target_seniority"] = reported_target_seniority(profile)

    coins_earned = 0
    new_coin_balance = None
    if should_grant_linkedin_xp:
        coins_earned, new_coin_balance = await grant_linkedin_profile_xp(user_id)

    return UpdateProfileResponse(**profile, coins_earned=coins_earned, new_coin_balance=new_coin_balance)


@router.get("/me/following/companies", response_model=FollowedCompaniesResponse)
def get_followed_companies(
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> FollowedCompaniesResponse:
    rows = followed_companies.list_followed_companies(users_repo, principal.id)
    return FollowedCompaniesResponse(companies=rows, total=len(rows))


@router.post("/me/following/companies", status_code=status.HTTP_201_CREATED)
def follow_company(
    body: FollowCompanyRequest,
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> dict:
    from app.services.matching import pile

    outcome = followed_companies.follow_company(users_repo, principal.id, body.company_name)
    pile.invalidate(getattr(users_repo, "_db", None), principal.id, all_tracks=True)
    return outcome


@router.delete("/me/following/companies/{company_name}", status_code=status.HTTP_204_NO_CONTENT)
def unfollow_company(
    company_name: str,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> None:
    from app.services.matching import pile

    followed_companies.unfollow_company(users_repo, principal.id, company_name)
    pile.invalidate(getattr(users_repo, "_db", None), principal.id, all_tracks=True)
    background_tasks.add_task(
        followed_company_alerts.resolve_for_user,
        principal.id,
        company_name=company_name,
    )


@router.get("/me/title-filter", response_model=TitleFilterResponse)
def get_title_filter(
    track_id: int | None = None,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> TitleFilterResponse:
    """Read the person's per-direction Title Filter (#75 T1). Never calls an LLM."""
    from app.repositories.job_tracks import JobTracksRepository
    from app.repositories.title_filters import TitleFiltersRepository
    from app.services.matching import title_filter

    profile = users_repo.get_profile(principal.id) or {}
    track_titles: list[str] | None = None
    if track_id is not None:
        track = JobTracksRepository(db).get(principal.id, track_id)
        if track is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such search.")
        track_titles = list(track.get("role_titles") or [])
    resolved, tf_status = title_filter.resolve_for_user(
        TitleFiltersRepository(db),
        principal.id,
        profile,
        track_id=track_id,
        track_titles=track_titles,
    )
    return TitleFilterResponse(**resolved.to_dict(status=tf_status, track_id=track_id))


@router.put("/me/title-filter", response_model=TitleFilterResponse)
def update_title_filter(
    body: UpdateTitleFilterRequest,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> TitleFilterResponse:
    """Save user-edited Include / Exclude / Seniority chips (`source = 'user'`)."""
    from app.repositories.job_tracks import JobTracksRepository
    from app.repositories.title_filters import TitleFiltersRepository
    from app.services.matching import title_filter

    profile = users_repo.get_profile(principal.id) or {}
    track_titles: list[str] | None = None
    if body.track_id is not None:
        track = JobTracksRepository(db).get(principal.id, body.track_id)
        if track is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such search.")
        track_titles = list(track.get("role_titles") or [])
    cleaned = title_filter.sanitize_user_filter(
        profile,
        positive=body.positive,
        negative=body.negative,
        seniority_boost=body.seniority_boost,
        track_titles=track_titles,
    )
    if not cleaned.positive:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Keep at least one include title phrase.",
        )
    TitleFiltersRepository(db).upsert(
        principal.id,
        direction_hash=cleaned.direction_hash,
        positive=list(cleaned.positive),
        negative=list(cleaned.negative),
        seniority_boost=list(cleaned.seniority_boost),
        source="user",
        model=None,
        track_id=body.track_id,
    )
    from app.services.matching import pile

    pile.invalidate(db, principal.id, track_id=body.track_id)
    return TitleFilterResponse(**cleaned.to_dict(status="ready", track_id=body.track_id))


@router.post("/me/title-filter/redraft", response_model=TitleFilterRedraftResponse)
def redraft_title_filter(
    track_id: int | None = None,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> TitleFilterRedraftResponse:
    """Queue a fresh one-call judge draft for this direction's Title Filter."""
    from app.repositories.job_tracks import JobTracksRepository
    from app.services.matching import title_filter

    profile = users_repo.get_profile(principal.id) or {}
    if track_id is not None:
        if JobTracksRepository(db).get(principal.id, track_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such search.")
    elif not direction.of(profile).is_set:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Choose a target role first.",
        )
    queued = title_filter.enqueue_draft(principal.id, track_id=track_id, force=True)
    from app.services.matching import pile

    pile.invalidate(db, principal.id, track_id=track_id)
    return TitleFilterRedraftResponse(queued=queued, track_id=track_id)


@router.get("/me/weekly-goal", response_model=WeeklyGoalResponse)
def get_weekly_goal(
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> WeeklyGoalResponse:
    """Weekly application goal and applications sent since Monday 00:00 IST (W2)."""
    return WeeklyGoalResponse(**users_repo.get_weekly_goal(principal.id))


@router.put("/me/weekly-goal", response_model=WeeklyGoalResponse)
def set_weekly_goal(
    body: WeeklyGoalUpdate,
    principal: Principal = Depends(get_principal),
    users_repo: UsersRepository = Depends(get_token_users_repository),
) -> WeeklyGoalResponse:
    """Set (1–20) or clear (null) the user's weekly application goal (W2)."""
    return WeeklyGoalResponse(**users_repo.set_weekly_goal(principal.id, body.goal))
