"""The /market list shows what the career-ops judge kept."""
from __future__ import annotations

from typing import Any

from app.services.matching.published_list import (
    cause_line,
    larger_cut,
    notice,
    order_by_score,
    skill_lines,
    worth_showing,
)


def test_a_job_under_the_bar_is_not_on_the_list() -> None:
    assert worth_showing(3.4, "Skip") is False
    assert worth_showing(3.5, "Negotiate") is True
    assert worth_showing(4.2, "Apply") is True
    assert worth_showing(4.8, "Skip") is False
    assert worth_showing(None, "Apply") is False


def test_the_list_is_the_judge_s_order() -> None:
    rows = order_by_score([
        {"job_id": "b", "overall_score": 3.6},
        {"job_id": "a", "overall_score": 4.4},
        {"job_id": "c", "overall_score": 4.4},
    ])
    assert [row["job_id"] for row in rows] == ["a", "c", "b"]


def test_eight_from_a_small_pool_names_the_aspirations() -> None:
    assert larger_cut(pool=10, cleared=8) == "aspirations"


def test_eight_from_a_large_pool_names_the_skills() -> None:
    assert larger_cut(pool=200, cleared=8) == "skills"


def test_a_full_list_of_good_jobs_needs_no_cause() -> None:
    assert larger_cut(pool=80, cleared=40) is None


def test_skill_lines_come_from_the_skipped_concerns() -> None:
    lines = skill_lines([
        {"concerns": ["SQL", "SQL", "stakeholder updates"]},
        {"concerns": ["a portfolio piece"]},
    ])
    assert lines == ["SQL", "stakeholder updates", "a portfolio piece"]


def test_the_notice_while_reading_is_not_the_count() -> None:
    text = notice(
        reading=True,
        cause="skills", skills=["SQL"], cv_replaced=False,
    )
    assert text is None


def test_a_finished_short_list_says_which_cut_was_larger() -> None:
    text = notice(
        reading=False,
        cause="skills", skills=["SQL", "a portfolio piece"], cv_replaced=False,
    )
    assert text == cause_line("skills", ["SQL", "a portfolio piece"])


def test_a_replaced_cv_is_named_while_the_new_one_is_read() -> None:
    text = notice(
        reading=True,
        cause=None, skills=[], cv_replaced=True,
    )
    assert text == "These matches are for the CV you replaced. Reading the one you saved."
    assert "Read 0" not in (text or "")


def test_a_card_that_omits_listing_time_does_not_validate() -> None:
    """A default of `is_stale=False` let a builder that forgot the field
    claim every listing was confirmed open. The card must say."""
    import pytest
    from app.schemas.jobs import JobFeedItem
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        JobFeedItem(job_id="j1", job_title="t", company_name=None, job_description=None)


def test_a_card_says_when_its_pay_band_sits_under_the_floor() -> None:
    """A floor never hides a card. It is said on the card instead."""
    from app.schemas.jobs import JobFeedItem
    from app.services.matching.published_list import _card

    row = {
        "job_id": "j1",
        "overall_score": 4.2,
        "recommendation": "Apply",
        "ctc_low_lpa": 24.0,
        "ctc_high_lpa": 32.0,
        "ctc_basis": "estimated",
        "jobs": {"job_title": "Account Executive", "company_name": "Acme", "is_active": True},
    }
    card = JobFeedItem(**_card(row, 35.0))
    assert (card.ctc_low_lpa, card.ctc_high_lpa, card.ctc_basis) == (24.0, 32.0, "estimated")
    assert card.pay_below_floor is True
    # No floor stated: nothing to be under.
    assert JobFeedItem(**_card(row, None)).pay_below_floor is None


