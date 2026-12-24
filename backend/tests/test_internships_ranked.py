"""The Internships list is ordered for the person reading it (#73 (2))."""

from __future__ import annotations

from typing import Any

from app.services.internships import list_internships
from tests.supabase_fake import InMemorySupabase


def _job(job_id: str, day: int, *skills: str, family: str = "Finance", **extra: Any) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "job_title": "Intern",
        "company_name": "Acme",
        "employment_kind": "internship",
        "seniority_level": "intern",
        "listing_venue": "career_page",
        "is_active": True,
        "listing_confidence": "active",
        "first_seen": 20261200 + day,
        "main_skills": list(skills),
        "role_family": family,
        **extra,
    }


JOBS = [
    _job("newest_finance", 9, "Accounting"),
    _job("video", 5, "Accounting", "Video Editing", "Python"),
    _job("python", 3, "Python"),
    _job("media", 2, family="Media Production"),
    _job("closed", 8, "Video Editing", is_active=False),
]


def _db(*skills: str, families: list[str] | None = None, dismissed: tuple[str, ...] = (), jobs=JOBS):
    return InMemorySupabase(
        {
            "jobs": [dict(job) for job in jobs],
            "user_skills": [
                {"user_id": "u1", "matched_level": 1, "skills": {"display_name": s}} for s in skills
            ],
            "user_profiles": [{"id": "u1", "target_roles": families or []}],
            "user_dismissed_job_cards": [{"user_id": "u1", "job_id": j} for j in dismissed],
        }
    )


def _ids(cards: list[dict[str, Any]]) -> list[str]:
    return [card["job_id"] for card in cards]


def test_signed_out_reads_newest_first() -> None:
    assert _ids(list_internships(_db())) == ["newest_finance", "video", "python", "media"]


def test_more_matching_skills_come_first_and_nothing_is_hidden() -> None:
    db = _db("Video Editing", "Python (Programming Language)")

    cards = list_internships(db, user_id="u1")

    assert _ids(cards) == ["video", "python", "newest_finance", "media"]
    assert cards[0]["matched_skills"] == ["Video Editing", "Python"]
    assert cards[0]["matched_skill_count"] == 2
    assert cards[0]["skills"] == ["Video Editing", "Python", "Accounting"]


def test_two_people_see_two_orders() -> None:
    editor = list_internships(_db("Video Editing"), user_id="u1")
    accountant = list_internships(_db("Accounting"), user_id="u1")

    assert _ids(editor)[0] == "video"
    assert _ids(accountant)[:2] == ["newest_finance", "video"]


def test_the_target_role_breaks_a_tie_on_skills() -> None:
    cards = list_internships(_db(families=["Media Production"]), user_id="u1")

    assert _ids(cards) == ["media", "newest_finance", "video", "python"]
    assert cards[0]["target_role_match"] == 1
    assert cards[1]["target_role_match"] == 0


def test_no_skills_and_no_target_reads_newest_first() -> None:
    assert _ids(list_internships(_db(), user_id="u1")) == ["newest_finance", "video", "python", "media"]


def test_dismissed_cards_leave_before_the_cut() -> None:
    cards = list_internships(_db(dismissed=("newest_finance",)), user_id="u1", limit=2)

    assert _ids(cards) == ["video", "python"]


def test_an_old_match_beats_every_newer_row_past_the_first_page() -> None:
    newer = [_job(f"new{i}", 9, "Accounting") for i in range(1200)]
    db = _db("Video Editing", jobs=[*newer, _job("old_match", 1, "Video Editing")])

    assert _ids(list_internships(db, user_id="u1", limit=1)) == ["old_match"]


def test_myro_supported_internships_lead_under_internships_and_myro_full_time_jobs_stay_out() -> None:
    rows = [
        _job("page_match", 9, "Video Editing", "Python"),
        _job("myro_intern", 1, "Testing", listing_venue="myro"),
        {
            **_job("myro_full_time", 9, "Video Editing", listing_venue="myro"),
            "job_title": "Area Sales Manager",
            "employment_kind": "full_time",
            "seniority_level": None,
        },
    ]
    db = _db("Video Editing", "Python", jobs=rows)

    signed_in = list_internships(db, user_id="u1")
    assert _ids(signed_in) == ["myro_intern", "page_match"]

    signed_out = list_internships(db)
    assert _ids(signed_out) == ["myro_intern", "page_match"]


def test_full_time_hosted_card_keeps_non_intern_seniority() -> None:
    from datetime import datetime, timezone
    from app.services.internships import intern_card

    card = intern_card(
        {
            "job_id": "myro_ft_1",
            "job_title": "Area Sales Manager",
            "company_name": "Campus Co",
            "listing_venue": "myro",
            "employment_kind": "full_time",
            "seniority_level": None,
            "min_years_experience": 3,
            "is_active": True,
            "listing_confidence": "active",
            "first_seen": 20261220,
            "main_skills": ["Sales"],
        },
        now=datetime(2026, 12, 24, tzinfo=timezone.utc),
    )
    assert card["employment_kind"] == "full_time"
    assert card["seniority_level"] is None


def test_one_internship_in_two_cities_is_one_card_but_a_hosted_post_is_its_own() -> None:
    same = {"role_key": "data intern"}
    jobs = [
        _job("pune", 9, "Accounting", **same), _job("mumbai", 3, "Python", **same),
        _job("other_company", 2, **{**same, "company_name": "Beta"}),
        _job("hosted_1", 8, listing_venue="myro", **same), _job("hosted_2", 7, listing_venue="myro", **same),
    ]
    cards = list_internships(_db("Python", jobs=jobs), user_id="u1")
    assert _ids(cards) == ["hosted_1", "hosted_2", "mumbai", "other_company"]


def test_an_internship_passed_on_in_one_city_leaves_in_the_other() -> None:
    db = _db(jobs=[_job("pune", 9, role_key="data intern"), _job("mumbai", 3, role_key="data intern")])
    db.tables["user_dismissed_job_cards"] = [
        {"user_id": "u1", "job_id": "pune", "company_name": "Acme", "role_key": "data intern"}
    ]
    assert list_internships(db, user_id="u1") == []
