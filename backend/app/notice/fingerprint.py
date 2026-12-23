"""cause_key = class + fingerprint. Route is never in the key."""

from __future__ import annotations

import re
import traceback
from pathlib import Path

from app.notice.site import app_relative
from app.notice.types import NAMED_TIMEOUT_LIMITERS, CloseProof, Sighting
from app.services.label_disagreements import FACTS
from app.services.probe import LISTING_UPKEEP, SNAPSHOTS

_TOKEN = re.compile(r"^[A-Za-z0-9_./-]+$")

_BREAK_KINDS = frozenset({
    "object_no_job",
    "job_never_claimed",
    "cv_layout_missing",
    "cv_interface_stalled",
})
_FACTS = frozenset(FACTS)
_SLOW_KINDS = frozenset(
    {"reads_over_budget", "capacity_queue", "no_reads", "slow_read", "db_stall"}
)
_BELTS = frozenset({
    "skill_floor",
    "listing_verifier",
    "job_ingestion",
    "notice_closer",
    *LISTING_UPKEEP,
    *(declaration.belt for declaration in SNAPSHOTS.values()),
})


def cause_key_for(sighting: Sighting) -> str:
    if sighting.cause_class == "unhandled_500":
        if sighting.exc is None:
            return "unhandled_500:unknown:unknown:unknown"
        file, function = app_frame(sighting.exc)
        return f"unhandled_500:{type(sighting.exc).__name__}:{file}:{function}"
    if sighting.cause_class == "capacity_503":
        limiter = _token(sighting.limiter)
        file = (sighting.site_file or "").strip()
        function = (sighting.site_function or "").strip()
        # One caller that did not finish is that caller, the same shape as a
        # slow read. No caller (the limiter refused the read, or the traceback
        # was only the transport) stays the unsited key.
        if limiter in NAMED_TIMEOUT_LIMITERS and file and function:
            return f"capacity_503:{limiter}:{file}:{function}"
        return f"capacity_503:{limiter}"
    if sighting.cause_class == "upload_guarantee":
        kind = _token(sighting.break_kind)
        if kind not in _BREAK_KINDS:
            kind = "job_never_claimed"
        return f"upload_guarantee:{kind}"
    if sighting.cause_class == "work_lane":
        return (
            f"work_lane:{_token(sighting.job_type)}:{_token(sighting.terminal_class)}"
        )
    if sighting.cause_class == "dead_man":
        belt = _token(sighting.belt)
        if belt not in _BELTS:
            belt = "unknown"
        return f"dead_man:{belt}"
    if sighting.cause_class == "disagreement":
        fact = _token(sighting.fact)
        return f"disagreement:{fact if fact in _FACTS else 'unknown'}"
    if sighting.cause_class == "slow_200":
        kind = _token(sighting.slow_kind)
        if kind not in _SLOW_KINDS:
            kind = "capacity_queue"
        if kind == "slow_read":
            # The code that asked the slow question, like an unhandled 500's
            # frame. One slow query is one cause, whichever routes call it.
            file = (sighting.site_file or "").strip() or "unknown"
            function = (sighting.site_function or "").strip() or "unknown"
            return f"slow_200:slow_read:{file}:{function}"
        return f"slow_200:{kind}"
    return f"{sighting.cause_class}:unspecified"


def cause_key_for_proof(proof: CloseProof) -> str:
    if proof.cause_key:
        return proof.cause_key
    return f"unhandled_500:{proof.exception_type}:{proof.file}:{proof.function}"


def app_frame(exc: BaseException) -> tuple[str, str]:
    frames = traceback.extract_tb(exc.__traceback__) or []
    for frame in reversed(frames):
        rel = app_relative(frame.filename)
        if rel is not None:
            return rel, frame.name
    if frames:
        last = frames[-1]
        return Path(last.filename).name, last.name
    return "unknown", "unknown"


def _token(value: str | None) -> str:
    text = (value or "").strip()
    if not text or ":" in text or not _TOKEN.match(text):
        return "unknown"
    return text