def test_a_card_says_when_the_company_published_only_a_title() -> None:
    from app.schemas.jobs import JobFeedItem
    from app.services.matching.published_list import _card

    row = {
        "job_id": "j1",
        "overall_score": 4.0,
        "recommendation": "Apply",
        "jobs": {"job_title": "Credit Manager", "company_name": "Kotak Mahindra Bank",
                 "job_description": "No JD provided on the company page.", "is_active": True},
    }
    assert JobFeedItem(**_card(row)).title_only is True
    row["jobs"]["job_description"] = "Underwrite personal loans. " * 20
    assert JobFeedItem(**_card(row)).title_only is False


def test_one_role_at_one_company_is_one_card_in_any_city() -> None:
    from app.services.matching.published_list import kept

    def row(job_id: str, score: float, city: str) -> dict[str, Any]:
        return {
            "job_id": job_id, "overall_score": score, "recommendation": "Apply",
            "jobs": {"job_title": "Program & Project Mgmt Manager", "company_name": "Accenture",
                     "role_key": "program project mgmt manager",
                     "location_city": city, "is_active": True, "listing_confidence": "active"},
        }

    rows = [row("R00362314", 4.0, "Bengaluru"), row("R00362316", 4.1, "Bengaluru"), row("R1", 3.9, "Pune")]
    assert [r["job_id"] for r in kept({}, rows)] == ["R00362316"]
    # The opening in a city they look in stands for the role, not the best one anywhere.
    in_pune = {"target_locations": ["Pune"]}
    assert [r["job_id"] for r in kept(in_pune, rows)] == ["R1"]


# ── Verdict Currency (#55 S1): a returning person's list does not vanish ─────

_PROFILE = {
    "target_role_titles": ["Data Analyst"],
    "target_seniority": "mid",
    "target_locations": ["Bengaluru"],
}


def _keys(baseline: int, profile: dict | None = None) -> tuple[str, str]:
    from app.services import onboarding_service

    prof = {**(profile or _PROFILE), "baseline_version_id": baseline}
    return onboarding_service.eval_context_key(prof), onboarding_service.context_key(prof)


def _row(job_id: str, score: float, *, eval_hash: str | None, direction: str | None, baseline: int = 7) -> dict:
    return {
        "job_id": job_id,
        "overall_score": score,
        "recommendation": "Apply",
        "eval_context_hash": eval_hash,
        "target_context_hash": direction,
        "baseline_version_id": baseline,
        "jobs": {"job_title": job_id, "is_active": True},
    }


class _Repo:
    def __init__(self, stack: list[dict], *, baseline: int = 7, profile: dict | None = None) -> None:
        self._stack = stack
        self._baseline = baseline
        self._profile = profile or _PROFILE

    def get_user_profile_targeting(self, user_id: str) -> dict:
        return dict(self._profile)

    def get_latest_baseline_id(self, user_id: str) -> int:
        return self._baseline

    def get_user_match_stack(self, user_id: str) -> list[dict]:
        return self._stack


def test_a_stale_verdict_is_shown_after_every_current_one() -> None:
    """A prompt bump or a distilled fact used to hide the whole list. A stale
    verdict now shows, marked, and never outranks a current one."""
    from app.services.matching.published_list import assemble

    now, direction = _keys(7)
    cards, judgment = assemble(_Repo([
        _row("stale-high", 4.8, eval_hash="an-older-prompt", direction=direction),
        _row("current-low", 3.6, eval_hash=now, direction=direction),
        _row("predates-the-key", 4.0, eval_hash=None, direction=direction),
    ]), "u1")

    assert [c["job_id"] for c in cards] == ["current-low", "stale-high", "predates-the-key"]
    assert [c["rereading"] for c in cards] == [False, True, True]
    assert judgment["cv_replaced"] is False


def _in_role(row: dict, role: str, city: str) -> dict:
    return {**row, "jobs": {**row["jobs"], "company_name": "Axis", "role_key": role, "location_city": city,
                            "openings": 456}}


