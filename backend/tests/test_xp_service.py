"""Tests for xp_service — idempotency, guards, accumulation."""

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.services import xp_service
from app.services.xp_service import get_xp_balance
from tests.supabase_fake import InMemorySupabase


@pytest.mark.asyncio
async def test_get_xp_balance_returns_integer():
    with patch("app.services.xp_service.get_supabase_admin", return_value=_mock_admin_rpc(balance=250)):
        result = await get_xp_balance("user-1")
    assert result == 250


# ── ADR-0004 (20260523b): atomic RPC-backed charge / refund ───────────────────
# These tests pin the *RPC call shape* — the Postgres function does the actual
# arithmetic + ledger write. The integration test for that lives in SQL land.


def _mock_admin_rpc(rpc_return: int | None = None, balance: int = 0):
    admin = MagicMock()
    # rpc(...).execute().data path
    admin.rpc.return_value.execute.return_value.data = rpc_return
    # get_xp_balance fallback path
    admin.table.return_value.select.return_value.eq.return_value.single.return_value.execute.return_value.data = {
        "coin_balance": balance,
    }
    return admin


@pytest.mark.asyncio
async def test_charge_or_raise_invokes_rpc_with_floor_and_ref():
    from app.services.xp_service import charge_or_raise
    admin = _mock_admin_rpc(rpc_return=100)
    with patch("app.services.xp_service.get_supabase_admin", return_value=admin):
        new_balance = await charge_or_raise(
            "user-1", 200, "cv_upload", floor=0,
            ref_table="cv_upload_jobs", ref_id="job-abc",
        )
    assert new_balance == 100
    admin.rpc.assert_called_once_with("charge_coins", {
        "p_user_id": "user-1",
        "p_amount": 200,
        "p_action": "cv_upload",
        "p_floor": 0,
        "p_ref_table": "cv_upload_jobs",
        "p_ref_id": "job-abc",
    })


@pytest.mark.asyncio
async def test_charge_or_raise_raises_400_when_rpc_returns_null():
    """RPC returns NULL when xp_balance - amount < floor (row not updated)."""
    from fastapi import HTTPException
    from app.services.xp_service import charge_or_raise
    admin = _mock_admin_rpc(rpc_return=None, balance=50)
    with patch("app.services.xp_service.get_supabase_admin", return_value=admin):
        with pytest.raises(HTTPException) as exc_info:
            await charge_or_raise("user-1", 200, "cv_upload", floor=0)
    assert exc_info.value.status_code == 400
    # The client opens its coin-shortfall dialog off code + cost + balance; the
    # balance is the floor-respecting one from get_xp_balance.
    assert exc_info.value.detail["code"] == "insufficient_xp"
    assert exc_info.value.detail["cost"] == 200
    assert exc_info.value.detail["balance"] == 50
    assert "Out of Myro Coins" in exc_info.value.detail["message"]
    assert exc_info.value.headers == {"X-Myro-Error-Code": "insufficient_xp"}


@pytest.mark.asyncio
async def test_refund_invokes_rpc_with_action_and_ref():
    from app.services.xp_service import refund
    admin = _mock_admin_rpc(rpc_return=3000)
    with patch("app.services.xp_service.get_supabase_admin", return_value=admin):
        new_balance = await refund(
            "user-1", 200, "cv_upload", reason="provider_unavailable",
            ref_table="cv_upload_jobs", ref_id="job-abc",
        )
    assert new_balance == 3000
    admin.rpc.assert_called_once_with("refund_coins", {
        "p_user_id": "user-1",
        "p_amount": 200,
        "p_action": "cv_upload",
        "p_reason": "provider_unavailable",
        "p_ref_table": "cv_upload_jobs",
        "p_ref_id": "job-abc",
    })


@pytest.mark.asyncio
async def test_charge_or_raise_zero_amount_is_noop():
    from app.services.xp_service import charge_or_raise
    admin = _mock_admin_rpc(balance=10)
    with patch("app.services.xp_service.get_supabase_admin", return_value=admin):
        new_balance = await charge_or_raise("user-1", 0, "noop")
    assert new_balance == 10
    admin.rpc.assert_not_called()


