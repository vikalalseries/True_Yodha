from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import pytest

from app.security import ServiceUnavailable
from app.services.job_refresh import _dispatch
from app.services.job_refresh.facade import JobRefresh
from app.services.job_refresh.types import (
    PROGRESS_LABELS,
    QUEUED_STRANDED_SECONDS,
    RefreshState,
    SEARCH_FAILED,
    SEARCH_RETRYING,
    SEARCH_TIMED_OUT,
    SEARCH_UNAVAILABLE,
)
from app.services.jobs_workflow import MatchComputeOutcome


def test_dispatch_runs_inline_when_redis_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "   ")
    monkeypatch.setattr(
        _dispatch,
        "_enqueue_refresh_rq",
        lambda **_kwargs: pytest.fail("local mode must not enqueue"),
    )
    states: list[tuple[str, Any]] = []
    monkeypatch.setattr(_dispatch, "_write_state", lambda user_id, state: states.append((user_id, state)))

    async def fake_run(*_args: Any, **_kwargs: Any) -> MatchComputeOutcome:
        return MatchComputeOutcome(kind="written", matches_written=2, batch_week=date(2026, 6, 1))

    monkeypatch.setattr(_dispatch._pipeline, "run", fake_run)

    async def run() -> None:
        ticket = await _dispatch.dispatch(
            user_id="user-1",
            batch_week=date(2026, 6, 1),
            excluded_job_ids=[],
        )
        assert ticket.state == "queued"
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(run())

    assert [state.state for _, state in states] == ["queued", "computing", "done"]
    assert states[-1][0] == "user-1"
    assert states[-1][1].matches_written == 2


