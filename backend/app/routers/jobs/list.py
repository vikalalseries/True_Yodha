import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from postgrest.exceptions import APIError

from app.deps import Principal, get_principal
from app.repositories.company_signals import (
    CompanySignalsRepository,
    get_company_signals_repository,
)
from app.repositories.jobs import (
    CompanySearchUnavailable,
    JobsRepository,
    get_public_jobs_repository,
    get_token_jobs_repository,
)
from app.security import ServiceUnavailable
from app.services.listing_time import SEED_COLUMN, day
from app.services.matching import feed_warm, judgment_meter, published_list
from app.services.matching.filter_spec import FilterSpec
from app.services.matching.job_query import JobQuery
from app.services.job_refresh import user_has_live_refresh
from app.services.phase_timing import phase_timer
from app.schemas import (
    CompanyOpenRoleItem,
    CompanyOpenRolesResponse,
    CompanyHiringItem,
    TopCompaniesAtResponse,
    EntitySkillsResponse,
    GlobalJobHit,
    GlobalJobSearchResponse,
    JobSearchResponse,
    MarketAnalyticsSummaryResponse,
    NameCountItem,
    SkillCountItem,
)
from app.schemas.jobs import (
    FeedWarmResponse,
    HiddenJobItem,
    JobFeedItem,
    JobFeedResponse,
    JobSearchItem,
    SkillHeatmapResponse,
)
from app.schemas.company_pulse import (
    CompanyPulseItem,
    CompanyPulseResponse,
    IndexableCompaniesResponse,
    IndexableCompanyItem,
)
from app.schemas.company_gap_signals import CompanyGapSignalItem, CompanyGapSignalsResponse

logger = logging.getLogger(__name__)
router = APIRouter()


def _iso_day(value: object) -> str | None:
    found = day(value)
    return None if found is None else found.isoformat()


