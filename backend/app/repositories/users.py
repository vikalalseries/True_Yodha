from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import Depends
from supabase import Client

from app.database import get_supabase_admin
from app.db_safe import safe_count, safe_profile_update, safe_read
from app.deps import get_user_db
from app.services.location_normalizer import derive_location_columns
from app.services.scoring import level_name

_IST = timezone(timedelta(hours=5, minutes=30))


def india_week_start(now: datetime | None = None) -> tuple[date, datetime]:
    """Monday 00:00:00 Asia/Kolkata (UTC+05:30) as (local_date, aware_datetime).

    Do not reuse `last_monday()`: it uses the server's clock, not India time.
    """
    current = (now or datetime.now(timezone.utc)).astimezone(_IST)
    monday = current.date() - timedelta(days=current.weekday())
    return monday, datetime(monday.year, monday.month, monday.day, 0, 0, 0, tzinfo=_IST)


# The values that define "which jobs am I asking Myro for". Order matters inside
# the lists — titles[0] is the primary role — so they compare as sequences.
_DIRECTION_KEYS = (
    "target_role_titles",
    "target_roles",
    "target_seniority",
    "target_locations",
)


def _direction_value(value: Any) -> Any:
    """Normalize for comparison: None and empty are the same absence, and a list
    keeps its order but not its whitespace."""
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    text = str(value).strip()
    return text or ()


def _sync_location_columns(payload: dict[str, Any]) -> None:
    """In-place: if a write touches location, recompute all four columns from
    the list — the one source; the singular columns are its synced copies."""
    if "target_locations" not in payload:
        return
    source = payload["target_locations"] or []
    payload.update(derive_location_columns(list(source)))


@dataclass(frozen=True)
class UserSkillRecord:
    key: str
    display_name: str
    level: int
    proficiency_title: str
    evidence_text: str | None
    description: str | None = None  # Lightcast definition from skills.description


