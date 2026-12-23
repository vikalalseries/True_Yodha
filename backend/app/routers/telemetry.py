from datetime import datetime, timedelta, timezone
import logging
from typing import Literal, get_args

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase_admin
from app.deps import Principal, get_principal
from app.services import core_loop, test_accounts

router = APIRouter(prefix="/v1/telemetry", tags=["telemetry"])
_log = logging.getLogger(__name__)


class RoutePerfPayload(BaseModel):
    #: What the USER waited for — the half no server metric can see. Railway
    #: measures edge time and `route.latency` measures server time; neither
    #: includes the render, and neither knows the connection the wait happened
    #: on. See ARCHITECTURE_READ_PATH §19.
    route: str
    ttfa_ms: int
    tti_cc_ms: int | None = None
    cls: float | None = None
    deploy_id: str | None = None
    backend_version: str | None = None
    viewport: str | None = None
    session_id: str | None = None
    network_type: str | None = None


class CVUploadPhasePayload(BaseModel):
    #: The trail used to stop at `parse`, so the two steps AFTER the upload —
    #: skill confirmation and Direction — had no telemetry at all. When 273
    #: users turned out to be sitting past that line, the whole investigation
    #: had to be reconstructed from end state instead of read from events, and
    #: a live dead end (a CV with no detected skills makes "keep at least one"
    #: unsatisfiable) had gone unreported because nothing could report it.
    #:
    #: `confirm` and `direction` close that blind spot. Same table, same
    #: alerting, so a stall in either now looks exactly like a stall in `put`.
    phase: Literal[
        "pick", "signed-url", "put", "poll", "parse", "confirm", "direction"
    ]
    outcome: Literal["started", "succeeded", "failed", "retrying", "skipped"]
    attempt: int | None = None
    job_id: str | None = None
    idempotency_key: str | None = None
    reason_code: str | None = None
    error_detail: str | None = None
    http_status: int | None = None
    file_name: str | None = None
    file_mime: str | None = None
    file_size_bytes: int | None = None
    route: str | None = None
    network_type: str | None = None


#: The vocabularies, derived from the models above so there is ONE definition.
#: `test_telemetry_vocabulary` ties these to the SQL CHECK constraints and to
#: the TypeScript unions that produce them. They have drifted before: `confirm`
#: and `direction` were added to the Literal and no migration widened the CHECK,
#: so for seven days every one of those events raised inside the BackgroundTask
#: — after the route had already answered 202 — and the table stayed empty
#: (migration 20260908b).
CV_UPLOAD_PHASES: tuple[str, ...] = get_args(
    CVUploadPhasePayload.model_fields["phase"].annotation
)
CV_UPLOAD_OUTCOMES: tuple[str, ...] = get_args(
    CVUploadPhasePayload.model_fields["outcome"].annotation
)


class CoreLoopStepPayload(BaseModel):
    #: The steps between a best job and an application that no other table
    #: records. Saving is `job_applications`, a tailored CV is `cv_versions`, a
    #: Mentor run is `coin_ledger`, an apply click is `job_apply_intents`; these
    #: are the gaps between them. On 2026-09-28 the funnel read 44 shown -> 11
    #: saved -> 6 tailored and nobody could say where in between people stopped.
    #: `apply_asked`: the "Did you apply?" prompt actually rendered. `applied`
    #: is NOT here — only the server states it (core_loop.SERVER_STEPS).
    #: `upload_shown`: onboarding's upload screen rendered (job_id 'onboarding').
    #: `upload_picker` / `upload_describe`: on that screen, the file chooser
    #: opened, "Describe your experience" opened. `upload_role`: a role picked
    #: (job_id is the role slug, or 'typed'). `upload_job_open` /
    #: `upload_job_cv`: on one of its jobs, "See the job" opened, "Upload CV
    #: for this job" pressed (job_id is the job). See services/role_door.
    #: `room_opened`: a Preparation room opened; job_id is the job, or 'role' for
    #: the target-role room (surface `job` | `role`, ARCHITECTURE_ONE_PREP.md §8).
    step: Literal[
        "card_tailor", "panel_opened", "panel_tailor",
        "editor_opened", "mentor_opened", "downloaded",
        "apply_asked",
        "door_shown", "door_paste", "door_extension", "door_fit", "job_imported",
        "upload_shown", "upload_picker", "upload_describe",
        "upload_role", "upload_job_open", "upload_job_cv",
        "room_opened",
    ]
    job_id: str = Field(min_length=1, max_length=200)
    surface: str | None = Field(default=None, max_length=40)
    #: web or android. Old clients omit it; those rows are the browser.
    shell: Literal["web", "android"] = "web"


