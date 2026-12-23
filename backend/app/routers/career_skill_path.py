"""The one authenticated career-skill-path contract."""
from fastapi import APIRouter, Depends, HTTPException, status
from supabase import Client

from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.repositories.skill_certificates import SkillCertificates
from app.schemas.career_path_api import (
    CareerSkillPathResponse,
    SkillCertificatePublic,
)
from app.services import forward_pass
from app.services.career_skill_path_read import assemble

router = APIRouter(prefix="/career-skill-path", tags=["career-skill-path"])


@router.get("", response_model=CareerSkillPathResponse)
def get_career_skill_path(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> CareerSkillPathResponse:
    payload = assemble(get_supabase_admin(), principal.id, own=db)
    # The page that shows the snapshot title is the door that retitles it.
    forward_pass.on_career_path_read(principal.id, payload.get("snapshot"))
    return CareerSkillPathResponse(**payload)


@router.get("/certificates/{verification_id}", response_model=SkillCertificatePublic)
def get_own_certificate(
    verification_id: str,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> SkillCertificatePublic:
    # The caller's own certificate, through their token: RLS returns nothing for
    # anyone else's, which answers 404 exactly as the owner check below does.
    cert = SkillCertificates(db).by_verification(verification_id)
    if not cert or str(cert.get("user_id")) != str(principal.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Certificate not found.")
    return SkillCertificatePublic(
        skill_display_name=str(cert["skill_display_name"]),
        achieved_level=int(cert["achieved_level"]),
        passed_at=str(cert["passed_at"]),
        verification_id=str(cert["verification_id"]),
        assessment_edition=str(cert["assessment_edition"]),
    )