class UsersRepository:
    def __init__(self, db: Client):
        self._db = db

    def get_profile(self, user_id: str) -> dict[str, Any] | None:
        result = (
            self._db.table("user_profiles")
            .select("*")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        return (result.data if result else None) or None

    def baseline_state(self, user_id: str) -> tuple[bool, bool]:
        """`(has_baseline, skills_confirmed)` from ONE read.

        Both facts come off the same latest baseline row, and `users.me` is
        fetched on every authed page, so asking twice would double a hop that
        every surface already pays.

        `skills_confirmed` answers "has this user EVER completed the skill
        review", not "is the newest upload reviewed". Those are different
        questions and the first version asked the wrong one: a user who
        onboarded months ago and later uploaded a fresh CV had an unconfirmed
        LATEST baseline, so the re-entry nudge told 29 fully set-up people —
        including Shivam, mid-session with 75 saved jobs — to go and confirm
        their skills. A newer unreviewed upload is not an onboarding gap.

        The nudge exists for people who have not finished setting up. Reviewing
        a re-upload is a different prompt for a different moment, and it does
        not belong in the same sentence.
        """
        rows = (
            self._db.table("cv_versions")
            .select("skills_confirmed_at")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .order("created_at", desc=True)
            .limit(60)
            .execute()
            .data
            or []
        )
        if not rows:
            return False, False
        return True, any(r.get("skills_confirmed_at") for r in rows)

    def has_baseline_cv(self, user_id: str) -> bool:
        """True iff the user owns at least one baseline cv_versions row.

        Canonical signal for the `<RequiresCV>` boundary primitive. Replaces
        the dropped `user_profiles.cv_parsed_at` column (removed in
        20260518_cv_versions_unify) — that field's absence silently broke
        the gate so every CV-uploaded user kept seeing the upload nag on
        Skills.
        """
        result = (
            self._db.table("cv_versions")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .limit(1)
            .execute()
        )
        return (result.count or 0) > 0

    def latest_cv_upload_job(self, user_id: str) -> dict[str, Any] | None:
        """Newest async CV upload job for this user (if any).

        The Job Refresh and CV Upload seams are intentionally decoupled; this
        read is only for route-level UX state (processing vs failed), not for
        scoring or matching logic.
        """
        result = (
            self._db.table("cv_upload_jobs")
            .select("id, status, error_code, created_at, finished_at")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return rows[0] if rows else None

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> bool:
        """Write a profile patch. Returns True iff it CHANGED the direction.

        Stamped here, at the single write seam, rather than at each caller:
        onboarding, the point-of-use role edit and the Career Ops preflight all
        change direction, and a caller that forgets leaves the system unable to
        tell an outstanding match run from a finished one — which is what let
        the onboarding shortlist serve the previous direction's cards.

        "Changed", not "written": re-submitting the same direction must not move
        the marker (which would strand the shortlist reading `computing` against
        a run that already covers it) and must not tell callers to force a full
        Career-Ops re-run for an identical question.
        """
        payload = dict(updates)
        _sync_location_columns(payload)
        changed = self._direction_changed(user_id, payload)
        if changed and "target_updated_at" not in payload:
            payload["target_updated_at"] = datetime.now(timezone.utc).isoformat()
        # Tolerant write: survives schema-cache lag so the profile still saves
        # if a derived location column hasn't been migrated yet (harden-first,
        # then migrate). Legacy scalar columns persist regardless.
        safe_profile_update(
            self._db.table("user_profiles"),
            payload,
            match_column="id",
            match_value=user_id,
            context="update_profile",
        )
        return changed

    def _direction_changed(self, user_id: str, payload: dict[str, Any]) -> bool:
        """Do the direction-defining values in `payload` differ from what's stored?

        Only the keys the caller actually supplied are compared, so a patch that
        never mentions direction costs one nothing — it returns before reading.
        Derived columns (career band, location countries) are excluded: they move
        as a consequence of these, so counting them would double-signal.
        """
        keys = [key for key in _DIRECTION_KEYS if key in payload]
        if not keys:
            return False
        rows = safe_read(
            self._db.table("user_profiles").select(",".join(keys)).eq("id", user_id).limit(1),
            default=[],
            context="direction_changed",
        )
        if not rows:
            return True  # no row to compare against — treat the first write as a change
        current = rows[0]
        return any(_direction_value(payload[key]) != _direction_value(current.get(key)) for key in keys)

    def list_user_skill_records(self, user_id: str) -> list[UserSkillRecord]:
        result = (
            self._db.table("user_skills")
            .select("matched_level, evidence_text, skills(taxonomy_key, display_name, description)")
            .eq("user_id", user_id)
            .execute()
        )
        records = []
        for row in result.data or []:
            if not row.get("skills"):
                continue
            skill = row["skills"]
            key = skill["taxonomy_key"]
            level = int(row["matched_level"])
            records.append(
                UserSkillRecord(
                    key=key,
                    display_name=skill.get("display_name") or key,
                    level=level,
                    proficiency_title=level_name(level),
                    evidence_text=row.get("evidence_text") or None,
                    description=skill.get("description"),
                )
            )
        return records

    def get_skill_id_by_taxonomy_key(self, taxonomy_key: str) -> int | None:
        result = (
            self._db.table("skills")
            .select("id")
            .eq("taxonomy_key", taxonomy_key)
            .maybe_single()
            .execute()
        )
        if not result or not result.data:
            return None
        return int(result.data["id"])

    def get_followed_companies(self, user_id: str) -> list[dict]:
        result = (
            self._db.table("followed_companies")
            .select("company_id, company_name, created_at")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return result.data or []

    def follow_company(self, user_id: str, company_name: str) -> dict[str, Any]:
        result = self._db.rpc("follow_company", {
            "p_user_id": user_id,
            "p_company_name": company_name,
        }).execute()
        rows = result.data or []
        if not rows:
            raise RuntimeError("Followed Company mutation returned no outcome.")
        return rows[0]

    def unfollow_company(self, user_id: str, company_name: str) -> None:
        self._db.rpc("unfollow_company", {
            "p_user_id": user_id,
            "p_company_name": company_name,
        }).execute()

    def _applications_sent_since(self, user_id: str, since_utc: str) -> int:
        return safe_count(
            self._db.table("job_applications")
            .select("job_id", count="exact")
            .eq("user_id", user_id)
            .gte("applied_at", since_utc),
            default=0,
            context="users.weekly_goal.done",
        )

    def get_weekly_goal(self, user_id: str, now: datetime | None = None) -> dict[str, Any]:
        """Return `{goal, done, week_start}` where `done` counts applied_at >= Monday 00:00 IST."""
        week_start, week_start_dt = india_week_start(now)
        since_utc = week_start_dt.astimezone(timezone.utc).isoformat()
        row = safe_read(
            self._db.table("user_profiles").select("weekly_goal").eq("id", user_id).maybe_single(),
            default={},
            context="users.weekly_goal.read",
        )
        raw_goal = row.get("weekly_goal") if isinstance(row, dict) else None
        goal = int(raw_goal) if raw_goal is not None else None
        done = self._applications_sent_since(user_id, since_utc)
        return {"goal": goal, "done": done, "week_start": week_start}

    def set_weekly_goal(
        self, user_id: str, goal: int | None, now: datetime | None = None
    ) -> dict[str, Any]:
        """Persist `user_profiles.weekly_goal` (1..20 or None) and return current week progress."""
        self._db.table("user_profiles").update({"weekly_goal": goal}).eq("id", user_id).execute()
        week_start, week_start_dt = india_week_start(now)
        since_utc = week_start_dt.astimezone(timezone.utc).isoformat()
        done = self._applications_sent_since(user_id, since_utc)
        return {"goal": goal, "done": done, "week_start": week_start}



def get_admin_users_repository(db: Client = Depends(get_supabase_admin)) -> UsersRepository:
    return UsersRepository(db)


def get_token_users_repository(db: Client = Depends(get_user_db)) -> UsersRepository:
    return UsersRepository(db)
