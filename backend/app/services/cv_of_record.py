"""Which CV went out with an application.

There have always been two ways to apply, and only one of them remembered
anything. The CV builder's Apply button froze a snapshot; marking a job
`applied` in the tracker — the path people actually use — froze nothing. The
result on prod: 67 users have moved a job past `saved` and **3** have an
application attempt on record.

Everything downstream of "which CV did they send" was thin because of it: the
prep room's "CV they have" line, the applied-CV version history, and the ₹99
plan's whole premise that there is a CV worth reading against a job.

The evidence rule is inherited from the builder, which states it exactly right:
*opening an external page is an attempt, never proof that this CV was
submitted.* Only an explicit act of the user's freezes an artifact. Marking a
job `applied` is that act — it is the user saying they did it — so this records
on that transition and on no other.

The two paths do NOT produce equally strong evidence, and the row says which it
is. A builder snapshot is the exact rendered CV the user pressed Apply on. This
one is the CV they had at the moment they said they applied. Both are useful;
conflating them would be the quiet kind of lie.
"""
from __future__ import annotations

import logging
from typing import Any

from app.database import get_supabase_admin
from app.repositories.cv import CVVersionsRepository

logger = logging.getLogger(__name__)

#: How the row came to exist. The builder path leaves no marker (its rows
#: predate this and are the stronger evidence by construction), so absence means
#: "captured at Apply".
CAPTURE_STATUS_CHANGE = "status_change"


def has_tailored_cv(db: Any, user_id: str, job_id: str) -> bool:
    """Has this person written a CV for this opening? The Main CV does not count."""
    rows = (
        db.table("cv_versions")
        .select("id")
        .eq("user_id", user_id)
        .eq("job_id", job_id)
        .neq("kind", "baseline_upload")
        .limit(1)
        .execute()
        .data
        or []
    )
    return bool(rows)


def sent_version(db: Any, user_id: str, job_id: str) -> dict[str, Any] | None:
    """The CV an application to this job sends: this job's document (ADR-0025),
    else the Main CV, else None. `cvOfRecordFor` is the client's copy.

    Never "the newest CV they have": that can be the one written for another
    company, and a Myro Supported apply puts this CV in front of a recruiter.

    The Main CV counts. 382 users have uploaded a CV and 14 have ever edited one,
    so excluding uploads would record nothing for almost everybody.
    """
    repo = CVVersionsRepository(db)
    return repo.job_document(user_id, job_id) or repo.latest_baseline(user_id)


def _snapshot(version: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    """Mirrors the shape the builder writes, so one history reads both."""
    return {
        "text": version.get("polished_text") or version.get("body_text") or "",
        "title": job.get("job_title") or version.get("title") or "",
        "company": job.get("company_name") or "",
        "structured": version.get("cv_structured") or {},
        "hidden": version.get("hidden_items") or [],
        "captured": CAPTURE_STATUS_CHANGE,
    }


def record_on_apply(user_id: str, job_id: str, *, since: str) -> None:
    """Freeze the CV of record for the Yes stamped at `since` (CONTEXT →
    Application Yes; `application_yes` is the only caller).

    Best-effort and silent. A status change is the user telling us something
    true about their job hunt; failing that write because a CV lookup went wrong
    would be trading the thing they care about for the thing we care about.

    Never overwrites. A submission is a historical fact, and a second row for
    the same Yes would make the version history claim they applied twice. A Yes
    after a withdrawal is a new submission: the earlier row stays as history.
    """
    try:
        admin = get_supabase_admin()
        existing = (
            admin.table("cv_application_attempts")
            .select("id")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .gte("submitted_at", since)
            .limit(1)
            .execute()
            .data
            or []
        )
        if existing:
            return

        version = sent_version(admin, user_id, job_id)
        if not version:
            # Applied without ever uploading a CV. Nothing to freeze, and
            # inventing an empty snapshot would put a row in their history that
            # says they applied with nothing.
            return

        job = (
            admin.table("job_applications")
            .select("job_id")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .limit(1)
            .execute()
            .data
            or [{}]
        )[0]

        admin.table("cv_application_attempts").insert(
            {
                "user_id": user_id,
                "job_id": job_id,
                "cv_version_id": version.get("id"),
                "cv_snapshot": _snapshot(version, job),
            }
        ).execute()
        logger.info(
            "metric cv_of_record.captured job=%s version=%s", job_id, version.get("id")
        )
    except Exception as exc:  # noqa: BLE001 — classified: never break a status change
        logger.warning(
            "metric cv_of_record.capture_failed job=%s reason=%s",
            job_id,
            type(exc).__name__,
        )
