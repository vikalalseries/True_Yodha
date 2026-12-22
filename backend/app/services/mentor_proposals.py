"""mentor_proposals — what Mentor may put in front of a person as a card.

The model returns loose dicts. This module is the one place that decides which of
them become `MentorActionProposal`s: typed, no-ops removed, nothing the server
would refuse a moment later, three at most. A dead button is worse than no
button, so every rule here is "would Apply work if they pressed it right now".

Pure: it reads the `journey` the turn already assembled and never touches a
database or a model. Proposing writes nothing (MYRO_MENTOR locks 3 and 5); the
only thing that saves is `mentor_commit`, on an explicit tap.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.services.career_target import MAX_TARGET_ROLES

logger = logging.getLogger(__name__)

MAX_PROPOSALS_PER_TURN = 3
_MAX_LIST = 10
_TITLE_CHARS = 90
_SUMMARY_CHARS = 220

Seniority = Literal["intern", "entry", "mid", "senior", "lead", "executive"]
WorkMode = Literal["remote", "hybrid", "onsite"]
UiAction = Literal["open_replace_cv", "open_dump_past", "open_tailor", "open_prep", "open_companies"]

#: Screens a ui_action may send someone to. `href` is never taken from the model
#: as written: a relative path or nothing, so a card cannot become a redirect.
_JOB_ACTIONS = frozenset({"open_tailor", "open_prep"})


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


class UiActionPayload(_Loose):
    action: UiAction
    job_id: str | None = None
    href: str | None = None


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


class UiActionCard(_Card):
    kind: Literal["ui_action"]
    payload: UiActionPayload


MentorActionProposal = Annotated[
    Union[UpdateTargets, FollowCompanies, ManageTrack, EditMasterCv, UiActionCard],
    Field(discriminator="kind"),
]
_ADAPTER: TypeAdapter[Any] = TypeAdapter(MentorActionProposal)


def parse(raw: Any) -> Any | None:
    """One card from a dict, or None when it is not one of the five kinds."""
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


def _minus(values: list[str], other: list[str]) -> list[str]:
    drop = {o.casefold() for o in other}
    return [v for v in values if v.casefold() not in drop]


def _current_titles(profile: dict[str, Any]) -> list[str]:
    from app.services import direction

    return list(direction.of(profile).titles)


def _clean_targets(p: UpdateTargetsPayload, profile: dict[str, Any]) -> UpdateTargetsPayload | None:
    titles = _current_titles(profile)
    add = _minus(_names(p.add_roles, cap=MAX_TARGET_ROLES), titles)
    remove = [t for t in _names(p.remove_roles, cap=MAX_TARGET_ROLES) if t.casefold() in {x.casefold() for x in titles}]
    cleaned = p.model_copy(update={
        "add_roles": add, "remove_roles": remove,
        "locations": _names(p.locations), "deal_breakers": _names(p.deal_breakers),
    })
    return cleaned if any((add, remove, cleaned.locations, cleaned.seniority, cleaned.work_mode, cleaned.deal_breakers)) else None


def _clean_follow(p: FollowCompaniesPayload, journey: dict[str, Any]) -> FollowCompaniesPayload | None:
    follow, unfollow = _names(p.follow), _names(p.unfollow)
    followed = (journey.get("followed_companies") or {}).get("names")
    if followed is not None:
        have = {n.casefold() for n in followed}
        follow = [n for n in follow if n.casefold() not in have]
        unfollow = [n for n in unfollow if n.casefold() in have]
    follow = _minus(follow, unfollow)
    return p.model_copy(update={"follow": follow, "unfollow": unfollow}) if (follow or unfollow) else None


def _clean_track(p: ManageTrackPayload, journey: dict[str, Any]) -> ManageTrackPayload | None:
    tracks = journey.get("tracks") or {}
    stored_ids = {t.get("id") for t in tracks.get("items") or [] if t.get("id") is not None}
    titles = _names(p.role_titles, cap=MAX_TARGET_ROLES)
    label = " ".join((p.label or "").split())[:60] or None
    if p.action == "open":
        # Never render a button the server will answer with a 409. Unknown (no
        # journey) counts as shut, as `preflight._can_open_track` does.
        if not tracks.get("can_open_another") or not label or not titles:
            return None
        return p.model_copy(update={"track_id": None, "label": label, "role_titles": titles})
    if p.track_id not in stored_ids:  # also keeps track 1, which is the profile, out of reach
        return None
    if p.action == "rename":
        return p.model_copy(update={"label": label, "role_titles": titles}) if (label or titles) else None
    return p.model_copy(update={"label": None, "role_titles": []})


def _clean_cv(p: EditMasterCvPayload) -> EditMasterCvPayload | None:
    contact = None
    if p.contact:
        given = {k: v.strip() for k, v in p.contact.model_dump().items() if isinstance(v, str) and v.strip()}
        contact = CvContact(**given) if given else None
    add_role = p.add_role
    if add_role and (not add_role.company.strip() or not add_role.role.strip()):
        add_role = None
    bullet = p.bullet_edit
    if bullet and not (bullet.new_text.strip() and bullet.company.strip() and bullet.role.strip()):
        bullet = None
    update = p.role_update
    if update and not (update.company.strip() and update.old_role.strip()
                       and any((update.new_role, update.new_dates, update.new_location))):
        update = None
    story = p.story_context if p.story_context and p.story_context.narrative.strip() else None
    cleaned = p.model_copy(update={
        "contact": contact, "role_update": update, "add_role": add_role,
        "bullet_edit": bullet, "story_context": story,
        "summary": (p.summary or "").strip() or None, "skills_line": (p.skills_line or "").strip() or None,
    })
    changes = (contact, cleaned.summary, cleaned.skills_line, update, add_role, bullet)
    # A story with nothing to change on the CV is Dump-your-past material, not a CV edit.
    return cleaned if any(changes) else None


def _clean_ui(p: UiActionPayload, journey: dict[str, Any]) -> UiActionPayload | None:
    job_id = p.job_id or (journey.get("job") or {}).get("job_id")
    if p.action in _JOB_ACTIONS and not job_id:
        return None
    href = (p.href or "").strip()
    return p.model_copy(update={"job_id": job_id, "href": href if href.startswith("/") and not href.startswith("//") else None})


def _identify(card: Any, index: int) -> Any:
    digest = hashlib.sha1(
        json.dumps([card.kind, card.payload.model_dump(mode="json")], sort_keys=True).encode()
    ).hexdigest()[:8]
    return card.model_copy(update={"id": f"m{index}-{digest}"})


def validate(raw: Any, *, journey: dict[str, Any] | None, profile: dict[str, Any]) -> list[Any]:
    """The cards a person may see this turn: at most three, every one appliable.

    `journey` is `mentor_journey.gather`'s output. A leg that could not be read is
    simply absent, and a rule that needs it stays quiet rather than guess, except
    where guessing wrong shows a dead button (opening a track).
    """
    journey = journey or {}
    has_cv = (journey.get("freshness") or {}).get("has_baseline_cv")
    out: list[Any] = []
    upload_offered = False

    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        item = {**item, "title": str(item.get("title") or "")[:_TITLE_CHARS],
                "summary": str(item.get("summary") or "")[:_SUMMARY_CHARS]}
        card = parse(item)
        if card is None or not card.title.strip():
            logger.info("metric mentor.proposal_dropped reason=unparseable kind=%s", item.get("kind"))
            continue

        cleaned: Any
        if card.kind == "update_targets":
            cleaned = _clean_targets(card.payload, profile)
        elif card.kind == "follow_companies":
            cleaned = _clean_follow(card.payload, journey)
        elif card.kind == "manage_track":
            cleaned = _clean_track(card.payload, journey)
        elif card.kind == "edit_master_cv":
            cleaned = _clean_cv(card.payload)
            if cleaned is not None and has_cv is False:
                # Nothing to edit yet. Offer the upload once instead.
                if not upload_offered:
                    upload_offered = True
                    out.append(UiActionCard(
                        kind="ui_action", title="Upload your CV",
                        summary="Add your CV first, then I can update it with you.",
                        payload=UiActionPayload(action="open_replace_cv"),
                    ))
                continue
        else:
            cleaned = _clean_ui(card.payload, journey)

        if cleaned is None:
            logger.info("metric mentor.proposal_dropped reason=no_op kind=%s", card.kind)
            continue
        out.append(card.model_copy(update={"payload": cleaned}))

    return [_identify(card, i + 1) for i, card in enumerate(out[:MAX_PROPOSALS_PER_TURN])]


__all__ = [
    "MAX_PROPOSALS_PER_TURN",
    "EditMasterCv",
    "EditMasterCvPayload",
    "FollowCompanies",
    "ManageTrack",
    "MentorActionProposal",
    "UiActionCard",
    "UpdateTargets",
    "parse",
    "validate",
]
