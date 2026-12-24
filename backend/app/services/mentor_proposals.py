"""mentor_proposals — typed action cards accepted by `POST /mentor/commit`.

Only confirmed state-changing cards (`update_targets`, `follow_companies`,
`manage_track`, `edit_master_cv`) cross `POST /mentor/commit`. Navigation,
apply, and skill-quiz actions live in `/career-agent` (`desk.py`) and execute
directly in the browser without touching `/mentor/commit`.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

_MAX_LIST = 10

Seniority = Literal["intern", "entry", "mid", "senior", "lead", "executive"]
WorkMode = Literal["remote", "hybrid", "onsite"]


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class UpdateTargetsPayload(_Loose):
    add_roles: list[str] = Field(default_factory=list)
    remove_roles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    seniority: Seniority | None = None
    work_mode: WorkMode | None = None
    deal_breakers: list[str] = Field(default_factory=list)


class FollowCompaniesPayload(_Loose):
    follow: list[str] = Field(default_factory=list)
    unfollow: list[str] = Field(default_factory=list)


class ManageTrackPayload(_Loose):
    action: Literal["open", "rename", "close"]
    track_id: int | None = None
    label: str | None = None
    role_titles: list[str] = Field(default_factory=list)


class CvContact(_Loose):
    name: str | None = None
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    linkedin: str | None = None


class RoleUpdate(_Loose):
    company: str
    old_role: str
    new_role: str | None = None
    new_dates: str | None = None
    new_location: str | None = None


class AddRole(_Loose):
    company: str
    role: str
    dates: str
    location: str | None = None
    bullets: list[str] = Field(default_factory=list)


class BulletEdit(_Loose):
    company: str
    role: str
    old_text: str | None = None
    new_text: str


class StoryContext(_Loose):
    title: str
    narrative: str
    result: str | None = None


class EditMasterCvPayload(_Loose):
    contact: CvContact | None = None
    summary: str | None = None
    skills_line: str | None = None
    role_update: RoleUpdate | None = None
    add_role: AddRole | None = None
    bullet_edit: BulletEdit | None = None
    story_context: StoryContext | None = None


class _Card(_Loose):
    id: str = ""
    title: str
    summary: str = ""


class UpdateTargets(_Card):
    kind: Literal["update_targets"]
    payload: UpdateTargetsPayload


class FollowCompanies(_Card):
    kind: Literal["follow_companies"]
    payload: FollowCompaniesPayload


class ManageTrack(_Card):
    kind: Literal["manage_track"]
    payload: ManageTrackPayload


class EditMasterCv(_Card):
    kind: Literal["edit_master_cv"]
    payload: EditMasterCvPayload


MentorActionProposal = Annotated[
    Union[UpdateTargets, FollowCompanies, ManageTrack, EditMasterCv],
    Field(discriminator="kind"),
]
_ADAPTER: TypeAdapter[Any] = TypeAdapter(MentorActionProposal)


def parse(raw: Any) -> Any | None:
    """One commit card from a dict, or None when it is not one of the four commit kinds."""
    try:
        return _ADAPTER.validate_python(raw)
    except ValidationError:
        return None


def _names(values: list[str], *, cap: int = _MAX_LIST) -> list[str]:
    """Trimmed, case-insensitively de-duplicated, in the order given."""
    seen: dict[str, str] = {}
    for value in values:
        text = " ".join(str(value or "").split())
        if text and text.casefold() not in seen:
            seen[text.casefold()] = text
    return list(seen.values())[:cap]


__all__ = [
    "AddRole",
    "BulletEdit",
    "CvContact",
    "EditMasterCv",
    "EditMasterCvPayload",
    "FollowCompanies",
    "FollowCompaniesPayload",
    "ManageTrack",
    "ManageTrackPayload",
    "MentorActionProposal",
    "RoleUpdate",
    "StoryContext",
    "UpdateTargets",
    "UpdateTargetsPayload",
    "parse",
]