@router.get("/feed/hidden", response_model=list[HiddenJobItem])
def hidden_feed_jobs(
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> list[HiddenJobItem]:
    return [HiddenJobItem(**row) for row in repo.get_dismissed_jobs(principal.id)]


@router.get("/companies/search")
def search_companies(
    q: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> list[str]:
    try:
        return repo.search_companies(q, limit=limit)
    except CompanySearchUnavailable as exc:
        raise ServiceUnavailable("Company search is temporarily unavailable.") from exc


def _family_totals(analytics: dict[str, Any], family: str) -> tuple[int, int]:
    """Jobs and companies in one corpus family, off the snapshot's `by_family`.

    Absent (a snapshot written before the key existed) is zero, not the whole
    market — a chip must not claim 60k jobs for one family.
    """
    for row in analytics.get("by_family") or []:
        if str(row.get("name") or "") == family:
            return int(row.get("jobs") or 0), int(row.get("companies") or 0)
    return 0, 0


@router.get("/analytics/me", response_model=MarketAnalyticsSummaryResponse)
def get_my_analytics(
    cluster: str | None = None,
    location_city: str | None = None,
    location_country: str | None = None,
    location_mode: str | None = None,
    repo: JobsRepository = Depends(get_token_jobs_repository),
    principal: Principal = Depends(get_principal),
) -> MarketAnalyticsSummaryResponse:
    # `cluster` is a corpus family (`direction.families`), the same string as
    # `jobs.role_family`. It used to be treated as a skill l2_cluster, resolved
    # to a role_domain, and then every job in that domain was paged into
    # Python. Sales & Marketing is 13,890 jobs — 14 reads — and a count of the
    # domain timed out at 8s (2026-10-11). The snapshot already holds the
    # compile; the family totals ride on it. A place filter still compiles
    # live, because the snapshot is not sliced by city.
    if location_city or location_country or location_mode:
        if cluster:
            role_domain = repo.resolve_role_domain_for_clusters([cluster])
        else:
            target_roles = repo.get_user_target_roles(principal.id)
            role_domain = (
                repo.resolve_role_domain_for_clusters(target_roles) if target_roles else None
            )
        analytics = repo.compile_market_analytics(
            role_domain=role_domain,
            location_city=location_city,
            location_country=location_country,
            location_mode=location_mode,
        )
    else:
        analytics = repo.compile_market_analytics()
        if cluster:
            jobs, companies = _family_totals(analytics, cluster)
            analytics = {**analytics, "total_jobs": jobs, "total_companies": companies}
    return MarketAnalyticsSummaryResponse(
        total_jobs=analytics["total_jobs"],
        total_companies=analytics["total_companies"],
        total_industries=analytics["total_industries"],
        latest_batch=analytics["latest_batch"],
        total_jobs_today=analytics.get("total_jobs_today", 0),
        jobs_added_1h=analytics.get("jobs_added_1h", 0),
        companies_added_7d=analytics.get("companies_added_7d", 0),
        by_company=[
            NameCountItem(
                name=name,
                count=count,
                last_seen_at=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("last_seen_at"),
                velocity_bins=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("velocity_bins"),
                country=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("country"),
                industry=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("industry"),
            )
            for name, count in analytics["by_company"]
        ],
        by_industry=[NameCountItem(name=name, count=count) for name, count in analytics["by_industry"]],
        by_role=[NameCountItem(name=name, count=count) for name, count in analytics["by_role"]],
        by_location_city=[NameCountItem(name=name, count=count) for name, count in analytics["by_location_city"]],
        by_location_country=[NameCountItem(name=name, count=count) for name, count in analytics["by_location_country"]],
        by_location_mode=[NameCountItem(name=name, count=count) for name, count in analytics["by_location_mode"]],
        industry_roles={
            industry: [NameCountItem(name=name, count=count) for name, count in roles]
            for industry, roles in analytics.get("industry_roles", {}).items()
        },
        top_skills=[SkillCountItem(skill=skill, count=count) for skill, count in analytics["top_skills"]],
    )


@router.get("/analytics/skill-heatmap", response_model=SkillHeatmapResponse)
def get_skill_heatmap(
    companies: Annotated[str, Query(min_length=1)],
    skills: Annotated[str, Query(min_length=1)],
    location_city: str | None = None,
    location_country: str | None = None,
    location_mode: str | None = None,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> SkillHeatmapResponse:
    company_list = [c.strip() for c in companies.split(",") if c.strip()]
    skill_list = [s.strip() for s in skills.split(",") if s.strip()]
    if len(company_list) == 1:
        row = repo.fetch_skill_heatmap_row(
            company_list[0], skill_list,
            location_city=location_city,
            location_country=location_country,
            location_mode=location_mode,
        )
        return SkillHeatmapResponse(matrix={company_list[0]: row})
    matrix = repo.fetch_skill_heatmap(company_list, skill_list)
    return SkillHeatmapResponse(matrix=matrix)


@router.get("/companies/pulse", response_model=CompanyPulseResponse)
def get_company_pulse(
    companies: Annotated[str, Query(min_length=1)],
    repo: CompanySignalsRepository = Depends(get_company_signals_repository),
) -> CompanyPulseResponse:
    """Demand pulse for a set of companies (Signal Thread S2). Public — the
    compare strip + directory read it. Capped at 20 companies (the compare-slot
    ceiling is 10; the directory pages its visible cards)."""
    names = [c.strip() for c in companies.split(",") if c.strip()][:20]
    if not names:
        return CompanyPulseResponse(companies=[])
    rows = repo.pulse_for(names)
    return CompanyPulseResponse(companies=[CompanyPulseItem(**r) for r in rows])


@router.get("/companies/indexable", response_model=IndexableCompaniesResponse)
def get_indexable_companies(
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> IndexableCompaniesResponse:
    """Companies whose detail page renders real content (>=1 live listing) — the
    SEO-indexing allowlist the sitemap reads (Fix 1, 2026-07-23 GSC report). A
    company with only delisted/unverified rows is a thin page Google crawls then
    drops; emitting only these keeps the sitemap honest and protects crawl
    budget. Public, cached 1h. A cold cache failure is explicitly unavailable,
    never silently represented as an empty directory."""
    try:
        rows = repo.fetch_indexable_companies()
    except APIError:
        return IndexableCompaniesResponse(companies=[], status="unavailable")
    return IndexableCompaniesResponse(
        companies=[IndexableCompanyItem(**r) for r in rows]
    )


@router.get("/companies/gap-signals", response_model=CompanyGapSignalsResponse)
def get_company_gap_signals(
    companies: Annotated[str, Query(min_length=1)],
    skills: Annotated[str, Query(min_length=1)],
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> CompanyGapSignalsResponse:
    """New-this-week (company × skill) role counts — the /intel gap-alert signal
    (S3). Public. The frontend passes the user's followed companies + their
    Gap/Building skills; the strip surfaces the strongest match."""
    company_list = [c.strip() for c in companies.split(",") if c.strip()][:20]
    skill_list = [s.strip() for s in skills.split(",") if s.strip()][:40]
    if not company_list or not skill_list:
        return CompanyGapSignalsResponse(signals=[])
    matrix = repo.fetch_new_role_skill_counts(company_list, skill_list)
    signals = [
        CompanyGapSignalItem(company_name=company, skill=skill, new_roles=count)
        for company, row in matrix.items()
        for skill, count in row.items()
        if count > 0
    ]
    signals.sort(key=lambda s: s.new_roles, reverse=True)
    return CompanyGapSignalsResponse(signals=signals)


@router.get("/analytics/skills", response_model=EntitySkillsResponse)
def get_entity_skills(
    entity: str,
    type: str = "company",
    location_city: str | None = None,
    location_country: str | None = None,
    location_mode: str | None = None,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> EntitySkillsResponse:
    skills = repo.fetch_entity_skills(
        entity_name=entity,
        entity_type=type,
        location_city=location_city,
        location_country=location_country,
        location_mode=location_mode,
    )
    return EntitySkillsResponse(
        entity=entity,
        type=type,
        skills=[SkillCountItem(skill=s["skill"], count=s["count"]) for s in skills],
    )


@router.get("/analytics", response_model=MarketAnalyticsSummaryResponse)
def get_market_analytics(
    role_domain: str | None = None,
    location_city: str | None = None,
    location_country: str | None = None,
    location_mode: str | None = None,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> MarketAnalyticsSummaryResponse:
    analytics = repo.compile_market_analytics(
        role_domain=role_domain,
        location_city=location_city,
        location_country=location_country,
        location_mode=location_mode,
    )
    return MarketAnalyticsSummaryResponse(
        total_jobs=analytics["total_jobs"],
        total_companies=analytics["total_companies"],
        total_industries=analytics["total_industries"],
        latest_batch=analytics["latest_batch"],
        total_jobs_today=analytics.get("total_jobs_today", 0),
        jobs_added_1h=analytics.get("jobs_added_1h", 0),
        companies_added_7d=analytics.get("companies_added_7d", 0),
        by_company=[
            NameCountItem(
                name=name,
                count=count,
                last_seen_at=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("last_seen_at"),
                velocity_bins=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("velocity_bins"),
                country=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("country"),
                industry=(analytics.get("by_company_enrichment", {}).get(name) or {}).get("industry"),
            )
            for name, count in analytics["by_company"]
        ],
        by_industry=[NameCountItem(name=name, count=count) for name, count in analytics["by_industry"]],
        by_role=[NameCountItem(name=name, count=count) for name, count in analytics["by_role"]],
        by_location_city=[NameCountItem(name=name, count=count) for name, count in analytics["by_location_city"]],
        by_location_country=[NameCountItem(name=name, count=count) for name, count in analytics["by_location_country"]],
        by_location_mode=[NameCountItem(name=name, count=count) for name, count in analytics["by_location_mode"]],
        industry_roles={
            industry: [NameCountItem(name=name, count=count) for name, count in roles]
            for industry, roles in analytics.get("industry_roles", {}).items()
        },
        top_skills=[SkillCountItem(skill=skill, count=count) for skill, count in analytics["top_skills"]],
    )


@router.get("/search", response_model=JobSearchResponse)
def search_jobs(
    company: Annotated[str, Query(min_length=1)],
    skill: Annotated[str, Query(min_length=1)],
    role_domain: str | None = None,
    location_city: str | None = None,
    location_country: str | None = None,
    location_mode: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> JobSearchResponse:
    # Company × skill drill-down → canonical FilterSpec → tuned SQL (Consolidation C).
    spec = FilterSpec(
        company=company,
        skill_facet=skill,
        role_domain=role_domain,
        location_city=location_city,
        location_country=location_country,
        location_mode=location_mode,
        page=page,
        page_size=page_size,
    )
    page_result = JobQuery.company_drill(repo, spec)
    items = [
        JobSearchItem(
            job_id=row["job_id"],
            job_title=row.get("job_title") or "",
            company_name=row.get("company_name"),
            job_description=row.get("job_description"),
            location=row.get("location"),
            location_city=row.get("location_city"),
            location_country=row.get("location_country"),
            location_mode=row.get("location_mode"),
            location_quality=row.get("location_quality"),
        )
        for row in page_result["rows"]
    ]
    return JobSearchResponse(
        jobs=items,
        available_total=page_result["available_total"],
        returned_total=page_result["returned_total"],
        page=page_result["page"],
        page_size=page_result["page_size"],
        has_next_page=page_result["has_next_page"],
    )


@router.get("/feed", response_model=JobFeedResponse)
def job_feed(
    background_tasks: BackgroundTasks,
    repo: JobsRepository = Depends(get_token_jobs_repository),
    principal: Principal = Depends(get_principal),
) -> JobFeedResponse:
    """The authed /market list: jobs this person's judge scored as worth pursuing.

    Takes no parameters. An unscored job is not on the list. Membership is
    overall_score ≥ 3.5 and a recommendation of Apply or Negotiate, ordered by
    that score. The overlap shortlist is not this response. Corpus-wide search
    is Myro Search, not this route.
    """
    uid = principal.id
    with phase_timer("jobs.feed") as timed:
        with timed("retrieve"):
            rows, judgment = published_list.assemble(repo, uid)
        background_tasks.add_task(
            repo.record_recommendation_exposures, uid, rows, surface="market"
        )
        with timed("serialize"):
            items = [JobFeedItem(**row) for row in rows]
    ranked_count = int(judgment.pop("ranked_count", len(items)))
    skill_demand = judgment.pop("skill_demand", [])
    return JobFeedResponse(
        jobs=items,
        shortlist_size=0,
        ranked_count=ranked_count,
        judgment=judgment,
        skill_demand=skill_demand,
    )


@router.post("/feed/warm", response_model=FeedWarmResponse)
async def warm_feed(
    principal: Principal = Depends(get_principal),
) -> FeedWarmResponse:
    """Queue a ranking of the /market shortlist. This request does not rank.

    It used to await the career-ops brain here: ten jobs, three at a time, up
    to 45s each, ~100s measured, while the client gave up at 7s and treated
    the abandonment as "nothing was warmed". The ranked rows then landed after
    the user had gone. The work is the `feed_warm` Background Job on the fast
    lane (a user is looking at this list). GET /jobs/feed is the Durable
    Answer: `ranked_count` says how many rows are read, and unread rows carry
    `verdict: "checking"`.

    A live match run still yields the lane. Idempotent within the claim
    window: a second POST while one is in flight reports pending and does not
    enqueue another.
    """
    uid = principal.id
    if user_has_live_refresh(uid):
        logger.info("metric feed_warm.yielded user=%s stage=route", uid)
        return FeedWarmResponse(ready=True, warmed=0, pending=False)
    return FeedWarmResponse(ready=True, warmed=0, pending=feed_warm.enqueue_feed_warm(uid))


@router.post("/feed/read-more", response_model=FeedWarmResponse)
def read_more(
    repo: JobsRepository = Depends(get_token_jobs_repository),
    principal: Principal = Depends(get_principal),
) -> FeedWarmResponse:
    """Read past a full list (List Reading, ADR-0027). This request does not rank.

    The drain reads a person's pile until the list holds 15 good jobs, then
    stops and GET /jobs/feed says `can_read_more`. This raises the target by
    one list and starts the drain; the rows land on the next feed reads, the
    same way a warm's do. `pending` is whether a drain is in flight.
    """
    judgment_meter.assert_can_judge(principal.id)
    return FeedWarmResponse(ready=True, warmed=0, pending=feed_warm.read_more(repo, principal.id))


@router.post("/feed/{job_id}/skip", status_code=status.HTTP_204_NO_CONTENT)
def skip_feed_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> None:
    """Skip a job from the triage feed → it stops appearing here and in the
    dashboard match stack (one canonical rejection signal). Reversible via DELETE."""
    repo.dismiss_dashboard_job_card(principal.id, job_id)


@router.delete("/feed/{job_id}/skip", status_code=status.HTTP_204_NO_CONTENT)
def unskip_feed_job(
    job_id: str,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_token_jobs_repository),
) -> None:
    """Undo a Skip (the 5s 'Skipped · Undo' toast)."""
    repo.undismiss_job_card(principal.id, job_id)


@router.get("/at/{company}", response_model=CompanyOpenRolesResponse)
def list_company_open_roles(
    company: str,
    limit: Annotated[int, Query(ge=1, le=50)] = 6,
    location_country: str | None = None,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> CompanyOpenRolesResponse:
    """Public — latest N roles at a company. Powers /intel Open Roles panel."""
    rows = repo.list_jobs_at_company(company, limit=limit, location_country=location_country)
    return CompanyOpenRolesResponse(
        company=company,
        jobs=[
            CompanyOpenRoleItem(
                job_id=str(r["job_id"]),
                job_title=r.get("job_title") or "",
                location_city=r.get("location_city"),
                location_country=r.get("location_country"),
                location_mode=r.get("location_mode"),
                # Age is the company's posting date. Discovery is the fallback
                # when that date was never stored. A crawler marker is not an age.
                created_at=_iso_day(r.get("date_posted") or r.get("first_seen")),
            )
            for r in rows
        ],
    )


@router.get("/companies-at", response_model=TopCompaniesAtResponse)
def list_top_companies_at(
    industry: str | None = None,
    city: str | None = None,
    sort_by: str = "roles",
    limit: Annotated[int, Query(ge=1, le=20)] = 8,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> TopCompaniesAtResponse:
    """Public — top companies hiring in an industry group or city.

    Powers the /intel Industries/Cities right panel. Exactly one of
    industry/city must be provided.
    """
    industry = (industry or "").strip() or None
    city = (city or "").strip() or None
    if bool(industry) == bool(city):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide exactly one of industry or city.",
        )
    # A client that has not refreshed still sends the retired crawler token.
    # Both that token and "discovered" are discovery order.
    requested: Literal["roles", "discovered"] = (
        "discovered" if sort_by in {"discovered", SEED_COLUMN} else "roles"
    )
    rows = repo.list_top_companies_at(
        industry=industry, city=city, limit=limit, sort_by=requested
    )
    return TopCompaniesAtResponse(
        kind="industry" if industry else "city",
        value=industry or city or "",
        companies=[
            CompanyHiringItem(
                company_name=r["company_name"],
                open_count=r["open_count"],
                location_country=r.get("location_country"),
                last_seen_at=r.get("last_seen_at"),
            )
            for r in rows
        ],
    )


@router.get("/search/global", response_model=GlobalJobSearchResponse)
def global_search_jobs(
    q: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> GlobalJobSearchResponse:
    """Public — trigram search across job_title + company_name. Powers ⌘K."""
    rows = repo.global_job_search(q, limit=limit)
    return GlobalJobSearchResponse(
        query=q,
        hits=[
            GlobalJobHit(
                job_id=str(r["job_id"]),
                job_title=r.get("job_title") or "",
                company_name=r.get("company_name"),
                location_city=r.get("location_city"),
                location_country=r.get("location_country"),
                location_mode=r.get("location_mode"),
                created_at=_iso_day(r.get("first_seen")),
            )
            for r in rows
        ],
    )
