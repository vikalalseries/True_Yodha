"""A value the server owns is written by the server, whoever's client read it.

DECISIONS OQ2 (2026-12-24): a person reads their own score, skills, matches,
piles, persona and merge verdicts through their token, and RLS gives them no
write on those tables. A repository handed the caller's token for its reads
must still send these writes through the service role, or the write is refused.
"""

from __future__ import annotations

import pytest

import app.database as database
from app.repositories.scores import ScoresRepository
from app.repositories.user_piles import UserPilesRepository
from tests.supabase_fake import InMemorySupabase


@pytest.fixture
def clients(monkeypatch):
    admin = InMemorySupabase(strict_filters=False)
    token = InMemorySupabase(strict_filters=False)
    setattr(token, database._TOKEN_SCOPED, True)
    monkeypatch.setattr(database, "get_supabase_admin", lambda: admin)
    return admin, token


def _written(db: InMemorySupabase) -> set[str]:
    return {q.table for q in db.queries if q.op != "select"}


def test_a_score_read_through_the_token_is_written_by_the_server(clients) -> None:
    admin, token = clients
    scores = ScoresRepository(token)

    scores.update_mirror_score("u1", {"total_score": 42.0})
    scores.append_score_history("u1", 42.0)
    scores.delete_user_skill("u1", 7)

    assert _written(token) == set()
    assert _written(admin) == {"mirror_scores", "mirror_score_history", "user_skills"}


def test_a_pile_reset_from_a_profile_edit_is_the_servers(clients) -> None:
    admin, token = clients

    UserPilesRepository(token).delete("u1", all_tracks=True)

    assert _written(token) == set()
    assert _written(admin) == {"user_piles"}


def test_a_worker_writes_as_itself() -> None:
    worker = InMemorySupabase(strict_filters=False)

    ScoresRepository(worker).update_mirror_score("u1", {"total_score": 42.0})

    assert database.server_writer(worker) is worker
    assert _written(worker) == {"mirror_scores"}
