"""GET /jobs/door: the roles the first screen offers, and live jobs for one.

The first screen after sign-in opens on jobs, not on an upload box. See
`services/role_door` for why and for the one definition of the roles.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.database import get_supabase_admin
from app.deps import Principal, get_principal
from app.repositories.jobs import JobsRepository, get_public_jobs_repository
from app.repositories.partners import PartnersRepository
from app.services import role_door
from app.services.listing_time import day

router = APIRouter()


class DoorRoleItem(BaseModel):
    slug: str
    label: str


class DoorJob(BaseModel):
    job_id: str
    title: str
    company: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    first_seen: str | None = None
    #: The company's own page for this opening. Myro Mentor's Apply button.
    source_url: str | None = None


class DoorResponse(BaseModel):
    roles: list[DoorRoleItem]
    #: The role these jobs are for: the slug asked for, else the one the
    #: person's partner programme points at, else the first role. Null for a
    #: typed search.
    role: str | None
    #: True when `role` came from the partner's programme, not a tap.
    from_programme: bool = False
    total: int
    #: The count hit the read's ceiling: show it as "500+".
    capped: bool
    jobs: list[DoorJob]


@router.get("/door", response_model=DoorResponse)
def role_door_jobs(
    role: Annotated[str | None, Query(max_length=60)] = None,
    q: Annotated[str | None, Query(min_length=2, max_length=80)] = None,
    company: Annotated[str | None, Query(min_length=2, max_length=80)] = None,
    principal: Principal = Depends(get_principal),
    repo: JobsRepository = Depends(get_public_jobs_repository),
) -> DoorResponse:
    picked = role_door.role(role)
    from_programme = False
    query = " ".join((q or "").split())
    at_company = " ".join((company or "").split())
    if at_company:
        picked = None
    elif picked is None and not query:
        picked = role_door.role_for_programme(
            PartnersRepository(get_supabase_admin()).programme_for_user(principal.id)
        )
        from_programme = picked is not None
        picked = picked or role_door.ROLES[0]
    if at_company:
        result = role_door.company_jobs(repo, at_company, query)
    else:
        result = role_door.open_jobs(repo, picked) if picked else role_door.search_jobs(repo, query)
    return DoorResponse(
        roles=[DoorRoleItem(slug=item.slug, label=item.label) for item in role_door.ROLES],
        role=picked.slug if picked else None,
        from_programme=from_programme,
        total=result["total"],
        capped=result["capped"],
        jobs=[
            DoorJob(**{**job, "first_seen": _iso_day(job.get("first_seen"))})
            for job in result["jobs"]
        ],
    )


def _iso_day(value: object) -> str | None:
    found = day(value)
    return None if found is None else found.isoformat()
