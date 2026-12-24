"""Followed companies first (#72 M0, #75 Decision 6) — pile.py and the drain.

Live jobs at companies a person follows, matching their Title Filter, country,
and level, lead the Pile (capped per company by `FOLLOWED_PER_COMPANY`) and are
judged even when the list is already full.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.services.matching import feed_warm, list_reading, pile, published_list
from app.services.matching.title_filter import TitleFilter
from tests.supabase_fake import InMemorySupabase


def _hit(job_id: str, company: str, *, role: str | None = None, score: float = 2.5, jd: bool = True) -> dict[str, Any]:
    return {"job_id": job_id, "company_name": company, "role_key": role or job_id, "title_score": score,
            "hit_count": 1, "boosted": False, "has_jd": jd}


def _build(hits: list[dict[str, Any]], *, follows: list[str] = [], **tables: Any) -> tuple[pile.CachedPile, InMemorySupabase]:
    db = InMemorySupabase(tables={"user_piles": [], **tables}, rpcs={"title_scan_rows": hits})
    profile = {
        "target_role_titles": ["Account Executive"], "target_location_countries": ["India"],
        "target_locations": ["Pune", "Mumbai"],
    }
    built = asyncio.run(pile.build(
        db, "me", profile, followed_companies=follows, tf=TitleFilter(positive=("account executive",)),
    ))
    return built, db


def test_followed_jobs_lead_the_pile_and_leave_the_rest_from_one_scan() -> None:
    built, db = _build(
        [_hit("fresh-1", "Gamma"), _hit("acme-1", "Acme"), _hit("beta-1", "Beta"), _hit("fresh-2", "Delta")],
        follows=["Beta", "Acme"],
    )
    assert built.followed == ["acme-1", "beta-1"]
    assert sorted(built.rest) == ["fresh-1", "fresh-2"]
    assert [name for name, _ in db.rpc_calls].count("title_scan_rows") == 1


def test_a_followed_company_leads_with_its_best_few() -> None:
    built, _ = _build(
        [_hit(f"acme-{n:02d}", "Acme", score=3.5 - n / 100) for n in range(pile.FOLLOWED_PER_COMPANY + 2)],
        follows=["Acme"],
    )
    assert built.followed == [f"acme-{n:02d}" for n in range(pile.FOLLOWED_PER_COMPANY)]
    assert built.rest == ["acme-10", "acme-11"]


def test_the_pile_keeps_its_best_after_the_cities_not_before() -> None:
    """The API returned 1,000 rows of the scan, so a job in the person's own city
    ranked past that was never considered, nor one at a company they follow."""
    delhi = [_hit(f"delhi-{n}", "Gamma", score=3.5) for n in range(pile.PILE_LIMIT)]
    hits = [*delhi, _hit("in-pune", "Delta", score=1.0), _hit("followed", "Acme", score=1.0)]
    jobs = [*(_in(h["job_id"], "Delhi") for h in delhi), _in("in-pune", "Pune"), _in("followed", "Mumbai")]
    built, _ = _build(hits, follows=["Acme"], jobs=jobs)
    assert (built.followed, built.rest) == (["followed"], ["in-pune"])

    many = [_hit(f"pune-{n}", "Gamma") for n in range(pile.PILE_LIMIT + 5)]
    assert len(_build(many)[0].rest) == pile.PILE_LIMIT


# ── One opening per role (#82) ─────────────────────────────────────────────


def _in(job_id: str, city: str) -> dict[str, Any]:
    return {"job_id": job_id, "location_city": city, "location_country": "India", "is_active": True}


def test_a_role_open_in_two_of_their_cities_is_read_once() -> None:
    hits = [_hit("pune", "Axis", role="teller", jd=False), _hit("mumbai", "Axis", role="teller"),
            _hit("kotak", "Kotak", role="teller")]
    jobs = [_in("pune", "Pune"), _in("mumbai", "Mumbai"), _in("kotak", "Pune")]
    assert sorted(_build(hits, jobs=jobs)[0].ids) == ["kotak", "mumbai"]

    # The one already judged for them stands for the role, or it is judged twice.
    judged = [{"id": 1, "user_id": "me", "job_id": "pune"}]
    assert sorted(_build(hits, jobs=jobs, user_job_matches=judged)[0].ids) == ["kotak", "pune"]


def test_the_opening_in_their_city_stands_for_the_role() -> None:
    hits = [_hit("delhi", "Axis", role="teller"), _hit("pune", "Axis", role="teller", jd=False)]
    assert _build(hits, jobs=[_in("delhi", "Delhi"), _in("pune", "Pune")])[0].ids == ["pune"]


def test_a_followed_companys_places_go_to_different_roles() -> None:
    same = [_hit(f"teller-{n}", "Axis", role="teller", score=3.5) for n in range(pile.FOLLOWED_PER_COMPANY)]
    built, _ = _build([*same, _hit("analyst", "Axis")], follows=["Axis"])
    assert len(built.followed) == 2 and "analyst" in built.followed


def test_a_role_they_passed_on_is_not_read_in_another_city() -> None:
    hits = [_hit("pune", "Axis", role="teller"), _hit("mumbai", "Axis", role="teller"),
            _hit("lead", "Axis"), _hit("lead-2", "Axis", role="lead")]
    passed = [
        {"user_id": "me", "job_id": "pune", "company_name": "Axis", "role_key": "teller"},
        # One dead link: the role's other opening stays.
        {"user_id": "me", "job_id": "lead", "company_name": None, "role_key": None},
        {"user_id": "someone-else", "job_id": "x", "company_name": "Axis", "role_key": "lead"},
    ]
    assert _build(hits, user_dismissed_job_cards=passed)[0].ids == ["lead-2"]


# ── The drain ──────────────────────────────────────────────────────────────

_PROFILE = {"target_roles": ["Sales"], "cv_markdown": "cv"}


class _DrainRepo:
    def __init__(self, *, judged: set[str]) -> None:
        self._judged = judged

    def get_user_profile_targeting(self, _user_id: str) -> dict[str, Any]:
        return dict(_PROFILE)

    def get_latest_baseline_id(self, _user_id: str) -> int:
        return 1

    def get_followed_company_names(self, _user_id: str) -> set[str]:
        return {"Acme"}

    def get_cached_pile(self, _user_id: str, **_kw: Any) -> dict[str, Any]:
        return {
            "pile_id": "pid-drain",
            "followed_ids": ["acme-1"],
            "rest_ids": ["fresh-1", "fresh-2"],
            "followed_companies": ["Acme"],
        }

    def get_shown_verdict_keys(self, _user_id: str, *, floor: float) -> list[dict[str, Any]]:
        return []

    def get_cached_match_evals(self, _user_id: str, ids: list[str]) -> dict[str, Any]:
        ctx = feed_warm.onboarding_service.eval_context_key({**_PROFILE, "baseline_version_id": 1})
        return {j: {"overall_score": 3.0, "eval_context_hash": ctx} for j in ids if j in self._judged}

    def get_user_match_stack(self, _user_id: str) -> list[dict[str, Any]]:
        return []


@pytest.fixture
def _full_list(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The list is already full; record what the drain judges."""
    rated: list[list[str]] = []

    async def _warm(_repo: Any, _provider: Any, _user_id: str, ids: list[str], **_kw: Any) -> int:
        rated.append(list(ids))
        return len(ids)

    monkeypatch.setattr(published_list, "cleared_current", lambda *_a: 40)
    monkeypatch.setattr(list_reading, "read_target", lambda *_a: 40)
    monkeypatch.setattr(feed_warm, "warm_feed_shortlist", _warm)
    monkeypatch.setattr(feed_warm, "_continue_drain", lambda *_a, **_kw: None)
    return rated


def test_a_full_list_still_reads_a_followed_company_s_job(_full_list: list[list[str]]) -> None:
    written = asyncio.run(feed_warm.run_feed_warm(_DrainRepo(judged=set()), object(), "u1"))  # type: ignore[arg-type]

    assert written == 1
    assert _full_list == [["acme-1"]]  # and none of the ordinary pile


def test_a_full_list_with_its_followed_jobs_read_reads_nothing(_full_list: list[list[str]]) -> None:
    written = asyncio.run(feed_warm.run_feed_warm(_DrainRepo(judged={"acme-1"}), object(), "u1"))  # type: ignore[arg-type]

    assert written == 0
    assert _full_list == []