def test_dispatch_refuses_when_redis_has_no_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """A dead Job Runner used to inline the Match Run on the API event loop,
    which blocked the progress stream and looked like a hung first step."""
    monkeypatch.setattr(_dispatch.settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(_dispatch, "_has_active_refresh_worker", lambda: False)
    monkeypatch.setattr(
        _dispatch,
        "_enqueue_refresh_rq",
        lambda **_kwargs: pytest.fail("must not enqueue to an unserved queue"),
    )
    writes: list[Any] = []
    monkeypatch.setattr(_dispatch, "_write_state", lambda _user_id, state: writes.append(state))


    async def run() -> None:
        # ServiceUnavailable: the boundary passes "try again" through, not a blank 5xx.
        with pytest.raises(ServiceUnavailable) as ei:
            await _dispatch.dispatch(
                user_id="user-1",
                batch_week=date(2026, 6, 1),
                excluded_job_ids=[],
            )
        assert ei.value.status_code == 503
        assert ei.value.detail == SEARCH_UNAVAILABLE

    asyncio.run(run())
    assert writes == []


def test_start_does_not_charge_when_the_runner_is_down(monkeypatch: pytest.MonkeyPatch, judgment_wallet) -> None:
    monkeypatch.setattr(_dispatch, "cannot_run", lambda: True)
    before = judgment_wallet.balance

    repo = _RefreshRepo(new_jobs=0)
    with pytest.raises(ServiceUnavailable) as ei:
        asyncio.run(JobRefresh.start("user-1", repo, date(2026, 6, 1)))  # type: ignore[arg-type]
    assert ei.value.status_code == 503
    assert ei.value.detail == SEARCH_UNAVAILABLE
    assert judgment_wallet.balance == before


def _queued() -> RefreshState:
    return RefreshState(
        ticket_id="t1",
        state="queued",
        progress_label=PROGRESS_LABELS["queued"],
        batch_week=date(2026, 6, 1),
    )


def test_abandon_stranded_fails_the_ticket_when_the_runner_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(_dispatch, "_has_active_refresh_worker", lambda: False)
    monkeypatch.setattr(_dispatch, "read_state", lambda _u, _t: _queued())
    monkeypatch.setattr(_dispatch, "_cancel_queued_job", lambda _u, _t: None)
    writes: list[RefreshState] = []
    monkeypatch.setattr(_dispatch, "_write_state", lambda _u, state: writes.append(state))


    result = asyncio.run(_dispatch.abandon_stranded("u1", "t1", queued_for=float(QUEUED_STRANDED_SECONDS)))
    assert result is not None
    assert result.state == "failed"
    assert result.error == SEARCH_UNAVAILABLE
    assert writes and writes[-1].state == "failed"


def test_abandon_stranded_waits_while_a_runner_is_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(_dispatch, "_has_active_refresh_worker", lambda: True)
    monkeypatch.setattr(_dispatch, "read_state", lambda _u, _t: _queued())

    def _no_write(*_a: Any, **_k: Any) -> None:
        raise AssertionError("a live runner is a wait, not a failure")

    monkeypatch.setattr(_dispatch, "_write_state", _no_write)

    result = asyncio.run(_dispatch.abandon_stranded("u1", "t1", queued_for=30.0))
    assert result is None


def test_abandon_stranded_does_not_fire_before_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(_dispatch, "_has_active_refresh_worker", lambda: False)

    result = asyncio.run(_dispatch.abandon_stranded("u1", "t1", queued_for=QUEUED_STRANDED_SECONDS - 1))
    assert result is None


def test_abandon_stranded_does_not_overwrite_a_started_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(_dispatch, "_has_active_refresh_worker", lambda: False)
    started = RefreshState(
        ticket_id="t1",
        state="computing",
        progress_label=PROGRESS_LABELS["computing"],
        batch_week=date(2026, 6, 1),
    )
    monkeypatch.setattr(_dispatch, "read_state", lambda _u, _t: started)
    monkeypatch.setattr(_dispatch, "_cancel_queued_job", lambda _u, _t: None)

    def _no_write(*_a: Any, **_k: Any) -> None:
        raise AssertionError("must not fail a ticket the runner already picked up")

    monkeypatch.setattr(_dispatch, "_write_state", _no_write)

    result = asyncio.run(_dispatch.abandon_stranded("u1", "t1", queued_for=30.0))
    assert result is None


class _RefreshRepo:
    def __init__(self, new_jobs: int = 0) -> None:
        self.batch_week_arg: date | None = date(1999, 1, 1)
        self._new_jobs = new_jobs

    def get_existing_match_job_ids(self, user_id: str, batch_week: date | None = None) -> list[str]:
        self.batch_week_arg = batch_week
        assert user_id == "user-1"
        return ["old-job", "older-job"]

    def count_new_jobs_for_user(self, user_id: str) -> int:
        assert user_id == "user-1"
        return self._new_jobs


def _fake_ticket(**kwargs: Any):
    return type(
        "Ticket",
        (),
        {
            "id": "ticket-1",
            "state": "queued",
            "progress_label": "Waiting to start",
            "batch_week": kwargs["batch_week"],
            "matches_written": None,
        },
    )()


def test_refresh_excludes_all_prior_match_jobs_for_novelty(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _RefreshRepo(new_jobs=0)
    captured: dict[str, Any] = {}

    async def fake_dispatch(**kwargs: Any):
        captured.update(kwargs)
        return _fake_ticket(**kwargs)

    monkeypatch.setattr(_dispatch, "cannot_run", lambda: False)
    monkeypatch.setattr("app.services.job_refresh._dispatch.dispatch", fake_dispatch)

    ticket = asyncio.run(JobRefresh.start("user-1", repo, date(2026, 6, 1)))  # type: ignore[arg-type]

    assert ticket.id == "ticket-1"
    assert repo.batch_week_arg is None
    assert captured["excluded_job_ids"] == ["old-job", "older-job"]


def test_refresh_has_no_upfront_wallet_debit(monkeypatch: pytest.MonkeyPatch, judgment_wallet) -> None:
    """#68 P4: Match Run takes no upfront flat debit; verdicts meter 1 coin each."""
    repo = _RefreshRepo(new_jobs=12)
    before = judgment_wallet.balance

    async def fake_dispatch(**kwargs: Any):
        return _fake_ticket(**kwargs)

    monkeypatch.setattr(_dispatch, "cannot_run", lambda: False)
    monkeypatch.setattr("app.services.job_refresh._dispatch.dispatch", fake_dispatch)

    asyncio.run(JobRefresh.start("user-1", repo, date(2026, 6, 1)))  # type: ignore[arg-type]

    assert judgment_wallet.balance == before


def test_a_failed_run_does_not_surface_the_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "   ")
    states: list[Any] = []
    monkeypatch.setattr(_dispatch, "_write_state", lambda _u, state: states.append(state))

    async def boom(*_a: Any, **_k: Any) -> MatchComputeOutcome:
        raise RuntimeError("httpx.InvalidURL URL component 'query' too long")

    monkeypatch.setattr(_dispatch._pipeline, "run", boom)

    final = asyncio.run(_dispatch._run_inline("u1", "t1", date(2026, 6, 1), []))

    assert final.state == "failed"
    assert final.error == SEARCH_FAILED
    assert "InvalidURL" not in (final.error or "")
    assert "query too long" not in (final.error or "")
    assert any(s.progress_label == SEARCH_RETRYING for s in states)


def test_one_retry_inside_the_ticket_still_lands(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "   ")
    states: list[Any] = []
    monkeypatch.setattr(_dispatch, "_write_state", lambda _u, state: states.append(state))
    calls = {"n": 0}

    async def flaky(*_a: Any, **_k: Any) -> MatchComputeOutcome:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("blip")
        return MatchComputeOutcome(kind="written", matches_written=3, batch_week=date(2026, 6, 1))

    monkeypatch.setattr(_dispatch._pipeline, "run", flaky)

    final = asyncio.run(_dispatch._run_inline("u1", "t1", date(2026, 6, 1), []))

    assert calls["n"] == 2
    assert final.state == "done"
    assert final.matches_written == 3
    assert any(s.progress_label == SEARCH_RETRYING for s in states)


def test_timeout_is_a_named_failure() -> None:
    from app.services.job_refresh import _failure

    kind, message = _failure.classify(TimeoutError("deadline"))
    assert kind == "timeout"
    assert message == SEARCH_TIMED_OUT
    assert "deadline" not in message


def test_rq_connection_is_binary_state_connection_is_decoded(monkeypatch) -> None:
    """Regression: RQ pickles job payloads, so its Redis connection MUST be
    binary. A decoded (decode_responses=True) RQ connection crashes the worker
    with UnicodeDecodeError on dequeue → no worker → every refresh is refused.
    App JSON state stays on a decoded connection."""
    from app.services.job_refresh import _redis_state

    monkeypatch.setattr(_redis_state.settings, "redis_url", "redis://localhost:6379/0")

    rq = _redis_state._rq_connection()
    state = _redis_state._connection()

    assert rq.connection_pool.connection_kwargs.get("decode_responses") in (None, False)
    assert state.connection_pool.connection_kwargs.get("decode_responses") is True


def test_live_index_tracks_queued_and_clears_on_done(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "")
    _dispatch.clear_inline_state()
    week = date(2026, 6, 1)
    queued = _dispatch._state("t1", "queued", week)
    _dispatch._write_state("user-live", queued)
    assert _dispatch.user_has_live_refresh("user-live") is True
    done = _dispatch._state("t1", "done", week, matches_written=3)
    _dispatch._write_state("user-live", done)
    assert _dispatch.user_has_live_refresh("user-live") is False


def test_live_index_ignores_a_stale_ticket_clearing_a_newer_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_dispatch.settings, "redis_url", "")
    _dispatch.clear_inline_state()
    week = date(2026, 6, 1)
    _dispatch._write_state("u", _dispatch._state("t1", "queued", week))
    _dispatch._write_state("u", _dispatch._state("t2", "computing", week))
    assert _dispatch.user_has_live_refresh("u") is True
    _dispatch._write_state("u", _dispatch._state("t1", "done", week, matches_written=1))
    assert _dispatch.user_has_live_refresh("u") is True
    _dispatch._write_state("u", _dispatch._state("t2", "failed", week, error="x"))
    assert _dispatch.user_has_live_refresh("u") is False


