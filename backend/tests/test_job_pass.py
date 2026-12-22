"""#68 J1, DECISIONS ENG8: one job, one pass — through `services/press.py`.

The wallet here is conftest's in-memory copy of `settle_job_press`; the SQL
itself was probed against the live database in a rolled-back transaction when
migration 20261210100000 was applied, and again for 20261223120000.
"""
from __future__ import annotations

import pytest

from app.services import press, xp_service
from app.services.xp_policy import AI_PRICES, JOB_PASS_COINS, JOB_PASS_PRESSES, price

pytestmark = pytest.mark.asyncio


async def _press(user: str, action: str, job: str | None) -> press.Settled:
    return await press.settle(await press.admit(user, action, job_id=job))


async def test_the_first_press_on_a_job_opens_its_pass(wallet) -> None:
    settled = await _press("u1", "cv_weave", "j1")
    assert settled.coins == JOB_PASS_COINS and settled.opened
    assert settled.balance == 1000 - JOB_PASS_COINS == wallet.balance
    assert wallet.charges == [("u1", "job_pass", JOB_PASS_COINS)]


async def test_every_other_press_on_that_job_rides_the_pass(wallet) -> None:
    await _press("u1", "cv_weave", "j1")
    for action in ("rewrite_bullet", "reach_pack", "filing_answers", "prep_brief", "mentor_chat", "project_rewrite"):
        settled = await _press("u1", action, "j1")
        assert settled.coins == 0 and settled.balance is None, action
    assert len(wallet.charges) == 1


async def test_the_press_after_the_limit_opens_the_next_pass(wallet) -> None:
    for _ in range(JOB_PASS_PRESSES):
        await _press("u1", "rewrite_bullet", "j1")
    assert len(wallet.charges) == 1
    settled = await _press("u1", "rewrite_bullet", "j1")
    assert settled.coins == JOB_PASS_COINS and settled.opened
    assert len(wallet.charges) == 2 and wallet.balance == 1000 - 2 * JOB_PASS_COINS


async def test_each_job_has_its_own_pass(wallet) -> None:
    await _press("u1", "cv_weave", "j1")
    await _press("u1", "cv_weave", "j2")
    assert wallet.balance == 1000 - 2 * JOB_PASS_COINS


async def test_a_press_is_refused_before_the_ai_runs_when_the_pass_cannot_be_paid(wallet) -> None:
    wallet.balance = JOB_PASS_COINS - 1
    with pytest.raises(xp_service.InsufficientXPError):
        await press.admit("u1", "cv_weave", job_id="j1")
    assert wallet.charges == []


async def test_an_open_pass_admits_a_press_at_zero_coins(wallet) -> None:
    await _press("u1", "cv_weave", "j1")
    wallet.balance = 0
    settled = await _press("u1", "prep_brief", "j1")
    assert settled.coins == 0 and wallet.balance == 0


async def test_a_myro_supported_job_is_free_to_someone_with_no_coins(wallet) -> None:
    """DECISIONS ENG9. Also the rule for a job paid for before passes existed."""
    wallet.first_pass_free.add(("u1", "j1"))
    wallet.balance = 0
    settled = await _press("u1", "cv_weave", "j1")
    assert settled.opened and settled.coins == 0 and settled.balance is None
    assert wallet.charges == [] and wallet.balance == 0


async def test_a_free_first_pass_still_ends_at_the_limit(wallet) -> None:
    """One cleared post is not a door to unlimited free AI."""
    wallet.first_pass_free.add(("u1", "j1"))
    for _ in range(JOB_PASS_PRESSES):
        await _press("u1", "mentor_chat", "j1")
    assert wallet.charges == []
    assert (await _press("u1", "mentor_chat", "j1")).coins == JOB_PASS_COINS


async def test_a_failed_write_after_the_opening_press_refunds_the_pass(wallet) -> None:
    settled = await _press("u1", "project_rewrite", "j1")
    assert await press.refund(settled, "write_failed") == 1000
    assert wallet.refunds == [("u1", "job_pass", JOB_PASS_COINS)]
    # The pass is gone: the next press opens it again.
    assert (await _press("u1", "project_rewrite", "j1")).coins == JOB_PASS_COINS


async def test_a_failed_write_after_a_riding_press_only_uncounts_it(wallet) -> None:
    await _press("u1", "cv_weave", "j1")
    settled = await _press("u1", "project_rewrite", "j1")
    assert await press.refund(settled, "write_failed") is None
    assert wallet.refunds == [] and wallet.balance == 1000 - JOB_PASS_COINS


async def test_off_a_job_a_press_costs_its_own_price(wallet) -> None:
    settled = await _press("u1", "rewrite_bullet", None)
    assert settled.coins == price("rewrite_bullet") and settled.pass_id is None
    assert wallet.charges == [("u1", "rewrite_bullet", price("rewrite_bullet"))]
    assert await press.refund(settled, "write_failed") == 1000


async def test_a_job_only_press_cannot_run_off_a_job(wallet) -> None:
    with pytest.raises(ValueError):
        await press.admit("u1", "cv_weave")


async def test_a_press_the_pass_does_not_count_cannot_name_a_job(wallet) -> None:
    with pytest.raises(ValueError):
        await press.admit("u1", "persona_refresh", job_id="j1")
    with pytest.raises(ValueError):
        await press.admit("u1", "jd_coverage", job_id="j1")


async def test_what_runs_by_itself_on_a_job_page_is_inside_the_pass_and_never_charged() -> None:
    for action in ("gap_plan", "jd_coverage"):
        row = AI_PRICES[action]
        assert row.job_pass == "free" and row.coins is None
