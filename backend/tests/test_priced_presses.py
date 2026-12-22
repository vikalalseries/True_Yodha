"""#68 P2 + J1: a press is refused before its AI runs, settled once its result
exists, and free when the AI returns nothing (CONTEXT.md "Coin balance"). On a
job it counts on that job's pass (DECISIONS ENG8)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal
from app.main import app
from app.routers import mentor as mentor_router
from app.routers import user_memory as memory_router
from app.services import cv_rewrite, mentor, persona_synthesis, press
from app.services.llm_provider import get_interactive_provider
from app.services.xp_policy import JOB_PASS_COINS, price


def _turns(n: int) -> list[dict[str, str]]:
    convo: list[dict[str, str]] = [{"role": "assistant", "content": "Tell me about your work."}]
    for i in range(n):
        if i:
            convo.append({"role": "assistant", "content": f"reply {i}"})
        convo.append({"role": "user", "content": f"message {i + 1}"})
    return convo


@pytest.mark.parametrize(("n", "charged"), [(1, True), (2, False), (10, False), (11, True), (12, False), (21, True)])
def test_mentor_charges_message_one_then_every_eleventh(n: int, charged: bool) -> None:
    assert mentor_router.charges_turn(_turns(n)) is charged


@pytest.fixture
def signed_in():
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1", email="a@b.co")
    app.dependency_overrides[get_interactive_provider] = lambda: object()
    yield
    app.dependency_overrides.clear()


def _mentor_replies(monkeypatch: pytest.MonkeyPatch, *, answered: bool) -> None:
    async def converse(_db, _user, _surface, _messages, _provider, **_kw):
        return mentor.MentorTurn(reply="Tell me more.", answered=answered)

    monkeypatch.setattr(mentor_router.mentor, "converse", converse)
    monkeypatch.setattr(mentor_router, "get_supabase_admin", lambda: object())
    monkeypatch.setattr(mentor_router, "SearchQueriesRepository", lambda _db: type("L", (), {"log": lambda *a, **k: None})())
    monkeypatch.setattr(mentor_router.mentor_learn, "learn_from_turn", lambda *a, **k: None)


def test_mentor_first_message_is_charged_once(monkeypatch, signed_in, wallet) -> None:
    _mentor_replies(monkeypatch, answered=True)
    with TestClient(app) as client:
        res = client.post("/mentor/converse", json={"surface": "cv", "messages": _turns(1)})
    assert res.status_code == 200
    assert [c[1] for c in wallet.charges] == ["mentor_chat"]
    assert res.json()["new_coin_balance"] == wallet.balance


def test_a_catch_up_chip_is_priced_like_any_other_first_message(monkeypatch, signed_in, wallet) -> None:
    """Tapping "Catch up my CV" sends message 1 with mode=catch_up. It is the same
    press (ENG8), charged once, and the turns after it ride free."""
    seen: list[bool] = []

    async def converse(_db, _user, _surface, _messages, _provider, **kw):
        seen.append(kw.get("catch_up", False))
        return mentor.MentorTurn(reply="What do you own now?", answered=True)

    _mentor_replies(monkeypatch, answered=True)
    monkeypatch.setattr(mentor_router.mentor, "converse", converse)
    with TestClient(app) as client:
        first = client.post("/mentor/converse", json={"surface": "cv", "mode": "catch_up", "messages": _turns(1)})
        second = client.post("/mentor/converse", json={"surface": "cv", "mode": "catch_up", "messages": _turns(2)})
    assert seen == [True, True]
    assert first.json()["new_coin_balance"] == wallet.balance
    assert second.json()["new_coin_balance"] is None
    assert [c[1] for c in wallet.charges] == ["mentor_chat"]


def test_cards_ride_the_converse_response_without_a_second_charge(monkeypatch, signed_in, wallet) -> None:
    from app.services import mentor_proposals

    card = mentor_proposals.parse({
        "kind": "follow_companies", "title": "Follow Meesho", "summary": "+1",
        "payload": {"follow": ["Meesho"], "unfollow": []},
    })

    async def converse(_db, _user, _surface, _messages, _provider, **_kw):
        return mentor.MentorTurn(reply="Want me to follow Meesho?", actions=[card], answered=True)

    _mentor_replies(monkeypatch, answered=True)
    monkeypatch.setattr(mentor_router.mentor, "converse", converse)
    with TestClient(app) as client:
        res = client.post("/mentor/converse", json={"surface": "market", "messages": _turns(2)})
    assert res.status_code == 200
    body = res.json()
    assert [c["kind"] for c in body["action_proposals"]] == ["follow_companies"]
    assert body["action_proposals"][0]["payload"]["follow"] == ["Meesho"]
    assert wallet.charges == [] and body["new_coin_balance"] is None


def test_mentor_fallback_reply_is_free(monkeypatch, signed_in, wallet) -> None:
    _mentor_replies(monkeypatch, answered=False)
    with TestClient(app) as client:
        res = client.post("/mentor/converse", json={"surface": "cv", "messages": _turns(1)})
    assert res.status_code == 200
    assert wallet.charges == [] and res.json()["new_coin_balance"] is None


def test_mentor_unpriced_turn_never_asks_the_wallet(monkeypatch, signed_in, wallet) -> None:
    _mentor_replies(monkeypatch, answered=True)
    wallet.balance = 0
    with TestClient(app) as client:
        res = client.post("/mentor/converse", json={"surface": "cv", "messages": _turns(2)})
    assert res.status_code == 200 and wallet.admitted == [] and wallet.charges == []


def test_mentor_on_a_job_counts_on_that_jobs_pass(monkeypatch, signed_in, wallet) -> None:
    _mentor_replies(monkeypatch, answered=True)
    with TestClient(app) as client:
        first = client.post("/mentor/converse", json={"surface": "prep", "job_id": "j1", "messages": _turns(1)})
        again = client.post("/mentor/converse", json={"surface": "prep", "job_id": "j1", "messages": _turns(1)})
    assert first.json()["new_coin_balance"] == 1000 - JOB_PASS_COINS
    assert again.json()["new_coin_balance"] is None
    assert wallet.charges == [("u1", "job_pass", JOB_PASS_COINS)]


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
