"""A call to a function that cannot write is a read at the transport.

supabase-py calls every PostgREST function with POST, and the transport told
reads from writes by method. So `/companies/{name}/jobs`, whose one read is the
`company_open_roles_page` function, logged `reads=0` on all 86 of its slow
requests between 2026-12-22 14:00Z and 12-23 14:46Z, its burst of eight
bypassed the read-capacity gate, and a dead pooled connection under it was a
500 rather than one quiet retry. STABLE and IMMUTABLE are the database's word
that a function cannot write; the transport asks for those names once.
"""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace

import httpx
import pytest

from app import database
from app.services import read_budget
from app.services.read_capacity import ReadCapacityExceeded, ReadCapacityLimiter

_READ = "https://example.supabase.co/rest/v1/rpc/company_open_roles_page"
_WRITE = "https://example.supabase.co/rest/v1/rpc/charge_coins"


class _Network:
    """The wire under the transport: each send answers with the next outcome."""

    def __init__(self, *outcomes: Exception | int) -> None:
        self._outcomes = list(outcomes)
        self.sent: list[str] = []

    def send(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request.url.path)
        outcome = self._outcomes.pop(0) if self._outcomes else 200
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome, request=request, json=[])


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> _Network:
    wire = _Network()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _transport, request: wire.send(request))
    return wire


@pytest.fixture(autouse=True)
def _database_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        database,
        "_read_only_functions",
        database._ReadOnlyFunctions(lambda: ["company_open_roles_page", "search_live_jobs"]),
    )


def _call(url: str) -> httpx.Response:
    request = httpx.Request("POST", url, json={"p_company": "Unilever"})
    return database._RetryingHTTPTransport().handle_request(request)


def _counted(url: str) -> int:
    token = read_budget.begin()
    try:
        _call(url)
        return read_budget.current_count()
    finally:
        read_budget.end(token)


def test_a_call_to_a_function_that_cannot_write_counts_as_a_read(network: _Network) -> None:
    assert _counted(_READ) == 1


def test_a_function_read_waits_its_turn_at_the_read_gate(
    monkeypatch: pytest.MonkeyPatch, network: _Network
) -> None:
    limiter = ReadCapacityLimiter(max_inflight=1, queue_timeout_seconds=0)
    monkeypatch.setattr(database, "_read_capacity", limiter)

    with limiter.claim(), pytest.raises(ReadCapacityExceeded):
        _call(_READ)

    assert network.sent == []


def test_a_function_read_is_retried_once_on_a_dead_pooled_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire = _Network(httpx.RemoteProtocolError("Server disconnected"), 200)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _transport, request: wire.send(request))

    assert _call(_READ).status_code == 200
    assert len(wire.sent) == 2


def test_a_function_that_writes_is_never_counted_gated_or_resent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limiter = ReadCapacityLimiter(max_inflight=1, queue_timeout_seconds=0)
    monkeypatch.setattr(database, "_read_capacity", limiter)
    wire = _Network(200, httpx.ReadError("connection reset"))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _transport, request: wire.send(request))

    with limiter.claim():
        assert _counted(_WRITE) == 0
        with pytest.raises(httpx.ReadError):
            _call(_WRITE)

    assert len(wire.sent) == 2


def test_a_table_write_that_shares_a_function_name_is_still_a_write(network: _Network) -> None:
    assert _counted("https://example.supabase.co/rest/v1/company_open_roles_page") == 0


def test_the_database_is_asked_once_per_process() -> None:
    asked: list[int] = []

    def ask() -> list[str]:
        asked.append(1)
        return ["company_open_roles_page"]

    functions = database._ReadOnlyFunctions(ask)

    assert "company_open_roles_page" in functions
    assert "charge_coins" not in functions
    assert len(asked) == 1


def test_until_the_database_answers_every_function_is_a_write_and_it_asks_again_after_a_minute(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(
        database, "time", SimpleNamespace(monotonic=lambda: clock[0], perf_counter=time.perf_counter)
    )
    answers: list[Exception | list[str]] = [httpx.ConnectTimeout("boot"), ["company_open_roles_page"]]

    def ask() -> list[str]:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    functions = database._ReadOnlyFunctions(ask)

    with caplog.at_level(logging.WARNING, logger="app.database"):
        assert "company_open_roles_page" not in functions
    assert "metric db.read_only_functions_unknown reason=ConnectTimeout" in caplog.text

    clock[0] += 30
    assert "company_open_roles_page" not in functions
    assert len(answers) == 1

    clock[0] += database._ReadOnlyFunctions.RETRY_SECONDS
    assert "company_open_roles_page" in functions


def test_the_question_is_itself_a_plain_read(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, bool]] = []

    class _Admin:
        def rpc(self, name: str, params: dict[str, object], *, get: bool = False) -> SimpleNamespace:
            calls.append((name, get))
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=["prep_rooms", "title_scan"]))

    monkeypatch.setattr(database, "get_supabase_admin", lambda: _Admin())

    assert database._ask_database_for_read_only_functions() == ["prep_rooms", "title_scan"]
    # GET: a POST would ask the transport whether it is a read, from inside the answer.
    assert calls == [("read_only_function_names", True)]
