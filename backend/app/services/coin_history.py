"""Plain-words coin history reader over `coin_ledger` (#68 P3).

Reads a user's ledger newest-first and turns each row into one human line
("Opened a pass on Zinnov · Account Manager", "Judged 34 jobs", "Welcome gift").
Job names are resolved in batched lookups — live `jobs` first, then the user's
`job_applications.job_snapshot` fallback for retired listings — never N+1.
"""
from __future__ import annotations

from typing import Any

from app.services import xp_service

_COLON_JOB_ACTIONS = frozenset({
    "cv_weave",
    "refund_cv_weave",
    "prep_brief",
    "refund_prep_brief",
    "reach_pack",
    "refund_reach_pack",
    "filing_answers",
    "refund_filing_answers",
    "analyse_job",
    "refund_analyse_job",
})

_STATIC_LABELS: dict[str, str] = {
    "welcome": "Welcome gift",
    "cv_upload": "Read your CV",
    "cv_upload_text": "Read your CV",
    "refund_cv_upload": "Returned CV read",
    "refund_cv_upload_text": "Returned CV read",
    "rewrite_bullet": "Rewrote a CV bullet",
    "refund_rewrite_bullet": "Returned CV bullet rewrite",
    "project_rewrite": "Rewrote a project",
    "refund_project_rewrite": "Returned project rewrite",
    "mentor_chat": "Asked Mentor",
    "refund_mentor_chat": "Returned Mentor chat",
    "persona_refresh": "Refreshed career profile",
    "refund_persona_refresh": "Returned career profile refresh",
    "match_run": "Ran Myro Search",
    "job_refresh": "Ran Myro Search",
    "refund_match_run": "Returned Myro Search",
    "refund_job_refresh": "Returned Myro Search",
    "cv_replace_match": "Recomputed jobs for new CV",
    "refund_cv_replace_match": "Returned job recompute",
    "upskilling_clear": "Cleared a skill level",
    "linkedin_profile": "Connected LinkedIn profile",
    "linkedin_check": "LinkedIn Human Check",
    "refund_linkedin_check": "Returned LinkedIn Human Check",
    "apply_pack": "Apply Pack",
    "full_pack": "Full Apply Pack",
    "coin_pack": "Myro Coins pack",
    "referral_credit": "Referral reward",
    "referral_signup": "Referral reward",
    "historical_snapshot": "Opening balance",
    "forge_session": "Practice session",
}


def format_job_label(company_name: str | None, job_title: str | None) -> str | None:
    company = (company_name or "").strip()
    title = (job_title or "").strip()
    if company and title:
        return f"{company} · {title}"
    return company or title or None


