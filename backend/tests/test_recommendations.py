"""Unified Career-Ops recommendations — aspirational ranking and live Agent Picks."""

from __future__ import annotations

from typing import Any

from app.services.matching import fit_bar, recommendations


def _row(
    job_id: str,
    *,
    score: float | None,
    fit_score: int | None = None,
    criteria: list[dict[str, Any]] | None = None,
    rec: str = "Apply",
    summary: str = "Strong overlap on growth + lifecycle; you'd hit the ground running.",
    overlap: float = 50.0,
    tier: str | None = None,
    seniority_compatibility: str | None = "compatible",
    active: bool = True,
    listing_confidence: str = "active",
    main_skills: list[str] | None = None,
    pick_reason: str | None = None,
    company: str | None = None,
    title: str | None = None,
    city: str | None = "Bengaluru",
    role_key: str | None = None,
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "overall_score": score,
        "fit_score": fit_score,
        "criteria": criteria,
        "recommendation": rec,
        "summary": summary,
        "pick_reason": pick_reason,
        "overlap_score": overlap,
        "legitimacy_tier": tier,
        "seniority_compatibility": seniority_compatibility,
        "jobs": {
            "is_active": active,
            "listing_confidence": listing_confidence,
            "job_title": title or f"Role {job_id}",
            "role_key": role_key if role_key is not None else (title or f"Role {job_id}").lower(),
            "company_name": company if company is not None else f"Company {job_id}",
            "location_city": city,
            "location_country": "India",
            "main_skills": main_skills,
        },
    }


def test_selects_only_strong_apply_verdicts() -> None:
    stack = [
        _row("j1", score=4.6),                  # strong + Apply → in
        _row("j2", score=3.9),                  # below the 80 lead bar (ungradable) → out
        _row("j3", score=4.0, rec="Skip"),      # strong score but Skip → out
        _row("j4", score=None),                 # never rated → out
        _row("j5", score=2.9, rec="Apply"),     # Grade D / 58 Stretch → out
    ]
    picks = recommendations.select_picks(stack)
    assert [p.row["job_id"] for p in picks] == ["j1"]


def test_ranks_by_score_and_assigns_tiers() -> None:
    stack = [
        _row("mid", score=4.1),
        _row("top", score=4.8),
        _row("bull", score=4.3),
    ]
    picks = recommendations.select_picks(stack)
    assert [p.row["job_id"] for p in picks] == ["top", "bull", "mid"]
    assert [p.agent_rank for p in picks] == [1, 2, 3]
    assert [p.tier for p in picks] == ["bullseye", "bullseye", "strong"]


def test_drops_inactive_jobs() -> None:
    stack = [
        _row("good", score=4.5),
        _row("delisted", score=4.4, active=False),
        _row("uncertain", score=4.8, listing_confidence="uncertain"),
    ]
    picks = recommendations.select_picks(stack)
    assert [p.row["job_id"] for p in picks] == ["good"]


def test_no_fabrication_and_strict_reader_voice_gate() -> None:
    """ADR-0024: Picks require clean 2nd-person prose; 3rd-person evaluator text
    ('the candidate', 'they') is rejected even if the score is high."""
    stack = [
        _row("has_why", score=4.2, pick_reason="Your GTM track record lines up with this charter."),
        _row("no_why", score=4.7, summary="   "),
        _row(
            "third_person",
            score=4.9,
            summary="This role at Google is a strong fit for the candidate's target roles, and they may adapt.",
        ),
    ]
    picks = recommendations.select_picks(stack)
    assert [p.row["job_id"] for p in picks] == ["has_why"]
    assert picks[0].narrative == "Your GTM track record lines up with this charter."


def test_incompatible_seniority_or_stretch_verdict_is_never_picked() -> None:
    """A pick can never contradict its own ring verdict."""
    stack = [
        _row("good", score=4.2, seniority_compatibility="compatible"),
        _row("incompatible", score=4.8, seniority_compatibility="incompatible"),
    ]
    picks = recommendations.select_picks(stack)
    assert [p.row["job_id"] for p in picks] == ["good"]


