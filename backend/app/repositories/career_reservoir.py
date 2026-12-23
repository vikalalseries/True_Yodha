"""career_reservoir — CRUD for the Career Story Reservoir (roles + stories).

The relational spine of the CV knowledge layer (migration 20260711h):
`career_roles` (stable role containers) → `career_stories` (STAR narratives with
metrics/skills/provenance) → `cv_points` phrasings (story_id-linked pointers).
Own-only end to end: RLS enforces `auth.uid() = user_id`; every query also
filters user_id for defence-in-depth. `safe_read` degrades pre-migration reads
to empty so nothing 500s before 20260711h lands.

The background ingest handler constructs this over the admin client (RLS bypass,
same trust model as memory_distiller) — user_id is always an explicit filter.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends
from supabase import Client

from app.database import server_writer
from app.db_safe import safe_read
from app.deps import get_user_db

# `kind` carries inflow intent, not just payload shape (migration 20260912130000).
# `note` is the user's words and is never extracted; everything here is read by
# the story extractor. `answer` was `note` until 2026-09-12, which is why the
# heal and the progress line were both blind to a failed gap answer for two
# months. Add a kind here and the CHECK constraint has to learn it too.
INFLOW_KINDS: tuple[str, ...] = ("file", "linkedin", "answer")


# A story id is 36 chars; `in_` sends them all in the URL. 60 keeps the query
# string near 2.5KB whatever the size of the reservoir behind it.
_ID_CHUNK = 60
# PostgREST's own response ceiling. It truncates in silence, so every read that
# can outgrow it pages instead of hoping.
_PAGE = 1000


def _processed_after(stamp: Any, since: datetime) -> bool:
    """True when a `processed_at` string is at or after `since`.

    Parsed, never string-compared: PostgREST has returned both `+00:00` and `Z`
    offsets for the same column, and a lexicographic test silently answers False
    for the whole window when the two spellings disagree.
    """
    if not stamp:
        return False
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment >= since


class CareerReservoirRepository:
    def __init__(self, db: Client):
        self._db = db

    def _paged(self, build: Callable[[], Any], context: str) -> list[dict[str, Any]]:
        """Read a query to exhaustion, `_PAGE` rows at a time."""
        rows: list[dict[str, Any]] = []
        while True:
            page = safe_read(
                build().range(len(rows), len(rows) + _PAGE - 1), default=[], context=context,
            ) or []
            rows.extend(page)
            if len(page) < _PAGE:
                return rows

    # ── roles ────────────────────────────────────────────────────────────────

    def list_roles(self, user_id: str) -> list[dict[str, Any]]:
        # Paged, and `id` is the tiebreak: `created_at` is not unique, and a
        # non-unique sort key lets PostgREST hand back the same row twice across
        # page boundaries while skipping another. Live max is 97 roles for one
        # user — a third of the way to nothing, but the forward pass is about to
        # bank 393 more people through this read.
        return self._paged(
            lambda: self._db.table("career_roles")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=False)
            .order("id"),
            "career_roles_list",
        )

    def add_role(self, user_id: str, role: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "user_id": user_id,
            "company": role.get("company") or "",
            "title": role.get("title") or "",
            "location": role.get("location") or "",
            "date_label": role.get("date_label") or "",
            "kind": role.get("kind") or "work",
            "source": role.get("source") or "ingest",
        }
        result = self._db.table("career_roles").insert(payload).execute()
        return (result.data or [{}])[0]

    def update_role(self, user_id: str, role_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        result = (
            self._db.table("career_roles")
            .update(updates)
            .eq("user_id", user_id)
            .eq("id", role_id)
            .execute()
        )
        return (result.data or [None])[0]

    # ── stories ──────────────────────────────────────────────────────────────

    def list_stories(self, user_id: str, *, include_archived: bool = False) -> list[dict[str, Any]]:
        def build() -> Any:
            query = self._db.table("career_stories").select("*").eq("user_id", user_id)
            if not include_archived:
                query = query.eq("status", "active")
            return query.order("created_at", desc=False).order("id")

        # `story_pointers` below pages because a dropped pointer is a CV bullet
        # that vanishes. This is that read's PARENT: a story truncated here takes
        # its pointers with it, and nothing says so. Live max is 153 active
        # stories for one user, from 50 inflows.
        return self._paged(build, "career_stories_list")

    def add_story(self, user_id: str, story: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "user_id": user_id,
            "role_id": story.get("role_id"),
            "kind": story.get("kind") or "project",
            "title": story.get("title") or "",
            "narrative": story.get("narrative") or {},
            "metrics": story.get("metrics") or [],
            "skills": story.get("skills") or [],
            "audience_tags": story.get("audience_tags") or [],
            "source": story.get("source") or "ingest",
            "inflow_ids": story.get("inflow_ids") or [],
        }
        result = self._db.table("career_stories").insert(payload).execute()
        return (result.data or [{}])[0]

    def update_story(self, user_id: str, story_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        result = (
            self._db.table("career_stories")
            .update(updates)
            .eq("user_id", user_id)
            .eq("id", story_id)
            .execute()
        )
        return (result.data or [None])[0]

    def set_story_embedding(self, user_id: str, story_id: str, vector_literal: str) -> None:
        self._db.table("career_stories").update({"embedding": vector_literal}).eq(
            "user_id", user_id
        ).eq("id", story_id).execute()

    def users_with_unembedded_stories(
        self, limit: int = 50, exclude: frozenset[str] = frozenset()
    ) -> list[str]:
        """Every user holding at least one active story with no vector — the
        cross-user half of `stories_missing_embedding`, for the sweep. Admin
        client only: a token-scoped caller sees just itself. `exclude` drops
        users before the limit applies (a handful of ids: Myro's own accounts)."""
        query = (
            self._db.table("career_stories")
            .select("user_id")
            .eq("status", "active")
            .is_("embedding", "null")
        )
        if exclude:
            query = query.not_.in_("user_id", sorted(exclude))
        rows = safe_read(
            query.limit(limit),
            default=[],
            context="career_stories_unembedded_users",
        )
        seen: list[str] = []
        for row in rows:
            uid = str(row.get("user_id") or "")
            if uid and uid not in seen:
                seen.append(uid)
        return seen

    def stories_missing_embedding(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """Active stories the ingest path stored WITHOUT a vector (embed is
        best-effort there) — invisible to every recall/coverage consumer until
        backfilled. Verified live 2026-07-16: a banked gap answer shipped
        embedding-less, so its requirement read "Missing" forever."""
        return safe_read(
            self._db.table("career_stories")
            .select("id, title, narrative")
            .eq("user_id", user_id)
            .eq("status", "active")
            .is_("embedding", "null")
            .limit(limit),
            default=[],
            context="career_stories_missing_embedding",
        )

    def story_embeddings(self, user_id: str) -> list[dict[str, Any]]:
        """(id, embedding) of active stories that HAVE an embedding — the in-Python
        dedup candidate set (user story counts are small; no ANN RPC needed)."""
        # A truncated candidate set does not fail — it silently stops proposing
        # the folds whose stories fell off the end, so a duplicate the judge would
        # have caught simply never comes up again.
        return self._paged(
            lambda: self._db.table("career_stories")
            .select("id, embedding")
            .eq("user_id", user_id)
            .eq("status", "active")
            .not_.is_("embedding", "null")
            .order("id"),
            "career_stories_embeddings",
        )

    # ── story-linked pointers (cv_points) ────────────────────────────────────

    def add_story_pointer(
        self, user_id: str, story_id: str, *, point_key: str, section: str, text: str,
        ordering: float, is_canonical: bool = True,
    ) -> dict[str, Any]:
        result = (
            self._db.table("cv_points")
            .insert({
                "user_id": user_id,
                "point_key": point_key,
                "story_id": story_id,
                "role_anchor": f"story:{story_id}",
                "section": section,
                "text": text,
                "source": "manual",
                "is_canonical": is_canonical,
                "ordering": ordering,
            })
            .execute()
        )
        return (result.data or [{}])[0]

    def story_pointers(self, user_id: str, story_ids: list[str]) -> list[dict[str, Any]]:
        """Every active phrasing of the given stories, whole.

        Two silent ceilings sit on the naive one-shot version of this, and a
        growing reservoir walks into both:

        * the id list travels in the URL, so `in_` over every story is a URL
          that gets longer with the user's career — 171 stories is already
          ~6.6KB and a typical proxy stops at 8KB;
        * PostgREST caps a response at 1000 rows and says nothing, so a reservoir
          past ~1000 phrasings would quietly lose the tail. Losing pointers is
          not a slow read, it is a CV with bullets missing.

        So the ids go in bounded chunks and every chunk is paged to exhaustion.
        """
        if not story_ids:
            return []
        rows: list[dict[str, Any]] = []
        for start in range(0, len(story_ids), _ID_CHUNK):
            chunk = story_ids[start:start + _ID_CHUNK]
            rows.extend(self._paged(
                lambda c=chunk: self._db.table("cv_points")
                .select("id, story_id, point_key, text, is_canonical, status, ordering")
                .eq("user_id", user_id)
                .in_("story_id", c)
                .eq("status", "active")
                .order("id"),
                "career_story_pointers",
            ))
        return rows

    # ── inflow ledger (cv_dump_entries processing state) ─────────────────────

    def pending_entries(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        return safe_read(
            self._db.table("cv_dump_entries")
            .select("id, text, kind, payload, source, created_at")
            .eq("user_id", user_id)
            .in_("kind", list(INFLOW_KINDS))
            .is_("processed_at", "null")
            .order("created_at", desc=False)
            .limit(limit),
            default=[],
            context="career_pending_entries",
        )

    def stale_pending_inflows(
        self, older_than_iso: str, limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Every user's pending inflow older than a cutoff — the sweep's work set.

        The ONE cross-user read in this repository, and admin-client only: the
        sweep has no user to scope to, which is the whole point of it. It selects
        ids and the shape metadata it must carry forward, never `text`, so a scan
        over everyone's inflows carries nobody's words; the ingest handler
        re-reads each entry under its own user_id filter.
        """
        return safe_read(
            self._db.table("cv_dump_entries")
            .select("id, user_id, payload, created_at")
            .in_("kind", list(INFLOW_KINDS))
            .is_("processed_at", "null")
            .lt("created_at", older_than_iso)
            .order("created_at", desc=False)
            .limit(limit),
            default=[],
            context="career_stale_pending_inflows",
        )

    def get_entry(self, user_id: str, entry_id: str) -> dict[str, Any] | None:
        return safe_read(
            self._db.table("cv_dump_entries")
            .select("id, text, kind, payload, source, processed_at, created_at")
            .eq("user_id", user_id)
            .eq("id", entry_id)
            .maybe_single(),
            default=None,
            context="career_get_entry",
        )

    def mark_processed(self, user_id: str, entry_id: str, story_ids: list[str]) -> None:
        self._db.table("cv_dump_entries").update(
            {"processed_at": "now()", "derived_story_ids": story_ids}
        ).eq("user_id", user_id).eq("id", entry_id).execute()

    def set_entry_payload(self, user_id: str, entry_id: str, payload: dict[str, Any]) -> None:
        """Replace an entry's shape metadata, leaving its processing state alone.
        The sweep's attempt counter lives here so a poison entry is bounded by a
        number on the row itself, not by a per-process memory that a redeploy
        resets to zero."""
        self._db.table("cv_dump_entries").update({"payload": payload}).eq(
            "user_id", user_id
        ).eq("id", entry_id).execute()

    def mark_skipped(self, user_id: str, entry_id: str, payload: dict[str, Any] | None, reason: str) -> None:
        """Close an entry WITHOUT extraction, recording why in its payload —
        a guarded skip must stay queryable, never silent."""
        self._db.table("cv_dump_entries").update(
            {
                "processed_at": "now()",
                "derived_story_ids": [],
                "payload": {**(payload or {}), "skip_reason": reason},
            }
        ).eq("user_id", user_id).eq("id", entry_id).execute()

    # ── role-merge verdicts (#38) ────────────────────────────────────────────

    def merge_proposals(self, user_id: str) -> list[dict[str, Any]]:
        """Judge-proposed pairs awaiting the user's ruling (Stories-tab cards)."""
        return safe_read(
            self._db.table("role_merge_verdicts")
            .select("role_a, role_b")
            .eq("user_id", user_id)
            .eq("verdict", "proposed"),
            default=[],
            context="role_merge_proposals",
        )

    def recent_auto_folds(self, user_id: str, days: int = 7) -> int:
        """Auto-folded pairs in the last N days — the visible 'Tidied N duplicate
        roles' receipt (no silent mutation)."""
        from datetime import datetime, timedelta, timezone

        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        rows = safe_read(
            self._db.table("role_merge_verdicts")
            .select("id")
            .eq("user_id", user_id)
            .eq("verdict", "auto_folded")
            .gte("created_at", since),
            default=[],
            context="role_merge_recent_folds",
        )
        return len(rows)

    def record_merge_verdict(
        self, user_id: str, role_a: str, role_b: str, verdict: str, decided_by: str,
    ) -> None:
        a, b = (role_a, role_b) if role_a < role_b else (role_b, role_a)
        server_writer(self._db).table("role_merge_verdicts").upsert(
            {"user_id": user_id, "role_a": a, "role_b": b, "verdict": verdict, "decided_by": decided_by},
            on_conflict="user_id,role_a,role_b",
        ).execute()

    def ingest_status(self, user_id: str) -> dict[str, Any]:
        """Pending vs processed inflow counts, plus the stories a banked answer is
        still on its way into.

        `payload` rides the same read rather than a second one: these rows are
        already being scanned to count them, and the payload of an inflow is a
        handful of ids. `awaiting_upgrade` is what stops the completion queue
        (#13 L3) asking a question whose answer is sitting in the ingest — the
        one way that surface could ask twice, and the reason it is resolved from
        the ledger rather than from a client that does not survive a reload.
        """
        # Two invariants ride on this count, and both fail SILENTLY on a
        # truncated read: the Stories tab stops polling when `pending` reads 0
        # while an ingest is still running, and a lost `awaiting_upgrade` id lets
        # the completion queue re-ask a question whose answer is mid-ingest —
        # the one way #13 L3's "never asked twice" can break.
        rows = self._paged(
            lambda: self._db.table("cv_dump_entries")
            .select("id, processed_at, payload")
            .eq("user_id", user_id)
            .in_("kind", list(INFLOW_KINDS))
            .order("id"),
            "career_ingest_status",
        )
        pending = [r for r in rows if not r.get("processed_at")]
        awaiting = {
            str((r.get("payload") or {}).get("upgrades_story_id") or "")
            for r in pending
        }
        awaiting.discard("")
        return {
            "pending": len(pending),
            "processed": len(rows) - len(pending),
            "awaiting_upgrade": awaiting,
        }

    def forward_pass_status(
        self, user_id: str, *, since: datetime,
    ) -> dict[str, Any]:
        """What the CV view needs to say "Myro is updating your CV", and nothing more.

        Deliberately NOT `ingest_status`. That read carries every inflow payload
        so the completion queue can resolve `awaiting_upgrade`, and it is paid on
        `/cv/reservoir/profile` — a read that already loads every story, every
        pointer and every role. This one rides the DEFAULT `/cv` view, which is
        the busiest authed read on the platform, so it selects three columns and
        derives two booleans from them.

        `banked_recently` is why a reload does not lose the moment. The panel
        appears while an ingest is in flight; without this the user who refreshes
        thirty seconds later sees their CV and no sign that anything happened.
        A `file` inflow processed inside the window IS that sign, and it expires
        on its own — no flag, no column, nothing to drift.

        Any `file` inflow counts, not just the forward pass's own: a user who
        dumped a CV by hand has done the same thing by a different door and has
        the same questions waiting.
        """
        rows = self._paged(
            lambda: self._db.table("cv_dump_entries")
            .select("id, kind, processed_at")
            .eq("user_id", user_id)
            .in_("kind", list(INFLOW_KINDS))
            .order("id"),
            "career_forward_pass_status",
        )
        pending = sum(1 for r in rows if not r.get("processed_at"))
        banked_recently = any(
            r.get("kind") == "file" and _processed_after(r.get("processed_at"), since)
            for r in rows
        )
        return {"pending": pending, "banked_recently": banked_recently}

    # ── the completion queue's one piece of stored state (#13 L3) ────────────

    def set_completion_declined(
        self, user_id: str, story_id: str, declined: bool,
    ) -> dict[str, Any] | None:
        """"There is no number for this one." ADR-0016 forbids inventing the
        number a bullet is missing, so this has to be an answer the user can
        actually give — otherwise the queue never reaches zero."""
        stamp = datetime.now(timezone.utc).isoformat() if declined else None
        result = (
            self._db.table("career_stories")
            .update({"completion_declined_at": stamp})
            .eq("user_id", user_id)
            .eq("id", story_id)
            .execute()
        )
        return (result.data or [None])[0]

    def clear_completion_declines(self, user_id: str) -> int:
        """Ask me again — every bullet the user set aside comes back."""
        result = (
            self._db.table("career_stories")
            .update({"completion_declined_at": None})
            .eq("user_id", user_id)
            .not_.is_("completion_declined_at", "null")
            .execute()
        )
        return len(result.data or [])


def get_career_reservoir_repository(db: Client = Depends(get_user_db)) -> CareerReservoirRepository:
    return CareerReservoirRepository(db)
