"""CI guard: one ordering answers "how good is this job for me".

Same shape as `test_read_contract.py` — the thing that actually regresses here is
STRUCTURAL, and every instance of it was found by hand, months later.

The history this guards against is specific. "Best fit" once named FOUR different
orderings at once (CONTEXT.md "Match Verdict"):

  * `/market` feed        — a page-relative skill·role·fresh composite
  * ...then overwritten by  `match_score`, for whatever rows happened to be warmed
  * dashboard             — `match_score`
  * Collections (DEFAULT) — `prize × winnability`, a client-side fit score that
                            could disagree with the number printed on the card it
                            was ordering

And `classifyMatch` bucketed by GRADE, only consulting `verdict` when a row had
no grade — so a row could arrive `verdict: "strong", is_strong: true` and still be
filed below the bar. That was `credible-recommendation.ts`, deleted from the
frontend when Match Verdict shipped, grown back one file over. It regrew because
nothing failed when it did.

`tests/dashboard-feed-model.test.ts` holds the frontend half. This is the backend
half.

When one of these fails: do not relax the assertion. A second fit ordering is a
design decision — it needs a name, a label the user can see, and an entry in the
register below with a reason.
"""

from __future__ import annotations

from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]


def _src(rel: str) -> str:
    return (_BACKEND / rel).read_text()


# ── The register ─────────────────────────────────────────────────────────────
#
# Every ordering the job read path is allowed to apply, and what question it
# answers. A debt register, not a permission slip.
#
# Two of the three entries here are GONE, and the register is shorter rather than
# annotated, because a retired ordering that stays listed reads as one that is
# still allowed:
#   * `browse_composite` (`_fit_scores`) was a page-relative skill·role·fresh
#     blend over whatever 500 rows the sample returned. It was declared to
#     "retire with R2"; it retired on 2026-09-24 with the sample itself.
#   * `recency` was the "Newest" half of the sort toggle. A finite list of forty
#     chosen jobs has one order, so there is no toggle to be the other half of.
DECLARED_ORDERINGS = {
    "match_verdict": (
        "MatchEval.match_score + recommendations.rank_matches — THE single "
        "aspirational fit order shared by `/market` (`published_list`) and "
        "live Agent Picks (`recommendations.live_agent_picks`): current "
        "verdicts before stale, aspirational direction (v6 role criterion or "
        "direction_fit), Fit Bar score (v6 fit_score first, else v5 "
        "overall_score), v6 growth criterion, and skill overlap."
    ),
    "retrieval_score": (
        "candidates_for_user's score — must-have-weighted skill overlap + freshness "
        "over the whole corpus — decides which forty jobs are fetched. shortlist_jobs "
        "then adds the direction term from direction_fit.grade, so an on-direction job "
        "moves ahead of a higher raw score. jobs.role_family is the recall filter only. "
        "NOT a fit claim and never shown as a number; the brain's verdict orders what "
        "it has warmed above this order."
    ),
}


def test_agent_picks_attach_the_same_verdict_the_list_does() -> None:
    """Agent Picks are derived live from `user_job_matches` through the same
    recommendation & MatchEval seam as `/market` — never from the retired
    `user_agent_job_picks` copy and never via router-level dict mutation."""
    router_src = _src("app/routers/jobs/match.py")
    assert "recommendations.live_agent_picks" in router_src
    assert "_attach_verdicts" not in router_src
    assert "user_agent_job_picks" not in router_src
    assert "user_agent_job_picks" not in _src("app/repositories/jobs.py")

    proj_src = _src("app/services/job_projection.py")
    assert "MatchEval.model_validate(row)" in proj_src


def test_no_router_reorders_the_list() -> None:
    """/market's order is the judge's overall_score (`published_list`). The feed
    ranker that could reorder by verdict had no caller and was deleted on
    2026-12-11; a reorder in a router is a second ordering."""
    src = _src("app/routers/jobs/list.py")
    assert "published_list.assemble" in src
    assert "_rank_feed_rows" not in src
    assert "reorder=" not in _src("app/routers/jobs/match.py")


def test_the_retired_browse_composite_has_not_grown_back() -> None:
    """`_fit_scores` ranked whatever the 500-row sample happened to return, and its
    own register entry said it would retire. The skill score is computed in SQL.
    The direction term in shortlist_jobs is retrieval_score, graded from skills
    already on the row — a page-relative composite over those rows is still a
    second ordering."""
    src = _src("app/repositories/jobs.py")
    assert "_fit_scores" not in src
    assert "_FIT_WEIGHTS" not in src
    assert "browse_composite" not in DECLARED_ORDERINGS
    assert "retrieval_score" in DECLARED_ORDERINGS


def test_no_undeclared_fit_scorer_has_grown_back() -> None:
    """The frontend twins are deleted (`tests/dashboard-feed-model.test.ts` holds
    that line). Nothing equivalent may appear on the backend."""
    for rel in (
        "app/routers/jobs/list.py",
        "app/repositories/jobs.py",
        "app/services/llm_ranker.py",
        "app/services/matching/ranking.py",
    ):
        src = _src(rel)
        assert "winnability" not in src.lower(), f"{rel}: prize × winnability is deleted"
        assert "def _prize" not in src, f"{rel}: undeclared scorer"


def test_neither_side_still_offers_a_sort_the_other_does_not() -> None:
    """There is no sort lens. A finite list of forty chosen jobs has one order, and
    the "Best fit ⇄ Newest" toggle went with the sample it was reordering.

    This test used to assert the two modes matched on both sides, because a third
    mode added on one side only is how a toggle starts lying about what it does.
    The same failure is now a mode surviving on one side at all."""
    src = _src("app/repositories/jobs.py")
    assert 'sort in {"fresh", "fit"}' not in src

    client = (_BACKEND.parent / "frontend" / "lib" / "api.ts").read_text()
    assert "JobFeedSort" not in client, "the client still offers a sort the server dropped"


def test_every_declared_ordering_says_what_question_it_answers() -> None:
    """A register entry without a reason is a permission slip."""
    for name, reason in DECLARED_ORDERINGS.items():
        assert len(reason) > 40, f"{name}: needs a real reason, not a label"
