"""Self-healing CV layout forward pass, parser guard, and Notice observability.

When a user's latest baseline CV has intact `body_text` but empty or
contact-only `cv_structured` (legacy pre-structured rows, repair_cv_contact
casualties like baseline #5, or a failed `cv_structured_enrich` run), reading
`GET /cv/versions` must enqueue `cv_structured_enrich` on the fast lane without
blocking the read — and permanent layout failures must open an operator Notice
instead of failing silently.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.notice import wiring as notice_wiring
from app.notice.board import NoticeBook
from app.routers.cv.versions import list_cv_versions
from app.services import cv_parser, cv_workflow, forward_pass
from app.services.model_outcome import ModelOutcome


_VALID_BODY = (
    "ANURAAG\n"
    "Project Manager & Business Consultant | IIM Lucknow | NIT Durgapur\n"
    "EXPERIENCE\n"
    "Executive Manager - Jaguar Overseas Limited (May 2025 - Present)\n"
    "- Managed procurement and cost optimization across solar and mining operations.\n"
)

_HEALTHY_STRUCTURED = {
    "contact": {"name": "Anuraag", "title": "PM", "email": "", "phone": "", "location": "", "linkedin": ""},
    "summary": "Project manager with 5+ years experience.",
    "education": [],
    "experience": [
        {"company": "Jaguar Overseas", "role": "Executive Manager", "dates": "2025 - Present", "location": "", "bullets": ["Cut spare cost 40%."]}
    ],
    "projects": [],
    "skills_line": "Power BI, CCPM",
    "achievements": [],
    "certs": [],
}


class _FakeCVRepo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def list_all(self, _user_id: str) -> list[dict[str, Any]]:
        return self._rows

    def list_thread_for_job(self, _user_id: str, _job_id: str) -> list[dict[str, Any]]:
        return self._rows


class _Principal:
    id = "u-anuraag"


def _row(
    *,
    vid: int = 5,
    kind: str = "baseline_upload",
    user_version_number: int = 1,
    cv_structured: dict[str, Any] | None = None,
    body_text: str = _VALID_BODY,
    age_seconds: int = 3600,
) -> dict[str, Any]:
    created_at = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    return {
        "id": vid,
        "user_id": "u-anuraag",
        "kind": kind,
        "job_id": None,
        "user_version_number": user_version_number,
        "parent_version_id": None,
        "baseline_version_id": None,
        "title": "Uploaded baseline CV",
        "hidden_items": [],
        "edited_items": {},
        "cv_structured": cv_structured if cv_structured is not None else {},
        "body_text": body_text,
        "polished_text": None,
        "ai_polished": False,
        "created_at": created_at.isoformat(),
    }


def test_versions_read_enqueues_layout_heal_once_for_contact_only_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Anuraag's exact prod state: contact-only cv_structured + intact body_text."""
    enqueued: list[tuple[str, str, dict[str, Any]]] = []
    claims: set[str] = set()
    book = NoticeBook.testing()
    notice_wiring.bind(book, background=False)
    try:
        monkeypatch.setattr(
            forward_pass.debounce,
            "claim",
            lambda key, ttl: False if key in claims else (claims.add(key) or True),
        )
        from app.services import background

        monkeypatch.setattr(
            background,
            "enqueue",
            lambda lane, job_type, **kw: enqueued.append((lane, job_type, kw)),
        )

        contact_only = {
            "contact": {"name": "ANURAAG", "email": "a@example.com", "phone": "", "title": "", "linkedin": "", "location": ""},
            "summary": None,
            "education": [],
            "experience": [],
            "projects": [],
            "skills_line": None,
            "achievements": [],
            "certs": [],
        }
        repo = _FakeCVRepo([_row(vid=5, cv_structured=contact_only, age_seconds=86400)])

        # First poll triggers heal + opens operator Notice
        resp1 = list_cv_versions(job_id="R-293224", principal=_Principal(), cv_repo=repo)  # type: ignore[arg-type]
        assert len(resp1.versions) == 1
        assert len(enqueued) == 1
        lane, job_type, kw = enqueued[0]
        assert lane == background.LANE_FAST
        assert job_type == "cv_structured_enrich"
        assert kw["payload"]["baseline_version_id"] == 5
        assert kw["payload"]["user_id"] == "u-anuraag"
        assert kw["payload"]["raw_text"] == _VALID_BODY.strip()

        # Repeated 2.5s polls do NOT re-enqueue
        list_cv_versions(job_id="R-293224", principal=_Principal(), cv_repo=repo)  # type: ignore[arg-type]
        assert len(enqueued) == 1

        # Operator Notice opened so future occurrences never stay silent
        keys = {row.cause_key for row in book.snapshot()}
        assert "upload_guarantee:cv_layout_missing" in keys
    finally:
        notice_wiring.unbind()


