from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.repositories.jobs import JobsRepository
from app.schemas import MatchEval
from app.services.job_projection import MATCH_JD_SNIPPET_CHARS, to_job_match


def test_to_job_match_preserves_row_batch_week_for_historical_cards() -> None:
    match = to_job_match(
        {
            "id": 1,
            "job_id": "job-old",
            "batch_week": "2026-05-25",
            "overlap_score": 81,
            "matched_skills": [],
            "is_recommended": True,
            "baseline_version_id": 17,
            "target_context_hash": "current-target",
            # The matcher (match_credibility) writes a string label here, not a
            # bool. Use the real persisted value so this test exercises the actual
            # write→read contract (a bool fixture hid the prod-500 type drift).
            "seniority_compatibility": "compatible",
            "jobs": {
                "job_title": "Analyst",
                "company_name": "Acme",
                "first_seen": 20260601,
                "last_seen": 20200101,
                "is_active": False,
            },
        },
        date(2026, 6, 1),
    )

    assert match.batch_week == date(2026, 5, 25)
    assert match.first_seen == "2026-06-01"
    assert match.last_seen_at is None
    assert match.is_stale is True
    assert match.is_active is False
    assert match.is_recommended is True
    assert match.baseline_version_id == 17
    assert match.target_context_hash == "current-target"
    assert match.seniority_compatibility == "compatible"


def _match(jobs: dict):
    return to_job_match(
        {
            "id": 1,
            "job_id": "job-1",
            "overlap_score": 70,
            "matched_skills": [],
            "is_recommended": True,
            "jobs": jobs,
        },
        date(2026, 6, 1),
    )


def test_a_recent_discovery_is_stale_until_it_is_confirmed_open():
    """Yesterday's crawl marker used to read as fresh. Nothing checked it."""
    today = int(datetime.now(timezone.utc).strftime("%Y%m%d"))
    job = {
        "first_seen": today,
        "last_seen": today,
        "is_active": True,
        "listing_confidence": "active",
    }

    assert _match(job).is_stale is True
    assert JobsRepository._feed_shape_row(job, None)["is_stale"] is True


def test_a_confirmed_listing_is_not_stale_however_old_discovery_is():
    stamp = datetime.now(timezone.utc) - timedelta(days=1)
    job = {
        "first_seen": 20200101,
        "last_seen": 20200101,
        "is_active": True,
        "listing_confidence": "active",
        "last_verified_live_at": stamp.isoformat(),
        "last_conclusive_verification_at": stamp.isoformat(),
        "reactivated_at": stamp.isoformat(),
    }

    assert _match(job).is_stale is False
    assert JobsRepository._feed_shape_row(job, None)["is_stale"] is False


@pytest.mark.parametrize("label", ["compatible", "incompatible", "unknown", None])
def test_to_job_match_round_trips_every_seniority_label(label) -> None:
    """The matcher emits a string label, never a bool. All three labels (and
    NULL) must round-trip through the read seam — the regression for the prod
    500 that fired only for users whose rows carried a non-bool value."""
    match = to_job_match(
        {"id": 1, "job_id": "j", "seniority_compatibility": label, "jobs": {}},
        date(2026, 6, 1),
    )
    assert match.seniority_compatibility == label


def test_match_eval_rejects_the_bool_drift() -> None:
    """A bool in seniority_compatibility is exactly the drift that 500'd prod.
    The typed seam must reject it here — at one clear, tested boundary — not at
    the per-user response gate."""
    with pytest.raises(ValidationError):
        MatchEval.model_validate({"seniority_compatibility": True})


def test_match_eval_ignores_unknown_columns() -> None:
    """Tolerant by design: a newly-added persisted column never narrows the read
    or 500s the dashboard."""
    ev = MatchEval.model_validate({"overlap_score": 80, "a_brand_new_column": "x"})
    assert ev.overlap_score == 80


# ── Match Verdict — the fusion seam is the test surface ───────────────────────

def _eval(**over) -> MatchEval:
    base = {
        "overlap_score": 70,
        "overall_score": 4.0,
        "is_recommended": True,
        "recommendation": "Apply",
        "seniority_compatibility": "compatible",
    }
    base.update(over)
    return MatchEval.model_validate(base)


def test_match_score_is_brain_spined_not_raw_overlap() -> None:
    """THE fix: the number reflects the brain's holistic eval, not raw overlap.
    A job with high skill overlap but a weak brain score reads LOW."""
    ev = _eval(overlap_score=90, overall_score=2.0)  # lots of skills, weak match
    assert ev.match_score == 40   # 2.0/5*100 — not 90
    assert ev.verdict == "stretch"


def test_checking_is_provisional_overlap_only_before_brain() -> None:
    """Before the async brain runs (overall_score None) the number is overlap-only
    and the verdict is the honest provisional 'checking' — never a fake-final."""
    ev = _eval(overall_score=None, overlap_score=63)
    assert ev.match_score == 63
    assert ev.verdict == "checking"
    assert ev.is_strong is False


def test_strong_requires_credibility_and_a_real_overlap_floor() -> None:
    ev = _eval(overall_score=4.2, overlap_score=75)
    assert ev.verdict == "strong"
    assert ev.is_strong is True
    assert ev.match_score == 84


def test_strong_is_earned_by_the_eval_not_the_recommended_flag() -> None:
    """The market feed warms its picks with is_recommended=False (so they don't
    flood the dashboard top-3), but a genuine strong match must still read 'strong'
    there. Strong is gated by the eval quality — high score, apply, compatible,
    real overlap — never by the top-3 promotion flag."""
    ev = _eval(overall_score=4.2, overlap_score=75, is_recommended=False)
    assert ev.verdict == "strong"
    assert ev.is_strong is True


