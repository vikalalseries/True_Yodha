"""A partner broadcast chooses jobs only for a partner that can receive them.

After every scraper batch `partner_broadcast` listed up to 500 linked seats and
ran `candidates_for_user` for each, 7-17s apiece on 2026-12-23, and only then
learned at the first send that the partner had no endpoint. No partner has one,
so the work could only be thrown away, and it failed first on the 8s read
timeout: "partner_broadcast failed slug=None: The read operation timed out" at
12-22 19:58Z (four times), 20:00Z and 12-23 15:28Z.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services import partner_alerts, partner_broadcast, partner_webhooks


class _Seats:
    def __init__(self, reads: list[str]) -> None:
        self._reads = reads

    def linked_users(self, partner_id: str, *, limit: int) -> list[dict[str, Any]]:
        self._reads.append("linked_users")
        return [{"id": "seat-1", "user_id": "u-1", "email": "a@example.test", "external_id": "x1"}]


class _Ledger:
    def __init__(self, reads: list[str]) -> None:
        self._reads = reads
        self.recorded: list[tuple[str, list[str]]] = []

    def record_delivered_jobs(self, seat_id: str, job_ids: list[str]) -> None:
        self.recorded.append((seat_id, job_ids))


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    reads: list[str] = []
    ledger = _Ledger(reads)
    state: dict[str, Any] = {"reads": reads, "ledger": ledger, "accepts": False, "events": []}

    monkeypatch.setattr(partner_broadcast, "get_supabase_admin", lambda: object())
    monkeypatch.setattr(partner_broadcast, "PartnersRepository", lambda _db: _Seats(reads))
    monkeypatch.setattr(partner_broadcast, "PartnerDeliveryRepository", lambda _db: ledger)
    monkeypatch.setattr(partner_broadcast, "JobsRepository", lambda *_db: object())

    def jobs_for_seat(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        reads.append("candidates_for_user")
        return [{"job_id": "j-1"}]

    def accepts(partner_id: str, event_type: str) -> bool:
        reads.append("webhook")
        return bool(state["accepts"])

    def enqueue_event(**kwargs: Any) -> str | None:
        state["events"].append(kwargs)
        return "evt_1" if state["accepts"] else None

    monkeypatch.setattr(partner_alerts, "jobs_for_seat", jobs_for_seat)
    monkeypatch.setattr(partner_webhooks, "accepts", accepts)
    monkeypatch.setattr(partner_webhooks, "enqueue_event", enqueue_event)
    return state


def test_a_partner_with_no_endpoint_costs_one_read(wired: dict[str, Any]) -> None:
    result = partner_broadcast.broadcast_new_jobs(partner_id="p-1", slug="finlatics")

    assert result == {"seats": 0, "events": 0, "jobs": 0}
    assert wired["reads"] == ["webhook"]
    assert wired["events"] == []


def test_a_dry_run_still_resolves_matches_without_an_endpoint(wired: dict[str, Any]) -> None:
    result = partner_broadcast.broadcast_new_jobs(partner_id="p-1", slug="finlatics", dry_run=True)

    assert result == {"seats": 1, "events": 1, "jobs": 1}
    assert "candidates_for_user" in wired["reads"]
    assert wired["ledger"].recorded == []


def test_a_partner_with_an_endpoint_is_sent_its_matches(wired: dict[str, Any]) -> None:
    wired["accepts"] = True

    result = partner_broadcast.broadcast_new_jobs(partner_id="p-1", slug="finlatics")

    assert result == {"seats": 1, "events": 1, "jobs": 1}
    assert wired["ledger"].recorded == [("seat-1", ["j-1"])]