def _parse_int_id(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _extract_job_id(
    row: dict[str, Any],
    pass_jobs: dict[int, str],
    app_jobs: dict[str, str],
) -> str | None:
    ref_table = (row.get("ref_table") or "").strip()
    ref_id = (row.get("ref_id") or "").strip() if row.get("ref_id") is not None else ""
    action = (row.get("action") or "").strip()

    if ref_table == "job_passes" and ref_id:
        pid = _parse_int_id(ref_id)
        if pid is not None:
            return pass_jobs.get(pid)
    if ref_table == "job_applications" and ref_id:
        return app_jobs.get(ref_id)
    if ref_table == "jobs" and ref_id:
        return ref_id
    if action in _COLON_JOB_ACTIONS and ref_id:
        head = ref_id.split(":", 1)[0].strip()
        if head:
            return head
    return None


def format_ledger_label(row: dict[str, Any], job_label: str | None = None) -> str:
    """Turn one `coin_ledger` row into a single plain-words line."""
    action = (row.get("action") or "").strip()
    delta = int(row.get("delta") or 0)

    if action == "judged_jobs":
        count = abs(delta)
        unit = "job" if count == 1 else "jobs"
        return f"Judged {count} {unit}"

    if action == "job_pass":
        return f"Opened a pass on {job_label}" if job_label else "Opened a job pass"
    if action == "refund_job_pass":
        return f"Returned pass on {job_label}" if job_label else "Returned job pass"

    if action == "cv_weave":
        return f"Tailored CV for {job_label}" if job_label else "Tailored CV"
    if action == "refund_cv_weave":
        return f"Returned CV tailor for {job_label}" if job_label else "Returned CV tailor"

    if action == "reach_pack":
        return f"Built outreach pack for {job_label}" if job_label else "Built outreach pack"
    if action == "refund_reach_pack":
        return f"Returned outreach pack for {job_label}" if job_label else "Returned outreach pack"

    if action == "prep_brief":
        return f"Built prep brief for {job_label}" if job_label else "Built prep brief"
    if action == "refund_prep_brief":
        return f"Returned prep brief for {job_label}" if job_label else "Returned prep brief"

    if action == "analyse_job":
        return f"Analysed {job_label}" if job_label else "Analysed a job"
    if action == "refund_analyse_job":
        return f"Returned job analysis for {job_label}" if job_label else "Returned job analysis"

    if action == "filing_answers":
        return f"Drafted form answers for {job_label}" if job_label else "Drafted form answers"
    if action == "refund_filing_answers":
        return f"Returned form answers for {job_label}" if job_label else "Returned form answers"

    if action == "add_job":
        return f"Saved {job_label}" if job_label else "Saved a job"

    if action in _STATIC_LABELS:
        return _STATIC_LABELS[action]

    if action.startswith("refund_"):
        base = action.removeprefix("refund_").replace("_", " ").strip()
        return f"Returned {base}" if base else "Returned coins"

    readable = action.replace("_", " ").strip()
    return readable[:1].upper() + readable[1:] if readable else "Coin activity"


def _resolve_job_labels(
    db: Any,
    shared: Any,
    user_id: str,
    rows: list[dict[str, Any]],
) -> tuple[dict[int, str], dict[str, str], dict[str, str]]:
    """Batch-resolve job_passes, job_applications, and live/snapshot job titles."""
    pass_ids = sorted({
        pid
        for row in rows
        if row.get("ref_table") == "job_passes"
        and (pid := _parse_int_id(row.get("ref_id"))) is not None
    })
    pass_jobs: dict[int, str] = {}
    if pass_ids:
        res = (
            db.table("job_passes")
            .select("id, job_id")
            .eq("user_id", user_id)
            .in_("id", pass_ids)
            .execute()
        )
        for p in res.data or []:
            pid = _parse_int_id(p.get("id"))
            jid = (p.get("job_id") or "").strip()
            if pid is not None and jid:
                pass_jobs[pid] = jid

    app_ids = sorted({
        str(row["ref_id"]).strip()
        for row in rows
        if row.get("ref_table") == "job_applications" and row.get("ref_id")
    })
    app_jobs: dict[str, str] = {}
    snapshot_labels: dict[str, str] = {}
    if app_ids:
        res = (
            db.table("job_applications")
            .select("id, job_id, job_snapshot")
            .eq("user_id", user_id)
            .in_("id", app_ids)
            .execute()
        )
        for a in res.data or []:
            aid = str(a.get("id") or "").strip()
            jid = (a.get("job_id") or "").strip()
            if aid and jid:
                app_jobs[aid] = jid
                snap = a.get("job_snapshot")
                if isinstance(snap, dict):
                    lbl = format_job_label(snap.get("company_name"), snap.get("job_title"))
                    if lbl:
                        snapshot_labels[jid] = lbl

    job_ids = sorted({
        jid
        for row in rows
        if (jid := _extract_job_id(row, pass_jobs, app_jobs)) is not None
    })
    job_labels: dict[str, str] = {}
    if job_ids:
        res = (
            shared.table("jobs")
            .select("job_id, company_name, job_title")
            .in_("job_id", job_ids)
            .execute()
        )
        for j in res.data or []:
            jid = (j.get("job_id") or "").strip()
            lbl = format_job_label(j.get("company_name"), j.get("job_title"))
            if jid and lbl:
                job_labels[jid] = lbl

        missing_ids = [jid for jid in job_ids if jid not in job_labels and jid not in snapshot_labels]
        if missing_ids:
            snap_res = (
                db.table("job_applications")
                .select("job_id, job_snapshot")
                .eq("user_id", user_id)
                .in_("job_id", missing_ids)
                .execute()
            )
            for a in snap_res.data or []:
                jid = (a.get("job_id") or "").strip()
                snap = a.get("job_snapshot")
                if jid and isinstance(snap, dict):
                    lbl = format_job_label(snap.get("company_name"), snap.get("job_title"))
                    if lbl:
                        snapshot_labels[jid] = lbl

        for jid, lbl in snapshot_labels.items():
            job_labels.setdefault(jid, lbl)

    return pass_jobs, app_jobs, job_labels


async def get_coin_history(
    user_id: str,
    *,
    own: Any,
    shared: Any,
    limit: int = 50,
    before_id: int | None = None,
) -> dict[str, Any]:
    """Return `{balance, items, has_more, next_before_id}` newest-first.

    `own` is the caller's token client: the ledger, passes and applications are
    theirs, and RLS keeps them so (DECISIONS OQ2). `shared` reads job titles,
    including listings that have since closed and so are hidden from a token.
    """
    balance = xp_service.read_balance(own, user_id)

    query = (
        own.table("coin_ledger")
        .select("id, delta, balance_after, action, ref_table, ref_id, reason, created_at")
        .eq("user_id", user_id)
    )
    if before_id is not None:
        query = query.lt("id", before_id)
    query = query.order("created_at", desc=True).order("id", desc=True).limit(limit + 1)

    raw_rows: list[dict[str, Any]] = list(query.execute().data or [])
    has_more = len(raw_rows) > limit
    page_rows = raw_rows[:limit]

    pass_jobs, app_jobs, job_labels = _resolve_job_labels(own, shared, user_id, page_rows)

    items: list[dict[str, Any]] = []
    for row in page_rows:
        job_id = _extract_job_id(row, pass_jobs, app_jobs)
        job_label = job_labels.get(job_id) if job_id else None
        items.append({
            "id": int(row["id"]),
            "delta": int(row["delta"]),
            "balance_after": int(row["balance_after"]),
            "action": str(row["action"]),
            "label": format_ledger_label(row, job_label),
            "created_at": str(row["created_at"]),
            "job_id": job_id,
        })

    next_before_id = items[-1]["id"] if has_more and items else None
    return {
        "balance": balance,
        "items": items,
        "has_more": has_more,
        "next_before_id": next_before_id,
    }
