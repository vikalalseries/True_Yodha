"""A signed-in route reads a person's own data with their token (DECISIONS OQ2).

Shivam, 2026-12-24: shared reference data may be read with the service-role
client; a person's own data (`app.private_tables.PRIVATE_TABLES`) is read with
their token, so Row Level Security keeps one user out of another's rows.

This drives every signed-in GET route against two in-memory databases, one
standing in for the service-role client and one for the caller's token, and
records which private tables each route read through the service role.

It started on 2026-12-24 with 19 such routes; all 19 were moved that day, so
the answer is held at none. Two kinds of work are not the route's and are kept
out of the sweep: a job queued for the worker, and a task run after the
response. Both are the server's own and read as the service role.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from collections.abc import Iterator

import pytest
from fastapi import BackgroundTasks
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import app.database as database
from app import deps
from app.config import settings
from app.main import app
from app.private_tables import PRIVATE_TABLES
from app.services.background import dispatch
from tests.supabase_fake import InMemorySupabase

# Not a signed-in person's request: workers, admin tools, partner keys, public
# pages, probes and the docs.
_NOT_SIGNED_IN = re.compile(
    r"^/(internal|admin|webhooks?|health|v1/telemetry|v1/status|mcp|docs|openapi|redoc|partner|public|dev)\b"
)
_AUTH = (deps.get_current_user, deps.get_principal, deps.get_principal_optional, deps.get_user_db)
_ID = "00000000-0000-0000-0000-000000000001"


def _signed_in(route: APIRoute) -> bool:
    """A route that knows who is calling: one of its dependencies, at any
    depth, is an auth dependency. A route with none reads no one's own data."""
    stack = list(route.dependant.dependencies)
    while stack:
        dependency = stack.pop()
        if dependency.call in _AUTH:
            return True
        stack.extend(dependency.dependencies)
    return False
_CALLER = "00000000-0000-0000-0000-0000000000aa"

@pytest.fixture(scope="module")
def private_reads_through_admin() -> Iterator[dict[str, frozenset[str]]]:
    admin = InMemorySupabase(strict_filters=False)
    own = InMemorySupabase(strict_filters=False)
    real_admin, real_token = database.get_supabase_admin, database.get_supabase_for_token
    with pytest.MonkeyPatch.context() as mp:
        # Nothing here may reach a real database or a model.
        mp.setattr(settings, "supabase_url", "http://127.0.0.1:9")
        mp.setattr(settings, "redis_url", "")
        mp.setattr(database, "get_supabase_admin", lambda: admin)
        mp.setattr(database, "get_supabase_admin_batch", lambda: admin)
        mp.setattr(database, "get_supabase", lambda: own)
        mp.setattr(database, "get_supabase_for_token", lambda _token: own)
        # A queued job is the worker's, and reads as the server. Without Redis it
        # would run inside the request and be counted against the route.
        mp.setattr(dispatch, "_invoke_inline", lambda _job_type, _payload: None)
        # Work a route hands to BackgroundTasks runs after the response, as the
        # server; the test client would otherwise run it inside the request.
        mp.setattr(BackgroundTasks, "add_task", lambda _self, _fn, *_a, **_k: None)
        for name, module in list(sys.modules.items()):
            if not name.startswith("app") or module is None:
                continue
            if getattr(module, "get_supabase_admin", None) is real_admin:
                mp.setattr(module, "get_supabase_admin", lambda: admin)
            if getattr(module, "get_supabase_for_token", None) is real_token:
                mp.setattr(module, "get_supabase_for_token", lambda _token: own)
        caller = deps.CurrentUser(id=_CALLER, email="caller@example.com", token="token")
        overrides = {
            deps.get_current_user: lambda: caller,
            deps.get_principal: lambda: deps.Principal(id=_CALLER, email="caller@example.com"),
            deps.get_user_db: lambda: own,
        }
        # Another test's overrides would stand in for the very clients this
        # checks, so the sweep runs on the app's own wiring.
        saved = dict(app.dependency_overrides)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(overrides)
        try:
            client = TestClient(app, raise_server_exceptions=False)
            found: dict[str, set[str]] = defaultdict(set)
            for route in app.routes:
                if (
                    not isinstance(route, APIRoute)
                    or "GET" not in route.methods
                    or _NOT_SIGNED_IN.match(route.path)
                    or not _signed_in(route)
                ):
                    continue
                before = len(admin.queries)
                client.get(re.sub(r"\{[^}]+\}", _ID, route.path))
                for query in admin.queries[before:]:
                    if query.op == "select" and query.table in PRIVATE_TABLES:
                        found[route.path].add(query.table)
            yield {path: frozenset(tables) for path, tables in found.items()}
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(saved)


def test_no_signed_in_route_reads_private_data_with_the_admin_client(
    private_reads_through_admin,
) -> None:
    assert {path: sorted(tables) for path, tables in private_reads_through_admin.items()} == {}, (
        "These signed-in routes read a person's own data with the service-role client. "
        "Read it with the caller's token (Depends(get_user_db)); see DECISIONS OQ2."
    )
