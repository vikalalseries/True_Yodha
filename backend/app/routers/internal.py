"""Internal service-to-service hooks after a scraper publication.

Not a user surface — guarded by a shared secret header, called by our own
infrastructure. The scrape-landed webhook hands every published run to the
deterministic Stage A skill-floor worker. It does not eagerly match users;
matching is pulled on their next visit (see `services/new_inventory.py`) so
LLM compute follows intent. A scrape never spends OpenRouter: that account
pays only for AI a person on Myro asked for (Shivam, 2026-11-30).
"""
from __future__ import annotations

import hmac
import logging
from datetime import datetime, timedelta, timezone

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase_admin
from app.repositories.jobs import JobsRepository
from app.repositories.partner_usage import PartnerUsageRepository
from app.repositories.partners import PartnersRepository
from app.schemas.partner import BroadcastRequest, BroadcastResponse
from app.security.refresh_secret import require_refresh_secret
from app.services import partner_broadcast, partner_webhooks, skill_floor_pipeline

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


@router.post("/notice/close", status_code=status.HTTP_202_ACCEPTED)
def notice_close(
    background_tasks: BackgroundTasks,
    x_myro_refresh_secret: Annotated[str, Header(min_length=10)],
) -> dict[str, bool]:
    """pg_cron's daily call: run the Notice closer after acknowledging.

    Production only. Dev shares the database but runs `Develop`, whose tests
    are not proofs on main — a pass there would close Notices on unreleased
    code (migration 20261010120000 holds the schedule).
    """
    require_refresh_secret(x_myro_refresh_secret)
    if not settings.is_production:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The Notice closer runs on production only.",
        )
    from app.notice import closer

    background_tasks.add_task(closer.run_or_alert)
    return {"accepted": True}


@router.post("/listings/check", status_code=status.HTTP_202_ACCEPTED)
def listings_check(
    background_tasks: BackgroundTasks,
    x_myro_refresh_secret: Annotated[str, Header(min_length=10)],
) -> dict[str, bool]:
    """pg_cron's ten-minute call: ask companies about jobs no list has confirmed.

    Acknowledges first: a round is polite, one request at a time, and takes a while.
    Production only, so two deployments never ask the same boards twice.
    """
    require_refresh_secret(x_myro_refresh_secret)
    if not settings.is_production:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Listing checks run on production only.",
        )
    from app.services import listing_rounds

    background_tasks.add_task(listing_rounds.run_round_safely)
    return {"accepted": True}


class GoldenDigestRequest(BaseModel):
    #: The API's public origin, for the `List-Unsubscribe` header. pg_cron passes
    #: the vault's `myro_api_base_url` — the same value it calls this route on.
    api_base_url: str | None = Field(default=None, max_length=200)
    #: Send every member's digest to this inbox instead, ignoring cadence and
    #: writing nothing (#59 S4: the preview Shivam approves before anything goes live).
    preview_to: str | None = Field(default=None, max_length=200)
    #: False composes and reports only.
    apply: bool = True


@router.post("/golden-digest/send", status_code=status.HTTP_202_ACCEPTED)
def golden_digest_send(
    body: GoldenDigestRequest,
    background_tasks: BackgroundTasks,
    x_myro_refresh_secret: Annotated[str, Header(min_length=10)],
) -> dict[str, bool]:
    """The golden-list digest's daily run (#59). Acknowledges, then runs — pg_cron
    waits 30s and a member's compose reads their whole match stack. Production
    only, like the closer: dev shares the members and their inboxes. The run's
    report is the `metric golden_digest.run` line and the `golden_digest` rows."""
    require_refresh_secret(x_myro_refresh_secret)
    if not settings.is_production:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The golden digest sends from production only.",
        )
    from app.services import golden_digest

    background_tasks.add_task(
        golden_digest.send_due,
        datetime.now(timezone.utc),
        store=golden_digest.SupabaseStore(get_supabase_admin()),
        mailer=golden_digest.ResendMailer(),
        apply=body.apply,
        app_url=settings.public_app_url,
        api_url=(body.api_base_url or "").rstrip("/") or None,
        preview_to=body.preview_to,
    )
    return {"accepted": True}


def require_scrape_webhook(x_scrape_token: str | None = Header(default=None)) -> None:
    expected = settings.scrape_webhook_token.strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Scrape webhook is not configured.",
        )
    supplied = (x_scrape_token or "").strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid scrape webhook token.",
        )


class ScrapeLandedRequest(BaseModel):
    run_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    # How far back counts as "this landing" (default 24h). Timestamps, not the
    # scraper's YYYYMMDD marker: that marker is the run-date FOLDER, so a batch
    # imported the morning after its run arrives already dated yesterday.
    since_hours: int = 24
    # Partner fan-out. ON by design: a partner's users are not on the site to
    # pull anything, and the broadcast is deterministic SQL, not LLM ranking, so
    # it costs no provider budget.
    notify_partners: bool = True


