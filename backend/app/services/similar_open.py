"""Roles like a gone one that are still open, for the person it was gone for.

Shivam, 2026-12-23: wherever a person goes to apply (a job's card, its CV, its
Preparation room) and comes back to find the role gone, Myro says so and hands
them the roles like it that are still open. Before this, each surface wired its
own "Find live alternatives": the market drawer just closed, Preparation opened
the whole market, the CV pages filtered by domain. And a person who reported
"link gone" was thanked and left there.

One read, every surface: up to three live roles, best first, by two rules.

  1. Their own list first. The pile their direction built is already ranked for
     them, so a role from it in the gone role's family is the best answer Myro
     has, ahead of any freshness order.
  2. Then the freshest live roles in that family (`idx_jobs_live_family_verified`),
     or in its domain when the gone role has no family (Workday leaves 1 in 5
     without one).

Never the gone job itself, a role they passed on, or a job they already
applied to. The gone role's own openings in other cities are fair game: they are
the same role, still open. The gone role's family is read from `jobs`, which holds a listing
someone's history holds for 30 days after it closes, and otherwise from the
snapshot on the CV they tailored for it.
"""
from __future__ import annotations

from typing import Any

from app.services.listing_liveness import live_only
from app.services.matching.role_card import RoleSet, one_per_role, passed_by

MAX_ROLES = 3
_PILE_READ = 150  # ids per `in_` read: a URL-length bound, not a quality one
_FRESH_READ = 20


def _gone_role(db: Any, own: Any, user_id: str, job_id: str) -> dict[str, Any] | None:
    rows = (
        db.table("jobs").select("job_id, role_family, role_domain")
        .eq("job_id", job_id).limit(1).execute().data or []
    )
    if rows:
        return rows[0]
    snaps = (
        own.table("cv_versions").select("job_snapshot")
        .eq("user_id", user_id).eq("job_id", job_id).limit(1).execute().data or []
    )
    snapshot = (snaps[0].get("job_snapshot") if snaps else None) or {}
    if not isinstance(snapshot, dict):
        return None
    family = snapshot.get("role_family")
    domain = snapshot.get("role_domain")
    return {"job_id": job_id, "role_family": family, "role_domain": domain} if family or domain else None


def _pile_ids(db: Any, user_id: str) -> list[str]:
    rows = (
        db.table("user_piles").select("followed_ids, rest_ids, built_at")
        .eq("user_id", user_id).order("built_at", desc=True).execute().data or []
    )
    ordered: list[str] = []
    for row in rows:
        for job_id in [*(row.get("followed_ids") or []), *(row.get("rest_ids") or [])]:
            if str(job_id) not in ordered:
                ordered.append(str(job_id))
    return ordered


def _not_for_them(db: Any, user_id: str) -> RoleSet:
    applied = (
        db.table("job_applications").select("job_id, status").eq("user_id", user_id).execute().data or []
    )
    return passed_by(db, user_id) | RoleSet(job_ids=frozenset(
        str(r["job_id"]) for r in applied
        if r.get("job_id") and str(r.get("status") or "saved") != "saved"
    ))


def _once(rows: list[dict[str, Any]], skip: RoleSet) -> list[dict[str, Any]]:
    """The first few of these the person may be offered, each role once."""
    return one_per_role([r for r in rows if not skip.covers(r)], job=lambda r: r)[:MAX_ROLES]


def _card(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": str(row["job_id"]),
        "job_title": row.get("job_title") or "",
        "company_name": row.get("company_name") or "",
        "location": row.get("location_city") or row.get("location") or "",
    }


def for_job(db: Any, user_id: str, job_id: str, *, own: Any) -> dict[str, Any] | None:
    """`{"roles": [...], "cluster": role_domain}`, or None when Myro cannot say
    what the gone role was (the caller links the whole market instead).

    `db` reads listings, including closed ones a token cannot see; `own` is the
    caller's token client for their CVs, piles, dismissals and applications
    (DECISIONS OQ2)."""
    gone = _gone_role(db, own, user_id, job_id)
    if gone is None:
        return None
    family = gone.get("role_family") or None
    domain = gone.get("role_domain") or None
    column, value = ("role_family", family) if family else ("role_domain", domain)
    skip = _not_for_them(own, user_id) | RoleSet(job_ids=frozenset({job_id}))
    picked: list[dict[str, Any]] = []

    fields = "job_id, job_title, role_key, company_name, location, location_city, role_family"
    pile = [jid for jid in _pile_ids(own, user_id) if jid not in skip.job_ids][:_PILE_READ]
    if pile:
        rows = live_only(
            db.table("jobs").select(fields).in_("job_id", pile).eq(column, value)
        ).execute().data or []
        by_id = {str(r["job_id"]): r for r in rows}
        picked = _once([by_id[jid] for jid in pile if jid in by_id], skip)

    if len(picked) < MAX_ROLES:
        fresh = live_only(
            db.table("jobs").select(fields).eq(column, value)
        ).order("last_verified_live_at", desc=True).limit(_FRESH_READ).execute().data or []
        picked = _once([*picked, *fresh], skip)

    return {"roles": [_card(r) for r in picked], "cluster": domain}
