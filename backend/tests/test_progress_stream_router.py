"""Tests for the ADR-0009 PR2 SSE relay endpoint.

GET /jobs/refresh/{ticket}/stream — snapshot-watch over Job Refresh state.
(The skill-edit stream had no client after 2026-06-10 and was deleted.)
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal
from app.main import app
from app.routers.jobs import match as match_router
from app.services import progress_stream
from app.services.job_refresh.types import RefreshState


@pytest.fixture(autouse=True)
def _fast_tick(monkeypatch):
    # Don't actually sleep 0.7s between relay ticks during tests.
    monkeypatch.setattr(progress_stream, "TICK_SECONDS", 0.0)


def _frames(body: str) -> list[dict]:
    out: list[dict] = []
    for chunk in body.split("\n\n"):
        chunk = chunk.strip()
        if chunk.startswith("data:"):
            out.append(json.loads(chunk[5:].strip()))
    return out


def _state(life: str, **kw: Any) -> RefreshState:
    return RefreshState(
        ticket_id="t1",
        state=life,
        progress_label=kw.get("progress_label", life),
        batch_week=date(2026, 5, 25),
        matches_written=kw.get("matches_written"),
        outcome_kind=kw.get("outcome_kind"),
        error=kw.get("error"),
        debug={},
        progress_done=kw.get("progress_done"),
        progress_total=kw.get("progress_total"),
        revealed=kw.get("revealed") or [],
    )


def test_refresh_stream_phase_then_done(monkeypatch):
    seq = [_state("computing"), _state("computing", progress_label="Ranking"),
           _state("done", matches_written=7, outcome_kind="ok")]

    async def fake_status(user_id, ticket_id):
        return seq.pop(0)

    monkeypatch.setattr(match_router.JobRefresh, "status", staticmethod(fake_status))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")

    with TestClient(app) as client:
        r = client.get("/jobs/refresh/t1/stream")
    app.dependency_overrides.clear()

    assert r.status_code == 200
    frames = _frames(r.text)
    phases = [f for f in frames if f["type"] == "phase"]
    done = [f for f in frames if f["type"] == "done"]
    assert len(phases) == 2  # computing → Ranking (label change)
    assert done and done[0]["result"]["matches_written"] == 7


def test_refresh_stream_emits_per_job_progress(monkeypatch):
    seq = [
        _state("computing", progress_done=1, progress_total=3,
               revealed=[{"title": "Eng", "company": "Acme"}]),
        _state("computing", progress_done=2, progress_total=3,
               revealed=[{"title": "Eng", "company": "Acme"}, {"title": "SRE", "company": "Beta"}]),
        _state("done", matches_written=3),
    ]

    async def fake_status(user_id, ticket_id):
        return seq.pop(0)

    monkeypatch.setattr(match_router.JobRefresh, "status", staticmethod(fake_status))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")

    with TestClient(app) as client:
        r = client.get("/jobs/refresh/t1/stream")
    app.dependency_overrides.clear()

    frames = _frames(r.text)
    progress = [f for f in frames if f["type"] == "progress"]
    assert [p["done"] for p in progress] == [1, 2]
    assert progress[0]["total"] == 3
    assert progress[1]["revealed"][-1]["title"] == "SRE"
    assert any(f["type"] == "done" for f in frames)


def test_refresh_stream_failed_emits_error(monkeypatch):
    async def fake_status(user_id, ticket_id):
        return _state("failed", error="boom")

    monkeypatch.setattr(match_router.JobRefresh, "status", staticmethod(fake_status))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")

    with TestClient(app) as client:
        r = client.get("/jobs/refresh/t1/stream")
    app.dependency_overrides.clear()

    frames = _frames(r.text)
    errors = [f for f in frames if f["type"] == "error"]
    assert errors and errors[0]["recoverable"] is True
    assert errors[0]["result"]["state"] == "failed"


def test_refresh_stream_abandons_a_stranded_queue(monkeypatch):
    failed = _state(
        "failed",
        error="Search couldn't start — try again in a moment.",
    )

    async def fake_status(user_id, ticket_id):
        return _state("queued")

    async def fake_abandon(user_id, ticket_id, queued_for):
        return failed

    monkeypatch.setattr(match_router.JobRefresh, "status", staticmethod(fake_status))
    monkeypatch.setattr(match_router.JobRefresh, "abandon_stranded", staticmethod(fake_abandon))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")

    with TestClient(app) as client:
        r = client.get("/jobs/refresh/t1/stream")
    app.dependency_overrides.clear()

    frames = _frames(r.text)
    errors = [f for f in frames if f["type"] == "error"]
    assert errors and errors[0]["message"] == "Search couldn't start — try again in a moment."


def test_refresh_stream_unknown_ticket(monkeypatch):
    async def fake_status(user_id, ticket_id):
        raise HTTPException(status_code=404, detail="nope")

    monkeypatch.setattr(match_router.JobRefresh, "status", staticmethod(fake_status))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")

    with TestClient(app) as client:
        r = client.get("/jobs/refresh/t1/stream")
    app.dependency_overrides.clear()

    frames = _frames(r.text)
    assert frames == [{"type": "error", "recoverable": False, "message": "Unknown refresh ticket."}]
