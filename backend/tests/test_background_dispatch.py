"""Tests for the durable Background-Work seam (ADR-0008)."""

from __future__ import annotations

import asyncio

import pytest

from app.services import background
from app.services.background import dispatch

NOTICE_CAUSE_KEY = "work_lane:drill_write:UnregisteredJobTypeError"


def _clear_handler(job_type: str):
    dispatch._HANDLERS.pop(job_type, None)


def test_enqueue_inline_runs_handler_when_no_redis(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "redis_url", "")
    seen: list[tuple[dict, bool]] = []

    @background.handler("t_inline")
    async def _h(payload, allow_retry):
        seen.append((payload, allow_retry))

    async def run():
        background.enqueue(background.LANE_FAST, "t_inline", payload={"x": 1})
        await asyncio.sleep(0)  # let the created task run
        await asyncio.sleep(0)

    try:
        asyncio.run(run())
        assert seen == [({"x": 1}, False)]  # inline path → allow_retry False
    finally:
        _clear_handler("t_inline")


def test_enqueue_durable_routes_to_rq(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "redis_url", "redis://fake:6379/0")
    captured: dict = {}

    def _fake_rq(lane, job_type, payload, correlation_id, job_timeout_seconds, retry_intervals, delay_seconds):
        captured.update(
            lane=lane,
            job_type=job_type,
            payload=payload,
            cid=correlation_id,
            timeout=job_timeout_seconds,
        )

    monkeypatch.setattr(dispatch, "_enqueue_rq", _fake_rq)

    @background.handler("t_durable")
    async def _h(payload, allow_retry):  # pragma: no cover — not run in durable test
        pass

    try:
        background.enqueue(
            background.LANE_BULK, "t_durable", payload={"y": 2}, correlation_id="abc"
        )
        assert captured == {
            "lane": "bulk",
            "job_type": "t_durable",
            "payload": {"y": 2},
            "cid": "abc",
            "timeout": None,
        }
    finally:
        _clear_handler("t_durable")


def test_enqueue_durable_stays_queued_when_no_worker_is_active(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "redis_url", "redis://fake:6379/0")
    captured: dict = {}
    monkeypatch.setattr(
        dispatch,
        "_enqueue_rq",
        lambda lane, job_type, payload, correlation_id, job_timeout_seconds, retry_intervals, delay_seconds: captured.update(
            lane=lane,
            job_type=job_type,
            payload=payload,
            cid=correlation_id,
            timeout=job_timeout_seconds,
        ),
    )

    @background.handler("t_durable_no_worker")
    async def _h(_payload, _allow_retry):  # pragma: no cover — queued, not run inline
        pytest.fail("durable work must not run in the web process")

    try:
        background.enqueue(
            background.LANE_FAST,
            "t_durable_no_worker",
            payload={"x": 3},
            correlation_id="job-3",
        )
        assert captured == {
            "lane": "fast",
            "job_type": "t_durable_no_worker",
            "payload": {"x": 3},
            "cid": "job-3",
            "timeout": None,
        }
    finally:
        _clear_handler("t_durable_no_worker")


def test_enqueue_rejects_unknown_lane(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "redis_url", "")

    @background.handler("t_lane")
    async def _h(payload, allow_retry):  # pragma: no cover
        pass

    try:
        with pytest.raises(ValueError, match="Work Lane"):
            background.enqueue("middle", "t_lane", payload={})
    finally:
        _clear_handler("t_lane")


def test_enqueue_rejects_unregistered_job_type(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "redis_url", "")
    with pytest.raises(ValueError, match="no handler"):
        background.enqueue(background.LANE_FAST, "never_registered", payload={})


def test_run_job_sync_propagates_transient_for_rq_retry():
    @background.handler("t_transient")
    async def _h(payload, allow_retry):
        raise background.TransientJobError("provider_down")

    try:
        with pytest.raises(background.TransientJobError):
            dispatch.run_job_sync("t_transient", {})
    finally:
        _clear_handler("t_transient")


def test_run_job_sync_does_not_raise_on_terminal_handler():
    # A handler that returns normally (e.g. permanent failure handled internally)
    # is terminal — RQ must NOT retry it.
    ran: list[bool] = []

    @background.handler("t_terminal")
    async def _h(payload, allow_retry):
        ran.append(allow_retry)  # allow_retry True on the RQ path

    try:
        dispatch.run_job_sync("t_terminal", {})
        assert ran == [True]
    finally:
        _clear_handler("t_terminal")


