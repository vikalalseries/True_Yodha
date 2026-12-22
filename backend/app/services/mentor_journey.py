"""mentor_journey — what Myro knows about where this person is, at $0.

`mentor.context` hands the model the profile plus recalled facts. The journey is
the part that needs no model at all: how old the CV is, whether the top role has
moved on, what contact detail is missing, which story the person told Myro that
the CV never absorbed. Everything here is a deterministic read, so the same
numbers drive the model's context AND the free opener the drawer shows before
the first coin is spent (#79 A7).

Two rules the module holds:

* **Every leg is fail-soft.** A slow table thins the journey; it never fails the
  turn or the opener. A leg that could not be read is absent, not guessed: a CV
  read that timed out must never tell someone who has a CV to upload one.
* **No contact PII leaves.** The CV summary carries role count, company/title/
  dates and three missing-field flags — never an email, phone or LinkedIn URL.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

from app.services.concurrent_reads import run_concurrently
from app.services.cv_structured_shape import has_content

logger = logging.getLogger(__name__)

#: A CV three months old has outlived a quarter of work (#79 §3.1).
STALE_CV_MONTHS = 3
MAX_CHIPS = 3
_SNIPPET_CHARS = 160
_PRESENT = re.compile(r"\b(present|current|now|ongoing|till date)\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z][a-z0-9+#]+")
# Words a title shares with every title, so overlapping on them proves nothing.
_TITLE_NOISE = frozenset({
    "senior", "junior", "lead", "manager", "associate", "intern", "head", "executive", "analyst",
    "and", "of", "for", "the", "in", "to", "with", "or",
})
_CONTACT_FIELDS = ("email", "phone", "linkedin")
_UNREAD = object()


def _read(legs: dict[str, Callable[[], Any]]) -> dict[str, Any]:
    """One wave of reads. A leg that raised is missing from the result, so a
    caller can tell "no row" (None) from "could not look"."""

    def _soft(label: str, read: Callable[[], Any]) -> Callable[[], Any]:
        def _leg() -> Any:
            try:
                return read()
            except Exception as exc:  # noqa: BLE001 — enrichment, never the turn
                logger.info("mentor_journey: %s unavailable reason=%s", label, exc.__class__.__name__)
                return _UNREAD

        return _leg

    got = run_concurrently({k: _soft(k, read) for k, read in legs.items()}, label="mentor.journey")
    return {k: v for k, v in got.items() if v is not _UNREAD}


def _moment(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _whole_months(since: datetime, now: datetime) -> int:
    months = (now.year - since.year) * 12 + (now.month - since.month)
    if now.day < since.day:
        months -= 1
    return max(months, 0)


def _structured(baseline: dict[str, Any] | None) -> dict[str, Any] | None:
    """The parsed CV, or None when the layout was never read. An unparsed upload
    is still a CV: nothing may be called missing from it."""
    structured = (baseline or {}).get("cv_structured")
    return structured if has_content(structured) else None


def _experience(structured: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [r for r in ((structured or {}).get("experience") or []) if isinstance(r, dict)]


def _missing_contact(structured: dict[str, Any]) -> list[str]:
    contact = structured.get("contact") or {}
    return [f for f in _CONTACT_FIELDS if not str(contact.get(f) or "").strip()]


def cv_summary(baseline: dict[str, Any] | None) -> dict[str, Any] | None:
    """The master CV as the model may see it: structure, never contact values.

    None without a parsed CV; `freshness.has_baseline_cv` says which it is."""
    structured = _structured(baseline)
    if baseline is None or structured is None:
        return None
    roles = _experience(structured)
    summary_text = str(structured.get("summary") or "").strip()
    skills_line = str(structured.get("skills_line") or "")
    return {
        "created_at": baseline.get("created_at"),
        "role_count": len(roles),
        "roles": [
            {"company": r.get("company") or "", "role": r.get("role") or "", "dates": r.get("dates") or ""}
            for r in roles
        ],
        "summary_snippet": summary_text[:_SNIPPET_CHARS],
        "skills_count": len([s for s in re.split(r"[,;|•]", skills_line) if s.strip()]),
        "missing_contact_fields": _missing_contact(structured),
    }


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _pivot_proof_gap(structured: dict[str, Any], targets: list[str]) -> bool:
    """The person aims somewhere their CV does not yet speak to: none of the
    distinctive words in their target titles appear in any section of it.

    When they last set the target is not evidence. Onboarding confirms the
    direction minutes AFTER the upload, so "retargeted since the CV" was true of
    192 people on 2026-12-23, 181 of them within a day of uploading.
    """
    wanted = {w for t in targets for w in _WORD.findall(t.lower())} - _TITLE_NOISE
    if not wanted:
        return False
    sections = {k: v for k, v in structured.items() if k != "contact"}
    return not (wanted & set(_WORD.findall(" ".join(_strings(sections)).lower())))


def freshness_signals(
    baseline: dict[str, Any] | None,
    profile: dict[str, Any],
    stories: list[dict[str, Any]] | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The CV Freshness & Catch-Up Diagnostic. Pure, $0, no model.

    `stories=None` means they were not read, and the count stays None."""
    if baseline is None:
        return {
            "has_baseline_cv": False, "cv_age_months": None, "stale_cv": False,
            "current_role_drift": None, "missing_contact_fields": [],
            "unpromoted_stories_count": 0, "pivot_proof_gap": False,
        }
    now = now or datetime.now(timezone.utc)
    written = _moment(baseline.get("created_at"))
    age = _whole_months(written, now) if written else None
    stale = age is not None and age >= STALE_CV_MONTHS

    structured = _structured(baseline)
    top = (_experience(structured) or [{}])[0]
    drift = None
    if stale and _PRESENT.search(str(top.get("dates") or "")):
        drift = {"company": top.get("company") or "", "role": top.get("role") or ""}

    unpromoted = None if stories is None else sum(
        1 for s in stories
        if (created := _moment(s.get("created_at"))) is not None and written is not None and created > written
    )
    targets = [str(t) for t in (profile.get("target_role_titles") or profile.get("target_roles") or []) if t]
    return {
        "has_baseline_cv": True,
        "cv_age_months": age,
        "stale_cv": stale,
        "current_role_drift": drift,
        "missing_contact_fields": _missing_contact(structured) if structured else [],
        "unpromoted_stories_count": unpromoted,
        "pivot_proof_gap": bool(structured) and _pivot_proof_gap(structured, targets),
    }