def test_job_refresh_runs_on_fast_work_lane_and_bills_real_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Manual Myro Search must run on the fast Work Lane inside `billed_to(user_id)`
    so real seekers can reach OpenRouter while test accounts stay on $0 Groq."""
    from app.services import llm_spender
    from app.services.background import dispatch as bg_dispatch, registry

    assert "job_refresh" in registry.registered_job_types()

    real_user = "11111111-1111-1111-1111-111111111111"
    test_user = "22222222-2222-2222-2222-222222222222"
    monkeypatch.setattr(llm_spender, "test_account_ids", lambda: frozenset({test_user}))
    monkeypatch.setattr(_dispatch.settings, "redis_url", "")
    _dispatch.clear_inline_state()

    seen_openrouter_allowed: dict[str, bool] = {}

    async def fake_pipeline_run(user_id: str, *_args: Any, **_kwargs: Any) -> MatchComputeOutcome:
        seen_openrouter_allowed[user_id] = llm_spender.openrouter_allowed()
        return MatchComputeOutcome(kind="written", matches_written=4, batch_week=date(2026, 6, 1))

    monkeypatch.setattr(_dispatch._pipeline, "run", fake_pipeline_run)

    for uid in (real_user, test_user):
        payload = {
            "user_id": uid,
            "ticket_id": f"ticket-{uid[:4]}",
            "batch_week": "2026-06-01",
            "excluded_job_ids": [],
        }
        asyncio.run(bg_dispatch._invoke("job_refresh", payload, allow_retry=True))

    assert seen_openrouter_allowed == {real_user: True, test_user: False}
    done_state = _dispatch.read_state(real_user, "ticket-1111")
    assert done_state is not None and done_state.state == "done"
    assert done_state.matches_written == 4


def test_abandoned_job_refresh_on_work_lane_fails_live_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.background import dispatch as bg_dispatch

    monkeypatch.setattr(_dispatch.settings, "redis_url", "")
    _dispatch.clear_inline_state()
    week = date(2026, 6, 1)
    _dispatch._write_state("u-aban", _dispatch._state("t-aban", "computing", week))


    fn = bg_dispatch._FAILURE_HANDLERS["job_refresh"]
    asyncio.run(
        fn(
            {
                "user_id": "u-aban",
                "ticket_id": "t-aban",
                "batch_week": "2026-06-01",
                "_abandoned": True,
            }
        )
    )
    final = _dispatch.read_state("u-aban", "t-aban")
    assert final is not None and final.state == "failed"
    assert final.error == SEARCH_UNAVAILABLE