def _clear_failure(job_type: str):
    dispatch._FAILURE_HANDLERS.pop(job_type, None)


class _FakeJob:
    def __init__(self, args):
        self.args = args
        self.id = "job:x"


def test_run_failure_sync_invokes_registered_failure_handler():
    """ADR-0008 instant-refund: on RQ retry exhaustion the failure handler fires
    with the job payload."""
    refunded: list[dict] = []

    @background.failure_handler("t_fail")
    async def _f(payload):
        refunded.append(payload)

    try:
        job = _FakeJob(["t_fail", {"job_id": "j1", "user_id": "u1"}])
        dispatch.run_failure_sync(job, None, None, None, None)
        # `_abandoned` distinguishes "the worker vanished" from "the retry ladder
        # ran out" — RQ routes both here and only the second is a provider fault.
        assert refunded == [{"job_id": "j1", "user_id": "u1", "_abandoned": False}]
    finally:
        _clear_failure("t_fail")


def test_run_failure_sync_no_handler_is_noop():
    job = _FakeJob(["t_unregistered", {"x": 1}])
    dispatch.run_failure_sync(job, None, None, None, None)  # must not raise


def test_run_failure_sync_opens_a_work_lane_notice():
    from app.notice import NoticeBook, bind, unbind

    book = NoticeBook.testing()
    bind(book)
    refunded: list[dict] = []

    @background.failure_handler("t_fail_notice")
    async def _f(payload):
        refunded.append(payload)

    try:
        job = _FakeJob(["t_fail_notice", {"job_id": "j1", "user_id": "u1"}])
        dispatch.run_failure_sync(job, None, RuntimeError, RuntimeError("x"), None)
        rows = book.snapshot()
        assert len(rows) == 1
        assert rows[0].cause_key == "work_lane:t_fail_notice:RuntimeError"
        assert "u1" not in rows[0].cause_key
        assert refunded
    finally:
        unbind()
        _clear_failure("t_fail_notice")


def test_run_failure_sync_swallows_handler_crash():
    @background.failure_handler("t_boom")
    async def _f(_payload):
        raise RuntimeError("boom")

    try:
        job = _FakeJob(["t_boom", {}])
        dispatch.run_failure_sync(job, None, None, None, None)  # swallowed, no raise
    finally:
        _clear_failure("t_boom")


NOTICE_CAUSE_KEY = "work_lane:feed_warm:ReadTimeout"


def test_a_raised_timeout_on_a_lane_names_the_caller() -> None:
    """The job type stays the path. The cause is the function that asked."""
    import httpx

    from app.notice import NoticeBook, bind, unbind

    def count_jobs_ingested_after() -> None:
        raise httpx.ReadTimeout("timed out")

    book = NoticeBook.testing()
    bind(book)
    try:
        try:
            count_jobs_ingested_after()
        except httpx.ReadTimeout as error:
            job = _FakeJob(["feed_warm", {"user_id": "u1"}])
            dispatch.run_failure_sync(job, None, type(error), error, error.__traceback__)
        rows = book.snapshot()
        assert [(r.cause_key, r.status) for r in rows] == [(
            "capacity_503:upstream.read_timeout:"
            "test_background_dispatch.py:count_jobs_ingested_after",
            "open",
        )]
        assert rows[0].last_path == "feed_warm"
    finally:
        unbind()


@pytest.mark.parametrize(
    ("exc", "key"),
    [
        ("read_timeout", "capacity_503:upstream.read_timeout"),
        ("statement_timeout", "capacity_503:db.statement_timeout"),
    ],
)
def test_a_lane_that_ran_out_on_a_slow_database_is_capacity(exc, key):
    """2026-09-25: feed_warm's write to user_job_matches read-timed-out after
    its retries and opened `work_lane:feed_warm:ReadTimeout` — the API files the
    same slow database under capacity_503. One cause, one blocked row, and the
    lane stays visible as its `last` path."""
    import httpx
    from postgrest.exceptions import APIError

    from app.notice import NoticeBook, bind, unbind

    error = {
        "read_timeout": httpx.ReadTimeout("timed out"),
        "statement_timeout": APIError({"code": "57014", "details": None, "hint": None,
                                       "message": "canceling statement due to statement timeout"}),
    }[exc]
    book = NoticeBook.testing()
    bind(book)
    try:
        job = _FakeJob(["feed_warm", {"user_id": "u1"}])
        dispatch.run_failure_sync(job, None, type(error), error, None)
        rows = book.snapshot()
        assert [(r.cause_key, r.status) for r in rows] == [(key, "blocked")]
        assert rows[0].last_path == "feed_warm"
    finally:
        unbind()