class _Rows:
    """`tracks_for` wants a repository; the rows were already read concurrently."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def list_for_user(self, _user_id: str) -> list[dict[str, Any]]:
        return self._rows


def _core_legs(db: Any, user_id: str) -> dict[str, Callable[[], Any]]:
    from app.repositories.cv import CVVersionsRepository
    from app.repositories.job_tracks import JobTracksRepository

    return {
        "baseline": lambda: CVVersionsRepository(db).latest_baseline(user_id),
        "track_rows": lambda: JobTracksRepository(db).list_for_user(user_id),
    }


def _assemble(got: dict[str, Any], user_id: str, profile: dict[str, Any]) -> dict[str, Any]:
    from app.services import job_tracks

    journey: dict[str, Any] = {}
    if "baseline" in got:
        journey["freshness"] = freshness_signals(got["baseline"], profile, got.get("stories"))
        journey["cv"] = cv_summary(got["baseline"])
    if "track_rows" in got:
        tracks = job_tracks.tracks_for(_Rows(got["track_rows"]), user_id, profile)  # type: ignore[arg-type]
        # An unread CV is a shut gate, the same answer `/preflight` gives.
        can_open, _why = job_tracks.can_open_another(tracks, has_baseline_cv=bool(got.get("baseline")))
        journey["tracks"] = {"items": [t.to_dict() for t in tracks], "can_open_another": can_open}
    if "followed" in got:
        names = [str(r.get("company_name")) for r in got["followed"] if r.get("company_name")]
        journey["followed_companies"] = {"count": len(names), "names": names}
    if got.get("job"):
        journey["job"] = got["job"]
    return journey


def gather_for_opener(db: Any, user_id: str, profile: dict[str, Any]) -> dict[str, Any]:
    """The two reads the free first screen speaks from, and no others."""
    return _assemble(_read(_core_legs(db, user_id)), user_id, profile)


def gather(db: Any, user_id: str, profile: dict[str, Any], *, job_id: str | None = None) -> dict[str, Any]:
    """Every non-model read the Mentor needs, each leg fail-soft.

    `profile` is passed in because the caller already holds it and track 1 is
    built from it. Two waves, because the read contract allows a request three
    concurrent reads (ARCHITECTURE_READ_PATH.md §2) and this needs five.
    """
    from app.repositories.career_reservoir import CareerReservoirRepository
    from app.repositories.users import UsersRepository
    from app.services import cv_of_record

    def _job() -> dict[str, Any] | None:
        from app.repositories.jobs import JobsRepository

        card = JobsRepository(db).get_job_card(str(job_id))
        if not card:
            return None
        return {
            "job_id": job_id,
            "job_title": card.get("job_title"),
            "company_name": card.get("company_name"),
            "location": card.get("location"),
            "has_tailored_cv": cv_of_record.has_tailored_cv(db, user_id, str(job_id)),
        }

    got = _read({
        **_core_legs(db, user_id),
        "followed": lambda: UsersRepository(db).get_followed_companies(user_id),
    })
    rest: dict[str, Callable[[], Any]] = {
        "stories": lambda: CareerReservoirRepository(db).list_stories(user_id),
    }
    if job_id:
        rest["job"] = _job
    return _assemble({**got, **_read(rest)}, user_id, profile)


def opener(journey: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """`{headline, stale_cv, chips}` from the journey alone. No model, no coins."""
    fresh = journey.get("freshness")
    chips: list[dict[str, str]] = []
    targets = [str(t) for t in (profile.get("target_role_titles") or profile.get("target_roles") or []) if t]

    def chip(key: str, label: str, prompt: str) -> None:
        if len(chips) < MAX_CHIPS and all(c["key"] != key for c in chips):
            chips.append({"key": key, "label": label, "prompt": prompt})

    if fresh is None:
        fresh = {}
        headline = "What would you like to work on?"
    elif not fresh.get("has_baseline_cv"):
        headline = "Upload your CV and I can start tailoring it to the jobs you want."
    elif fresh.get("stale_cv") or fresh.get("current_role_drift"):
        months = fresh.get("cv_age_months")
        drift = fresh.get("current_role_drift") or {}
        where = f" ({drift['company']})" if drift.get("company") else ""
        headline = f"Your CV is {months} months old{where}. Spend 2 minutes catching up on what you shipped recently?"
        chip("catch_up", "Catch up my CV (2 min)", "Help me catch my CV up on what I've done recently.")
    elif fresh.get("pivot_proof_gap") and targets:
        headline = f"Your CV doesn't yet show why you fit {targets[0]}."
    elif fresh.get("missing_contact_fields"):
        headline = "Your CV is missing contact details recruiters look for."
    else:
        headline = "What would you like to work on?"

    if fresh.get("pivot_proof_gap") and targets:
        chip("bridge", f"Bridge my CV to {targets[0]}", f"Help me show on my CV that I fit {targets[0]}.")
    if fresh.get("missing_contact_fields"):
        chip("contact", "Fix missing CV details", "Help me fill in the missing details on my CV.")
    chip("targets", "Update my target roles & cities", "I want to change the roles and cities I'm targeting.")
    chip("follow", "Review my followed companies", "Help me review the companies I follow.")
    if (journey.get("tracks") or {}).get("can_open_another"):
        chip("track", "Open a 2nd job search track", "I want to open a second job search track.")

    return {"headline": headline, "stale_cv": bool(fresh.get("stale_cv")), "chips": chips}