class ScrapeLandedResponse(BaseModel):
    new_jobs: int
    skill_floor_enqueued: bool
    since: str


@router.post(
    "/scrape/landed",
    response_model=ScrapeLandedResponse,
    dependencies=[Depends(require_scrape_webhook)],
)
def scrape_landed(body: ScrapeLandedRequest) -> ScrapeLandedResponse:
    """The scraper finished a batch → floor its jobs and acknowledge it.

    Deliberately does NOT match anyone (Shivam, 2026-07-28). The rows themselves,
    stamped `ingested_at` by the DB, ARE the record; each user's next visit turns
    that into a visible prompt and the user pulls their own match. Matching every
    affected user on landing spends the shared LLM budget on people who may never
    return, and it is the users who DO come back that we want to serve.

    It used to take `sweep=true`, which queued a match recompute for every
    affected user, billed as that user's own work: OpenRouter paying for a
    scrape. Nothing sent it, and it is gone. A deliberate admin fan-out is
    `scrape_sweep_cli`, a person's decision, never a scrape's.
    """
    since = datetime.now(timezone.utc) - timedelta(hours=max(1, body.since_hours))
    admin_db = get_supabase_admin()
    repo = JobsRepository(admin_db, admin_db)
    floor_enqueued = skill_floor_pipeline.enqueue_drain(body.run_id)

    if body.notify_partners:
        partner_broadcast.enqueue_broadcast()

    new_jobs = repo.count_new_jobs_since(since)
    logger.info("metric scrape_webhook.landed since=%s new_jobs=%d", since, new_jobs)
    return ScrapeLandedResponse(
        new_jobs=new_jobs,
        skill_floor_enqueued=floor_enqueued,
        since=since.isoformat(),
    )


# ── partner integrations ───────────────────────────────────────────────────


@router.get(
    "/partners/usage",
    dependencies=[Depends(require_scrape_webhook)],
)
def partners_usage(
    partner_slug: str | None = None,
    period: str | None = None,
) -> dict[str, object]:
    """Metered usage per account, period and metric.

    `period` is 'YYYY-MM' (IST months — a 4am IST login on the 1st is 22:30 UTC
    on the previous month's last day, and belongs to the later month). Omit both
    arguments for everything on record.

    `active_seats` is the billable unit: distinct seats seen in the period. It is
    NOT the roster size, and the two diverge exactly as intended — a partner does
    not pay for a student who signed in once in August and never returned.
    """
    admin_db = get_supabase_admin()
    partner_id: str | None = None
    if partner_slug:
        partner = PartnersRepository(admin_db).get_partner_by_slug(partner_slug)
        if not partner:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Unknown partner slug."
            )
        partner_id = str(partner["id"])
    rows = PartnerUsageRepository(admin_db).summary(partner_id=partner_id, period=period)
    return {"usage": rows}


@router.post(
    "/partners/broadcast",
    response_model=BroadcastResponse,
    dependencies=[Depends(require_scrape_webhook)],
)
def partners_broadcast(body: BroadcastRequest) -> BroadcastResponse:
    """Fan the current inventory out to partner seats.

    `dry_run` runs the identical resolution and reports what WOULD be sent
    without emitting or writing the ledger — run it before the first real
    broadcast to a new partner, because the ledger cannot be un-written.
    """
    kwargs = {
        "jobs_per_user": body.jobs_per_user,
        "max_experience_years": body.max_experience_years,
        "dry_run": body.dry_run,
    }
    if body.partner_slug:
        admin_db = get_supabase_admin()
        partner = PartnersRepository(admin_db).get_partner_by_slug(body.partner_slug)
        if not partner:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Unknown partner slug."
            )
        result = partner_broadcast.broadcast_new_jobs(
            partner_id=str(partner["id"]), slug=body.partner_slug, **kwargs
        )
        return BroadcastResponse(results={body.partner_slug: result})
    return BroadcastResponse(results=partner_broadcast.broadcast_all(**kwargs))


@router.post(
    "/partners/webhook-sweep",
    response_model=dict,
    dependencies=[Depends(require_scrape_webhook)],
)
def partners_webhook_sweep(limit: int = 100) -> dict:
    """Re-enqueue partner webhook deliveries whose next attempt is due.

    This IS the retry engine — nothing else re-attempts a failed delivery. Run it
    on a schedule; without it a partner outage means one attempt and silence.
    """
    return partner_webhooks.sweep_due(limit=max(1, min(limit, 500)))
