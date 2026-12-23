"""A shared-cache entry reaches Redis whatever numbers its windows are.

redis-py refuses a float expiry (`DataError: ex must be datetime.timedelta or
int`) before anything is sent. The feed state's windows are 60.0 and 300.0
seconds, so from the day it moved to Redis its entry was never stored:
`metric shared_cache.write_failed key=jobs:feed_state:v1 exc=DataError`, nine
times between 2026-12-22 15:40Z and 12-23 14:55Z, and every reader recomputed it.

These tests use redis-py's own client with only the wire replaced, so its
argument checks run exactly as in production.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
import redis

from app.services import shared_cache
from app.services.background import debounce
from app.services.job_intelligence import FeedState, SharedFeedStateCache


class _Wire(redis.Redis):
    """redis-py's client; GET/SET answered in memory instead of over TCP."""

    def __init__(self) -> None:
        super().__init__(decode_responses=True)
        self.stored: dict[str, str] = {}
        self.expiries: dict[str, int] = {}

    def execute_command(self, *args: Any, **options: Any) -> Any:
        command, key = args[0], args[1]
        if command == "GET":
            return self.stored.get(key)
        if command == "SET":
            self.stored[key] = args[2]
            if "EX" in args:
                self.expiries[key] = args[args.index("EX") + 1]
            return True
        raise AssertionError(f"unexpected command {command}")


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> _Wire:
    conn = _Wire()
    monkeypatch.setattr(shared_cache, "_redis", lambda: conn)
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_CLAIMS.clear()
    debounce._LOCAL_LEASES.clear()
    return conn


def test_an_entry_with_fractional_windows_is_stored_and_never_expires_early(wire: _Wire) -> None:
    assert shared_cache.get_or_compute("k", lambda: {"n": 1}, ttl_seconds=60.0, stale_seconds=0.5) == {"n": 1}

    assert "sc:k" in wire.stored
    assert wire.expiries["sc:k"] == 61


def test_the_feed_state_is_computed_once_for_two_readers(wire: _Wire) -> None:
    loads: list[int] = []

    def load() -> FeedState:
        loads.append(1)
        return FeedState(
            feed_version="v42",
            published_at=datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc),
            imported_job_count=64990,
        )

    cache = SharedFeedStateCache()
    first = cache.get_or_load(load)
    second = cache.get_or_load(load)

    assert len(loads) == 1
    assert second == first
    assert wire.expiries["sc:jobs:feed_state:v1"] == 360