def test_a_role_with_a_current_card_has_no_stale_one_and_is_not_read_again() -> None:
    from app.services.matching.published_list import assemble, due_a_reread

    now, direction = _keys(7)
    repo = _Repo([
        _in_role(_row("teller-new", 3.6, eval_hash=now, direction=direction), "teller", "Bengaluru"),
        _in_role(_row("teller-old", 4.8, eval_hash="older", direction=direction), "teller", "Bengaluru"),
        _in_role(_row("lead-old", 4.0, eval_hash="older", direction=direction), "lead", "Bengaluru"),
        _in_role(_row("lead-older", 3.9, eval_hash="older", direction=direction), "lead", "Bengaluru"),
        _in_role(_row("elsewhere", 4.9, eval_hash="older", direction=direction), "analyst", "Pune"),
    ])
    cards, _ = assemble(repo, "u1")

    assert [(c["job_id"], c["rereading"]) for c in cards] == [("teller-new", False), ("lead-old", True)]
    assert cards[0]["openings"] == 456

    repo.get_shown_verdict_keys = lambda _uid, *, floor: repo._stack  # type: ignore[attr-defined]
    profile = {**_PROFILE, "baseline_version_id": 7}
    assert [row["job_id"] for row in due_a_reread(repo, "u1", profile)] == ["lead-old"]


def test_another_direction_s_verdict_is_not_shown() -> None:
    from app.services.matching.published_list import assemble

    _, left_direction = _keys(7, {**_PROFILE, "target_role_titles": ["Product Manager"]})
    cards, judgment = assemble(_Repo([
        _row("old-direction", 4.6, eval_hash="whatever", direction=left_direction),
    ]), "u1")

    assert cards == []
    assert judgment["cv_replaced"] is False


def test_a_replaced_cv_still_shows_the_old_list_while_the_new_one_is_read() -> None:
    from app.services.matching.published_list import assemble

    old_eval, old_direction = _keys(6)
    cards, judgment = assemble(_Repo([
        _row("from-the-old-cv", 4.2, eval_hash=old_eval, direction=old_direction, baseline=6),
    ], baseline=7), "u1")

    assert [c["job_id"] for c in cards] == ["from-the-old-cv"]
    assert cards[0]["rereading"] is False
    assert judgment["cv_replaced"] is True


def test_a_replaced_cv_from_another_direction_is_not_shown() -> None:
    """Replacing a Sales CV with a Video/Data CV and switching direction must
    never show the old Sales cards under the new direction (#363)."""
    from app.services.matching.published_list import assemble

    sales_profile = {**_PROFILE, "target_role_titles": ["Specialized Sales"]}
    old_eval, old_sales_direction = _keys(6, sales_profile)
    cards, judgment = assemble(_Repo([
        _row("old-sales-card", 4.4, eval_hash=old_eval, direction=old_sales_direction, baseline=6),
    ], baseline=7), "u1")

    assert cards == []
    assert judgment["cv_replaced"] is False


def test_a_replaced_cv_stays_on_screen_while_early_new_verdicts_are_skips(monkeypatch) -> None:
    """While the new CV's pile is still being read and only <3.5 Skip verdicts
    have landed so far, keep the old CV's same-direction list visible instead of
    flashing an empty screen at '2 of 1,000 opened' (#363)."""
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    list_reading._LOCAL.clear()

    profile_with_roles = {**_PROFILE, "target_roles": ["Data Analytics"]}
    old_eval, old_direction = _keys(6, profile_with_roles)
    now_eval, now_direction = _keys(7, profile_with_roles)
    skip_1 = {
        **_row("new-skip-1", 2.4, eval_hash=now_eval, direction=now_direction, baseline=7),
        "recommendation": "Skip",
    }
    skip_2 = {
        **_row("new-skip-2", 2.8, eval_hash=now_eval, direction=now_direction, baseline=7),
        "recommendation": "Skip",
    }
    old_good = _row("from-the-old-cv", 4.2, eval_hash=old_eval, direction=old_direction, baseline=6)

    repo_reading = _PileRepo(
        [old_good, skip_1, skip_2],
        ["new-skip-1", "new-skip-2", "unread-1", "unread-2"],
    )
    cards, judgment = assemble(repo_reading, "u1")
    assert [c["job_id"] for c in cards] == ["from-the-old-cv"]
    assert judgment["cv_replaced"] is True
    assert judgment["reading"] is True
    assert judgment["read"] == 2
    assert judgment["pending"] == 2

    # Once the entire pile has been read on v7 and still 0 jobs cleared 3.5,
    # reading is done so the old CV fallback retires honestly.
    repo_exhausted = _PileRepo([old_good, skip_1, skip_2], ["new-skip-1", "new-skip-2"])
    cards_done, judgment_done = assemble(repo_exhausted, "u1")
    assert cards_done == []
    assert judgment_done["cv_replaced"] is False
    assert judgment_done["reading"] is False


