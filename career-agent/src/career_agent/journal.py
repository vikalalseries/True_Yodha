"""When each person practised what, and how it went.

Holds marks and the one fix. It never holds what the person said (ADR 0003): that is
theirs to save as a story in Myro, where they can also delete it.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

_SCHEMA = """
create table if not exists asked (
  person text not null, question text not null, body text not null, primary key (person, question));
create table if not exists attempts (
  person text not null, question text not null, job text, score integer not null,
  verdict text not null, fix text not null, day text not null, due text not null);
create index if not exists attempts_person on attempts (person, day);
create table if not exists offers (person text not null, day text not null);
create table if not exists uses (
  person text not null, day text not null, n integer not null, primary key (person, day));
"""


@dataclass(frozen=True)
class Attempt:
    question: str
    job: str | None
    score: int
    verdict: str
    fix: str
    day: date
    due: date


class Journal:
    """SQLite, one file. `Journal(":memory:")` for tests."""

    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)

    def hold(self, person: str, question: str, body: dict[str, Any]) -> None:
        """Remember the question shown, so the answer is marked against what was asked."""
        self._write("insert or replace into asked values (?, ?, ?)", person, question, json.dumps(body))

    def held(self, person: str, question: str) -> dict[str, Any] | None:
        rows = self._read("select body from asked where person = ? and question = ?", person, question)
        return json.loads(rows[0][0]) if rows else None

    def record(self, person: str, attempt: Attempt) -> None:
        a = attempt
        self._write(
            "insert into attempts values (?, ?, ?, ?, ?, ?, ?, ?)",
            person, a.question, a.job, a.score, a.verdict, a.fix, a.day.isoformat(), a.due.isoformat(),
        )

    def attempts(self, person: str) -> list[Attempt]:
        """Oldest first."""
        rows = self._read(
            "select question, job, score, verdict, fix, day, due from attempts where person = ? order by rowid",
            person,
        )
        return [Attempt(*r[:5], date.fromisoformat(r[5]), date.fromisoformat(r[6])) for r in rows]

    def note_offer(self, person: str, day: date) -> None:
        self._write("insert into offers values (?, ?)", person, day.isoformat())

    def offered_since(self, person: str, day: date) -> bool:
        return bool(self._read("select 1 from offers where person = ? and day >= ?", person, day.isoformat()))

    def spend(self, person: str, day: date, limit: int) -> bool:
        """Take one of today's model uses. False when they are gone."""
        self._write(
            "insert into uses values (?, ?, 1) on conflict (person, day) do update set n = n + 1",
            person, day.isoformat(),
        )
        used = self._read("select n from uses where person = ? and day = ?", person, day.isoformat())
        return used[0][0] <= limit

    def scoreboard(self, today: date) -> dict[str, int]:
        """The numbers this repo is judged on (ADR 0003). Counts only, nobody's name."""
        since = (today - timedelta(days=30)).isoformat()
        days = "select person, count(distinct day) as days from attempts where day >= ? group by person"
        practised, returned = self._read(f"select count(*), coalesce(sum(days > 1), 0) from ({days})", since)[0]
        answers = self._read("select count(*) from attempts where day >= ?", since)[0][0]
        offers = self._read("select count(*) from offers where day >= ?", since)[0][0]
        used = self._read("select count(distinct person) from uses where day >= ?", since)[0][0]
        return {
            "days": 30, "people_used": used, "people_practised": practised, "people_returned": returned,
            "answers": answers, "offers_shown": offers,
        }

    def _read(self, sql: str, *values: Any) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    def _write(self, sql: str, *values: Any) -> None:
        with self._lock, self._db:
            self._db.execute(sql, values)
