"""Myro's read of a CV as a direction: the role, the level, the city.

Direction was where uploads went to die. Of the 30 people who uploaded a CV in
the 30 days to 2026-12-22, 6 never got a single job, and 5 of those 6 had
started the five-step Direction wizard (field, role, level, where, name) and
walked away; no save failed. Each step opened pre-filled, from a skill-fit
ranking that missed what 7 of the 14 people who did finish went on to choose.

The read proposes the whole answer in one call, so Direction opens on it: the
person confirms with one tap or changes it in the wizard. Nothing is saved here
(Shivam, 2026-12-23: "we can pick a direction, but we should take a final
confirmation"). The model is the platform's one click lane, the same as a CV
pass: the person pressed "find my fit" and is watching for the answer.

It reads from the whole live catalogue, not the six skill-fit suggestions, and
every name it returns is checked against that catalogue: a family that is not a
real, open role family is dropped, and with none left there is no read and the
wizard opens as before. The level is never the model's: it is
`seniority_from_cv`, the reader the score uses, and when the CV does not state it
the card asks. The city must be one where the role is open.
One read per CV version, cached, so reopening Direction costs nothing.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from app.config import settings
from app.repositories.cv import CVVersionsRepository
from app.repositories.role_families import RoleFamiliesRepository
from app.security.personal_data import contains_redaction_token, sanitize_cv_text_for_ai
from app.services.experience_years import seniority_from_cv
from app.services.job_eligibility import SOURCE_SENIORITY
from app.services.llm_provider import LLMProvider, LLMProviderError, get_click_provider

logger = logging.getLogger(__name__)

MAX_FAMILIES = 2
MAX_REASON_CHARS = 140
_CV_CHARS = 8_000
_CACHE_SECONDS = 30 * 24 * 3600
# CV version id → (read, monotonic expiry). Only when Redis is absent.
_LOCAL: dict[int, tuple[dict[str, Any], float]] = {}

_PROMPT = """You read one CV and name the person's next job direction.

Pick from the CATALOGUE only, copying names exactly. Choose the one or two distinct role
families this person is most likely to be hired into next, judged by what they
have actually done (roles, projects, degree, tools), not by the words they use
most. A student is read by their degree, internships and projects.

For `city`: use ONLY the city where the person currently works or lives (e.g. from their
contact header or current job). NEVER pick a past university, college, or MBA campus city
(e.g. Kozhikode, Pilani, Kharagpur) unless they are a current student there or it is
explicitly their current work/residence city. If uncertain, return empty string "".