def test_a_prompt_version_bump_leaves_the_card_count_unchanged(monkeypatch) -> None:
    """ARCHITECTURE_RETURN_LOOP.md 'Done means': a bump re-reads, it does not empty."""
    from app.services import llm_ranker
    from app.services.matching.published_list import assemble

    now, direction = _keys(7)
    repo = _Repo([
        _row("a", 4.4, eval_hash=now, direction=direction),
        _row("b", 3.9, eval_hash=now, direction=direction),
    ])
    before, _ = assemble(repo, "u1")
    monkeypatch.setattr(llm_ranker, "PROMPT_VERSION", llm_ranker.PROMPT_VERSION + "-next")
    after, _ = assemble(repo, "u1")

    assert len(before) == len(after) == 2
    assert all(c["rereading"] for c in after)


# ── List Reading (ADR-0027): a full list stops reading and offers more ──────

class _PileRepo(_Repo):
    def __init__(self, stack: list[dict], pool: list[str]) -> None:
        super().__init__(stack, profile={**_PROFILE, "target_roles": ["Data Analytics"]})
        self._pool = pool

    def get_cached_pile(self, _user_id: str, **_kw: Any) -> dict[str, Any]:
        return {
            "pile_id": "pid-test",
            "followed_ids": [],
            "rest_ids": list(self._pool),
            "followed_companies": [],
        }


def _pile(cleared: int, unread: int) -> _PileRepo:
    now, direction = _keys(7, {**_PROFILE, "target_roles": ["Data Analytics"]})
    stack = [_row(f"good-{i}", 4.2, eval_hash=now, direction=direction) for i in range(cleared)]
    pool = [f"good-{i}" for i in range(cleared)] + [f"unread-{i}" for i in range(unread)]
    return _PileRepo(stack, pool)


def test_a_full_list_stops_reading_and_offers_more(monkeypatch) -> None:
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    cards, judgment = assemble(_pile(cleared=40, unread=300), "u1")
    assert len(cards) == 40
    assert judgment["reading"] is False
    assert judgment["can_read_more"] is True
    assert judgment["pending"] == 300