@pytest.mark.asyncio
async def test_insufficient_xp_error_carries_amount_and_balance():
    """Callers branch on the structured exception fields, not the message text.
    Pin those fields so a regression that flattens the error is caught."""
    from app.services.xp_service import InsufficientXPError, charge_or_raise
    admin = _mock_admin_rpc(rpc_return=None, balance=42)
    with patch("app.services.xp_service.get_supabase_admin", return_value=admin):
        with pytest.raises(InsufficientXPError) as exc_info:
            await charge_or_raise("u1", 200, "cv_upload", floor=0)
    assert exc_info.value.amount == 200
    assert exc_info.value.balance == 42
    assert exc_info.value.action == "cv_upload"
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_refund_emits_structured_metric(caplog):
    """metric refund.fired warning is what Grafana scrapes for alerting."""
    import logging
    from app.services.xp_service import refund
    admin = _mock_admin_rpc(rpc_return=3000)
    with caplog.at_level(logging.WARNING, logger="app.services.xp_service"):
        with patch("app.services.xp_service.get_supabase_admin", return_value=admin):
            await refund("u1", 200, "cv_upload", reason="provider_unavailable",
                         ref_table="cv_upload_jobs", ref_id="job-1")
    metric_lines = [r.getMessage() for r in caplog.records if "metric refund.fired" in r.getMessage()]
    assert len(metric_lines) == 1
    assert "action=cv_upload" in metric_lines[0]
    assert "reason=provider_unavailable" in metric_lines[0]
    assert "amount=200" in metric_lines[0]


def _linkedin_wallet(*, balance: int = 1000, granted: bool = False) -> InMemorySupabase:
    """A wallet where only the `reward_coins` function moves coins, as in the database."""
    db = InMemorySupabase(
        {
            "user_profiles": [
                {"id": "user-1", "coin_balance": balance, "linkedin_coins_granted": granted}
            ],
            "coin_ledger": [],
        }
    )

    def _reward_coins(params: dict[str, Any]) -> int:
        profile = db.tables["user_profiles"][0]
        ref = (params["p_action"], params["p_ref_table"], params["p_ref_id"])
        rows = db.tables["coin_ledger"]
        if not any((r["action"], r["ref_table"], r["ref_id"]) == ref for r in rows):
            profile["coin_balance"] += params["p_amount"]
            rows.append(
                {
                    "user_id": params["p_user_id"],
                    "delta": params["p_amount"],
                    "balance_after": profile["coin_balance"],
                    "action": ref[0],
                    "ref_table": ref[1],
                    "ref_id": ref[2],
                }
            )
        return profile["coin_balance"]

    db.rpcs["reward_coins"] = _reward_coins
    return db


@pytest.mark.asyncio
async def test_linkedin_reward_leaves_a_ledger_row_for_every_coin(monkeypatch) -> None:
    """The balance moved by 50 with no ledger row, so the wallet and its history disagreed."""
    db = _linkedin_wallet()
    monkeypatch.setattr(xp_service, "get_supabase_admin", lambda: db)

    assert await xp_service.grant_linkedin_profile_xp("user-1") == (50, 1050)

    profile = db.tables["user_profiles"][0]
    ledger = db.tables["coin_ledger"]
    assert profile["linkedin_coins_granted"] is True
    assert [(r["action"], r["delta"], r["balance_after"]) for r in ledger] == [
        ("linkedin_profile", 50, 1050)
    ]
    assert profile["coin_balance"] == 1000 + sum(r["delta"] for r in ledger)


@pytest.mark.asyncio
async def test_linkedin_reward_is_paid_once(monkeypatch) -> None:
    db = _linkedin_wallet()
    monkeypatch.setattr(xp_service, "get_supabase_admin", lambda: db)
    await xp_service.grant_linkedin_profile_xp("user-1")

    assert await xp_service.grant_linkedin_profile_xp("user-1") == (0, 1050)
    # A crash between the reward and the flag: the ledger row alone stops a second payment.
    db.tables["user_profiles"][0]["linkedin_coins_granted"] = False
    await xp_service.grant_linkedin_profile_xp("user-1")

    assert db.tables["user_profiles"][0]["coin_balance"] == 1050
    assert len(db.tables["coin_ledger"]) == 1


@pytest.mark.asyncio
async def test_linkedin_reward_already_paid_before_the_ledger_stays_paid(monkeypatch) -> None:
    db = _linkedin_wallet(balance=3050, granted=True)
    monkeypatch.setattr(xp_service, "get_supabase_admin", lambda: db)

    assert await xp_service.grant_linkedin_profile_xp("user-1") == (0, 3050)
    assert db.tables["coin_ledger"] == []
