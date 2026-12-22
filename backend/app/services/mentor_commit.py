"""mentor_commit — the one place a confirmed Mentor card becomes a saved change.

`POST /mentor/converse` only ever proposes. A person taps Apply on a card and the
card comes back here, where each kind is handed to the module that already owns
that write:

    update_targets    -> targeting_write.apply
    follow_companies  -> followed_companies (unfollow first, then follow)
    manage_track      -> job_tracks.open_track / rename_track / close_track
    edit_master_cv    -> a new immutable baseline revision (SE1), then the story
                         and memory it came from (A6)

Nothing here re-implements a rule those modules hold. The card is not trusted
either: the gate for a track, the match for a role and the shape of a CV are
checked again here, because the client could be stale or the card could have
been edited on the way back.

Commit costs 0 coins. Anything inside a delegate that prices itself bills there.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import HTTPException

from app.services import (
    background,
    cv_compose,
    cv_skill_edit,
    direction,
    followed_companies,
    job_tracks,
    mentor_cv_edit,
    mentor_proposals,
    targeting_write,
)
from app.services.career_target import MAX_TARGET_ROLES

logger = logging.getLogger(__name__)

#: Scopes the client should refetch after each kind (#79 §3.2).
SCOPES: dict[str, list[str]] = {
    "update_targets": ["profile", "market", "tracks"],
    "follow_companies": ["followedCompanies", "market", "coins"],
    "manage_track": ["tracks", "market"],
    "edit_master_cv": [
        "cvVersions", "cvStructured", "scores", "careerReservoirProfile", "userMemory", "personaCanvas",
    ],
}


class CommitError(Exception):
    """A card that cannot be applied. `status` is the HTTP code, `detail` is for the person."""

    def __init__(self, detail: str, status: int = 409) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


@dataclass
class Seams:
    """Everything a commit touches, handed in so a test can swap each one.

    `schedule(fn, *args)` runs work after the response (FastAPI's BackgroundTasks)."""

    users_repo: Any
    cv_repo: Any
    tracks_repo: Any
    reservoir_repo: Any
    memory_repo: Any
    schedule: Callable[..., None]


@dataclass
class CommitResult:
    applied: bool
    summary: str
    new_coin_balance: int | None = None
    invalidated_scopes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def commit(proposal: Any, user_id: str, seams: Seams) -> CommitResult:
    """Apply one confirmed card. Raises `CommitError` when it cannot be."""
    if proposal.kind == "update_targets":
        return _update_targets(proposal.payload, user_id, seams)
    if proposal.kind == "follow_companies":
        return _follow_companies(proposal.payload, user_id, seams)
    if proposal.kind == "manage_track":
        return _manage_track(proposal.payload, user_id, seams)
    if proposal.kind == "edit_master_cv":
        return _edit_master_cv(proposal.payload, user_id, seams)
    # A ui_action opens a screen on the client. There is nothing to save.
    raise CommitError("That card opens a screen; there is nothing to apply.", status=422)


def _done(kind: str, summary: str, *, warnings: list[str] | None = None, balance: int | None = None) -> CommitResult:
    return CommitResult(
        applied=True, summary=summary, new_coin_balance=balance,
        invalidated_scopes=list(SCOPES[kind]), warnings=warnings or [],
    )


# ── targets ──────────────────────────────────────────────────────────────────


def _update_targets(p: mentor_proposals.UpdateTargetsPayload, user_id: str, seams: Seams) -> CommitResult:
    profile = seams.users_repo.get_profile(user_id) or {}
    patch: dict[str, Any] = {}
    parts: list[str] = []

    if p.add_roles or p.remove_roles:
        gone = {r.casefold() for r in p.remove_roles}
        kept = [t for t in direction.of(profile).titles if t.casefold() not in gone]
        titles = mentor_proposals._names([*kept, *p.add_roles], cap=MAX_TARGET_ROLES)
        patch["target_role_titles"] = titles
        parts.append("roles: " + ", ".join(titles))
    if p.locations:
        patch["target_locations"] = p.locations
        parts.append("locations: " + ", ".join(p.locations))
    if p.seniority:
        patch["target_seniority"] = p.seniority
        parts.append(f"seniority: {p.seniority}")
    if p.deal_breakers:
        patch["deal_breakers"] = mentor_proposals._names(
            [*(profile.get("deal_breakers") or []), *p.deal_breakers]
        )
        parts.append("won't take: " + ", ".join(p.deal_breakers))

    warnings: list[str] = []
    if patch:
        targeting_write.apply(seams.users_repo, user_id, patch)
    if p.work_mode:
        # Work mode has no profile column; it is a lean, kept beside the others
        # rather than replacing them.
        try:
            seams.memory_repo.add(user_id, kind="preference", text=f"{p.work_mode} work")
            parts.append(f"work mode: {p.work_mode}")
        except Exception as exc:  # noqa: BLE001 — the direction above is already saved
            logger.info("mentor_commit: work mode not saved reason=%s", exc.__class__.__name__)
            warnings.append("I couldn't save your work-mode preference.")
    if not parts and not warnings:
        raise CommitError("Nothing to change.", status=422)
    return _done("update_targets", "Updated " + "; ".join(parts) + "." if parts else "Updated.", warnings=warnings)


# ── followed companies ───────────────────────────────────────────────────────


def _follow_companies(p: mentor_proposals.FollowCompaniesPayload, user_id: str, seams: Seams) -> CommitResult:
    """Unfollow first. Freeing the slots before taking new ones is what lets a
    six-for-six swap stay inside the free follow window."""
    warnings: list[str] = []
    unfollowed: list[str] = []
    followed: list[str] = []

    for name in p.unfollow:
        try:
            followed_companies.unfollow_company(seams.users_repo, user_id, name)
            unfollowed.append(name)
        except Exception as exc:  # noqa: BLE001 — one failure must not strand the rest
            warnings.append(f"Couldn't unfollow {name}.")
            logger.info("mentor_commit: unfollow failed reason=%s", exc.__class__.__name__)
    for name in p.follow:
        try:
            receipt = followed_companies.follow_company(seams.users_repo, user_id, name)
            followed.append(receipt["company_name"])
        except HTTPException as exc:
            warnings.append(f"Couldn't follow {name}: {exc.detail}")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Couldn't follow {name}.")
            logger.info("mentor_commit: follow failed reason=%s", exc.__class__.__name__)

    if not (followed or unfollowed):
        raise CommitError(warnings[0] if warnings else "Nothing to change.", status=409)

    _invalidate_pile(seams, user_id)
    bits = []
    if followed:
        bits.append("Following " + ", ".join(followed))
    if unfollowed:
        bits.append(("unfollowed " if followed else "Unfollowed ") + ", ".join(unfollowed))
    profile = seams.users_repo.get_profile(user_id) or {}
    balance = profile.get("coin_balance")
    return _done(
        "follow_companies", "; ".join(bits) + ".", warnings=warnings,
        balance=int(balance) if isinstance(balance, (int, float)) else None,
    )


def _invalidate_pile(seams: Seams, user_id: str) -> None:
    try:
        from app.services.matching import pile

        pile.invalidate(getattr(seams.users_repo, "_db", None), user_id, all_tracks=True)
    except Exception as exc:  # noqa: BLE001 — the follow is saved; the feed catches up on its own
        logger.info("mentor_commit: pile invalidate failed reason=%s", exc.__class__.__name__)


# ── tracks ───────────────────────────────────────────────────────────────────


def _manage_track(p: mentor_proposals.ManageTrackPayload, user_id: str, seams: Seams) -> CommitResult:
    repo = seams.tracks_repo
    if p.action == "open":
        if not p.label or not p.role_titles:
            raise CommitError("A search needs a name and at least one role.", status=422)
        profile = seams.users_repo.get_profile(user_id) or {}
        try:
            job_tracks.open_track(
                repo, user_id, profile, label=p.label, role_titles=p.role_titles,
                has_baseline_cv=seams.cv_repo.has_baseline(user_id),
            )
        except job_tracks.TrackNotOpenable as exc:
            raise CommitError(str(exc)) from exc
        return _done("manage_track", f"Opened a new search: {p.label}.")

    if p.track_id is None:
        raise CommitError("Which search?", status=422)
    if p.action == "rename":
        if not job_tracks.rename_track(repo, user_id, p.track_id, label=p.label, role_titles=p.role_titles or None):
            raise CommitError("No such search.", status=404)
        return _done("manage_track", "Updated your search.")
    if not job_tracks.close_track(repo, user_id, p.track_id):
        raise CommitError("No such search.", status=404)
    return _done("manage_track", "Closed that search.")


# ── master CV ────────────────────────────────────────────────────────────────


def _edit_master_cv(p: mentor_proposals.EditMasterCvPayload, user_id: str, seams: Seams) -> CommitResult:
    from app.repositories.cv import CVVersionWriteSpec

    baseline = seams.cv_repo.latest_baseline(user_id)
    if baseline is None:
        raise CommitError("Upload your CV first.", status=409)

    try:
        new_structured, changes = mentor_cv_edit.apply(baseline.get("cv_structured") or {}, p)
    except mentor_cv_edit.CvPatchError as exc:
        raise CommitError(str(exc), status=409) from exc
    if not changes:
        return CommitResult(
            applied=False, summary="That's already on your CV.", invalidated_scopes=[],
        )

    # The repository validates the shape on the way in (R-CV1) and refuses a
    # payload that would leave an empty CV. Each revision is a new baseline row;
    # the old one stays as it was (SE1).
    body_text = cv_skill_edit.render_baseline_text(
        new_structured, previous_body_text=baseline.get("body_text") or ""
    )
    next_n = seams.cv_repo.next_user_version_number(user_id)
    created = seams.cv_repo.create(user_id, CVVersionWriteSpec(
        kind="baseline_upload", job_id=None, parent_version_id=None,
        body_text=body_text, cv_structured=new_structured,
        title="Master CV · Mentor update",
        snapshot_hash=cv_compose.item_id("mentor_edit", next_n, body_text),
        confidence_label="user-edited",
    ))
    background.enqueue(
        background.LANE_BULK, "skill_retag",
        payload={"user_id": user_id, "baseline_id": created["id"], "new_body_text": body_text},
        correlation_id=str(created["id"]),
    )

    warnings = _dual_save(p, user_id, seams)
    return _done(
        "edit_master_cv", "Updated your master CV: " + ", ".join(changes) + ".", warnings=warnings,
    )


def _story_from(p: mentor_proposals.EditMasterCvPayload) -> tuple[str, str, str | None] | None:
    """`(title, narrative, result)` for what this edit says they did, or None.

    The person's own words when the card carried them. Otherwise the new role or
    bullet itself, so a promotion typed into Mentor is not lost to the reservoir."""
    if p.story_context:
        s = p.story_context
        return s.title.strip(), s.narrative.strip(), (s.result or "").strip() or None
    if p.add_role:
        a = p.add_role
        return f"{a.role} at {a.company}", " ".join(a.bullets) or f"{a.role} at {a.company}, {a.dates}", None
    if p.bullet_edit:
        b = p.bullet_edit
        return f"{b.role} at {b.company}", b.new_text.strip(), None
    return None


def _dual_save(p: mentor_proposals.EditMasterCvPayload, user_id: str, seams: Seams) -> list[str]:
    """A6: what they told Mentor also goes to Dump your past and to what Myro
    knows about them. The CV is already saved, so a failure here is a warning."""
    story = _story_from(p)
    if story is None:
        return []
    title, narrative, result = story
    warnings: list[str] = []
    try:
        existing = {s.get("title", "").strip().casefold() for s in seams.reservoir_repo.list_stories(user_id)}
        if title.casefold() not in existing:
            seams.reservoir_repo.add_story(user_id, {
                "kind": "achievement", "title": title[:200],
                "narrative": {"action": narrative, **({"result": result} if result else {})},
                "source": "manual",
            })
    except Exception as exc:  # noqa: BLE001
        logger.info("mentor_commit: story save failed reason=%s", exc.__class__.__name__)
        warnings.append("Saved to your CV, but not to Dump your past.")

    from app.services import mentor_learn, persona_synthesis

    seams.schedule(mentor_learn.learn_from_turn, user_id, narrative, "cv")
    seams.schedule(persona_synthesis.maybe_synthesize, user_id)
    return warnings
