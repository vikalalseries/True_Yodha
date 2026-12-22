"""Shared test fixtures.

Single source of truth for the authenticated-principal shape used in
`app.dependency_overrides[get_current_user]` / `[get_principal]` test mocks.
"""
from __future__ import annotations

import os

import pytest
from typing import Any

from tests.shipped_runtime import refuse_off_the_shipped_runtime

refuse_off_the_shipped_runtime()

# No test reaches the database. Dev and prod share ONE Supabase, and Settings
# reads the real `.env`, so every `with TestClient(app)` ran the boot hooks
# against production (the skill-floor count, the orphaned-upload sweep) and
# every unstubbed test wrote fake ids there. On 2026-11-24 a morning of gate
# runs did that 2,633 times on top of the scraper's ingest; the Micro host
# starved and the Data API answered 503 for hours. Set before `app` is
# imported, the environment beats `.env`: no client is ever built with the
# real address, and a test that forgot its stub fails on every machine alike.
for _name in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_KEY"):
    os.environ[_name] = ""

from app.deps import CurrentUser, Principal  # noqa: E402
from app.services import test_accounts  # noqa: E402


def fake_principal(user_id: str = "u1", email: str | None = "test@example.com") -> Principal:
    return Principal(id=user_id, email=email)


def fake_current_user(
    user_id: str = "u1",
    email: str | None = "test@example.com",
    token: str = "test-token",
) -> CurrentUser:
    """Use in `app.dependency_overrides[get_current_user] = lambda: fake_current_user(...)`.

    Cascades through both `get_principal` and `get_user_db` because both
    deps internally depend on `get_current_user`.
    """
    return CurrentUser(id=user_id, email=email, token=token)


@pytest.fixture(autouse=True)
def _reset_test_account_memo() -> Any:
    """`test_accounts.excluded_user_ids` memoises for 5 minutes, which is right
    in a process serving requests and wrong in a suite: one test's fake ids
    would otherwise decide whether a LATER test's counter filters at all, and
    the failure would depend on collection order.
    """
    test_accounts.reset_cache()
    yield
    test_accounts.reset_cache()


class InMemoryJudgmentMeter:
    """In-memory replacement for Postgres `meter_judged_jobs` during pytest."""

    def __init__(self, balance: int = 1000) -> None:
        self.balance = balance
        self.charged_keys: set[tuple[str, str, str]] = set()
        self.ledger: dict[tuple[str, str], dict[str, int]] = {}
        self.day = "2026-12-12"

    def balance_of(self, user_id: str) -> int:  # noqa: ARG002
        return self.balance

    def record(
        self,
        user_id: str,
        job_ids: list[str],
        eval_ctx: str,
        *,
        unit_price: int,
    ) -> dict[str, int]:
        fresh = 0
        for jid in dict.fromkeys(job_ids):
            key = (user_id, jid, eval_ctx)
            if key not in self.charged_keys:
                self.charged_keys.add(key)
                fresh += 1
        if fresh == 0:
            return {"charged_jobs": 0, "debited": 0, "balance": self.balance}
        debit = min(max(self.balance, 0), fresh * max(unit_price, 1))
        if debit == 0:
            return {"charged_jobs": 0, "debited": 0, "balance": self.balance}
        self.balance -= debit
        row = self.ledger.setdefault((user_id, self.day), {"delta": 0, "balance_after": self.balance})
        row["delta"] -= debit
        row["balance_after"] = self.balance
        return {"charged_jobs": fresh, "debited": debit, "balance": self.balance}


@pytest.fixture(autouse=True)
def judgment_wallet(monkeypatch: pytest.MonkeyPatch) -> InMemoryJudgmentMeter:
    """Swap in the in-memory judging meter for every test (#68 P4)."""
    from app.services.matching import judgment_meter

    meter = InMemoryJudgmentMeter(balance=1000)
    monkeypatch.setattr(judgment_meter, "backend", meter)
    return meter


