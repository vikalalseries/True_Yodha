"""The bell: what changed for you, and what you started (Notifications v2).

Shivam, 2026-12-23, from the GitHub-style preview: the bell has two sections.

  New          things that changed for the person, stored as `user_notifications`
               rows. Counted in the badge. One row per subject, never one per
               event: several roles they acted on that closed are one row.
  In progress  things they started and left, derived on open and never stored,
               so they can never go stale or pile up: an Apply click they have
               not answered, a CV tailored for a live role and not sent, a Prep
               room started and not finished. Never counted in the badge.

What the bell stopped showing, and why:
  * "X is gone" for a role the person never touched. The old close trigger
    pinged every auto-match: 18,278 unread rows for 284 people by 2026-12-23,
    every one in their badge. The trigger was fixed (20261223090000); here the
    read stops counting the rows it already wrote, without touching them.
  * Kinds nothing writes any more (`RETIRED_KINDS`).
  * Older copies of a running state (`LATEST_ONLY_KINDS`): the newest
    new-roles count, CV analysis or saved-jobs-off-list row is the state.

The badge is the New section's unread count from stored rows only: the poll is
cheap, and opening the bell is what pays for In progress.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from app.services.listing_liveness import is_live

#: Kinds with no writer left. Their rows stay in the table; the bell never shows them.
RETIRED_KINDS = frozenset({"collection_attention", "skill_review", "coins_returned"})
MATCH_KINDS = frozenset({"new_jobs", "fresh_matches", "followed_company_roles"})
#: Kinds that describe one running state, not separate events: the newest row is
#: the state, an older one is a number that is no longer true ("20,631 new roles").
LATEST_ONLY_KINDS = frozenset({"new_jobs", "fresh_matches", "cv_analysis", "saved_jobs_unloaded"})
GONE_KIND = "listing_vanished"
ROW_READ = 200
GONE_SHOWN = 5
IN_PROGRESS_CAP = 4
CV_READY_DAYS = 30
_STEPS = 4


@dataclass(frozen=True)
class Prefs:
    new_matches: bool = True
    submit_reminders: bool = True


@dataclass
class Entry:
    key: str
    kind: str
    title: str
    at: str
    body: str | None = None
    action_url: str | None = None
    unread: bool = False
    ids: list[int] = field(default_factory=list)
    state: str | None = None
    items: list[dict[str, str | None]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "kind": self.kind, "title": self.title, "body": self.body,
            "action_url": self.action_url, "unread": self.unread, "ids": self.ids,
            "state": self.state, "items": self.items, "at": self.at,
        }


class BellStore(Protocol):
    def recent_rows(self, user_id: str) -> list[dict[str, Any]]: ...
    def acted_job_ids(self, user_id: str, job_ids: list[str]) -> set[str]: ...
    def prefs(self, user_id: str) -> Prefs: ...
    def pending_clicks(self, user_id: str) -> list[dict[str, Any]]: ...
    def tailored(self, user_id: str) -> list[dict[str, Any]]: ...
    def applied_job_ids(self, user_id: str) -> set[str]: ...
    def rooms(self, user_id: str) -> list[dict[str, Any]]: ...
    def jobs(self, job_ids: list[str]) -> dict[str, dict[str, Any]]: ...


# ── New ─────────────────────────────────────────────────────────────────────

def new_section(rows: list[dict[str, Any]], acted: set[str], prefs: Prefs) -> list[Entry]:
    """Stored rows → one entry per subject, newest first."""
    entries: list[Entry] = []
    gone: list[dict[str, Any]] = []
    latest_seen: set[str] = set()
    for row in rows:
        kind = str(row.get("kind") or "")
        if kind in RETIRED_KINDS or (kind in MATCH_KINDS and not prefs.new_matches):
            continue
        if kind == GONE_KIND:
            if str(row.get("job_id") or "") in acted:
                gone.append(row)
            continue
        if kind in LATEST_ONLY_KINDS:
            if kind in latest_seen:
                continue
            latest_seen.add(kind)
        entries.append(_entry(row))
    if len(gone) == 1:
        entries.append(_entry(gone[0]))
    elif gone:
        entries.append(Entry(
            key="gone",
            kind=GONE_KIND,
            title=f"{len(gone)} roles you were on closed",
            body="Roles like them are still open.",
            action_url=None,
            unread=any(r.get("read_at") is None for r in gone),
            ids=[int(r["id"]) for r in gone],
            at=max(str(r.get("created_at") or "") for r in gone),
            items=[
                {"title": str(r.get("title") or ""), "action_url": r.get("action_url")}
                for r in gone[:GONE_SHOWN]
            ],
        ))
    entries.sort(key=lambda e: e.at, reverse=True)
    return entries


def _entry(row: dict[str, Any]) -> Entry:
    return Entry(
        key=f"n{row['id']}",
        kind=str(row.get("kind") or ""),
        title=str(row.get("title") or ""),
        body=row.get("body"),
        action_url=row.get("action_url") or _fallback_url(row),
        unread=row.get("read_at") is None,
        ids=[int(row["id"])],
        state=row.get("state"),
        at=str(row.get("created_at") or ""),
    )


def _fallback_url(row: dict[str, Any]) -> str | None:
    kind = row.get("kind")
    if kind == "fresh_matches":
        job_id = row.get("job_id")
        return f"/collections?jobId={job_id}" if job_id else "/market"
    if kind == "cv_analysis":
        return "/cv"
    if kind == "new_jobs":
        return "/market?search=1"
    if kind == "followed_company_roles":
        return "/companies"
    return None


# ── In progress ─────────────────────────────────────────────────────────────

def in_progress_section(
    *,
    pending: list[dict[str, Any]],
    tailored: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    applied: set[str],
    jobs: dict[str, dict[str, Any]],
    prefs: Prefs,
    now: datetime,
) -> list[Entry]:
    """What they started and left, most decisive first: an answer they owe,
    a CV ready to send, a Prep room half done."""
    out: list[Entry] = []

    if prefs.submit_reminders:
        for click in pending:
            job_id = str(click["job_id"])
            out.append(Entry(
                key=f"submit:{job_id}", kind="did_you_submit", title="Did you submit?",
                body=_role(jobs.get(job_id)), action_url=f"/collections?jobId={job_id}",
                at=str(click.get("clicked_at") or ""),
            ))

    cutoff = (now - timedelta(days=CV_READY_DAYS)).isoformat()
    asked = {e.key.split(":", 1)[1] for e in out}
    seen: set[str] = set()
    for cv in tailored:
        job_id = str(cv.get("job_id") or "")
        if not job_id or job_id in seen or job_id in applied or job_id in asked:
            continue
        seen.add(job_id)
        job = jobs.get(job_id)
        if not _live(job) or str(cv.get("created_at") or "") < cutoff:
            continue
        out.append(Entry(
            key=f"cv:{job_id}", kind="cv_ready", title="CV ready to send",
            body=_role(job), action_url=f"/cv?jobId={job_id}", at=str(cv.get("created_at") or ""),
        ))

    started = [r for r in rooms if 0 < int(r.get("pct") or 0) < 100]
    started.sort(key=lambda r: int(r.get("pct") or 0), reverse=True)
    for room in started[:1]:
        job_id = str(room["job_id"])
        step = int(room.get("current_step") or 1)
        out.append(Entry(
            key=f"prep:{job_id}", kind="prep_step", title=f"Prep step {step} of {_STEPS}",
            body=_role(jobs.get(job_id) or room), action_url=f"/preparations/{job_id}?step={step}",
            at="",
        ))
    return out[:IN_PROGRESS_CAP]


def _live(job: dict[str, Any] | None) -> bool:
    return job is not None and is_live(job)


def _role(job: dict[str, Any] | None) -> str | None:
    if not job:
        return None
    parts = [str(job.get("job_title") or "").strip(), str(job.get("company_name") or "").strip()]
    return " · ".join(p for p in parts if p) or None


# ── reads ───────────────────────────────────────────────────────────────────

def _new(store: BellStore, user_id: str, prefs: Prefs) -> list[Entry]:
    rows = store.recent_rows(user_id)
    gone_ids = sorted({
        str(r["job_id"]) for r in rows if r.get("kind") == GONE_KIND and r.get("job_id")
    })
    acted = store.acted_job_ids(user_id, gone_ids) if gone_ids else set()
    return new_section(rows, acted, prefs)


def unread(store: BellStore, user_id: str) -> int:
    """The badge: unread entries in New. Stored rows only, so the poll stays cheap."""
    return sum(1 for e in _new(store, user_id, store.prefs(user_id)) if e.unread)


def read(store: BellStore, user_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    from app.services.concurrent_reads import run_concurrently

    def _read_header() -> tuple[Prefs, list[dict[str, Any]]]:
        return store.prefs(user_id), store.recent_rows(user_id)

    def _read_activity() -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
        tailored_rows = store.tailored(user_id)
        pending_rows = store.pending_clicks(user_id)
        applied_ids = store.applied_job_ids(user_id) if tailored_rows else set()
        return tailored_rows, pending_rows, applied_ids

    wave = run_concurrently(
        {
            "header": _read_header,
            "activity": _read_activity,
            "rooms": lambda: store.rooms(user_id),
        },
        label="bell.read",
    )
    prefs, rows = wave["header"]
    tailored, raw_pending, applied = wave["activity"]
    rooms = wave["rooms"]

    gone_ids = sorted({
        str(r["job_id"]) for r in rows if r.get("kind") == GONE_KIND and r.get("job_id")
    })
    acted = store.acted_job_ids(user_id, gone_ids) if gone_ids else set()
    new = new_section(rows, acted, prefs)
    pending = raw_pending if prefs.submit_reminders else []
    job_ids = sorted(
        {str(c["job_id"]) for c in pending}
        | {str(t["job_id"]) for t in tailored if t.get("job_id")}
        | {str(r["job_id"]) for r in rooms if r.get("job_id") and not r.get("job_title")}
    )
    progress = in_progress_section(
        pending=pending,
        tailored=tailored,
        rooms=rooms,
        applied=applied,
        jobs=store.jobs(job_ids) if job_ids else {},
        prefs=prefs,
        now=now or datetime.now(timezone.utc),
    )
    return {
        "new": [e.as_dict() for e in new],
        "in_progress": [e.as_dict() for e in progress],
        "unread_count": sum(1 for e in new if e.unread),
        "prefs": {"new_matches": prefs.new_matches, "submit_reminders": prefs.submit_reminders},
    }