#: What a client may send — tied to `CoreLoopStep` in lib/api.ts.
CORE_LOOP_BEACON_STEPS: tuple[str, ...] = get_args(
    CoreLoopStepPayload.model_fields["step"].annotation
)
#: What the table stores — tied to the `core_loop_events.step` CHECK. Both by
#: `test_telemetry_vocabulary`.
CORE_LOOP_STEPS: tuple[str, ...] = CORE_LOOP_BEACON_STEPS + core_loop.SERVER_STEPS


def _persist_route_perf(payload: RoutePerfPayload, user_id: str) -> None:
    _write("route_perf_events", {
        "user_id": user_id,
        "route": payload.route,
        "ttfa_ms": payload.ttfa_ms,
        "tti_cc_ms": payload.tti_cc_ms,
        "cls": payload.cls,
        "deploy_id": payload.deploy_id,
        "backend_version": payload.backend_version,
        "viewport": payload.viewport,
        "session_id": payload.session_id,
        "network_type": payload.network_type,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    })


def _write(table: str, row: dict) -> bool:
    """Insert one telemetry row, and SAY SO when it fails.

    Not a swallow — the opposite. These writes run in a BackgroundTask after the
    route has already answered 202, so an exception here reaches nobody: not the
    client, which read nothing, and not us, because FastAPI logs a background
    failure without naming the table that stayed empty. That is how the
    `cv_upload_phase_events` CHECK mismatch survived seven days of every single
    event failing (migration 20260908b). The metric is the fix; re-raising would
    only move the silence.
    """
    try:
        get_supabase_admin().table(table).insert(row).execute()
        return True
    except Exception as exc:  # noqa: BLE001 — a dropped beacon must be visible, never fatal
        _log.warning("metric telemetry.persist_failed table=%s error=%s", table, exc)
        return False


def _persist_loop_step(payload: CoreLoopStepPayload, user_id: str) -> None:
    core_loop.record_step(
        user_id, payload.job_id, payload.step, payload.surface, payload.shell,
    )


@router.post("/loop-step", status_code=202)
def record_loop_step(
    payload: CoreLoopStepPayload,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
) -> dict:
    """Accept one core-loop step and answer; write it after the response.

    Most callers navigate the moment they fire this (a Tailor click opens the
    CV editor), so they send it `keepalive` and read nothing back.
    """
    background_tasks.add_task(_persist_loop_step, payload, principal.id)
    return {"ok": True}


@router.post("/route-perf", status_code=202)
def record_route_perf(
    payload: RoutePerfPayload,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
) -> dict:
    """Accept the measurement and answer; write it after the response.

    A telemetry beacon must not lengthen the journey it measures. Both callers
    fire-and-forget (`fetch(...).catch(() => {})`, `keepalive: true`) and read
    nothing from the body, so 202 is the honest code: accepted, not yet stored.
    """
    background_tasks.add_task(_persist_route_perf, payload, principal.id)
    return {"ok": True}


def _count_cv_upload_events(
    *,
    phase: str,
    since_iso: str,
    outcome: str | None = None,
) -> int:
    admin = get_supabase_admin()
    # Read the exclusions BEFORE building the count query, not after: this is an
    # ALERT denominator and the Match Quality personas upload a CV on every gate
    # run, so leaving them in dilutes a real failure rate below the threshold —
    # the one direction of error an alert must never have.
    excluded = test_accounts.excluded_user_ids(admin)
    query = (
        admin.table("cv_upload_phase_events")
        .select("id", count="exact")
        .eq("phase", phase)
        .gte("occurred_at", since_iso)
        .limit(1)
    )
    if outcome:
        query = query.eq("outcome", outcome)
    if excluded:
        query = query.not_.in_("user_id", sorted(excluded))
    result = query.execute()
    return int(getattr(result, "count", 0) or 0)


def _maybe_emit_cv_upload_alert(payload: CVUploadPhasePayload) -> bool:
    if payload.outcome != "failed":
        return False
    window_start = datetime.now(timezone.utc) - timedelta(minutes=settings.cv_upload_alert_window_minutes)
    since_iso = window_start.isoformat()
    total = _count_cv_upload_events(phase=payload.phase, since_iso=since_iso)
    if total < settings.cv_upload_alert_min_samples:
        _log.warning(
            "metric cv_upload.phase_failed phase=%s reason=%s attempts=%s threshold_pending=true",
            payload.phase,
            payload.reason_code or "unknown",
            payload.attempt or 0,
        )
        return False
    failed = _count_cv_upload_events(phase=payload.phase, since_iso=since_iso, outcome="failed")
    ratio = failed / total if total else 0.0
    if ratio >= settings.cv_upload_alert_failure_ratio:
        _log.error(
            "metric cv_upload.alert phase=%s failed=%d total=%d ratio=%.4f window_min=%d",
            payload.phase,
            failed,
            total,
            ratio,
            settings.cv_upload_alert_window_minutes,
        )
        return True
    _log.warning(
        "metric cv_upload.phase_failed phase=%s reason=%s attempts=%s ratio=%.4f",
        payload.phase,
        payload.reason_code or "unknown",
        payload.attempt or 0,
        ratio,
    )
    return False


