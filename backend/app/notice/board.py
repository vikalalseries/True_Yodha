"""NoticeBook — one Module, three entry points: observe, settle, snapshot."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from app.notice.clock import Clock, FrozenClock
from app.notice.fingerprint import cause_key_for, cause_key_for_proof
from app.notice.mailer import Mailer, SilentMailer
from app.notice.memory import MemoryNoticeStore
from app.notice.store import NoticeStore
from app.notice.types import NAMED_TIMEOUT_LIMITERS, CloseProof, Digest, NoticeRecord, Sighting, Status

_logger = logging.getLogger("app.notice")

_CAPACITY_BLOCKED = "Overload Policy / paid compute gate"
_NO_READS_BLOCKED = "No database read: time went to writes, auth or outside calls"

#: How long a belt must go without a dead sighting before a healthy harvest may
#: clear its failed close: a week of daily closer runs, ingestion's own stall
#: window (168h).
RECOVERY_HELD = timedelta(days=7)

#: Any non-closed Notice silent for longer than this window is pruned from the
#: active board so resolved or deleted call sites do not bloat the digest.
QUIET_EXPIRY = timedelta(days=7)


def _is_error(row: NoticeRecord) -> bool:
    """True for failures (500s, worker errors, dead-men, disagreements, named timeouts);
    False for slowness (slow_200) and blocked backpressure."""
    return row.cause_class != "slow_200" and row.status != "blocked"


def _blocked_band(count: int) -> int:
    """Highest power of two at or below count. Slowness/blocked rows mail when this changes."""
    if count <= 0:
        return 0
    return 1 << (count.bit_length() - 1)


def _open_set_fingerprint(rows: tuple[NoticeRecord, ...]) -> str:
    """Identity of what the operator needs to hear about.

    An active error includes its exact count, so another user hitting the same
    failure is news. Slowness (`slow_200`) and `blocked` backpressure rows
    include only the power-of-two band, so routine Micro latency does not page
    every morning it ticks, and does page when it doubles (or on Monday).
    Dead-man probes refresh last_seen_at and leave the count alone.
    """
    parts: list[str] = []
    for row in rows:
        if not _is_error(row):
            parts.append(f"{row.cause_key}:{row.status}:x{_blocked_band(row.occurrence_count)}")
        else:
            parts.append(f"{row.cause_key}:{row.status}:n={row.occurrence_count}")
    return hashlib.sha256("\n".join(sorted(parts)).encode()).hexdigest()


_PRIORITY = ("failed-close", "open", "open-on-prod", "blocked")
_SETTLEABLE = frozenset(
    {
        "unhandled_500",
        "capacity_503",
        "work_lane",
        "upload_guarantee",
        "dead_man",
        "slow_200",
        "disagreement",
    }
)


class NoticeBook:
    def __init__(
        self,
        *,
        store: NoticeStore,
        clock: Clock,
        persist: bool,
        mailer: Mailer | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._persist = persist
        self._mailer = mailer

    @classmethod
    def testing(cls) -> NoticeBook:
        return cls(
            store=MemoryNoticeStore(),
            clock=FrozenClock(datetime(2026, 9, 6, tzinfo=timezone.utc)),
            persist=True,
            mailer=SilentMailer(),
        )

    def observe(self, sighting: Sighting) -> None:
        """Record a failure. Never raises. Never mails."""
        try:
            if not self._persist:
                return
            self._record(sighting)
        except Exception:
            _logger.exception("metric notice.observe_failed")

    def snapshot(self, *, status: Status | None = None) -> tuple[NoticeRecord, ...]:
        rows = self._store.list_all()
        if status is None:
            return rows
        return tuple(row for row in rows if row.status == status)

    def _worth_sending(
        self,
        now: datetime,
        rows: tuple[NoticeRecord, ...],
        closed: list[str],
        retired_quiet: list[str],
    ) -> bool:
        """Send only when something moved — plus a Monday heartbeat.

        Errors mail on any new occurrence; slowness and blocked backpressure
        mail only when their count doubles. Quiet expiries and closes are
        always news. Monday always sends so a quiet week still proves the
        closer is alive.
        """
        if closed or retired_quiet:
            return True
        if now.weekday() == 0:
            return True
        if not rows:
            return False
        try:
            last = self._store.last_digest_fingerprint()
        except Exception:  # noqa: BLE001 — never lose a digest to a read failure
            _logger.exception("metric notice.digest_fingerprint_read_failed")
            return True
        return _open_set_fingerprint(rows) != last

    def settle(self, proofs: list[CloseProof] | tuple[CloseProof, ...] = ()) -> Digest:
        """Apply proofs, prune quiet zombies (>7d silent), then emit one digest."""
        closed: list[str] = []
        retired_quiet: list[str] = []
        now = self._clock.now()
        by_key: dict[str, list[CloseProof]] = {}
        for proof in proofs:
            by_key.setdefault(cause_key_for_proof(proof), []).append(proof)
        for row in self._store.list_not_closed():
            if row.cause_class not in _SETTLEABLE:
                continue
            if row.status not in ("open", "failed-close"):
                continue
            proof = _proof_that_can_close(row, by_key.get(row.cause_key, ()), now)
            if proof is None:
                continue
            next_status: Status = "closed" if proof.on_main else "open-on-prod"
            self._store.put(
                NoticeRecord(
                    cause_key=row.cause_key,
                    cause_class=row.cause_class,
                    status=next_status,
                    occurrence_count=row.occurrence_count,
                    first_seen_at=row.first_seen_at,
                    last_seen_at=row.last_seen_at,
                    last_method=row.last_method,
                    last_path=row.last_path,
                    last_correlation_id=row.last_correlation_id,
                    closing_commit=proof.sha,
                    blocked_reason=row.blocked_reason,
                    proof_test=proof.test_nodeid,
                )
            )
            if next_status == "closed":
                closed.append(row.cause_key)
        for row in self._store.list_not_closed():
            if now - row.last_seen_at > QUIET_EXPIRY:
                self._store.delete(row.cause_key)
                retired_quiet.append(row.cause_key)
        rows = self._ordered(self._store.list_not_closed())
        text = _digest_text(now, rows, tuple(closed), tuple(retired_quiet))
        informed = False
        had_recipient = self._mailer is not None
        if self._mailer is not None and self._worth_sending(now, rows, closed, retired_quiet):
            informed = bool(
                self._mailer.send(
                    subject=f"Myro Notice digest ({now.date().isoformat()})",
                    text=text,
                )
            )
            if informed:
                self._store.record_digest(_open_set_fingerprint(rows), now)
        # The run is the artefact, including the run that correctly sent
        # nothing. A quiet day with no row is indistinguishable from a dead
        # Action. A missing table must not swallow the digest.
        try:
            self._store.mark_closer_ran(now)
        except Exception:
            _logger.exception("metric notice.closer_heartbeat_failed")
        return Digest(
            as_of=now,
            rows=rows,
            closed_this_run=tuple(closed),
            informed=informed,
            had_recipient=had_recipient,
            retired_quiet=tuple(retired_quiet),
        )

    def _record(self, sighting: Sighting) -> None:
        key = cause_key_for(sighting)
        now = self._clock.now()
        existing = self._store.get(key)
        if (
            existing is not None
            and sighting.cause_class == "dead_man"
            and existing.status != "closed"
        ):
            self._store.put(
                NoticeRecord(
                    cause_key=existing.cause_key,
                    cause_class=existing.cause_class,
                    status=existing.status,
                    occurrence_count=existing.occurrence_count,
                    first_seen_at=existing.first_seen_at,
                    last_seen_at=now,
                    last_method=sighting.method or existing.last_method,
                    last_path=sighting.path or existing.last_path,
                    last_correlation_id=(
                        sighting.correlation_id or existing.last_correlation_id
                    ),
                    closing_commit=existing.closing_commit,
                    blocked_reason=existing.blocked_reason,
                    proof_test=existing.proof_test,
                )
            )
            return
        if existing is None:
            status, blocked_reason = _opening(sighting)
            self._store.put(
                NoticeRecord(
                    cause_key=key,
                    cause_class=sighting.cause_class,
                    status=status,
                    occurrence_count=1,
                    first_seen_at=now,
                    last_seen_at=now,
                    last_method=sighting.method,
                    last_path=sighting.path,
                    last_correlation_id=sighting.correlation_id,
                    closing_commit=None,
                    blocked_reason=blocked_reason,
                    proof_test=None,
                )
            )
            return
        next_status = (
            "failed-close" if existing.status == "closed" else existing.status
        )
        self._store.put(
            NoticeRecord(
                cause_key=existing.cause_key,
                cause_class=existing.cause_class,
                status=next_status,
                occurrence_count=existing.occurrence_count + 1,
                first_seen_at=existing.first_seen_at,
                last_seen_at=now,
                last_method=sighting.method or existing.last_method,
                last_path=sighting.path or existing.last_path,
                last_correlation_id=(
                    sighting.correlation_id or existing.last_correlation_id
                ),
                closing_commit=existing.closing_commit,
                blocked_reason=existing.blocked_reason,
                proof_test=existing.proof_test,
            )
        )

    def _ordered(self, rows: tuple[NoticeRecord, ...]) -> tuple[NoticeRecord, ...]:
        rank = {status: index for index, status in enumerate(_PRIORITY)}
        return tuple(sorted(rows, key=lambda row: rank.get(row.status, 99)))


def _proof_that_can_close(
    row: NoticeRecord, proofs: Sequence[CloseProof], now: datetime
) -> CloseProof | None:
    """The first proof this row would accept, or None.

    An open cause takes any proof. A failed close takes only a proof that has
    not already failed it. The test that closed it last time is refused:
    production re-presents every test it ships on every run, so the digest said
    "closed" for `fetch_company_jobs_page` on 2026-10-17 and 10-18 while it
    fired 701 times. A harvest proof is one healthy sample, and the sample that
    failed to hold may not launder it — until the belt has gone `RECOVERY_HELD`
    without a dead sighting. A dead-man's `last_seen_at` is the last time it was
    seen dead, and some belts' causes (the scraper) live in no test here.
    """
    for proof in proofs:
        if row.status == "failed-close":
            if proof.test_nodeid.startswith("harvest:"):
                if now - row.last_seen_at < RECOVERY_HELD:
                    continue
            elif proof.test_nodeid == row.proof_test:
                continue
        return proof
    return None


def _opening(sighting: Sighting) -> tuple[Status, str | None]:
    if sighting.cause_class == "capacity_503":
        # One caller that did not finish is a query to fix, same as a slow read.
        # A refusal, a stall, or a timeout with no caller is backpressure.
        if (
            sighting.limiter in NAMED_TIMEOUT_LIMITERS
            and sighting.site_file
            and sighting.site_function
        ):
            return "open", None
        return "blocked", _CAPACITY_BLOCKED
    if sighting.cause_class == "slow_200" and sighting.slow_kind in ("capacity_queue", "db_stall"):
        return "blocked", _CAPACITY_BLOCKED
    if sighting.cause_class == "slow_200" and sighting.slow_kind == "no_reads":
        # One row for every route whose slow time was not a read: no single
        # fix closes it, so it retires after a quiet week like a queue row.
        return "blocked", _NO_READS_BLOCKED
    return "open", None


def _format_row(row: NoticeRecord) -> str:
    seen = row.last_seen_at.date().isoformat()
    tail = f" last={row.last_method} {row.last_path}".rstrip()
    return f"  {row.status} {row.cause_key} n={row.occurrence_count} seen={seen}{tail}"


def _digest_text(
    as_of: datetime,
    rows: tuple[NoticeRecord, ...],
    closed: tuple[str, ...],
    retired_quiet: tuple[str, ...] = (),
) -> str:
    lines = [f"as_of={as_of.isoformat()}", ""]
    if closed:
        lines.append("closed this run:")
        lines.extend(f"  {key}" for key in closed)
        lines.append("")
    if retired_quiet:
        lines.append("retired (quiet >7d):")
        lines.extend(f"  {key}" for key in retired_quiet)
        lines.append("")
    if not rows:
        lines.append("no open Notices.")
        return "\n".join(lines)
    errors = [row for row in rows if _is_error(row)]
    slowness = [row for row in rows if not _is_error(row)]
    if errors:
        lines.append("errors (action required):")
        lines.extend(_format_row(row) for row in errors)
    else:
        lines.append("errors (action required): none")
    if slowness:
        lines.append("")
        lines.append("slowness / backpressure:")
        lines.extend(_format_row(row) for row in slowness)
    return "\n".join(lines)
