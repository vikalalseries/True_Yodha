"""#68 P2 + J1: a press is refused before its AI runs, settled once its result
exists, and free when the AI returns nothing (CONTEXT.md "Coin balance"). On a
job it counts on that job's pass (DECISIONS ENG8)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal
from app.main import app
from app.routers import user_memory as memory_router
from app.services import cv_rewrite, persona_synthesis, press
from app.services.llm_provider import get_click_provider
from app.services.xp_policy import JOB_PASS_COINS, price


@pytest.fixture
def signed_in():
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1", email="a@b.co")
    app.dependency_overrides[get_click_provider] = lambda: object()
    yield
    app.dependency_overrides.clear()


def test_a_rewrite_on_a_jobs_cv_counts_on_that_jobs_pass(monkeypatch, signed_in, wallet) -> None:
    async def suggest(*_a, **_k):
        return {"mode": "rewrite", "rewritten_text": "Ran a team of 6", "rationale": "", "citations": []}

    monkeypatch.setattr(cv_rewrite, "suggest_rewrite", suggest)
    with TestClient(app) as client:
        on_job = [client.post("/cv/rewrite-bullet", json={"bullet": "Ran the team", "job_id": "j1"}) for _ in range(3)]
        main_cv = client.post("/cv/rewrite-bullet", json={"bullet": "Ran the team"})
    assert [r.json()["new_coin_balance"] for r in on_job] == [1000 - JOB_PASS_COINS, None, None]
    assert main_cv.json()["new_coin_balance"] == 1000 - JOB_PASS_COINS - price("rewrite_bullet")
    assert [c[1] for c in wallet.charges] == ["job_pass", "rewrite_bullet"]


def test_a_press_without_coins_is_refused_before_the_ai_runs(monkeypatch, signed_in, wallet) -> None:
    ran: list[bool] = []

    async def suggest(*_a, **_k):
        ran.append(True)
        return {"mode": "rewrite", "rewritten_text": "x"}

    monkeypatch.setattr(cv_rewrite, "suggest_rewrite", suggest)
    wallet.balance = 10
    with TestClient(app) as client:
        res = client.post("/cv/rewrite-bullet", json={"bullet": "Ran the team"})
    assert res.status_code == 400
    assert ran == [] and wallet.charges == []


def test_persona_refresh_is_charged_only_when_a_canvas_is_written(monkeypatch, wallet) -> None:
    ticket = press.Ticket(user_id="u1", action="persona_refresh", job_id=None)
    monkeypatch.setattr(persona_synthesis, "maybe_synthesize", lambda _user, _force: False)
    memory_router._refresh_persona_press(ticket)
    assert wallet.charges == []

    monkeypatch.setattr(persona_synthesis, "maybe_synthesize", lambda _user, _force: True)
    memory_router._refresh_persona_press(ticket)
    assert wallet.charges == [("u1", "persona_refresh", price("persona_refresh"))]
