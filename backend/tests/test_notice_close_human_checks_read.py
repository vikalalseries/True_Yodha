"""Proof test closing `unhandled_500:APIError:app/services/human_check.py:for_user`.

`public.human_checks` grants column-level SELECT to `authenticated` so
`contact_whatsapp` and `draft` stay inaccessible to browser tokens. When
`GET /human-checks` and `GET /human-checks/{id}/file` moved onto `get_user_db`
(DECISIONS OQ2), `for_user()` and `by_id()` still ran `.select("*")`, causing
PostgREST `42501 permission denied for table human_checks` on every call.
"""
from __future__ import annotations

from typing import Any

from app.services import human_check

NOTICE_CAUSE_KEY = "unhandled_500:APIError:app/services/human_check.py:for_user"

_REVOKED_COLUMNS = {"*", "contact_whatsapp", "draft"}


class _RecordingQuery:
    def __init__(self, selects: list[str], rows: list[dict[str, Any]]) -> None:
        self._selects = selects
        self._rows = rows
        self._single = False

    def select(self, columns: str) -> _RecordingQuery:
        self._selects.append(columns)
        return self

    def eq(self, *_a: Any, **_k: Any) -> _RecordingQuery:
        return self

    def order(self, *_a: Any, **_k: Any) -> _RecordingQuery:
        return self

    def limit(self, *_a: Any, **_k: Any) -> _RecordingQuery:
        return self

    def maybe_single(self) -> _RecordingQuery:
        self._single = True
        return self

    def execute(self) -> Any:
        class _Res:
            pass

        res = _Res()
        res.data = (self._rows[0] if self._rows else None) if self._single else list(self._rows)
        return res


class _RecordingDB:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.selects: list[str] = []
        self._rows = rows

    def table(self, name: str) -> _RecordingQuery:
        assert name == "human_checks"
        return _RecordingQuery(self.selects, self._rows)


def test_for_user_and_user_file_reads_select_only_granted_columns() -> None:
    db = _RecordingDB(
        [
            {
                "id": "chk-1",
                "user_id": "u1",
                "status": "queued",
                "has_contact": True,
                "has_delivered_file": True,
                "delivered_file_path": "delivered-checks/chk-1/cv.pdf",
                "delivered_file_name": "cv.pdf",
            }
        ]
    )
    store = human_check.SupabaseHumanCheckStore(db)

    rows = store.for_user("u1")
    file_row = store.user_file_by_id("chk-1")

    assert len(rows) == 1
    assert file_row is not None and file_row["delivered_file_path"] == "delivered-checks/chk-1/cv.pdf"
    assert len(db.selects) == 2
    for select_expr in db.selects:
        requested = {col.strip() for col in select_expr.split(",") if col.strip()}
        assert requested.isdisjoint(_REVOKED_COLUMNS), f"revoked column selected: {requested}"
    assert "has_contact" in {c.strip() for c in db.selects[0].split(",")}
    assert "has_delivered_file" in {c.strip() for c in db.selects[0].split(",")}
