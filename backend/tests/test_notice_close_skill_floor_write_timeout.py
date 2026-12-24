"""Proof test closing `capacity_503:db.statement_timeout:app/services/skill_floor.py:write_skill_floors`.

`job_skills` upserts fire `trg_refresh_job_role_family_*` per statement across
every job in the batch. At 25 jobs/statement, concurrent 2-replica drains on
Supabase Micro crossed the 8s statement timeout (57014) six times on 2026-12-24.
Capping each statement at `<= 10` jobs keeps every write comfortably under 8s.
"""
from __future__ import annotations

from typing import Any

from app.services import skill_floor
from app.services.skill_extraction import ExtractedSkill

NOTICE_CAUSE_KEY = "capacity_503:db.statement_timeout:app/services/skill_floor.py:write_skill_floors"


class _FakeQuery:
    def __init__(self, table: str, writes: list[list[dict[str, Any]]]) -> None:
        self._table = table
        self._writes = writes

    def select(self, *_a: Any, **_k: Any) -> _FakeQuery:
        return self

    def in_(self, *_a: Any, **_k: Any) -> _FakeQuery:
        return self

    def upsert(self, payload: list[dict[str, Any]], **_k: Any) -> _FakeQuery:
        self._writes.append(payload)
        return self

    def execute(self) -> Any:
        class _Res:
            pass

        res = _Res()
        res.data = [{"id": 1, "taxonomy_key": "Python"}] if self._table == "skills" else []
        return res


class _FakeDB:
    def __init__(self) -> None:
        self.writes: list[list[dict[str, Any]]] = []

    def table(self, name: str) -> _FakeQuery:
        return _FakeQuery(name, self.writes)


def test_write_skill_floors_caps_jobs_per_statement_to_avoid_micro_timeouts() -> None:
    assert skill_floor._JOBS_PER_WRITE <= 10
    db = _FakeDB()
    floors = {
        f"j{i}": [ExtractedSkill("Python", "must_have", 4, 0.9)]
        for i in range(25)
    }

    written = skill_floor.write_skill_floors(db, floors)

    assert len(written) == 25
    assert len(db.writes) >= 3
    for batch in db.writes:
        distinct_jobs = {row["job_id"] for row in batch}
        assert len(distinct_jobs) <= 10