def _persist_cv_upload_phase(payload: CVUploadPhasePayload, user_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    stored = _write("cv_upload_phase_events", {
        "user_id": user_id,
        "phase": payload.phase,
        "outcome": payload.outcome,
        "attempt": payload.attempt,
        "job_id": payload.job_id,
        "idempotency_key": payload.idempotency_key,
        "reason_code": payload.reason_code,
        "error_detail": payload.error_detail,
        "http_status": payload.http_status,
        "file_name": payload.file_name,
        "file_mime": payload.file_mime,
        "file_size_bytes": payload.file_size_bytes,
        "route": payload.route,
        "network_type": payload.network_type,
        "occurred_at": now,
    })
    # The alert counts rows in this table. An event that never landed must not
    # move a denominator built from rows that did.
    if stored:
        _maybe_emit_cv_upload_alert(payload)


@router.post("/cv-upload-phase", status_code=202)
def record_cv_upload_phase(
    payload: CVUploadPhasePayload,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
) -> dict:
    """Accept the phase event and answer; write and evaluate it afterwards.

    This ran inline and measured 3,806-4,339ms on prod (2026-08-22 and 08-23,
    ARCHITECTURE_READ_PATH.md S16), landing in the same alert window as the
    `POST /cv/upload/finalize` it reports on — 3,554ms and 4,101ms. A failed
    phase cost THREE sequential round trips: the insert, then two `count=exact`
    reads inside `_maybe_emit_cv_upload_alert`. The browser never waited on any
    of it (the caller ignores the response), but the request held a slot in the
    read bulkhead at the exact moment the user's upload needed one.

    The alert still fires; it fires off the response path.
    """
    background_tasks.add_task(_persist_cv_upload_phase, payload, principal.id)
    return {"ok": True}


class CVInterfaceIssuePayload(BaseModel):
    #: Client-visible CV interface stall or recovery event. Closes the blind
    #: spot where a user sits on a skeleton or plain-text fallback while every
    #: API request returns 200 OK (like baseline #5 on 2026-12-18).
    surface: Literal[
        "cv_library", "cv_tailor", "cv_master_edit", "cv_export", "onboarding_cv"
    ]
    reason: Literal["layout_timeout", "versions_error", "empty_structured"]
    baseline_version_id: int | None = None
    job_id: str | None = Field(default=None, max_length=200)
    waited_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    detail: str | None = Field(default=None, max_length=300)


CV_INTERFACE_SURFACES: tuple[str, ...] = get_args(
    CVInterfaceIssuePayload.model_fields["surface"].annotation
)
CV_INTERFACE_REASONS: tuple[str, ...] = get_args(
    CVInterfaceIssuePayload.model_fields["reason"].annotation
)


def _record_cv_interface_issue(payload: CVInterfaceIssuePayload, user_id: str) -> None:
    _log.warning(
        "metric cv.interface_stall surface=%s reason=%s user=%s baseline=%s job_id=%s waited_ms=%s detail=%s",
        payload.surface,
        payload.reason,
        user_id,
        payload.baseline_version_id,
        payload.job_id or "",
        payload.waited_ms if payload.waited_ms is not None else -1,
        (payload.detail or "")[:120],
    )
    try:
        excluded = test_accounts.excluded_user_ids(get_supabase_admin())
    except Exception:  # noqa: BLE001 — fail-open so alerting never drops on a cache miss
        excluded = frozenset()
    if user_id in excluded:
        return
    from app.notice.types import Sighting
    from app.notice.wiring import observe

    observe(Sighting.upload_guarantee(break_kind="cv_interface_stalled"))


@router.post("/cv-interface-issue", status_code=202)
def record_cv_interface_issue(
    payload: CVInterfaceIssuePayload,
    background_tasks: BackgroundTasks,
    principal: Principal = Depends(get_principal),
) -> dict:
    """Record a client-visible CV stall and open an operator Notice off-path."""
    background_tasks.add_task(_record_cv_interface_issue, payload, principal.id)
    return {"ok": True}