def test_strong_is_denied_without_skill_coverage_even_if_brain_is_generous() -> None:
    """The invariant: cannot read 'strong' with too few of the required skills,
    however high the brain scores it. The number can be generous; the word cannot."""
    ev = _eval(overall_score=4.8, overlap_score=25)  # below the overlap floor
    assert ev.match_score == 96
    assert ev.verdict != "strong"
    assert ev.is_strong is False


def test_incompatible_seniority_never_beats_stretch() -> None:
    ev = _eval(overall_score=4.5, seniority_compatibility="incompatible")
    assert ev.verdict == "stretch"


def test_worth_it_is_the_decent_middle() -> None:
    ev = _eval(overall_score=3.2, recommendation="Skip", is_recommended=False)
    assert ev.verdict == "worth_it"


def test_verdict_reaches_the_response_through_the_single_reader() -> None:
    """to_job_match is the one place the verdict is set — no surface re-derives it."""
    match = to_job_match(
        {
            "id": 1,
            "job_id": "j",
            "overlap_score": 75,
            "overall_score": 4.2,
            "is_recommended": True,
            "recommendation": "Apply",
            "seniority_compatibility": "compatible",
            "jobs": {},
        },
        date(2026, 6, 1),
    )
    assert match.match_score == 84
    assert match.verdict == "strong"
    assert match.is_strong is True


def test_match_eval_reads_v6_fit_score_and_enforces_reader_voice_narrative() -> None:
    """v6 fit_score leads over overall_score, and reader_narrative drops any
    3rd-person evaluator summary ('the candidate', 'they') per ADR-0024."""
    ev_v6 = _eval(
        overall_score=3.8,
        fit_score=84,
        criteria=[{"key": "role", "score": 100}, {"key": "growth", "score": 75}],
        pick_reason="Your GTM track record matches this charter.",
        summary="This role fits the candidate's target roles.",
    )
    assert ev_v6.match_score == 84
    assert ev_v6.criterion_score("role") == 100
    assert ev_v6.criterion_score("growth") == 75
    assert ev_v6.reader_narrative == "Your GTM track record matches this charter."

    ev_dirty = _eval(
        pick_reason=None,
        summary="This role at Google is a strong fit for the candidate, and they adapt well.",
    )
    assert ev_dirty.reader_narrative is None

    projected = to_job_match(
        {
            "id": 9,
            "job_id": "j-dirty",
            "overlap_score": 70,
            "overall_score": 4.2,
            "recommendation": "Apply",
            "seniority_compatibility": "compatible",
            "summary": "The candidate has relevant skills and they should apply.",
            "pick_reason": None,
            "jobs": {"job_title": "Account Manager", "company_name": "Google"},
        },
        date(2026, 12, 21),
    )
    assert projected.summary is None
    assert projected.pick_reason is None


# ── JD snippet bound (payload weight, ARCHITECTURE_READ_PATH.md S4-followup) ──
#
# job_description averaged 3,734 chars and was 59.8% of the /jobs/matches
# payload (56KB of 93KB for 15 matches), while every consumer but desktop's
# JdPanel truncates it anyway — card snippets to 200 chars, mobile to 260.
# List payloads now carry a bounded snippet + a flag; the full text is fetched
# on demand from GET /jobs/{job_id}/description.


def _match_with_description(description: str | None):
    return to_job_match(
        {
            "id": 1,
            "job_id": "job-1",
            "batch_week": "2026-06-01",
            "overlap_score": 50,
            "matched_skills": [],
            "is_recommended": True,
            "baseline_version_id": 1,
            "target_context_hash": "ctx",
            "jobs": {"job_title": "Engineer", "job_description": description},
        },
        date(2026, 6, 1),
    )


def test_long_job_description_is_bounded_and_flagged() -> None:
    match = _match_with_description("x" * 5000)
    assert match.job_description is not None
    assert len(match.job_description) == MATCH_JD_SNIPPET_CHARS
    # The flag is what tells the JD panel to go fetch the rest.
    assert match.job_description_truncated is True


def test_short_job_description_is_untouched_and_not_flagged() -> None:
    # Comfortably above the 200/260 the card and mobile truncate to, so a
    # description this size must survive whole and cost no extra fetch.
    body = "y" * 400
    match = _match_with_description(body)
    assert match.job_description == body
    assert match.job_description_truncated is False


def test_missing_job_description_is_not_flagged_as_truncated() -> None:
    match = _match_with_description(None)
    assert match.job_description is None
    assert match.job_description_truncated is False


def test_snippet_bound_exceeds_every_client_side_truncation() -> None:
    # Guards the bound against being lowered below what consumers already slice
    # to — card snippetOf() default is 200, mobile slices at 260. If this ever
    # fails, the snippet stopped being self-sufficient for those surfaces.
    assert MATCH_JD_SNIPPET_CHARS >= 260


def test_a_saved_card_says_when_the_company_published_only_a_title() -> None:
    """#74: the Saved rows read this projection; the verdict on a job with no
    description was read off its title, and the row says so."""
    stub = "No JD provided on the company page. Matching and skill extraction are limited."
    assert _match({"job_title": "Credit Manager", "job_description": stub}).title_only is True
    assert _match({"job_title": "Credit Manager", "job_description": "Underwrite loans. " * 30}).title_only is False