def test_one_pick_per_company_and_caps_at_max_picks() -> None:
    stack = [
        _row("google-1", score=4.8, company="Google"),
        _row("google-2", score=4.7, company="Google"),
        *[_row(f"c{i}", score=4.0 + i * 0.02, company=f"Firm {i}") for i in range(15)],
    ]
    picks = recommendations.select_picks(stack)
    ids = [p.row["job_id"] for p in picks]
    assert len(picks) == recommendations.MAX_PICKS
    assert "google-1" in ids
    assert "google-2" not in ids


# ── unified aspirational ranking (v5 direction_fit + v6 criteria) ────────────

SALES = frozenset({"regional sales", "sales process", "market share"})


def test_aspiration_outranks_the_score_on_both_picks_and_market_list() -> None:
    stack = [
        _row("off", score=4.9, main_skills=["Welding", "Forklift"]),
        _row("on", score=4.1, main_skills=["Regional Sales", "Sales Process"]),
    ]
    picks = recommendations.select_picks(stack, vocabulary=SALES)
    market = recommendations.kept({}, stack, vocabulary=SALES)

    assert [p.row["job_id"] for p in picks] == ["on", "off"]
    assert [p.direction for p in picks] == ["on_direction", "off_direction"]
    assert [r["job_id"] for r in market] == ["on", "off"]


def test_v6_role_and_growth_criteria_drive_aspirational_order() -> None:
    """When v6 criteria exist, `role` determines aspirational direction and
    `growth` breaks ties between equal fit scores."""
    stack = [
        _row(
            "pivot-high-score",
            score=4.5,
            fit_score=90,
            criteria=[{"key": "role", "score": 25}, {"key": "growth", "score": 0}],
        ),
        _row(
            "target-steady",
            score=4.1,
            fit_score=82,
            criteria=[{"key": "role", "score": 100}, {"key": "growth", "score": 50}],
        ),
        _row(
            "target-direct-growth",
            score=4.1,
            fit_score=82,
            criteria=[{"key": "role", "score": 100}, {"key": "growth", "score": 100}],
        ),
    ]
    picks = recommendations.select_picks(stack)
    market = recommendations.kept({}, stack)

    expected = ["target-direct-growth", "target-steady", "pivot-high-score"]
    assert [p.row["job_id"] for p in picks] == expected
    assert [p.direction for p in picks] == ["on_direction", "on_direction", "off_direction"]
    assert [r["job_id"] for r in market] == expected


def test_an_ungradable_listing_sits_between_on_and_off_direction() -> None:
    stack = [
        _row("off", score=4.8, main_skills=["Welding"]),
        _row("unknown", score=4.2, main_skills=None),
        _row("on", score=4.0, main_skills=["Regional Sales", "Market Share"]),
    ]
    picks = recommendations.select_picks(stack, vocabulary=SALES)
    assert [p.row["job_id"] for p in picks] == ["on", "unknown", "off"]


def test_current_verdicts_always_outrank_stale_verdicts() -> None:
    stack = [
        _row("stale-higher", score=4.9),
        _row("current-lower", score=4.1),
    ]
    standings = {"stale-higher": "stale", "current-lower": "current"}
    picks = recommendations.select_picks(stack, standing_of=lambda r: standings[r["job_id"]])
    assert [(p.row["job_id"], p.rereading) for p in picks] == [
        ("current-lower", False),
        ("stale-higher", True),
    ]


def test_the_apply_bar_is_the_lead_line() -> None:
    assert fit_bar.LEAD == 80
    stack = [_row("just_under", score=3.99), _row("at_bar", score=4.0)]
    assert [p.row["job_id"] for p in recommendations.select_picks(stack)] == ["at_bar"]


# ── thin band top-up with on-direction reach ─────────────────────────────────


