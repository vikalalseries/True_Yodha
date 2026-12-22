"""The bell's reads (`services/bell.py` holds the rules; this only fetches).

Owner reads go through the person's token client, so RLS scopes every row to
them, and every query also names the user (defence in depth). Two reads need the
service client: the job titles behind a click or a CV (a closed listing is hidden
from a user's token), and the preference write.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from supabase import Client

from app.db_safe import safe_read
from app.services.bell import ROW_READ, Prefs
from app.services.collections import PENDING_INTENT_AFTER, PENDING_INTENT_FOR
from app.services.new_inventory_projection import reconcile_new_inventory

_IN_CHUNK = 100  # ids per `in_` read: a URL-length bound
_PENDING_SHOWN = 3
_TAILORED_READ = 20


def _chunks(ids: list[str]) -> list[list[str]]:
    return [ids[i:i + _IN_CHUNK] for i in range(0, len(ids), _IN_CHUNK)]


class SupabaseBellStore:
    def __init__(
        self,
        db: Client,
        admin_db: Client,
        *,
        jobs_repo: Any | None = None,
        reconcile: bool = True,
    ) -> None:
        self._db = db
        self._admin = admin_db
        self._jobs_repo = jobs_repo
        # The badge poll skips re-deriving the new-roles count (`count_new_jobs_for_user`,
        # a slow read); opening the bell pays for it.
        self._reconcile = reconcile

    def recent_rows(self, user_id: str) -> list[dict[str, Any]]:
        rows = safe_read(
            self._db.table("user_notifications")
            .select("id, kind, title, body, job_id, source_id, action_url, state, match_count, read_at, created_at")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(ROW_READ),
            default=[],
            context="bell.recent_rows",
        ) or []
        if self._reconcile:
            return reconcile_new_inventory(self._db, self._admin, user_id, list(rows))
        return list(rows)

    def acted_job_ids(self, user_id: str, job_ids: list[str]) -> set[str]:
        """Of these jobs, the ones the person saved, tailored a CV for or clicked Apply on."""
        acted: set[str] = set()
        for chunk in _chunks(job_ids):
            for table in ("job_applications", "cv_versions", "job_apply_intents"):
                rows = self._db.table(table).select("job_id").eq("user_id", user_id).in_("job_id", chunk).execute().data or []
                acted |= {str(r["job_id"]) for r in rows if r.get("job_id")}
        return acted

    def prefs(self, user_id: str) -> Prefs:
        rows = safe_read(
            self._db.table("user_profiles")
            .select("notify_new_matches, notify_submit_reminders")
            .eq("id", user_id)
            .limit(1),
            default=[],
            context="bell.prefs",
        ) or []
        row = rows[0] if rows else {}
        return Prefs(
            new_matches=row.get("notify_new_matches") is not False,
            submit_reminders=row.get("notify_submit_reminders") is not False,
        )

    def save_prefs(self, user_id: str, changes: dict[str, bool]) -> None:
        columns = {"new_matches": "notify_new_matches", "submit_reminders": "notify_submit_reminders"}
        patch = {columns[key]: bool(value) for key, value in changes.items() if key in columns}
        if patch:
            self._admin.table("user_profiles").update(patch).eq("id", user_id).execute()

    def pending_clicks(self, user_id: str) -> list[dict[str, Any]]:
        """Apply clicks still owed an answer: the same window Collections asks in,
        never a click on a listing that has since closed."""
        now = datetime.now(timezone.utc)
        rows = (
            self._db.table("job_apply_intents")
            .select("job_id, clicked_at")
            .eq("user_id", user_id)
            .is_("answered_at", "null")
            .is_("listing_closed_at", "null")
            .gte("clicked_at", (now - PENDING_INTENT_FOR).isoformat())
            .lte("clicked_at", (now - PENDING_INTENT_AFTER).isoformat())
            .order("clicked_at", desc=True)
            .limit(20)
            .execute()
            .data
            or []
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            if row.get("job_id") and all(o["job_id"] != row["job_id"] for o in out):
                out.append(row)
        return out[:_PENDING_SHOWN]

    def tailored(self, user_id: str) -> list[dict[str, Any]]:
        return (
            self._db.table("cv_versions")
            .select("job_id, created_at")
            .eq("user_id", user_id)
            .not_.is_("job_id", "null")
            .order("created_at", desc=True)
            .limit(_TAILORED_READ)
            .execute()
            .data
            or []
        )

    def applied_job_ids(self, user_id: str) -> set[str]:
        rows = (
            self._db.table("job_applications")
            .select("job_id, status, applied_at")
            .eq("user_id", user_id)
            .execute()
            .data
            or []
        )
        return {
            str(r["job_id"]) for r in rows
            if r.get("job_id") and (r.get("applied_at") or str(r.get("status") or "saved") != "saved")
        }

    def rooms(self, user_id: str) -> list[dict[str, Any]]:
        if self._jobs_repo is None:
            return []
        from app.services.prep_ladder_read import assemble

        return list(assemble(self._jobs_repo, user_id).get("rooms") or [])

    def jobs(self, job_ids: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(job_ids):
            rows = (
                self._admin.table("jobs")
                .select("job_id, job_title, company_name, is_active, listing_confidence")
                .in_("job_id", chunk)
                .execute()
                .data
                or []
            )
            out |= {str(r["job_id"]): r for r in rows}
        return out
