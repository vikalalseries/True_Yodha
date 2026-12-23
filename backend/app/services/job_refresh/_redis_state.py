"""Redis-backed state + RQ queue glue. Imported lazily — local dev skips it."""

from __future__ import annotations

import json
import logging
from typing import Any

from redis import Redis

from app.config import settings

_STATE_TTL_SECONDS = 24 * 3600


def _connection() -> Redis:
    """Decoded connection for app JSON state (set_state/get_state) — the values
    are UTF-8 JSON strings, so decode_responses=True is convenient here."""
    url = settings.redis_url.strip()
    if not url:
        raise RuntimeError("REDIS_URL is required for async job refresh.")
    return Redis.from_url(url, decode_responses=True)


def _rq_connection() -> Redis:
    """Binary connection for RQ (Queue / Worker / liveness).

    RQ job payloads are pickled — a decoded (decode_responses=True) connection
    makes the worker raise UnicodeDecodeError on the first hgetall of a job
    hash, which silently kills the worker. Dispatch then refuses the run
    (503) rather than inlining LLM compute on the API event loop. RQ MUST
    use a binary connection.
    """
    url = settings.redis_url.strip()
    if not url:
        raise RuntimeError("REDIS_URL is required for async job refresh.")
    return Redis.from_url(url)


def set_state(key: str, payload: dict[str, Any]) -> None:
    conn = _connection()
    conn.set(key, json.dumps(payload), ex=_STATE_TTL_SECONDS)


def get_state(key: str) -> dict[str, Any] | None:
    conn = _connection()
    raw = conn.get(key)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def delete_state(key: str) -> None:
    conn = _connection()
    conn.delete(key)


def cancel_pipeline(user_id: str, ticket_id: str) -> None:
    """Drop a queued RQ job so a late runner cannot complete an abandoned ticket."""
    from rq.exceptions import NoSuchJobError
    from rq.job import Job

    try:
        job = Job.fetch(
            f"job_refresh:{user_id}:{ticket_id}",
            connection=_rq_connection(),
        )
        job.cancel()
    except NoSuchJobError:
        return
    except Exception:
        logging.getLogger(__name__).exception(
            "cancel_pipeline failed user=%s ticket=%s", user_id, ticket_id
        )


def get_redis_connection() -> Redis:
    # Used by the RQ Worker entrypoint and the worker-liveness check — must be
    # the binary RQ connection (see _rq_connection).
    return _rq_connection()
