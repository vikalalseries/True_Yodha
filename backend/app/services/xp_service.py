"""
XP wallet service.

A balance moves only through the SQL functions below, which write the balance and
its `coin_ledger` row in one transaction. Nothing here writes `coin_balance`
itself: a write from Python left no ledger row, and two at once lost one of them.

All mutations use the admin client (bypasses RLS) so the service can be called
from any context. The welcome gift is not granted here: the user_profiles
BEFORE INSERT trigger grants `public.welcome_coins()` (DECISIONS XP-DB1).
"""

import logging

from fastapi import HTTPException, status
from supabase import Client

from app.database import get_supabase_admin
from app.services.xp_policy import LINKEDIN_PROFILE_XP

_log = logging.getLogger(__name__)


def read_balance(db: Client, user_id: str) -> int:
    """The wallet as stored. A route showing it passes the caller's token
    client (DECISIONS OQ2); the charge paths below read through the service
    client because they write the same row next."""
    result = (
        db.table("user_profiles")
        .select("coin_balance")
        .eq("id", user_id)
        .single()
        .execute()
    )
    return int((result.data or {}).get("coin_balance", 0))


async def get_xp_balance(user_id: str) -> int:
    return read_balance(get_supabase_admin(), user_id)


# ── ADR-0004: atomic charge / refund via SQL RPCs ─────────────────────────────
# These wrap charge_xp / refund_xp Postgres functions (migration 20260523b).
# The RPCs perform the read+update+ledger-insert in one transaction with a
# row lock, so two concurrent charges from the same user can't both win the
# balance >= cost check. Refunds are idempotent on (ref_table, ref_id).


class InsufficientXPError(HTTPException):
    """Raised when a charge would breach the floor.

    The detail is machine-readable (`code`, `cost`, `balance`), so the frontend
    opens its one coin-shortfall dialog, with the Apply Pack, on any paid action
    that runs out. `message` is the sentence a surface shows inline."""

    CODE = "insufficient_xp"

    def __init__(self, *, amount: int, balance: int, action: str) -> None:
        self.amount = amount
        self.balance = balance
        self.action = action
        self.message = f"Out of Myro Coins — this action costs {amount} Myro Coins and you have {balance}."
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": self.CODE, "message": self.message, "cost": amount, "balance": balance},
            headers={"X-Myro-Error-Code": self.CODE},
        )


async def charge_or_raise(
    user_id: str,
    amount: int,
    action: str,
    *,
    floor: int = 0,
    ref_table: str | None = None,
    ref_id: str | None = None,
) -> int:
    """Deduct `amount` XP atomically. Raises InsufficientXPError if floor breached.

    `ref_table` + `ref_id` link the charge to the originating row so the
    ledger entry can be queried later and `refund` can short-circuit double
    credits. Pass them whenever a row owns the charge (e.g. cv_upload_jobs).
    """
    if amount <= 0:
        return await get_xp_balance(user_id)
    admin = get_supabase_admin()
    result = admin.rpc("charge_coins", {
        "p_user_id": user_id,
        "p_amount": amount,
        "p_action": action,
        "p_floor": floor,
        "p_ref_table": ref_table,
        "p_ref_id": ref_id,
    }).execute()
    new_balance = result.data
    if new_balance is None:
        current = await get_xp_balance(user_id)
        raise InsufficientXPError(amount=amount, balance=current, action=action)
    _log.info(
        "XP charge: user=%s action=%s amount=%d balance=→%d ref=%s/%s",
        user_id, action, amount, int(new_balance), ref_table, ref_id,
    )
    return int(new_balance)


async def refund(
    user_id: str,
    amount: int,
    action: str,
    reason: str,
    *,
    ref_table: str,
    ref_id: str,
) -> int:
    """Credit `amount` XP back. Idempotent on (ref_table, ref_id) — calling
    twice for the same originating row is a no-op (returns current balance).

    The RPC scans coin_ledger for a prior `refund_*` entry tied to the same ref;
    if found, no mutation runs. This is the durable guard against the
    double-refund class of bugs (worker retries, manual replays).
    """
    if amount <= 0:
        return await get_xp_balance(user_id)
    admin = get_supabase_admin()
    result = admin.rpc("refund_coins", {
        "p_user_id": user_id,
        "p_amount": amount,
        "p_action": action,
        "p_reason": reason,
        "p_ref_table": ref_table,
        "p_ref_id": ref_id,
    }).execute()
    new_balance = int(result.data)
    _log.info(
        "XP refund: user=%s action=%s amount=%d balance=→%d ref=%s/%s reason=%s",
        user_id, action, amount, new_balance, ref_table, ref_id, reason,
    )
    # Structured metric — easy to grep/parse downstream (Grafana / log alerts).
    # Refund rate > 5% over a rolling window = LLM provider chain is degraded.
    _log.warning(
        "metric refund.fired action=%s reason=%s amount=%d ref=%s/%s",
        action, reason, amount, ref_table, ref_id,
    )
    return new_balance


async def reward(
    user_id: str,
    amount: int,
    action: str,
    reason: str,
    *,
    ref_table: str,
    ref_id: str,
) -> int:
    """Credit a behavioural reward. Idempotent on (action, ref_table, ref_id) —
    re-saving the same originating row is a no-op (returns current balance).

    Unlike `refund`, this is for positive engagement grants (e.g. adding a job to
    the tracker), not provider-failure credits, so it emits no refund metric.
    """
    if amount <= 0:
        return await get_xp_balance(user_id)
    admin = get_supabase_admin()
    result = admin.rpc("reward_coins", {
        "p_user_id": user_id,
        "p_amount": amount,
        "p_action": action,
        "p_reason": reason,
        "p_ref_table": ref_table,
        "p_ref_id": ref_id,
    }).execute()
    new_balance = int(result.data) if result.data is not None else await get_xp_balance(user_id)
    _log.info(
        "XP reward: user=%s action=%s amount=%d balance=→%d ref=%s/%s",
        user_id, action, amount, new_balance, ref_table, ref_id,
    )
    return new_balance


async def grant_linkedin_profile_xp(user_id: str) -> tuple[int, int]:
    """Grant LinkedIn profile XP once. Returns (coins_earned, new_balance).

    The reward comes before the flag: if the flag write is lost, the ledger row
    already stops a second payment. The flag still answers for the people paid
    before this reward had a ledger row."""
    admin = get_supabase_admin()
    profile = (
        admin.table("user_profiles")
        .select("coin_balance, linkedin_coins_granted")
        .eq("id", user_id)
        .single()
        .execute()
    ).data or {}
    if profile.get("linkedin_coins_granted"):
        return 0, int(profile.get("coin_balance", 0))

    new_balance = await reward(
        user_id,
        LINKEDIN_PROFILE_XP,
        "linkedin_profile",
        "LinkedIn profile added",
        ref_table="user_profiles",
        ref_id=user_id,
    )
    admin.table("user_profiles").update({"linkedin_coins_granted": True}).eq("id", user_id).execute()
    return LINKEDIN_PROFILE_XP, new_balance
