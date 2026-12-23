"""Upskilling router (PRD §7).

The ladder list, serve a set, grade and award.

All routes are token-scoped via get_principal. Served-set responses never carry
the answer key — grading is server-only in /sets/{id}/submit.
"""

from fastapi import APIRouter, Depends, Query, Response, status
from supabase import Client

from app.deps import Principal, get_principal, get_user_db
from app.schemas.upskilling import (
    ActivityDatesResponse,
    DrillBuilding,
    DrillStateResponse,
    StartSetRequest,
    StartSetResponse,
    SubmitSetRequest,
    SubmitSetResponse,
    UpskillingSkill,
)
from app.services import skill_drill, upskilling_service

router = APIRouter(prefix="/upskilling", tags=["upskilling"])


@router.get("/skills", response_model=list[UpskillingSkill])
def list_skills(
    principal: Principal = Depends(get_principal),
) -> list[UpskillingSkill]:
    rows = upskilling_service.list_skills(principal.id)
    return [UpskillingSkill(**r) for r in rows]


@router.get("/activity", response_model=ActivityDatesResponse)
def activity_dates(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> ActivityDatesResponse:
    """Recent upskilling-set submission dates — powers the home practice streak."""
    return ActivityDatesResponse(dates=upskilling_service.list_activity_dates(db, principal.id))


@router.get("/drills", response_model=DrillStateResponse)
def drill_state(
    skill_id: int = Query(ge=1),
    level: int = Query(ge=1, le=5),
    principal: Principal = Depends(get_principal),
) -> DrillStateResponse:
    """What the waiting screen polls. Reads only: it never starts a build."""
    _ = principal
    return DrillStateResponse(state=skill_drill.state(skill_id, level))


@router.post("/sets", response_model=StartSetResponse | DrillBuilding)
def start_set(
    body: StartSetRequest,
    response: Response,
    principal: Principal = Depends(get_principal),
) -> StartSetResponse | DrillBuilding:
    result = upskilling_service.start_set(
        principal.id, body.skill_id, body.level,
        taxonomy_key=body.taxonomy_key, job_id=body.job_id,
    )
    if result.get("building"):
        response.status_code = status.HTTP_202_ACCEPTED
        return DrillBuilding(**result)
    return StartSetResponse(**result)


@router.post("/sets/{set_id}/submit", response_model=SubmitSetResponse)
async def submit_set(
    set_id: str,
    body: SubmitSetRequest,
    principal: Principal = Depends(get_principal),
) -> SubmitSetResponse:
    result = await upskilling_service.submit_set(
        user_id=principal.id,
        set_id=set_id,
        answers=[a.model_dump() for a in body.answers],
        idempotency_key=body.idempotency_key,
    )
    return SubmitSetResponse(**result)
