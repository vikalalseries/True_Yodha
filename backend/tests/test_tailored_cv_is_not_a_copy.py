"""A job's CV is tailored when it says something the Main CV does not."""
from __future__ import annotations

from typing import Any

from app.repositories.cv import CVVersionsRepository
from tests.supabase_fake import InMemorySupabase

_MAIN = {"summary": "Analyst", "experience": [{"company": "Infosys", "bullets": ["Built reports"]}]}
_WOVEN = {"summary": "Analyst", "experience": [{"company": "Infosys", "bullets": ["Built claims reports in SQL"]}]}


def _version(version_id: int, job_id: str | None, structured: Any, **more: Any) -> dict[str, Any]:
    return {
        "id": version_id, "user_id": "u1", "job_id": job_id, "kind": "deterministic" if job_id else "baseline_upload",
        "user_version_number": version_id, "baseline_version_id": 1 if job_id else None, "cv_structured": structured,
        "hidden_items": None, "edited_items": None, "polished_text": None, "section_order": None, **more,
    }


def _tailored(*rows: dict[str, Any]) -> set[str]:
    db = InMemorySupabase({"cv_versions": [_version(1, None, _MAIN), *rows]})
    return set(CVVersionsRepository(db).latest_for_jobs("u1"))


def test_a_copy_nobody_touched_is_not_tailored() -> None:
    assert _tailored(_version(2, "opened", _MAIN), _version(3, "woven", _WOVEN)) == {"woven"}


def test_hiding_a_line_or_moving_a_section_is_tailoring() -> None:
    rows = (
        _version(2, "hid", _MAIN, hidden_items=["experience.0.bullets.0"]),
        _version(3, "moved", _MAIN, section_order=["skills", "experience"]),
    )
    assert _tailored(*rows) == {"hid", "moved"}


def test_a_cv_whose_main_cannot_be_read_is_not_called_a_copy() -> None:
    assert _tailored(_version(2, "orphan", _MAIN, baseline_version_id=99)) == {"orphan"}
