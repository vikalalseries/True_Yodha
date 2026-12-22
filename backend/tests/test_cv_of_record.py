"""The CV of record, captured when a job is marked applied.

Two apply paths existed and only the builder remembered anything. On prod, 67
users had moved a job past `saved` and 3 had an application attempt. These lock
the rules that make the tracker path trustworthy rather than merely present.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services import cv_of_record as svc
from tests.supabase_fake import InMemorySupabase


YES = "2026-10-27T10:00:00+00:00"


def _version(**over: Any) -> dict[str, Any]:
    base = {
        "id": 1, "user_id": "u1", "job_id": None, "kind": "baseline_upload", "user_version_number": 1,
        "title": "CV", "cv_structured": {"x": 1}, "body_text": "body",
        "polished_text": None, "hidden_items": [], "created_at": "2026-09-01T00:00:00Z",
    }
    base.update(over)
    return base


def _wire(
    monkeypatch: pytest.MonkeyPatch, *, versions: list[dict[str, Any]], attempts: list[dict[str, Any]] | None = None,
) -> InMemorySupabase:
    db = InMemorySupabase({
        "cv_application_attempts": [{"user_id": "u1", "job_id": "j1", **a} for a in attempts or []],
        "cv_versions": versions,
        "job_applications": [{"user_id": "u1", "job_id": "j1"}],
    })
    monkeypatch.setattr(svc, "get_supabase_admin", lambda: db)
    return db


def _frozen(db: InMemorySupabase) -> list[dict[str, Any]]:
    return db.inserted.get("cv_application_attempts", [])


def test_a_submission_is_never_overwritten(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second row for the same Yes would make the version history claim they
    applied twice."""
    db = _wire(monkeypatch, attempts=[{"id": "a1", "submitted_at": "2026-10-27T10:00:01+00:00"}], versions=[_version()])
    svc.record_on_apply("u1", "j1", since=YES)
    assert _frozen(db) == []


def test_a_cv_tailored_for_this_job_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """That is the whole point of tailoring, and it mirrors the client's
    `latestCVVersionForJob` so room and record cannot disagree."""
    db = _wire(monkeypatch, versions=[
        _version(id=9, created_at="2026-09-05T00:00:00Z"),
        _version(id=4, job_id="j1", kind="tailored", user_version_number=2),
        _version(id=3, job_id="j1", kind="tailored", user_version_number=1),
    ])
    svc.record_on_apply("u1", "j1", since=YES)
    assert _frozen(db)[0]["cv_version_id"] == 4


def test_an_upload_still_counts_when_nothing_is_tailored(monkeypatch: pytest.MonkeyPatch) -> None:
    """382 users have uploaded a CV and 14 have ever edited one. Excluding
    baselines would record nothing for almost everybody and leave this exactly
    as broken as it was."""
    db = _wire(monkeypatch, versions=[_version(id=7)])
    svc.record_on_apply("u1", "j1", since=YES)
    assert _frozen(db)[0]["cv_version_id"] == 7


def test_a_cv_written_for_another_company_is_never_the_one_sent() -> None:
    """A Myro Supported apply puts this CV in front of a recruiter. The newest CV
    a person has can be the one they wrote for someone else."""
    db = InMemorySupabase({"cv_versions": [
        _version(id=1), _version(id=5, job_id="j2", kind="polished", user_version_number=4, created_at="2026-10-01T00:00:00Z"),
    ]})
    assert (svc.sent_version(db, "u1", "j1") or {}).get("id") == 1

    db.tables["cv_versions"] = [row for row in db.tables["cv_versions"] if row["id"] == 5]
    assert svc.sent_version(db, "u1", "j1") is None


def test_applying_with_no_cv_records_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty snapshot would put a row in their history saying they applied
    with nothing."""
    db = _wire(monkeypatch, versions=[])
    svc.record_on_apply("u1", "j1", since=YES)
    assert _frozen(db) == []


def test_the_row_says_how_it_was_captured(monkeypatch: pytest.MonkeyPatch) -> None:
    """A builder snapshot is the exact rendered CV the user pressed Apply on.
    This is the CV they had when they said they applied. Conflating them would
    be the quiet kind of lie."""
    db = _wire(monkeypatch, versions=[_version()])
    svc.record_on_apply("u1", "j1", since=YES)
    assert _frozen(db)[0]["cv_snapshot"]["captured"] == svc.CAPTURE_STATUS_CHANGE


def test_the_snapshot_matches_the_builders_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    """One version history reads rows from both paths."""
    db = _wire(monkeypatch, versions=[_version()])
    svc.record_on_apply("u1", "j1", since=YES)
    snapshot = _frozen(db)[0]["cv_snapshot"]
    for key in ("text", "title", "company", "structured", "hidden"):
        assert key in snapshot


def test_a_capture_failure_never_breaks_the_status_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """A status change is the user telling us something true about their job
    hunt. Failing it because a CV lookup went wrong trades the thing they care
    about for the thing we care about."""
    def _down() -> Any:
        raise RuntimeError("data api down")

    monkeypatch.setattr(svc, "get_supabase_admin", _down)
    svc.record_on_apply("u1", "j1", since=YES)  # must not raise


def test_a_yes_after_a_withdrawal_freezes_the_cv_it_went_out_with(monkeypatch: pytest.MonkeyPatch) -> None:
    """Back to Saved withdrew the earlier Yes (CONTEXT → Application Yes). The
    old snapshot stays as history; the new Yes is its own submission."""
    db = _wire(
        monkeypatch, attempts=[{"id": "a1", "submitted_at": "2026-10-01T00:00:00+00:00"}], versions=[_version()],
    )
    svc.record_on_apply("u1", "j1", since=YES)
    assert len(_frozen(db)) == 1