def test_a_job_can_carry_its_own_retry_ladder(monkeypatch):
    """A drain nobody waits on retries for longer than a user's job does."""
    import redis
    import rq

    captured: dict = {}

    class _Queue:
        def __init__(self, *_args, **_kwargs):
            pass

        def enqueue(self, _fn, *_args, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(rq, "Queue", _Queue)
    monkeypatch.setattr(redis.Redis, "from_url", classmethod(lambda _cls, _url: object()))

    dispatch._enqueue_rq("bulk", "t_ladder", {}, "cid", None, (5, 60, 300))
    assert (captured["retry"].max, captured["retry"].intervals) == (3, [5, 60, 300])

    dispatch._enqueue_rq("bulk", "t_ladder", {}, "cid", None, None)
    assert (captured["retry"].max, captured["retry"].intervals) == (
        dispatch._RETRY_MAX,
        dispatch._RETRY_INTERVALS,
    )


def test_a_delayed_job_stays_off_the_lane_until_then(monkeypatch):
    import redis
    import rq

    queued: list[tuple] = []

    class _Queue:
        def __init__(self, *_args, **_kwargs):
            pass

        def enqueue(self, _fn, *_args, **_kwargs):
            queued.append(("now", None))

        def enqueue_in(self, delay, _fn, *_args, **kwargs):
            queued.append((kwargs["job_id"], delay.total_seconds()))

    monkeypatch.setattr(rq, "Queue", _Queue)
    monkeypatch.setattr(redis.Redis, "from_url", classmethod(lambda _cls, _url: object()))

    dispatch._enqueue_rq("bulk", "t_later", {}, "cid", None, None, 180)
    dispatch._enqueue_rq("bulk", "t_later", {}, "cid", None, None)

    assert queued == [("t_later:cid", 180.0), ("now", None)]


class _WaitingJob:
    """The RQ job a worker is running, as `get_current_job` hands it back."""

    def __init__(self, waits: int):
        self.args = ("t_not_on_this_build", {"skill_id": 7})
        self.origin = "fast"
        self.connection = object()
        self.timeout = 900
        self.meta = {"deploy_waits": waits} if waits else {}
        self.retries_left = 3
        self.retry_intervals = [5, 15, 45]


def _worker_running(monkeypatch, job):
    import rq

    queued: list[tuple] = []

    class _Queue:
        def __init__(self, name, connection=None):
            self.name = name

        def enqueue_in(self, delay, fn, *args, **kwargs):
            queued.append((self.name, delay.total_seconds(), fn, args, kwargs))

    monkeypatch.setattr(rq, "get_current_job", lambda: job)
    monkeypatch.setattr(rq, "Queue", _Queue)
    return queued


def test_a_job_the_old_worker_cannot_run_waits_for_the_new_one(monkeypatch):
    """The API deploys minutes before the worker: the job waits, it does not fail."""
    queued = _worker_running(monkeypatch, _WaitingJob(waits=0))

    dispatch.run_job_sync("t_not_on_this_build", {"skill_id": 7})

    [(lane, delay, fn, args, kwargs)] = queued
    assert (lane, delay, fn) == ("fast", 60, "app.services.background.dispatch.run_job_sync")
    assert args == ("t_not_on_this_build", {"skill_id": 7})
    assert kwargs["meta"] == {"deploy_waits": 1}
    assert kwargs["job_timeout"] == 900
    assert kwargs["on_failure"] is dispatch.run_failure_sync


def test_a_job_type_still_unknown_after_fifteen_minutes_fails(monkeypatch):
    queued = _worker_running(monkeypatch, _WaitingJob(waits=dispatch._DEPLOY_WAITS))

    with pytest.raises(dispatch.UnregisteredJobTypeError):
        dispatch.run_job_sync("t_not_on_this_build", {"skill_id": 7})
    assert queued == []
