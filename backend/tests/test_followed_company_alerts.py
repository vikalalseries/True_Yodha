"""W4 followed-company bell alerts (`services/followed_company_alerts.py`).

Covers:
  * no-op when user follows no companies (cheapest gate first — 1 read total)
  * no-op for never-matched users, plus fallback to MAX(user_job_matches.computed_at)
  * `listing_liveness.live_only` filtering + strict `ingested_at > last_match_run_at`
  * one row per followed company updated in place (never stacked), unread idempotency
  * read-row debounce vs re-opening on new match window or higher count after 24h
  * stale unread rows retired when live count drops to 0 or company is unfollowed
  * URL encoding for spaces and special characters (`/companies/{slug}`)
  * `new_inventory.resolve_for_user` + `DELETE /users/me/following/companies/{name}`
  * fail-soft background wrapper never raises
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient

from app.deps import CurrentUser, get_current_user
from app.main import app
from app.routers import users
from app.services import followed_company_alerts, new_inventory
from tests.supabase_fake import InMemorySupabase

USER = "u1"
T0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _job(
    job_id: str,
    company: str,
    ingested_at: datetime,
    *,
    is_active: bool = True,
    confidence: str = "active",
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "company_name": company,
        "ingested_at": ingested_at.astimezone(timezone.utc).isoformat(),
        "is_active": is_active,
        "listing_confidence": confidence,
    }


def _db(
    *,
    followed: list[str] | None = None,
    last_match_run_at: datetime | None = T0,
    legacy_match_at: datetime | None = None,
    jobs: list[dict[str, Any]] | None = None,
    notifications: list[dict[str, Any]] | None = None,
) -> InMemorySupabase:
    tables: dict[str, list[dict[str, Any]]] = {
        "followed_companies": [
            {"user_id": USER, "company_name": name} for name in (followed or [])
        ],
        "user_profiles": [
            {
                "id": USER,
                "last_match_run_at": (
                    last_match_run_at.astimezone(timezone.utc).isoformat()
                    if last_match_run_at is not None
                    else None
                ),
            }
        ],
        "user_job_matches": (
            [
                {
                    "user_id": USER,
                    "computed_at": legacy_match_at.astimezone(timezone.utc).isoformat(),
                }
            ]
            if legacy_match_at is not None
            else []
        ),
        "jobs": jobs or [],
        "user_notifications": notifications or [],
    }
    return InMemorySupabase(tables, auto_ids=True)


def test_no_followed_companies_exits_after_one_query() -> None:
    db = _db(
        followed=[],
        jobs=[_job("j1", "Stripe", T0 + timedelta(hours=2))],
    )

    changed = followed_company_alerts.sync_for_user(db, USER, now=NOW)  # type: ignore[arg-type]

    assert changed == 0
    assert db.tables["user_notifications"] == []
    assert [q.table for q in db.queries] == ["followed_companies"]


def test_never_matched_user_receives_no_alert() -> None:
    db = _db(
        followed=["Stripe"],
        last_match_run_at=None,
        legacy_match_at=None,
        jobs=[_job("j1", "Stripe", NOW - timedelta(hours=1))],
    )

    changed = followed_company_alerts.sync_for_user(db, USER, now=NOW)  # type: ignore[arg-type]

    assert changed == 0
    assert db.tables["user_notifications"] == []


def test_falls_back_to_legacy_match_computed_at_when_profile_marker_is_null() -> None:
    db = _db(
        followed=["Stripe"],
        last_match_run_at=None,
        legacy_match_at=T0,
        jobs=[
            _job("j-old", "Stripe", T0 - timedelta(hours=1)),
            _job("j-new", "Stripe", T0 + timedelta(hours=3)),
        ],
    )

    changed = followed_company_alerts.sync_for_user(db, USER, now=NOW)  # type: ignore[arg-type]

    assert changed == 1
    rows = db.tables["user_notifications"]
    assert len(rows) == 1
    assert rows[0]["title"] == "Stripe posted 1 new role"
    assert rows[0]["match_count"] == 1
    assert rows[0]["action_url"] == "/companies/Stripe"


def test_counts_only_live_roles_ingested_after_last_match_run_at() -> None:
    db = _db(
        followed=["Ernst & Young", "Razorpay"],
        last_match_run_at=T0,
        jobs=[
            # Live & after T0 -> counted (2 for Ernst & Young)
            _job("j1", "Ernst & Young", T0 + timedelta(minutes=1)),
            _job("j2", "Ernst & Young", T0 + timedelta(hours=5)),
            # Ignored: exactly at T0 or older
            _job("j3", "Ernst & Young", T0),
            _job("j4", "Ernst & Young", T0 - timedelta(days=1)),
            # Ignored: not live (`listing_liveness.live_only`)
            _job("j5", "Ernst & Young", T0 + timedelta(hours=2), is_active=False),
            _job("j6", "Ernst & Young", T0 + timedelta(hours=2), confidence="uncertain"),
            _job("j7", "Ernst & Young", T0 + timedelta(hours=2), confidence="likely_closed"),
            _job("j8", "Ernst & Young", T0 + timedelta(hours=2), confidence="closed"),
            # Ignored: unfollowed company
            _job("j9", "Unfollowed Co", T0 + timedelta(hours=2)),
            # Razorpay has only closed roles -> no row
            _job("j10", "Razorpay", T0 + timedelta(hours=2), confidence="closed"),
        ],
    )

    changed = followed_company_alerts.sync_for_user(db, USER, now=NOW)  # type: ignore[arg-type]

    assert changed == 1
    rows = db.tables["user_notifications"]
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "followed_company_roles"
    assert row["source_id"] == "company:ernst & young"
    assert row["title"] == "Ernst & Young posted 2 new roles"
    assert row["action_url"] == "/companies/Ernst%20%26%20Young"
    assert row["match_count"] == 2
    assert row["read_at"] is None


def test_updates_in_place_without_stacking_and_skips_unchanged_unread() -> None:
    db = _db(
        followed=["Stripe", "Swiggy"],
        last_match_run_at=T0,
        jobs=[
            _job("j1", "Stripe", T0 + timedelta(hours=1)),
            _job("j2", "Swiggy", T0 + timedelta(hours=1)),
        ],
    )

    assert followed_company_alerts.sync_for_user(db, USER, now=NOW) == 2  # type: ignore[arg-type]
    assert len(db.tables["user_notifications"]) == 2

    # Second identical sync is a strict no-op (no duplicate rows, no extra upserts).
    upserts_before = len([q for q in db.queries if q.op == "upsert"])
    assert followed_company_alerts.sync_for_user(db, USER, now=NOW + timedelta(minutes=5)) == 0  # type: ignore[arg-type]
    assert len([q for q in db.queries if q.op == "upsert"]) == upserts_before

    # Stripe posts a second role -> Stripe's existing row updates in place, Swiggy untouched.
    db.tables["jobs"].append(_job("j3", "Stripe", T0 + timedelta(hours=4)))
    assert followed_company_alerts.sync_for_user(db, USER, now=NOW + timedelta(hours=1)) == 1  # type: ignore[arg-type]

    rows = {r["source_id"]: r for r in db.tables["user_notifications"]}
    assert set(rows) == {"company:stripe", "company:swiggy"}
    assert rows["company:stripe"]["title"] == "Stripe posted 2 new roles"
    assert rows["company:stripe"]["match_count"] == 2
    assert rows["company:swiggy"]["title"] == "Swiggy posted 1 new role"


def test_read_row_respects_debounce_and_only_reopens_on_more_roles_or_new_search() -> None:
    seen_at = NOW - timedelta(hours=2)
    db = _db(
        followed=["Stripe"],
        last_match_run_at=T0,
        jobs=[
            _job("j1", "Stripe", T0 + timedelta(hours=1)),
            _job("j2", "Stripe", T0 + timedelta(hours=2)),
        ],
        notifications=[
            {
                "id": 11,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:stripe",
                "title": "Stripe posted 2 new roles",
                "action_url": "/companies/Stripe",
                "match_count": 2,
                "read_at": seen_at.isoformat(),
                "created_at": (T0 + timedelta(hours=3)).isoformat(),
            }
        ],
    )

    # Same count (2), even after 48h -> user already saw these roles, do not nag.
    assert followed_company_alerts.sync_for_user(db, USER, now=seen_at + timedelta(hours=48)) == 0  # type: ignore[arg-type]
    assert db.tables["user_notifications"][0]["read_at"] == seen_at.isoformat()

    # More roles land (3 > 2), but inside 24h debounce -> hold off.
    db.tables["jobs"].append(_job("j3", "Stripe", T0 + timedelta(hours=6)))
    assert followed_company_alerts.sync_for_user(db, USER, now=seen_at + timedelta(hours=12)) == 0  # type: ignore[arg-type]

    # After 24h debounce with more roles (3 > 2) -> reopen in place!
    reopen_at = seen_at + timedelta(hours=followed_company_alerts.DEBOUNCE_HOURS + 1)
    assert followed_company_alerts.sync_for_user(db, USER, now=reopen_at) == 1  # type: ignore[arg-type]
    row = db.tables["user_notifications"][0]
    assert row["read_at"] is None
    assert row["title"] == "Stripe posted 3 new roles"
    assert row["match_count"] == 3


def test_resolved_after_match_run_reopens_immediately_even_with_smaller_count_and_clock_skew() -> None:
    """`match_run` stamps `last_match_run_at = T1`, then calls `resolve_for_user`
    ~100ms later (`T2 > T1`). Resetting `match_count = 0` on resolve ensures
    the next 1 new role reopens immediately despite `T2 > T1` and `1 < 5`."""
    t1 = NOW
    t2 = NOW + timedelta(milliseconds=150)
    db = _db(
        followed=["Stripe"],
        last_match_run_at=t1,
        jobs=[_job("j-after", "Stripe", t1 + timedelta(minutes=10))],
        notifications=[
            {
                "id": 7,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:stripe",
                "title": "Stripe posted 5 new roles",
                "action_url": "/companies/Stripe",
                "match_count": 5,
                "read_at": None,
                "created_at": T0.isoformat(),
            }
        ],
    )

    followed_company_alerts.resolve_for_user(USER, db=db, now=t2)  # type: ignore[arg-type]
    assert db.tables["user_notifications"][0]["read_at"] == t2.isoformat()
    assert db.tables["user_notifications"][0]["match_count"] == 0

    changed = followed_company_alerts.sync_for_user(db, USER, now=t1 + timedelta(minutes=15))  # type: ignore[arg-type]
    assert changed == 1
    row = db.tables["user_notifications"][0]
    assert row["read_at"] is None
    assert row["title"] == "Stripe posted 1 new role"
    assert row["match_count"] == 1


def test_retires_stale_unread_rows_when_roles_close_or_company_unfollowed() -> None:
    db = _db(
        followed=["Stripe"],
        last_match_run_at=T0,
        jobs=[_job("j1", "Stripe", T0 + timedelta(hours=1), confidence="closed")],
        notifications=[
            {
                "id": 1,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:stripe",
                "title": "Stripe posted 1 new role",
                "action_url": "/companies/Stripe",
                "match_count": 1,
                "read_at": None,
            },
            {
                "id": 2,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:old co",
                "title": "Old Co posted 2 new roles",
                "action_url": "/companies/Old%20Co",
                "match_count": 2,
                "read_at": None,
            },
        ],
    )

    changed = followed_company_alerts.sync_for_user(db, USER, now=NOW)  # type: ignore[arg-type]

    assert changed == 0
    assert all(r["read_at"] == NOW.isoformat() for r in db.tables["user_notifications"])
    assert all(r["match_count"] == 0 for r in db.tables["user_notifications"])


def test_new_inventory_resolve_also_retires_followed_company_alerts(monkeypatch: Any) -> None:
    db = _db(
        notifications=[
            {
                "id": 1,
                "user_id": USER,
                "kind": "new_jobs",
                "title": "10 new roles to search",
                "match_count": 10,
                "read_at": None,
            },
            {
                "id": 2,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:stripe",
                "title": "Stripe posted 2 new roles",
                "match_count": 2,
                "read_at": None,
            },
        ]
    )
    monkeypatch.setattr(new_inventory, "get_supabase_admin", lambda: db)

    new_inventory.resolve_for_user(USER)

    by_id = {r["id"]: r for r in db.tables["user_notifications"]}
    assert by_id[1]["read_at"] is not None
    assert by_id[2]["read_at"] is not None
    assert by_id[2]["match_count"] == 0


def test_unfollow_route_resolves_only_unfollowed_company_alert(monkeypatch: Any) -> None:
    db = _db(
        notifications=[
            {
                "id": 1,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:stripe",
                "title": "Stripe posted 2 new roles",
                "match_count": 2,
                "read_at": None,
            },
            {
                "id": 2,
                "user_id": USER,
                "kind": "followed_company_roles",
                "source_id": "company:razorpay",
                "title": "Razorpay posted 1 new role",
                "match_count": 1,
                "read_at": None,
            },
        ]
    )

    class _Repo:
        def __init__(self) -> None:
            self.unfollowed: list[tuple[str, str]] = []

        def unfollow_company(self, user_id: str, company_name: str) -> None:
            self.unfollowed.append((user_id, company_name))

    repo = _Repo()
    monkeypatch.setattr(followed_company_alerts, "get_supabase_admin", lambda: db)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=USER, email=None, token="t")
    app.dependency_overrides[users.get_token_users_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.delete("/users/me/following/companies/Stripe")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 204
    assert repo.unfollowed == [(USER, "Stripe")]
    by_id = {r["id"]: r for r in db.tables["user_notifications"]}
    assert by_id[1]["read_at"] is not None
    assert by_id[2]["read_at"] is None


def test_matches_route_schedules_followed_company_alerts_only_when_new_jobs_exist(
    monkeypatch: Any,
) -> None:
    from app.deps import Principal, get_principal
    from app.repositories.jobs import get_token_jobs_repository
    from tests.test_job_match_router import _FakeJobsRepo

    called: list[str] = []
    monkeypatch.setattr(new_inventory, "announce_for_user", lambda *_a, **_k: None)
    monkeypatch.setattr(
        followed_company_alerts,
        "announce_for_user",
        lambda user_id: called.append(user_id) or 0,
    )

    repo_empty = _FakeJobsRepo(stack=[], new_jobs=0)
    app.dependency_overrides[get_principal] = lambda: Principal(id=USER)
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo_empty
    try:
        with TestClient(app) as client:
            assert client.get("/jobs/matches").status_code == 200
    finally:
        app.dependency_overrides.clear()
    assert called == []

    repo_fresh = _FakeJobsRepo(
        stack=[{"id": 1, "job_id": "j1", "computed_at": T0.isoformat()}],
        new_jobs=4,
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id=USER)
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo_fresh
    try:
        with TestClient(app) as client:
            assert client.get("/jobs/matches").status_code == 200
    finally:
        app.dependency_overrides.clear()
    assert called == [USER]


def test_announce_for_user_is_fail_soft() -> None:
    class _BrokenDb:
        def table(self, _name: str) -> Any:
            raise RuntimeError("supabase down")

    assert followed_company_alerts.announce_for_user(USER, db=_BrokenDb()) == 0  # type: ignore[arg-type]
