"""New-inventory model (2026-07-28): a scrape landing announces itself at the
user's next visit; the user pulls the match. Covers the announcement projection
(debounce + one live row), the resolve-on-run, and the price waiver."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.repositories.notifications import (
    NEW_INVENTORY_DEBOUNCE_HOURS,
    NotificationsRepository,
)
from app.repositories.bell_store import SupabaseBellStore
from app.services import new_inventory
from tests.supabase_fake import InMemorySupabase


def _db(
    existing: list[dict[str, Any]],
    *,
    live_count: int = 0,
    count_error: Exception | None = None,
) -> InMemorySupabase:
    return InMemorySupabase(
        {"user_notifications": existing},
        rpcs={"count_new_jobs_for_user": count_error if count_error is not None else live_count},
        strict_filters=False,
    )


def _repo(existing: list[dict[str, Any]]) -> tuple[NotificationsRepository, InMemorySupabase]:
    db = _db(existing)
    return NotificationsRepository(db, db), db  # type: ignore[arg-type]


# ── announcement ────────────────────────────────────────────────────────────


def test_announces_when_nothing_pending() -> None:
    repo, db = _repo([])
    assert repo.record_new_inventory("u1", count=12_431) is True
    row = db.inserted["user_notifications"][0]
    assert row["kind"] == "new_jobs"
    assert row["match_count"] == 12_431
    assert "12,431" in row["title"]          # readable at a glance, not "12431"
    assert row["action_url"] == "/market?search=1"


def test_zero_new_jobs_never_announces() -> None:
    repo, db = _repo([])
    assert repo.record_new_inventory("u1", count=0) is False
    assert not db.inserted and not db.updated


def test_growing_inventory_updates_the_live_row_instead_of_stacking() -> None:
    repo, db = _repo([{"id": 5, "read_at": None, "match_count": 900}])
    assert repo.record_new_inventory("u1", count=1_400) is True
    assert not db.inserted                   # one live announcement, never a pile
    assert db.updated["user_notifications"][0]["match_count"] == 1_400


def test_unchanged_count_is_not_rewritten() -> None:
    repo, db = _repo([{"id": 5, "read_at": None, "match_count": 900}])
    assert repo.record_new_inventory("u1", count=900) is False
    assert not db.inserted and not db.updated


def test_seen_announcement_is_not_re_raised_inside_the_debounce() -> None:
    seen = datetime.now(timezone.utc) - timedelta(hours=1)
    repo, db = _repo([{"id": 5, "read_at": seen.isoformat(), "match_count": 900}])
    assert repo.record_new_inventory("u1", count=1_000) is False
    assert not db.inserted


def test_announcement_returns_after_the_debounce_window() -> None:
    seen = datetime.now(timezone.utc) - timedelta(hours=NEW_INVENTORY_DEBOUNCE_HOURS + 1)
    repo, db = _repo([{"id": 5, "read_at": seen.isoformat(), "match_count": 900}])
    assert repo.record_new_inventory("u1", count=1_000) is True
    assert db.inserted["user_notifications"][0]["match_count"] == 1_000


def test_inbox_rederives_unread_new_inventory_before_returning_it() -> None:
    existing = [{
        "id": 5,
        "kind": "new_jobs",
        "read_at": None,
        "match_count": 900,
        "title": "900 new roles to search",
        "body": "old",
    }]
    db = _db(existing, live_count=1_400)
    writer_db = _db([])

    rows = SupabaseBellStore(db, writer_db).recent_rows("u1")  # type: ignore[arg-type]

    assert rows[0]["match_count"] == 1_400
    assert rows[0]["title"] == "1,400 new roles to search"
    assert db.updated == {}
    assert writer_db.updated["user_notifications"][0]["match_count"] == 1_400
    assert db.rpc_calls == [("count_new_jobs_for_user", {"p_user_id": "u1"})]


def test_inbox_resolves_new_inventory_when_live_count_is_zero() -> None:
    existing = [{
        "id": 5,
        "kind": "new_jobs",
        "read_at": None,
        "match_count": 900,
        "title": "900 new roles to search",
    }]
    db = _db(existing, live_count=0)

    rows = SupabaseBellStore(db, db).recent_rows("u1")  # type: ignore[arg-type]

    assert rows == []
    assert db.updated["user_notifications"][0]["read_at"]


def test_inbox_hides_persisted_count_when_live_rederivation_fails(caplog: Any) -> None:
    existing = [{
        "id": 5,
        "kind": "new_jobs",
        "read_at": None,
        "match_count": 900,
        "title": "900 new roles to search",
    }]
    db = _db(existing, count_error=RuntimeError("count unavailable"))

    rows = SupabaseBellStore(db, db).recent_rows("u1")  # type: ignore[arg-type]

    assert rows == []
    assert db.updated == {}
    assert "new_inventory.reconcile_failed" in caplog.text


# ── count + failure posture ─────────────────────────────────────────────────


class _RepoNeverMatched:
    def count_new_jobs_for_user(self, _user_id: str) -> int:
        return 0


class _RepoBroken:
    def count_new_jobs_for_user(self, _user_id: str) -> int:
        raise RuntimeError("postgrest is having a day")


def test_count_is_zero_for_a_never_matched_user() -> None:
    assert new_inventory.count_for_user(_RepoNeverMatched(), "u1") == 0


def test_count_failure_is_unknown_not_zero() -> None:
    """It may never take the page down — but "we could not tell" is not "zero".

    This asserted `== 0` until 2026-08-22, and 0 is the value that prices a run
    at the full Myro Search price. The query read-timed-out four times in one hour of prod
    logs on 2026-08-21, and every one of those would have billed a user 100
    coins because our database was slow.

    The original intent still holds: `None` is falsy at every DISPLAY site, so a
    broken count still reads as "nothing new" and never as a prompt. What
    changed is that the WALLET no longer reads it as a caught-up user.
    """
    assert new_inventory.count_for_user(_RepoBroken(), "u1") is None


def test_the_waiver_is_one_rule() -> None:
    """Three surfaces price a run — `/preflight/price`, the legacy
    `/jobs/refresh/preflight`, and `JobRefresh.start`, which is the one that
    debits. When they drift, a user is quoted one number and billed another."""
    assert new_inventory.waives_charge(None) is True, "unknown waives"
    assert new_inventory.waives_charge(7) is True, "new inventory waives"
    assert new_inventory.waives_charge(0) is False, "caught up — a real second search"


# ── the announcement is spent by the run it asked for ───────────────────────


def test_resolve_marks_the_live_announcement_read(monkeypatch: Any) -> None:
    db = _db([])
    monkeypatch.setattr(new_inventory, "get_supabase_admin", lambda: db)
    new_inventory.resolve_for_user("u1")
    assert db.updated["user_notifications"][0]["read_at"]