@pytest.fixture(autouse=True)
def judge_split_on_v5(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test judges on v5 unless it opens the split itself
    (ARCHITECTURE_JUDGE_CRITERIA J4): a test's made-up user id must not decide
    which judge, and so which eval key, its fixtures were written under."""
    from app.services.matching import judge_criteria

    monkeypatch.setattr(judge_criteria, "SPLIT_SHARE_PERCENT", 0)


@pytest.fixture(autouse=True)
def _reset_visitor_gate() -> Any:
    """Keep one test's visitor free-try state out of the next test."""
    from app.security import visitor_gate

    visitor_gate.reset()
    yield
    visitor_gate.reset()


@pytest.fixture(autouse=True)
def _reset_family_name_memo() -> Any:
    """`role_families.live_family_names` memoises the corpus for 15 minutes; a
    fake set from one test must not decide which families a later one retires."""
    from app.repositories import role_families

    role_families.reset_family_name_cache()
    yield
    role_families.reset_family_name_cache()


@pytest.fixture(autouse=True)
def _reset_partner_credential_cache() -> Any:
    """A partner key resolved in one test must not stay valid in the next: a
    revoked-key test run after a valid-key test would pass for the wrong reason."""
    from app.security import partner_auth

    partner_auth.reset_credential_cache()
    yield
    partner_auth.reset_credential_cache()


def _vocab_rows() -> list[dict[str, Any]]:
    """A slice of public.location_vocab (seeded from the scraper's india_cities.json)."""
    rows: list[dict[str, Any]] = [
        {"kind": "country", "key": key, "canonical": key, "state": None}
        for key in ("india", "united states", "united kingdom", "singapore", "us", "uk")
    ]
    for state in ("Maharashtra", "Karnataka", "Haryana", "Uttar Pradesh", "Tamil Nadu",
                  "Gujarat", "Goa", "Telangana", "West Bengal"):
        rows.append({"kind": "state", "key": state.casefold(), "canonical": state, "state": state})
    for city, state in (
        ("Pune", "Maharashtra"), ("Mumbai", "Maharashtra"), ("Thane", "Maharashtra"),
        ("Bengaluru", "Karnataka"), ("Chennai", "Tamil Nadu"), ("Hyderabad", "Telangana"),
        ("Gurugram", "Haryana"), ("Noida", "Uttar Pradesh"), ("Lucknow", "Uttar Pradesh"),
        ("Delhi NCR", "Delhi"), ("Ahmedabad", "Gujarat"), ("Kolkata", "West Bengal"),
    ):
        rows.append({"kind": "city", "key": city.casefold(), "canonical": city, "state": state})
    for alias, city, state in (
        ("bangalore", "Bengaluru", "Karnataka"), ("gurgaon", "Gurugram", "Haryana"),
        ("new delhi", "Delhi NCR", "Delhi"), ("delhi", "Delhi NCR", "Delhi"),
    ):
        rows.append({"kind": "alias", "key": alias, "canonical": city, "state": state})
    for member, state in (("Delhi NCR", "Delhi"), ("Gurugram", "Haryana"), ("Noida", "Uttar Pradesh")):
        rows.append({"kind": "metro", "key": "delhi ncr", "canonical": member, "state": state})
    return rows


@pytest.fixture(autouse=True)
def _pinned_location_vocab() -> Any:
    """Location rules read public.location_vocab; a suite must never reach the network for it."""
    from app.services import location_vocab

    location_vocab.set_vocab(location_vocab.build_vocab(_vocab_rows()))
    yield
    location_vocab.set_vocab(None)


class RecordedSnapshotWrites:
    """The service-role client `career_target.record_from_profile` holds."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, name: str, params: dict[str, Any]) -> "RecordedSnapshotWrites":
        self.calls.append((name, params))
        return self

    def execute(self) -> None:
        return None


#: Settings fields that open a paid model provider. Embeddings ride the
#: OpenRouter key too.
_LLM_KEY_FIELDS = (
    "openrouter_api_key", "groq_api_key", "google_api_key", "openai_api_key", "anthropic_api_key",
)
#: The same providers as plain environment variables, for code that reads the environment directly.
_LLM_KEY_ENV = (
    "OPENROUTER_API_KEY", "GROQ_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
    "CEREBRAS_API_KEY", "SAMBANOVA_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
)


@pytest.fixture(autouse=True)
def no_live_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches a paid model, on any machine.

    Settings loads the real `.env`, so on a laptop with keys a test that forgot
    to stub its provider made a live call and passed, while CI (no keys) failed:
    the weave answer route's judge, 2026-10-19. Blank here, a missing stub fails
    the same way everywhere. A test that needs a provider passes a fake one.
    """
    from app.config import settings

    for field in _LLM_KEY_FIELDS:
        monkeypatch.setattr(settings, field, "")
    for name in _LLM_KEY_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def snapshot_writes(monkeypatch: pytest.MonkeyPatch) -> RecordedSnapshotWrites:
    """Every direction write ends in `record_from_profile`, which holds its own
    service-role client. With a real `.env` that client is production: no test
    writes a career target there. A test that cares reads `.calls`.
    """
    from app.services import career_target

    writes = RecordedSnapshotWrites()
    monkeypatch.setattr(career_target, "get_supabase_admin", lambda: writes)
    return writes


class RecordedWallet:
    """The coin wallet with no database, behind `services/press.py`'s seam.

    Job passes follow the same rules as `settle_job_press` (migration
    20261210100000): the first press on a job opens a pass for its price, the
    next presses up to the limit ride on it, the one after opens the next pass.
    `first_pass_free` holds jobs whose first pass opens at 0: posted on Myro and
    cleared (20261223120000), or charged before passes existed.
    """

    def __init__(self, balance: int) -> None:
        self.balance = balance
        self.admitted: list[tuple[str, str, str | None]] = []
        self.charges: list[tuple[str, str, int]] = []
        self.refunds: list[tuple[str, str, int]] = []
        self.passes: dict[tuple[str, str], list[dict]] = {}
        self.first_pass_free: set[tuple[str, str]] = set()
        self._ids = 0

    def _open(self, user_id: str, job_id: str) -> dict | None:
        rows = self.passes.get((user_id, job_id))
        return rows[-1] if rows else None

    async def balance_of(self, user_id: str) -> int:
        return self.balance

    async def job_press_cost(self, user_id: str, job_id: str) -> int:
        from app.services.xp_policy import JOB_PASS_COINS, JOB_PASS_PRESSES

        current = self._open(user_id, job_id)
        if current is not None and current["presses"] + 1 <= JOB_PASS_PRESSES:
            return 0
        if current is None and (user_id, job_id) in self.first_pass_free:
            return 0
        return JOB_PASS_COINS

    async def settle_job_press(self, user_id: str, job_id: str) -> dict:
        from app.services.xp_policy import JOB_PASS_COINS, JOB_PASS_PRESSES

        current = self._open(user_id, job_id)
        if current is not None and current["presses"] + 1 <= JOB_PASS_PRESSES:
            current["presses"] += 1
            return {"pass_id": current["id"], "opened": False, "charged": 0, "balance": None}
        price = 0 if current is None and (user_id, job_id) in self.first_pass_free else JOB_PASS_COINS
        if self.balance < price:
            return {"refused": True, "balance": self.balance}
        self.balance -= price
        self._ids += 1
        generation = 1 if current is None else current["generation"] + 1
        self.passes.setdefault((user_id, job_id), []).append(
            {"id": self._ids, "generation": generation, "presses": 1, "coins": price},
        )
        if price:
            self.charges.append((user_id, "job_pass", price))
        return {"pass_id": self._ids, "opened": True, "charged": price, "balance": self.balance if price else None}

    async def unsettle_job_press(self, user_id: str, pass_id: int, opened: bool, reason: str) -> int | None:
        for rows in self.passes.values():
            for row in rows:
                if row["id"] != pass_id:
                    continue
                if opened and row["presses"] <= 1:
                    rows.remove(row)
                    if row["coins"]:
                        self.balance += row["coins"]
                        self.refunds.append((user_id, "job_pass", row["coins"]))
                        return self.balance
                    return None
                row["presses"] = max(row["presses"] - 1, 0)
                return None
        return None

    async def charge(self, user_id: str, amount: int, action: str, ref_id: str) -> int:
        from app.services import xp_service

        if self.balance < amount:
            raise xp_service.InsufficientXPError(amount=amount, balance=self.balance, action=action)
        self.balance -= amount
        self.charges.append((user_id, action, amount))
        return self.balance

    async def refund(self, user_id: str, amount: int, action: str, reason: str, ref_id: str) -> int:
        self.balance += amount
        self.refunds.append((user_id, action, amount))
        return self.balance


@pytest.fixture
def wallet(monkeypatch: pytest.MonkeyPatch) -> RecordedWallet:
    """Opt in where a route settles a press (#68 J1); set `.balance` to test a refusal."""
    from app.services import press

    recorded = RecordedWallet(balance=1000)
    real_admit = press.admit

    async def admit(user_id: str, action: str, *, job_id: str | None = None) -> press.Ticket:
        recorded.admitted.append((user_id, action, job_id))
        return await real_admit(user_id, action, job_id=job_id)

    class _Adapter:
        balance = staticmethod(recorded.balance_of)
        job_press_cost = staticmethod(recorded.job_press_cost)
        settle_job_press = staticmethod(recorded.settle_job_press)
        unsettle_job_press = staticmethod(recorded.unsettle_job_press)
        charge = staticmethod(recorded.charge)
        refund = staticmethod(recorded.refund)

    monkeypatch.setattr(press, "wallet", _Adapter())
    monkeypatch.setattr(press, "admit", admit)
    return recorded
