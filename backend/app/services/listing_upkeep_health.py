"""Is anything keeping listings honest, and for which companies is it failing?

On 2026-12-21 the import crashed for 16 companies and 235 others landed, so the
ingestion dead-man read healthy: it asks when anything last ran. Accenture had
been partial on every run for seven weeks. This asks about the outcome instead:
which companies have live jobs nobody has confirmed. A crash, a refused board
and a list cut short all look the same from here, which is the point.

Three belts, because each is repaired differently:

  listing_checks       the hourly check round stopped
  listing_age          the daily 30-day step stopped, or refused to run
  listing_unconfirmed  a company has 50 or more live jobs unconfirmed for 14 days
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.database import get_supabase_admin
from app.services.probe import BeltState, _age_hours, remember, reset_cache as _reset

log = logging.getLogger(__name__)

CHECKS_STALE_HOURS = 6
AGE_STALE_HOURS = 36
#: The company question reads thousands of rows, so /health asks it hourly.
_INTERVAL = timedelta(minutes=60)


@dataclass(frozen=True)
class UpkeepHealth:
    states: dict[str, BeltState] = field(default_factory=dict)  # belt -> ok | stalled
    companies: list[str] = field(default_factory=list)


def check_upkeep(now: datetime | None = None) -> UpkeepHealth:
    """Every belt's state. Returns states and writes nothing."""
    now = now or datetime.now(timezone.utc)
    return remember("listing_upkeep", now, _INTERVAL, lambda: _evaluate(now))


def _evaluate(now: datetime) -> UpkeepHealth:
    states: dict[str, BeltState] = {}
    companies: list[str] = []
    try:
        db = get_supabase_admin()
        rows = db.table("listing_upkeep").select("step,ran_at,result").execute().data or []
        steps = {str(row.get("step")): row for row in rows}
        states["listing_checks"] = _step_state(steps.get("check_round"), CHECKS_STALE_HOURS, now)
        states["listing_age"] = _step_state(steps.get("hide_unconfirmed"), AGE_STALE_HOURS, now)
    except Exception:  # noqa: BLE001 — a health probe must never raise
        log.warning("metric listing_upkeep.heartbeat_read_failed", exc_info=True)
    try:
        found = get_supabase_admin().rpc("companies_unconfirmed", {}).execute().data or []
        companies = [f"{row['company_name']} {row['unconfirmed']}" for row in found]
        states["listing_unconfirmed"] = "stalled" if found else "ok"
        if found:
            log.warning("metric listing_upkeep.unconfirmed companies=%s", "; ".join(companies))
    except Exception:  # noqa: BLE001
        log.warning("metric listing_upkeep.companies_read_failed", exc_info=True)
    return UpkeepHealth(states, companies)


def _step_state(row: dict[str, Any] | None, stale_hours: int, now: datetime) -> BeltState:
    """A step that never ran and one that stopped look the same to a user."""
    if row is None:
        return "stalled"
    if (row.get("result") or {}).get("refused"):
        log.warning("metric listing_upkeep.refused result=%s", row.get("result"))
        return "stalled"
    age = _age_hours(row.get("ran_at"), now)
    return "stalled" if age is None or age >= stale_hours else "ok"


def reset_cache() -> None:
    """Test seam — drops the throttle window."""
    _reset("listing_upkeep")