def test_healthy_baseline_costs_zero_claims_and_zero_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claimed: list[str] = []
    enqueued: list[Any] = []
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: claimed.append(key) or True)
    from app.services import background

    monkeypatch.setattr(background, "enqueue", lambda *a, **kw: enqueued.append((a, kw)))

    repo = _FakeCVRepo([_row(vid=99, cv_structured=_HEALTHY_STRUCTURED, age_seconds=86400)])
    list_cv_versions(job_id=None, principal=_Principal(), cv_repo=repo)  # type: ignore[arg-type]

    assert claimed == []
    assert enqueued == []


def test_fresh_upload_within_grace_window_is_not_double_enqueued_or_noticed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueued: list[Any] = []
    book = NoticeBook.testing()
    notice_wiring.bind(book, background=False)
    try:
        monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: True)
        from app.services import background

        monkeypatch.setattr(background, "enqueue", lambda *a, **kw: enqueued.append((a, kw)))

        repo = _FakeCVRepo([_row(vid=101, cv_structured={}, age_seconds=10)])
        list_cv_versions(job_id=None, principal=_Principal(), cv_repo=repo)  # type: ignore[arg-type]

        assert enqueued == []
        assert book.snapshot() == ()
    finally:
        notice_wiring.unbind()


def test_reparse_structured_only_rejects_empty_llm_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An LLM returning JSON with no recognized CV sections must not pass as ok."""

    class _EmptyKeysProvider:
        async def complete(self, *_args: Any, **_kwargs: Any) -> str:
            return '{"work_history": ["wrong key name"], "bio": "ignored"}'

    monkeypatch.setattr(cv_parser, "get_cv_extraction_provider", lambda: _EmptyKeysProvider())

    outcome = asyncio.run(cv_parser.reparse_structured_only(_VALID_BODY))

    assert outcome.kind == "malformed"
    assert outcome.detail == "empty_structure"


def test_enrich_handler_opens_work_lane_notice_on_permanent_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    book = NoticeBook.testing()
    notice_wiring.bind(book, background=False)
    try:
        async def _malformed(_text: str) -> ModelOutcome:
            return ModelOutcome.malformed("empty_structure")

        monkeypatch.setattr(cv_workflow.cv_parser, "reparse_structured_only", _malformed)

        asyncio.run(
            cv_workflow._cv_structured_enrich_handler(
                {"user_id": "u1", "raw_text": _VALID_BODY, "baseline_version_id": 77},
                allow_retry=True,
            )
        )

        keys = {row.cause_key for row in book.snapshot()}
        assert "work_lane:cv_structured_enrich:layout_empty_structure" in keys
    finally:
        notice_wiring.unbind()


def test_cv_interface_issue_telemetry_opens_notice_for_real_user_and_skips_test_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import BackgroundTasks
    from app.routers import telemetry

    book = NoticeBook.testing()
    notice_wiring.bind(book, background=False)
    try:
        monkeypatch.setattr(telemetry, "get_supabase_admin", lambda: object())
        monkeypatch.setattr(
            telemetry.test_accounts,
            "excluded_user_ids",
            lambda _db: frozenset({"u-qa-test"}),
        )

        # Test account is logged but does not open an operator Notice.
        bg_qa = BackgroundTasks()
        qa_principal = type("_P", (), {"id": "u-qa-test"})()
        payload = telemetry.CVInterfaceIssuePayload(
            surface="cv_tailor",
            reason="layout_timeout",
            baseline_version_id=5,
            job_id="R-293224",
            waited_ms=45000,
        )
        res_qa = telemetry.record_cv_interface_issue(payload, bg_qa, principal=qa_principal)  # type: ignore[arg-type]
        assert res_qa == {"ok": True}
        asyncio.run(bg_qa())
        assert book.snapshot() == ()

        # Real user opens upload_guarantee:cv_interface_stalled Notice.
        bg_real = BackgroundTasks()
        real_principal = type("_P", (), {"id": "u-real"})()
        res_real = telemetry.record_cv_interface_issue(payload, bg_real, principal=real_principal)  # type: ignore[arg-type]
        assert res_real == {"ok": True}
        asyncio.run(bg_real())
        keys = {row.cause_key for row in book.snapshot()}
        assert "upload_guarantee:cv_interface_stalled" in keys
    finally:
        notice_wiring.unbind()
