"""Accenture was partial on every run for seven weeks and 16 companies crashed on
one night. The ingestion belt read healthy both times, because others landed."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.notice.fingerprint import cause_key_for
from app.notice.harvest import harvest_belts
from app.services import listing_upkeep_health
from app.services.probe import LISTING_UPKEEP
from tests.supabase_fake import InMemorySupabase

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _no_throttle():
    listing_upkeep_health.reset_cache()
    yield
    listing_upkeep_health.reset_cache()


def _check(monkeypatch, *, checks=1.0, aged=5.0, refused=False, companies=()):
    rows = []
    if checks is not None:
        rows.append({"step": "check_round", "ran_at": (NOW - timedelta(hours=checks)).isoformat(), "result": {}})
    if aged is not None:
        rows.append({"step": "hide_unconfirmed", "ran_at": (NOW - timedelta(hours=aged)).isoformat(),
                     "result": {"refused": refused}})
    db = InMemorySupabase({"listing_upkeep": rows}, rpcs={"companies_unconfirmed": list(companies)})
    monkeypatch.setattr(listing_upkeep_health, "get_supabase_admin", lambda: db)
    return listing_upkeep_health.check_upkeep(NOW)


def test_everything_running_and_confirmed_is_ok(monkeypatch) -> None:
    assert set(_check(monkeypatch).states.values()) == {"ok"}


def test_one_company_nobody_confirms_is_enough(monkeypatch) -> None:
    health = _check(monkeypatch, companies=[{"company_name": "Accenture", "unconfirmed": 9576}])
    assert health.states["listing_unconfirmed"] == "stalled"
    assert health.companies == ["Accenture 9576"]


@pytest.mark.parametrize(("facts", "belt"), [
    ({"checks": 7}, "listing_checks"),
    ({"checks": None}, "listing_checks"),
    ({"aged": 40}, "listing_age"),
    ({"aged": None}, "listing_age"),
    ({"refused": True}, "listing_age"),
])
def test_a_step_that_stopped_or_refused_is_stalled(monkeypatch, facts, belt) -> None:
    states = _check(monkeypatch, **facts).states
    assert states.pop(belt) == "stalled"
    assert set(states.values()) == {"ok"}


def test_an_unreachable_database_is_no_verdict(monkeypatch) -> None:
    class Down:
        def table(self, _): raise RuntimeError("down")
        def rpc(self, *_): raise RuntimeError("down")

    monkeypatch.setattr(listing_upkeep_health, "get_supabase_admin", lambda: Down())
    assert listing_upkeep_health.check_upkeep(NOW).states == {}


def test_each_belt_opens_and_closes_its_own_notice() -> None:
    def harvest(state):
        return harvest_belts(skill_awaiting=None, verifier_state=None, sha="s", on_main=True,
                             listing_states={belt: state for belt in LISTING_UPKEEP})

    opened, _ = harvest("stalled")
    _, closed = harvest("ok")
    keys = {f"dead_man:{belt}" for belt in LISTING_UPKEEP}
    assert {cause_key_for(sighting) for sighting in opened} == keys
    assert {proof.cause_key for proof in closed} == keys
