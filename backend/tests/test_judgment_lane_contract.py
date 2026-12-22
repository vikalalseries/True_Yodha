"""No ranking, verdict or triage path may reach a small model.

The rule is old (`feedback_no_cheap_models_judgment`, ADR-0017) and the machinery
to enforce it exists — `JUDGMENT_OR_TIERS` drops any tier containing a model in
`_JUDGMENT_UNSAFE_MODELS`, by exclusion, so a reorder cannot leak one. What was
missing was anything checking that the ranking ROUTES actually use it.

They did not. Until 2026-08-04, `POST /jobs/feed/warm` (which decides the ten
cards a user sees first), the on-open brain write, and
`POST /jobs/analyse/{id}/stream` (the fit rationale, charged at 10 XP) all depended on
the interactive lane, whose lead tier was `google/gemma-3-4b-it` — the model
the tier table itself names for ranking banker jobs to a senior SWE with zero
errors. A confidently-wrong shortlist is invisible to fallback logic: nothing
errors, nothing retries, and the user simply gets the wrong jobs.

So the contract is asserted where it can be checked mechanically: at the route's
dependency, and at the resolved model list. `POST /jobs/{id}/brain` and
`POST /jobs/feed/warm` are Durable Answer requests that enqueue
`job_brain_eval` and `feed_warm`; the worker is the judgment path. The warm
used to take a user-blocking lane and await the model inside the
request. Since 2026-12-23 every click shares `get_click_provider` (strong only).
"""

from __future__ import annotations

import pytest

from fastapi.routing import APIRoute

from app.main import app
from app.services import llm_provider as lp

# Routes whose output IS a judgment — a rank, a verdict, a grade, a rationale.
# Add a route here the day it starts asking a model "is this job good for them".
# `POST /jobs/analyse/{id}/stream` was the first; it had no caller and was
# deleted 2026-12-10 (#68 J1). The prep brief is graded against the job's
# requirements and is held to the same floor.
JUDGMENT_ROUTES = {
    ("POST", "/jobs/{job_id}/prep/brief"),
}

# The factories that are allowed to serve them. Both derive their tiers from
# JUDGMENT_OR_TIERS, so neither can reach a small model.
JUDGMENT_SAFE_FACTORIES = {
    lp.get_judgment_provider,
    lp.get_click_provider,
}

PROVIDER_FACTORIES = {
    lp.get_llm_provider,
} | JUDGMENT_SAFE_FACTORIES


def _provider_factories_for(route: APIRoute) -> set:
    return {
        dependency.call
        for dependency in route.dependant.dependencies
        if dependency.call in PROVIDER_FACTORIES
    }


def test_every_judgment_route_uses_a_judgment_safe_provider() -> None:
    seen: set[tuple[str, str]] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods:
            key = (method, route.path)
            if key not in JUDGMENT_ROUTES:
                continue
            seen.add(key)
            factories = _provider_factories_for(route)
            assert factories, f"{key} declares no LLM provider dependency"
            unsafe = factories - JUDGMENT_SAFE_FACTORIES
            assert not unsafe, (
                f"{key} resolves a judgment call through "
                f"{sorted(f.__name__ for f in unsafe)} — that lane can reach a "
                "small model. Use get_click_provider (user waiting) "
                "or get_judgment_provider (background)."
            )
    missing = JUDGMENT_ROUTES - seen
    assert not missing, f"judgment routes vanished from the app — renamed or deleted? {missing}"


@pytest.mark.parametrize("path", ["/jobs/feed/warm", "/jobs/feed/read-more"])
def test_starting_the_feed_drain_does_not_resolve_a_model_on_the_request(path: str) -> None:
    """Both enqueue `feed_warm` and return. Read more (ADR-0027) is the same
    Durable Answer as the warm: the request never waits on a model."""
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path != path or "POST" not in route.methods:
            continue
        assert not _provider_factories_for(route), (
            f"POST {path} enqueues feed_warm — a provider dependency "
            "means the request can wait on a model"
        )
        return
    raise AssertionError(f"POST {path} vanished from the app")


def test_feed_warm_worker_uses_the_judgment_provider() -> None:
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app/services/matching/feed_warm.py").read_text()
    assert '@background.handler("feed_warm")' in src
    # The worker resolves the provider. The request path must not.
    # Keyword args (the CV the drain started with) may follow the user id.
    handler = src.split('@background.handler("feed_warm")', 1)[1]
    assert "await run_feed_warm(" in handler
    assert "get_judgment_provider()" in handler


def test_opening_a_job_does_not_resolve_a_model_on_the_request() -> None:
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path != "/jobs/{job_id}/brain" or "POST" not in route.methods:
            continue
        assert not _provider_factories_for(route), (
            "POST /jobs/{job_id}/brain is a Durable Answer — a provider "
            "dependency means the request can wait on a model"
        )
        return
    raise AssertionError("POST /jobs/{job_id}/brain vanished from the app")


def test_job_brain_eval_worker_uses_the_judgment_provider() -> None:
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app/services/matching/on_demand.py").read_text()
    assert "get_judgment_provider" in src
    assert '@background.handler("job_brain_eval")' in src


def test_feed_warm_yields_to_a_live_match_run() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    route = (root / "app/routers/jobs/list.py").read_text()
    warm = (root / "app/services/matching/feed_warm.py").read_text()
    dispatch = (root / "app/services/job_refresh/_dispatch.py").read_text()
    assert "user_has_live_refresh" in route
    assert "feed_warm.yielded" in route
    assert "user_has_live_refresh" in warm
    assert "stage=pre_eval" in warm
    assert "def user_has_live_refresh" in dispatch
    assert "job_refresh:live:" in dispatch


def test_judgment_safe_factories_cannot_reach_a_small_model() -> None:
    """The route contract above is only worth as much as this one.

    Asserted on the TIER TABLES rather than a built provider, because a provider
    built without API keys is empty and would pass vacuously.
    """
    for tiers in (lp.JUDGMENT_OR_TIERS, lp.WRITER_OR_TIERS):
        leaked = [m for tier in tiers for m in tier if m in lp._JUDGMENT_UNSAFE_MODELS]
        assert not leaked, f"small model on a judgment lane: {leaked}"


def test_the_background_lane_is_still_the_thing_being_guarded_against() -> None:
    """Falsifies the whole file: if the free-first background ladder ever stops
    carrying a small model, these assertions prove nothing and this suite should
    be re-derived rather than left as decoration."""
    reachable = {m for tier in lp.OR_TIERS for m in tier}
    assert reachable & lp._JUDGMENT_UNSAFE_MODELS, (
        "the background lane no longer reaches any small model — the judgment/"
        "background split may be obsolete; re-check before trusting this suite"
    )
