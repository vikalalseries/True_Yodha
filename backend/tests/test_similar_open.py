"""Roles like a gone one that are still open (every Apply surface, 2026-12-23)."""
from __future__ import annotations

from typing import Any

from app.services import similar_open
from tests.supabase_fake import InMemorySupabase

USER = "user-1"



def _for_job(db, user_id, job_id):
    return similar_open.for_job(db, user_id, job_id, own=db)

def _job(job_id: str, *, family: str | None = "Business Intelligence", domain: str = "Data & Analytics",
         live: bool = True, verified: str = "2026-12-20T00:00:00+00:00", **extra: Any) -> dict[str, Any]:
    return {
        "job_id": job_id, "job_title": f"Analyst {job_id}", "company_name": f"Co {job_id}",
        "role_key": f"analyst {job_id}", "location": "Pune, India", "location_city": "Pune",
        "role_family": family, "role_domain": domain,
        "is_active": live, "listing_confidence": "active" if live else "closed",
        "last_verified_live_at": verified, **extra,
    }


def _db(jobs: list[dict[str, Any]], *, pile: list[str] | None = None,
        dismissed: list[str] | None = None, applied: list[str] | None = None,
        tailored_snapshot: dict[str, Any] | None = None) -> InMemorySupabase:
    return InMemorySupabase(tables={
        "jobs": jobs,
        "user_piles": [{"user_id": USER, "followed_ids": [], "rest_ids": pile or [],
                        "built_at": "2026-12-20T00:00:00+00:00"}],
        "user_dismissed_job_cards": [{"user_id": USER, "job_id": j} for j in dismissed or []],
        "job_applications": [{"user_id": USER, "job_id": j, "status": "applied"} for j in applied or []],
        "cv_versions": [{"user_id": USER, "job_id": "gone", "job_snapshot": tailored_snapshot}]
        if tailored_snapshot else [],
    })


def test_their_own_list_comes_first_then_the_freshest_open_roles() -> None:
    jobs = [
        _job("gone", live=False),
        _job("pile-2"), _job("pile-1"),
        _job("fresh-new", verified="2026-12-22T00:00:00+00:00"),
        _job("fresh-old", verified="2026-12-01T00:00:00+00:00"),
        _job("other-family", family="Financial Analysis"),
    ]

    out = _for_job(_db(jobs, pile=["pile-1", "other-family", "pile-2"]), USER, "gone")

    assert out is not None
    assert [r["job_id"] for r in out["roles"]] == ["pile-1", "pile-2", "fresh-new"]
    assert out["roles"][0] == {
        "job_id": "pile-1", "job_title": "Analyst pile-1", "company_name": "Co pile-1", "location": "Pune",
    }
    assert out["cluster"] == "Data & Analytics"


def test_never_the_gone_role_a_dismissed_card_or_one_already_applied_to() -> None:
    jobs = [_job("gone"), _job("dismissed"), _job("applied"), _job("closed-too", live=False), _job("ok")]

    out = _for_job(
        _db(jobs, pile=["gone", "dismissed", "applied", "closed-too", "ok"],
            dismissed=["dismissed"], applied=["applied"]),
        USER, "gone",
    )

    assert out is not None
    assert [r["job_id"] for r in out["roles"]] == ["ok"]


def test_the_three_are_three_roles_and_none_they_passed_on() -> None:
    teller = {"company_name": "Axis", "role_key": "teller"}
    passed = {"company_name": "Axis", "role_key": "analyst"}
    jobs = [_job("gone"), _job("teller-pune", **teller), _job("teller-thane", **teller),
            _job("passed-pune", **passed), _job("passed-thane", **passed), _job("ok")]
    db = _db(jobs, pile=["teller-pune", "teller-thane", "passed-thane", "ok"])
    db.tables["user_dismissed_job_cards"] = [{"user_id": USER, "job_id": "passed-pune", **passed}]

    out = _for_job(db, USER, "gone")

    assert out is not None
    assert [r["job_id"] for r in out["roles"]] == ["teller-pune", "ok"]


def test_a_role_with_no_family_is_matched_on_its_domain() -> None:
    jobs = [_job("gone", family=None), _job("same-domain", family=None),
            _job("elsewhere", family=None, domain="Finance")]

    out = _for_job(_db(jobs), USER, "gone")

    assert out is not None
    assert [r["job_id"] for r in out["roles"]] == ["same-domain"]


def test_an_unloaded_role_is_read_from_the_cv_tailored_for_it() -> None:
    jobs = [_job("same-domain", family=None)]

    out = _for_job(
        _db(jobs, tailored_snapshot={"job_id": "gone", "role_domain": "Data & Analytics"}), USER, "gone",
    )

    assert out is not None
    assert [r["job_id"] for r in out["roles"]] == ["same-domain"]


def test_a_role_myro_cannot_place_is_no_answer() -> None:
    assert _for_job(_db([]), USER, "gone") is None
