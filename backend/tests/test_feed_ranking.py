"""Card projection seam — job_projection.to_feed_card / to_agent_pick_card.

Replaces the deleted router-level `_attach_verdicts` mutation: one projection
hydrates a `user_job_matches` (+ embedded `jobs`) row with Match Verdict,
ADR-0024 reader-voice narrative, pay band, and title-only status.
"""
from __future__ import annotations

from typing import Any

from app.repositories.jobs import JobsRepository
from app.services.job_projection import to_agent_pick_card, to_feed_card


def _row(
    job_id: str,
    *,
    overall: float | None = 4.2,
    fit_score: int | None = None,
    overlap: float = 70.0,
    rec: str = "Apply",
    sen: str = "compatible",
    pick_reason: str | None = None,
    summary: str | None = None,
    description: str | None = "Full role description " * 30,
    track_id: int | None = None,
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "overall_score": overall,
        "fit_score": fit_score,
        "overlap_score": overlap,
        "recommendation": rec,
        "grade": "A",
        "seniority_compatibility": sen,
        "legitimacy_tier": "high_confidence",
        "archetype": "builder",
        "pick_reason": pick_reason,
        "summary": summary,
        "track_id": track_id,
        "matched_skills": ["Python"],
        "jobs": {
            "job_title": f"Role {job_id}",
            "company_name": "Acme",
            "job_description": description,
            "main_skills": ["Python", "SQL"],
            "is_active": True,
            "listing_confidence": "active",
        },
    }


def test_to_feed_card_projects_match_verdict_and_v6_fit_score() -> None:
    v5 = to_feed_card(_row("a", overall=4.5))
    assert v5["verdict"] == "strong"
    assert v5["match_score"] == 90
    assert v5["is_strong"] is True

    v6 = to_feed_card(_row("b", overall=4.0, fit_score=87))
    assert v6["match_score"] == 87
    assert v6["verdict"] == "strong"


def test_to_feed_card_enforces_reader_voice_on_pick_reason() -> None:
    assert "pick_reason" in JobsRepository._MATCH_EVAL_BADGE_COLS
    assert "fit_score" in JobsRepository._MATCH_EVAL_BADGE_COLS
    assert "criteria" in JobsRepository._MATCH_EVAL_BADGE_COLS

    clean = to_feed_card(_row("a", pick_reason=" You already ran this billing rewrite. "))
    dirty = to_feed_card(
        _row("b", pick_reason=None, summary="This role is strong for the candidate and they fit.")
    )
    assert clean["pick_reason"] == "You already ran this billing rewrite."
    assert dirty["pick_reason"] is None


def test_to_agent_pick_card_blanks_agent_comment_and_carries_track_and_title_only() -> None:
    card = to_agent_pick_card(
        _row(
            "a",
            pick_reason="Your pipeline work directly fits.",
            description="No JD provided.",
            track_id=7,
        ),
        rank=1,
        tier="strong",
        direction="on_direction",
    )
    assert card["agent_rank"] == 1
    assert card["agent_tier"] == "strong"
    assert card["agent_direction"] == "on_direction"
    assert card["agent_comment"] == ""
    assert card["pick_reason"] == "Your pipeline work directly fits."
    assert card["track_id"] == 7
    assert card["title_only"] is True
    assert card["on_direction"] is True