def test_a_list_short_of_forty_waits_for_user_pull_until_warm_runs(monkeypatch) -> None:
    from app.services.background import debounce
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    monkeypatch.setattr(debounce.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    debounce._LOCAL_CLAIMS.clear()
    # Idle: never claims `reading=True` without an active run/claim.
    _, idle_judgment = assemble(_pile(cleared=12, unread=300), "u1")
    assert idle_judgment["reading"] is False
    assert idle_judgment["can_read_more"] is True

    # Active warm claim: reports `reading=True` honestly while worker runs.
    debounce.claim("feed_warm:u1", 180)
    try:
        _, active_judgment = assemble(_pile(cleared=12, unread=300), "u1")
        assert active_judgment["reading"] is True
        assert active_judgment["can_read_more"] is False
    finally:
        debounce._LOCAL_CLAIMS.clear()


def test_after_read_more_claim_the_full_list_reports_reading(monkeypatch) -> None:
    from app.services import onboarding_service
    from app.services.background import debounce
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    monkeypatch.setattr(debounce.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    debounce._LOCAL_CLAIMS.clear()
    ctx = onboarding_service.eval_context_key({**_PROFILE, "target_roles": ["Data Analytics"], "baseline_version_id": 7})
    list_reading.ask_for_more("u1", ctx, cleared=40)
    debounce.claim("feed_warm:u1", 180)
    try:
        _, judgment = assemble(_pile(cleared=40, unread=300), "u1")
        assert judgment["reading"] is True and judgment["can_read_more"] is False
    finally:
        debounce._LOCAL_CLAIMS.clear()


def test_nothing_left_to_read_offers_nothing(monkeypatch) -> None:
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    _, judgment = assemble(_pile(cleared=40, unread=0), "u1")
    assert judgment["reading"] is False and judgment["can_read_more"] is False


# ── Followed companies first (#72 M0) ───────────────────────────────────────

class _FollowedPileRepo(_PileRepo):
    """A cached pile carrying followed-company jobs at the front."""

    def __init__(self, stack: list[dict], pool: list[str], followed_pool: list[str]) -> None:
        super().__init__(stack, pool)
        self._followed_pool = followed_pool

    def get_followed_company_names(self, user_id: str) -> set[str]:
        return {"Acme"}

    def get_cached_pile(self, _user_id: str, **_kw: Any) -> dict[str, Any]:
        lead = set(self._followed_pool)
        return {
            "pile_id": "pid-followed",
            "followed_ids": list(self._followed_pool),
            "rest_ids": [jid for jid in self._pool if jid not in lead],
            "followed_companies": ["Acme"],
        }


def _full_list_with_followed(followed_pool: list[str]) -> _FollowedPileRepo:
    now, direction = _keys(7, {**_PROFILE, "target_roles": ["Data Analytics"]})
    stack = [_row(f"good-{i}", 4.2, eval_hash=now, direction=direction) for i in range(40)]
    pool = [f"good-{i}" for i in range(40)] + [f"unread-{i}" for i in range(300)]
    return _FollowedPileRepo(stack, pool, followed_pool)


def test_a_full_list_offers_evaluating_followed_companies_without_fake_reading_state(monkeypatch) -> None:
    """ADR-0027 amended: unread followed-company roles keep `can_read_more=True`
    even on a 40-card list, and `reading` is True only while a worker claim runs."""
    from app.services.background import debounce
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    monkeypatch.setattr(debounce.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    debounce._LOCAL_CLAIMS.clear()
    _, idle = assemble(_full_list_with_followed(["at-acme"]), "u1")
    assert idle["reading"] is False
    assert idle["can_read_more"] is True

    debounce.claim("feed_warm:u1", 180)
    try:
        _, active = assemble(_full_list_with_followed(["at-acme"]), "u1")
        assert active["reading"] is True
        assert active["can_read_more"] is False
    finally:
        debounce._LOCAL_CLAIMS.clear()


def test_once_followed_jobs_are_read_a_full_list_offers_more_again(monkeypatch) -> None:
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    _, judgment = assemble(_full_list_with_followed(["good-0"]), "u1")
    assert judgment["reading"] is False
    assert judgment["can_read_more"] is True


def test_a_card_at_a_followed_company_says_so(monkeypatch) -> None:
    from app.services.matching import list_reading
    from app.services.matching.published_list import assemble

    monkeypatch.setattr(list_reading.settings, "redis_url", "")
    list_reading._LOCAL.clear()
    now, direction = _keys(7, {**_PROFILE, "target_roles": ["Data Analytics"]})
    at_acme = {**_row("at-acme", 4.2, eval_hash=now, direction=direction),
               "jobs": {"job_title": "Analyst", "company_name": "Acme", "is_active": True}}
    elsewhere = {**_row("elsewhere", 4.0, eval_hash=now, direction=direction),
                 "jobs": {"job_title": "Analyst", "company_name": "Other", "is_active": True}}
    cards, _ = assemble(_FollowedPileRepo([at_acme, elsewhere], ["elsewhere"], ["at-acme"]), "u1")
    assert {c["job_id"]: c["followed_company"] for c in cards} == {"at-acme": True, "elsewhere": False}


def test_compute_match_skill_demand_counts_and_detects_gaps() -> None:
    from app.services.matching.published_list import compute_match_skill_demand

    matches = [
        {"jobs": {"main_skills": ["Python", "LangChain", "Docker"]}},
        {"jobs": {"main_skills": ["Python", "LangChain", "Kubernetes"]}},
        {"jobs": {"main_skills": ["LangChain", "FastAPI"]}},
    ]
    user_has = {"python", "docker"}

    demand = compute_match_skill_demand(matches, user_has, limit=8)
    assert len(demand) == 5
    # LangChain appears in all 3 jobs; user does not have it -> have is False
    assert demand[0] == {"skill": "LangChain", "jobs": 3, "have": False}
    # Python appears in 2 jobs; user has it -> have is True
    assert demand[1] == {"skill": "Python", "jobs": 2, "have": True}

    skills_dict = {d["skill"]: (d["jobs"], d["have"]) for d in demand}
    assert skills_dict["LangChain"] == (3, False)
    assert skills_dict["Python"] == (2, True)
    assert skills_dict["Docker"] == (1, True)
    assert skills_dict["FastAPI"] == (1, False)
    assert skills_dict["Kubernetes"] == (1, False)


def test_compute_match_skill_demand_deduplicates_within_same_job() -> None:
    from app.services.matching.published_list import compute_match_skill_demand

    matches = [
        {"jobs": {"main_skills": ["Python", "python", "Python  "]}},
    ]
    demand = compute_match_skill_demand(matches, {"python"}, limit=8)
    assert len(demand) == 1
    assert demand[0] == {"skill": "Python", "jobs": 1, "have": True}


def test_compute_match_skill_demand_caps_at_limit() -> None:
    from app.services.matching.published_list import compute_match_skill_demand

    matches = [
        {"jobs": {"main_skills": [f"Skill_{i}" for i in range(15)]}},
    ]
    demand = compute_match_skill_demand(matches, set(), limit=8)
    assert len(demand) == 8


def test_compute_match_skill_demand_empty_matches() -> None:
    from app.services.matching.published_list import compute_match_skill_demand

    demand = compute_match_skill_demand([], set(), limit=8)
    assert demand == []


def test_assemble_computes_skill_demand_from_canonical_user_skill_keys_and_all_cards() -> None:
    from app.services.matching.published_list import assemble

    now, direction = _keys(7)
    vetted = {
        **_row("vetted-1", 4.3, eval_hash=now, direction=direction),
        "jobs": {
            "job_title": "Data Analyst",
            "company_name": "Acme",
            "is_active": True,
            "main_skills": ["SQL", "LangChain"],
        },
    }
    discovery = {
        "job_id": "disc-1",
        "matched_skills": ["Python"],
        "jobs": {
            "job_title": "BI Analyst",
            "company_name": "Beta",
            "is_active": True,
            "main_skills": ["Python", "LangChain"],
        },
    }

    class _DemandRepo(_Repo):
        def get_cached_pile(self, user_id: str) -> None:
            return None

        def user_skill_keys(self, user_id: str) -> set[str]:
            return {"sql"}

        def get_followed_company_names(self, user_id: str) -> list[str]:
            return ["Beta"]

        def discover_deterministic_feed(self, *args, **kwargs) -> list[dict]:
            return [discovery]

    cards, judgment = assemble(_DemandRepo([vetted]), "u1")
    assert len(cards) == 2
    assert judgment["skill_demand"] == [
        {"skill": "LangChain", "jobs": 2, "have": False},
        {"skill": "Python", "jobs": 1, "have": True},
        {"skill": "SQL", "jobs": 1, "have": True},
    ]


