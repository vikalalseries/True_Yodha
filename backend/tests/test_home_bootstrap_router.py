"""Home bootstrap BFF composition.

The BFF's own responsibility is assembly + degradation, not the per-section
logic (each composed handler has its own test). So we stub the composed
handlers and assert: (1) one call returns the full bundle, (2) a score 404
degrades to null instead of failing the whole bundle, (3) a non-404 from a
section still propagates.

Every stub binds against the REAL handler signature first (`_stub` below). The
BFF calls those handlers directly, so FastAPI's DI never fills their
parameters — the kwargs in home.py ARE the contract, and a `lambda **_` stub
accepts a call site that no longer works. That is exactly how `get_job_matches`
gaining a required `background_tasks` shipped green and then 500'd
/home/bootstrap for every authed user in prod (2026-08-04).
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException, status
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal, get_user_db
from app.main import app
from app.routers import home as home_module
from app.routers.home import CVVersionListResponse
from app.repositories.cv import get_token_cv_repository
from app.repositories.jobs import get_token_jobs_repository
from app.repositories.scores import get_token_scores_repository
from app.repositories.users import get_token_users_repository
from app.schemas import (
    MirrorScoreResponse,
    UserProfileResponse,
)

_PROFILE = {
    "id": "u1",
    "email": "ninja@example.com",
    "full_name": "Test Ninja",
    "linkedin_url": None,
    "target_roles": [],
    "cv_url": None,
    "created_at": datetime.now(timezone.utc),
    "last_active_at": datetime.now(timezone.utc),
    "has_cv": True,
    "cv_readiness": "ready",
}


def _stub(monkeypatch, name: str, answer) -> None:
    """Replace a composed handler with a stub that checks the call site first.

    `signature.bind(**kwargs)` raises TypeError when home.py stops satisfying
    the handler's real parameters — a required param added upstream fails here,
    where a green suite is supposed to mean the bundle still assembles, instead
    of in prod on the first authed page load. Params carrying a `Depends(...)`
    default bind fine when omitted; only genuinely required ones fail.
    """
    signature = inspect.signature(getattr(home_module, name))

    def _stubbed(**kwargs):
        signature.bind(**kwargs)
        return answer(**kwargs) if callable(answer) else answer

    monkeypatch.setattr(home_module, name, _stubbed)


def _stub_all(monkeypatch, *, score_exc: HTTPException | None = None) -> None:
    _stub(monkeypatch, "get_me", lambda **_: UserProfileResponse(**_PROFILE))

    def _score(**_):
        if score_exc is not None:
            raise score_exc
        return MirrorScoreResponse(
            total_score=42,
            domain_scores={},
            gap_skills=[],
            skills_assessed=3,
            computed_at=datetime.now(timezone.utc),
        )

    _stub(monkeypatch, "get_my_score", _score)
    _stub(monkeypatch, "get_applications", lambda **_: [])
    _stub(monkeypatch, "list_cv_versions", lambda **_: CVVersionListResponse(versions=[]))
    monkeypatch.setattr(home_module.upskilling_service, "list_activity_dates", lambda *_: [])


@pytest.fixture
def client():
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1", email="ninja@example.com")
    for dep in (
        get_token_users_repository,
        get_token_scores_repository,
        get_token_jobs_repository,
        get_token_cv_repository,
        get_user_db,
    ):
        app.dependency_overrides[dep] = lambda: object()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_bootstrap_returns_full_bundle(client, monkeypatch):
    _stub_all(monkeypatch)
    r = client.get("/home/bootstrap")
    assert r.status_code == 200
    body = r.json()
    # `matches` left the bundle: it was the slowest section in 14 of 21 prod
    # loads, up to 12.4s, and held every other section hostage. The client
    # reads /jobs/matches on its own clock.
    assert set(body) == {
        "profile", "score", "applications", "cv_versions", "practice_activity",
    }
    assert body["profile"]["full_name"] == "Test Ninja"
    assert body["score"]["total_score"] == 42
    assert body["practice_activity"] == {"dates": []}


def test_score_404_degrades_to_null(client, monkeypatch):
    _stub_all(monkeypatch, score_exc=HTTPException(status_code=status.HTTP_404_NOT_FOUND))
    r = client.get("/home/bootstrap")
    assert r.status_code == 200
    assert r.json()["score"] is None


def test_non_404_section_error_propagates(client, monkeypatch):
    _stub_all(monkeypatch, score_exc=HTTPException(status_code=503, detail="down"))
    r = client.get("/home/bootstrap")
    assert r.status_code == 503