def test_thin_band_tops_up_with_on_direction_reach() -> None:
    stack = [
        _row("pick", score=4.4, main_skills=["Regional Sales", "Sales Process"]),
        _row("reach", score=3.8, main_skills=["Market Share", "Sales Process"]),
    ]
    picks = recommendations.select_picks(stack, vocabulary=SALES)
    assert [p.row["job_id"] for p in picks] == ["pick", "reach"]
    assert [p.tier for p in picks] == ["bullseye", "reach"]
    assert [p.direction for p in picks] == ["on_direction", "on_direction"]


def test_reach_never_fills_with_off_direction_or_ungradable() -> None:
    stack = [
        _row("pick", score=4.4, main_skills=["Regional Sales", "Sales Process"]),
        _row("off", score=3.9, main_skills=["Welding", "Forklift"]),
        _row("ungradable", score=3.9, main_skills=None),
    ]
    picks = recommendations.select_picks(stack, vocabulary=SALES)
    assert [p.row["job_id"] for p in picks] == ["pick"]


def test_a_band_that_is_not_thin_is_never_padded_and_fill_stops_at_min() -> None:
    on = ["Regional Sales", "Sales Process"]
    full_stack = [
        _row("p1", score=4.6, main_skills=on),
        _row("p2", score=4.4, main_skills=on),
        _row("p3", score=4.2, main_skills=on),
        _row("r1", score=3.9, main_skills=on),
    ]
    assert [p.row["job_id"] for p in recommendations.select_picks(full_stack, vocabulary=SALES)] == [
        "p1", "p2", "p3",
    ]

    reach_only = [_row(f"r{i}", score=3.9 - i * 0.01, main_skills=on) for i in range(6)]
    picks = recommendations.select_picks(reach_only, vocabulary=SALES)
    assert len(picks) == recommendations.MIN_PICKS
    assert {p.tier for p in picks} == {"reach"}


def test_nothing_below_the_credibility_floor_is_ever_shown() -> None:
    on = ["Regional Sales", "Sales Process"]
    stack = [_row("weak", score=3.4, main_skills=on)]
    assert recommendations.select_picks(stack, vocabulary=SALES) == []


def test_the_band_prefers_pick_reason_over_summary() -> None:
    stack = [_row("j1", score=4.5, pick_reason="Your renewals work is most of this JD.")]
    picks = recommendations.select_picks(stack)
    assert picks[0].narrative == "Your renewals work is most of this JD."


# ── passed-on directions ─────────────────────────────────────────────────────

DATA = frozenset({"pyspark", "data pipelines", "etl"})


def test_a_direction_you_rejected_twice_stops_showing_up() -> None:
    stack = [
        _row("data", score=4.6, main_skills=["PySpark", "Data Pipelines"]),
        _row("sales", score=4.1, main_skills=["Regional Sales", "Sales Process"]),
    ]
    picks = recommendations.select_picks(stack, vocabulary=SALES, passed_on=[DATA])
    market = recommendations.kept({}, stack, vocabulary=SALES, passed_on=[DATA])
    assert [p.row["job_id"] for p in picks] == ["sales"]
    assert [r["job_id"] for r in market] == ["sales"]


def test_your_own_direction_outranks_a_pattern_read_off_your_skips() -> None:
    stack = [_row("both", score=4.4, main_skills=["Regional Sales", "Sales Process", "PySpark", "ETL"])]
    picks = recommendations.select_picks(stack, vocabulary=SALES, passed_on=[DATA])
    assert [p.row["job_id"] for p in picks] == ["both"]


# ── live_agent_picks end-to-end derivation (no user_agent_job_picks table) ──

_PROFILE = {
    "target_role_titles": ["Data Analyst"],
    "target_seniority": "mid",
    "target_locations": ["Bengaluru"],
    "target_location_countries": ["India"],
}


def _judged_for(row: dict[str, Any], profile: dict[str, Any] = _PROFILE) -> dict[str, Any]:
    from app.services import onboarding_service

    keyed = {**profile, "baseline_version_id": 7}
    return {
        **row,
        "eval_context_hash": onboarding_service.eval_context_key(keyed),
        "target_context_hash": onboarding_service.context_key(keyed),
    }


