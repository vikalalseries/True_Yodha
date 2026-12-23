"""The bell (Notifications v2, 2026-12-23): New rolled up per subject, In
progress derived from what the person started, the badge counting New only."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services import bell
from app.services.bell import Prefs

USER = "u1"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _row(id_: int, kind: str, *, job_id: str | None = None, read: bool = False,
         at: str = "2026-12-22T10:00:00+00:00", title: str = "t", **extra: Any) -> dict[str, Any]:
    return {"id": id_, "kind": kind, "job_id": job_id, "title": title, "body": None,
            "action_url": extra.get("action_url"), "state": None,
            "read_at": "2026-12-22T11:00:00+00:00" if read else None, "created_at": at}


class _Store:
    def __init__(self, **data: Any) -> None:
        self.data = data

    def recent_rows(self, _u: str) -> list[dict[str, Any]]:
        return self.data.get("rows", [])

    def acted_job_ids(self, _u: str, job_ids: list[str]) -> set[str]:
        return set(job_ids) & set(self.data.get("acted", []))

    def prefs(self, _u: str) -> Prefs:
        return self.data.get("prefs", Prefs())

    def pending_clicks(self, _u: str) -> list[dict[str, Any]]:
        return self.data.get("pending", [])

    def tailored(self, _u: str) -> list[dict[str, Any]]:
        return self.data.get("tailored", [])

    def applied_job_ids(self, _u: str) -> set[str]:
        return set(self.data.get("applied", []))

    def rooms(self, _u: str) -> list[dict[str, Any]]:
        return self.data.get("rooms", [])

    def jobs(self, job_ids: list[str]) -> dict[str, dict[str, Any]]:
        return {j: v for j, v in self.data.get("jobs", {}).items() if j in job_ids}


def _live(title: str, company: str) -> dict[str, Any]:
    return {"job_title": title, "company_name": company, "is_active": True, "listing_confidence": "active"}


def test_a_role_the_person_never_touched_closing_is_not_news() -> None:
    """18,278 such rows were unread on 2026-12-23. They stay in the table; the bell
    stops showing and counting them."""
    rows = [_row(i, "listing_vanished", job_id=f"auto{i}") for i in range(40)]
    store = _Store(rows=rows, acted=[])

    out = bell.read(store, USER, now=NOW)

    assert out["new"] == []
    assert out["unread_count"] == 0
    assert bell.unread(store, USER) == 0


def test_roles_they_acted_on_that_closed_are_one_entry_with_each_role_in_it() -> None:
    rows = [
        _row(1, "listing_vanished", job_id="a", title="Analyst at Acme closed", action_url="/market?cluster=Finance"),
        _row(2, "listing_vanished", job_id="b", title="Analyst at Beta closed", read=True),
        _row(3, "listing_vanished", job_id="untouched"),
    ]
    store = _Store(rows=rows, acted=["a", "b"])

    out = bell.read(store, USER, now=NOW)

    assert len(out["new"]) == 1
    gone = out["new"][0]
    assert gone["title"] == "2 roles you were on closed"
    assert gone["ids"] == [1, 2]
    assert gone["unread"] is True
    assert gone["items"][0] == {"title": "Analyst at Acme closed", "action_url": "/market?cluster=Finance"}
    assert out["unread_count"] == 1


def test_retired_kinds_never_show_and_only_the_newest_cv_analysis_does() -> None:
    rows = [
        _row(1, "cv_analysis", at="2026-12-22T10:00:00+00:00", title="new"),
        _row(2, "cv_analysis", at="2026-11-01T10:00:00+00:00", title="old"),
        _row(3, "skill_review"), _row(4, "coins_returned"), _row(5, "collection_attention"),
    ]

    out = bell.read(_Store(rows=rows), USER, now=NOW)

    assert [e["title"] for e in out["new"]] == ["new"]
    assert out["new"][0]["action_url"] == "/cv"


def test_a_running_state_shows_once_at_its_newest() -> None:
    """The QA bell showed three "N new roles to search" rows, each with its own
    Run Myro Search button; only the newest number is true."""
    rows = [
        _row(1, "new_jobs", at="2026-12-22T10:00:00+00:00", title="22,369 new roles to search"),
        _row(2, "new_jobs", at="2026-12-10T10:00:00+00:00", title="20,631 new roles to search", read=True),
        _row(3, "fresh_matches", at="2026-12-21T10:00:00+00:00"),
        _row(4, "fresh_matches", at="2026-12-01T10:00:00+00:00"),
        _row(5, "human_check", at="2026-12-20T10:00:00+00:00"),
        _row(6, "human_check", at="2026-12-19T10:00:00+00:00"),
    ]

    out = bell.read(_Store(rows=rows), USER, now=NOW)

    assert [e["key"] for e in out["new"]] == ["n1", "n3", "n5", "n6"]


def test_switching_off_new_matches_hides_them_and_their_count() -> None:
    rows = [
        _row(1, "new_jobs"),
        _row(2, "fresh_matches"),
        _row(3, "followed_company_roles", action_url="/companies/Stripe"),
        _row(4, "human_check"),
    ]
    store = _Store(rows=rows, prefs=Prefs(new_matches=False))

    out = bell.read(store, USER, now=NOW)

    assert [e["kind"] for e in out["new"]] == ["human_check"]
    assert bell.unread(store, USER) == 1


def test_followed_company_roles_keep_one_entry_per_company_and_open_company_page() -> None:
    rows = [
        _row(
            1,
            "followed_company_roles",
            at="2026-12-23T10:00:00+00:00",
            title="Stripe posted 3 new roles",
            action_url="/companies/Stripe",
        ),
        _row(
            2,
            "followed_company_roles",
            at="2026-12-23T09:00:00+00:00",
            title="Ernst & Young posted 1 new role",
            action_url="/companies/Ernst%20%26%20Young",
        ),
        _row(
            3,
            "followed_company_roles",
            at="2026-12-22T09:00:00+00:00",
            title="Fallback company alert",
            read=True,
        ),
    ]
    store = _Store(rows=rows)

    out = bell.read(store, USER, now=NOW)

    assert [e["title"] for e in out["new"]] == [
        "Stripe posted 3 new roles",
        "Ernst & Young posted 1 new role",
        "Fallback company alert",
    ]
    assert [e["action_url"] for e in out["new"]] == [
        "/companies/Stripe",
        "/companies/Ernst%20%26%20Young",
        "/companies",
    ]
    assert out["unread_count"] == 2
    assert bell.unread(store, USER) == 2


def test_in_progress_is_what_they_started_most_decisive_first() -> None:
    store = _Store(
        pending=[{"job_id": "p1", "clicked_at": "2026-12-20T09:00:00+00:00"}],
        tailored=[
            {"job_id": "cv-live", "created_at": "2026-12-21T09:00:00+00:00"},
            {"job_id": "cv-applied", "created_at": "2026-12-21T09:00:00+00:00"},
            {"job_id": "cv-closed", "created_at": "2026-12-21T09:00:00+00:00"},
            {"job_id": "cv-old", "created_at": "2026-10-01T09:00:00+00:00"},
            {"job_id": "p1", "created_at": "2026-12-21T09:00:00+00:00"},
        ],
        applied=["cv-applied"],
        rooms=[
            {"job_id": "room-half", "pct": 50, "current_step": 3},
            {"job_id": "room-done", "pct": 100, "current_step": 4},
            {"job_id": "room-new", "pct": 0, "current_step": 1},
        ],
        jobs={
            "p1": _live("Data Analyst", "Acme"),
            "cv-live": _live("BI Analyst", "Beta"),
            "cv-applied": _live("X", "Y"),
            "cv-closed": {**_live("Z", "W"), "is_active": False, "listing_confidence": "closed"},
            "cv-old": _live("Old", "Co"),
            "room-half": _live("Product Analyst", "Gamma"),
        },
    )

    out = bell.read(store, USER, now=NOW)

    assert [(e["kind"], e["body"], e["action_url"]) for e in out["in_progress"]] == [
        ("did_you_submit", "Data Analyst · Acme", "/collections?jobId=p1"),
        ("cv_ready", "BI Analyst · Beta", "/cv?jobId=cv-live"),
        ("prep_step", "Product Analyst · Gamma", "/preparations/room-half?step=3"),
    ]
    assert out["in_progress"][2]["title"] == "Prep step 3 of 4"
    assert all(e["unread"] is False for e in out["in_progress"])
    assert out["unread_count"] == 0


def test_switching_off_submit_reminders_stops_the_question() -> None:
    store = _Store(
        pending=[{"job_id": "p1", "clicked_at": "2026-12-20T09:00:00+00:00"}],
        jobs={"p1": _live("Data Analyst", "Acme")},
        prefs=Prefs(submit_reminders=False),
    )

    assert bell.read(store, USER, now=NOW)["in_progress"] == []
