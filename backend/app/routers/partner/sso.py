"""POST /partner/v1/sso/session — a partner hands us one of their signed-in users.

The partner's server calls this with their user's email; we return a url for
that user's BROWSER. No password, no second signup, no shared session between
partners.

Two shapes, one behaviour for the caller: redirect to whichever url came back.
`login_url` lands the user inside Myro; `connect_url` lands them on the consent
screen because the address already has a Myro account. The gate that decides
which lives in `services/partner_sso` — read that docstring before changing
anything here.
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends

from app.database import get_supabase_admin
from app.repositories.partner_usage import METRIC_SSO_SESSION, PartnerUsageRepository
from app.repositories.partners import PartnerCredential, PartnersRepository
from app.schemas.partner import SsoSessionRequest, SsoSessionResponse
from app.security.partner_auth import SCOPE_SSO, require_scope
from app.services import partner_sso
from app.services.user_provisioning import ensure_user_provisioned

router = APIRouter()


@router.post("/sso/session", response_model=SsoSessionResponse)
def create_sso_session(
    body: SsoSessionRequest,
    background_tasks: BackgroundTasks,
    partner: PartnerCredential = Depends(require_scope(SCOPE_SSO)),
) -> SsoSessionResponse:
    admin = get_supabase_admin()
    repo = PartnersRepository(admin)
    outcome = partner_sso.start_session(
        repo,
        admin,
        partner=partner,
        external_id=body.external_id.strip(),
        email=str(body.email),
        full_name=body.full_name,
    )
    if outcome.provision:
        # First in the queue: background tasks run in order, and this is the one
        # the user will reach — they land on /auth/post-signin seconds from now.
        # It used to run inline, on the new-account path, before the partner got
        # a url at all. post-signin seeds too, so a race converges either way.
        background_tasks.add_task(ensure_user_provisioned, *outcome.provision)
    programme = " ".join((body.programme or "").split())
    if programme:
        # Right after provisioning: the first screen reads it to open on that
        # programme's role, and the user lands there seconds from now.
        background_tasks.add_task(repo.set_programme, outcome.user_ref, programme)
    if outcome.mode == "direct":
        background_tasks.add_task(repo.touch_sso, outcome.user_ref)
    # Metered in BOTH modes, with the mode recorded. `direct` hands the user a
    # login; `connect_required` hands them a consent screen they may not
    # complete. Which of those counts as an active seat is a pricing question
    # that is deliberately still open — recording both keeps it answerable later
    # without re-instrumenting. `user_ref` is the seat id in either mode, so the
    # distinct-seat count is sound across the two.
    background_tasks.add_task(
        PartnerUsageRepository(admin).record,
        partner_id=partner.partner_id,
        metric=METRIC_SSO_SESSION,
        subject_id=outcome.user_ref,
        detail={"mode": outcome.mode},
    )
    return SsoSessionResponse(
        mode=outcome.mode,
        login_url=outcome.login_url,
        connect_url=outcome.connect_url,
        user_ref=outcome.user_ref,
        message=outcome.message,
    )