class _LiveRepo:
    _db = None
    client = None

    def __init__(
        self,
        stack: list[dict[str, Any]],
        *,
        dismissed: list[str] | None = None,
        saved: list[str] | None = None,
        passed_on: list[str] | None = None,
    ) -> None:
        self._stack = stack
        self._dismissed = dismissed or []
        self._saved = saved or []
        self._passed_on = passed_on or []

    def get_list_columns(self, _user_id: str) -> dict[str, Any]:
        return dict(_PROFILE)

    def get_latest_baseline_id(self, _user_id: str) -> int:
        return 7

    def get_user_match_stack(self, _user_id: str, *, dismissed: set[str] | None = None) -> list[dict[str, Any]]:
        return self._stack

    def get_dismissed_job_card_ids(self, _user_id: str) -> list[str]:
        return list(self._dismissed)

    def get_saved_job_ids(self, _user_id: str) -> list[str]:
        return list(self._saved)

    def passed_on_directions(self, _user_id: str) -> list[str]:
        return list(self._passed_on)

    def get_followed_company_names(self, _user_id: str) -> list[str]:
        return []


def test_live_agent_picks_derives_from_matches_blanks_agent_comment_and_drops_gone_or_downgraded() -> None:
    left_profile = {**_PROFILE, "target_role_titles": ["Sales Manager"]}
    stack = [
        _judged_for(_row("keep", score=4.5, pick_reason="Your analytics work fits this team.")),
        _judged_for(_row("skipped", score=4.6, pick_reason="Your analytics work fits this team.")),
        _judged_for(_row("saved", score=4.7, pick_reason="Your analytics work fits this team.")),
        _judged_for(_row("downgraded", score=2.9, rec="Skip", pick_reason="Doesn't match your Data & AI path.")),
        _judged_for(_row("wrong-city", score=4.6, city="Chennai", pick_reason="Your analytics work fits.")),
        _judged_for(_row("left-dir", score=4.8, pick_reason="Your sales work fits."), left_profile),
        {**_judged_for(_row("stale", score=4.8, pick_reason="Your work fits this charter.")), "eval_context_hash": "old"},
    ]
    repo = _LiveRepo(stack, dismissed=["skipped"], saved=["saved"], passed_on=["Engineering & Data"])

    cards, passed_names = recommendations.live_agent_picks(repo, "u1")

    assert [(c["job_id"], c["rereading"]) for c in cards] == [("keep", False), ("stale", True)]
    assert all(c["agent_comment"] == "" for c in cards)
    assert cards[0]["pick_reason"] == "Your analytics work fits this team."
    assert passed_names == ["Engineering & Data"]


# ── One card per role (#82) ──────────────────────────────────────────────────


def _ids(rows: list[dict[str, Any]]) -> list[str]:
    return [row["job_id"] for row in rows]


def test_one_role_in_one_city_is_one_card_and_the_best_copy_wins() -> None:
    rows = [
        _row("best", score=4.6, company="Axis", title="Branch:Teller_Pune", role_key="branch teller", city="Pune"),
        _row("copy", score=4.2, company="Axis", title="Branch: Teller 48213", role_key="branch teller", city="Pune"),
    ]
    assert _ids(recommendations.dedupe_roles(rows)) == ["best"]


def test_one_title_with_two_skills_is_two_cards() -> None:
    rows = [
        _row("java", score=4.6, company="Accenture", title="Custom Software Engineer",
             role_key="custom software engineer | java · 5"),
        _row("sap", score=4.2, company="Accenture", title="Custom Software Engineer",
             role_key="custom software engineer | sap abap · 5"),
    ]
    assert _ids(recommendations.dedupe_roles(rows)) == ["java", "sap"]


def test_the_same_role_in_another_city_or_company_is_its_own_card() -> None:
    rows = [
        _row("pune", score=4.6, company="Axis", role_key="teller", city="Pune"),
        _row("thane", score=4.5, company="Axis", role_key="teller", city="Thane"),
        _row("kotak", score=4.4, company="Kotak", role_key="teller", city="Pune"),
    ]
    assert _ids(recommendations.dedupe_roles(rows)) == ["pune", "thane", "kotak"]