Return JSON only:
{"families": ["<catalogue name>", ...up to 2, best first],
 "city": "<current work or residence city, or empty>",
 "reason": "<one sentence under 120 characters naming one concrete thing from the CV>"}"""


def _key(baseline_id: int) -> str:
    return f"direction_read:v2:{baseline_id}"


def _cached(baseline_id: int) -> dict[str, Any] | None:
    url = settings.redis_url.strip()
    if not url:
        held = _LOCAL.get(baseline_id)
        return held[0] if held and held[1] > time.monotonic() else None
    try:
        from redis import Redis

        raw = Redis.from_url(url, decode_responses=True).get(_key(baseline_id))
    except Exception as exc:  # noqa: BLE001 — an unreadable cache is a miss: read again
        logger.warning("metric direction_read.cache_unavailable exc=%s", exc.__class__.__name__)
        return None
    return json.loads(raw) if raw else None


def _remember(baseline_id: int, read: dict[str, Any]) -> None:
    url = settings.redis_url.strip()
    if not url:
        _LOCAL[baseline_id] = (read, time.monotonic() + _CACHE_SECONDS)
        return
    try:
        from redis import Redis

        Redis.from_url(url, decode_responses=True).set(
            _key(baseline_id), json.dumps(read), ex=_CACHE_SECONDS
        )
    except Exception as exc:  # noqa: BLE001 — the read is still returned; the next visit reads again
        logger.warning("metric direction_read.cache_unwritable exc=%s", exc.__class__.__name__)


def _catalogue(db: Any) -> dict[str, dict[str, Any]]:
    """Every open role family, by name. The snapshot the family labels read."""
    rows = (
        db.table("role_family_labels")
        .select("family, open_count, is_catch_all")
        .gt("open_count", 0)
        .execute()
        .data
        or []
    )
    return {
        str(row["family"]): row
        for row in rows
        if row.get("family") and not row.get("is_catch_all")
    }


def _parse(raw: str) -> dict[str, Any] | None:
    start = raw.find("{")
    if start < 0:
        return None
    try:
        parsed, _ = json.JSONDecoder().raw_decode(raw, start)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _families(named: Any, catalogue: dict[str, dict[str, Any]]) -> list[str]:
    by_lower = {name.lower(): name for name in catalogue}
    picked: list[str] = []
    for value in named if isinstance(named, list) else []:
        name = by_lower.get(str(value).strip().lower())
        if name and name not in picked:
            picked.append(name)
    return picked[:MAX_FAMILIES]


def _reason(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text or contains_redaction_token(text):
        return ""
    return text if len(text) <= MAX_REASON_CHARS else text[: MAX_REASON_CHARS - 1].rstrip() + "…"


def _city(families_repo: RoleFamiliesRepository, family: str, city: Any) -> list[str]:
    """The CV's city, only as a place this role is open."""
    wanted = str(city or "").strip()
    if not wanted:
        return []
    # Exact, not "contains": the location column carries junk rows ("Gcc Service
    # India Pvt. Ltd."), and a substring match put a company where a city goes.
    for option in families_repo.list_locations(family, query=wanted, limit=8):
        location = str(option.get("location") or "").strip()
        if location.lower() == wanted.lower() and int(option.get("open_count") or 0) > 0:
            return [location]
    return []


async def read(
    db: Any,
    user_id: str,
    *,
    provider: LLMProvider | None = None,
) -> dict[str, Any] | None:
    """The proposed direction for this person's current CV, or None.

    None means there is nothing honest to propose (no CV, the model is down, or
    it named nothing in the catalogue): Direction opens on the wizard instead.
    """
    baseline = CVVersionsRepository(db).latest_baseline(user_id)
    if not baseline or not baseline.get("id"):
        return None
    baseline_id = int(baseline["id"])
    held = _cached(baseline_id)
    if held is not None:
        return held

    text = str(baseline.get("body_text") or "").strip()
    catalogue = _catalogue(db)
    if not text or not catalogue:
        return None

    messages = [
        {"role": "system", "content": _PROMPT},
        {"role": "user", "content": (
            "CATALOGUE (role family | open roles):\n"
            + "\n".join(f"{name} | {row.get('open_count')}" for name, row in sorted(catalogue.items()))
            + f"\n\nCV:\n---\n{sanitize_cv_text_for_ai(text)[:_CV_CHARS]}\n---"
        )},
    ]
    try:
        raw = await (provider or get_click_provider()).complete(
            messages, max_tokens=400, temperature=0
        )
    except LLMProviderError:
        logger.warning("metric direction_read.unavailable user=%s", user_id)
        return None

    answer = _parse(raw) or {}
    names = _families(answer.get("families"), catalogue)
    if not names:
        logger.warning("metric direction_read.no_family user=%s", user_id)
        return None

    families_repo = RoleFamiliesRepository(db)
    rows = families_repo.resolve_families(user_id, names)
    if not rows:
        return None
    # The level is read the one way the score reads it, and never guessed: an
    # unknown level is asked on the card, not invented by the model.
    from_cv = seniority_from_cv(baseline).get("value")
    seniority = from_cv if from_cv in SOURCE_SENIORITY else None
    result = {
        "baseline_version_id": baseline_id,
        "families": rows,
        "seniority": seniority,
        "locations": _city(families_repo, names[0], answer.get("city")),
        "reason": _reason(answer.get("reason")),
    }
    _remember(baseline_id, result)
    return result
