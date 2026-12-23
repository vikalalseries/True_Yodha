"""A signed-in route reads a person's own data with their token (DECISIONS OQ2).

Shivam, 2026-12-24: shared reference data may be read with the service-role
client; a person's own data (`app.private_tables.PRIVATE_TABLES`) is read with
their token, so Row Level Security keeps one user out of another's rows.

This drives every signed-in GET route against two in-memory databases, one
standing in for the service-role client and one for the caller's token, and
records which private tables each route read through the service role.

`STILL_ON_ADMIN` is the debt this rule started with on 2026-12-24, route by
route. It only shrinks: a route that reads a private table through the service
role and is not listed fails, and so does a listed read that no longer happens
(delete its line when you move it). Empty data stops most handlers early, so a
route can read more than is listed here once it has rows to work on.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from collections.abc import Iterator

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import app.database as database
from app import deps
from app.config import settings
from app.main import app
from app.private_tables import PRIVATE_TABLES
from tests.supabase_fake import InMemorySupabase

# Not a signed-in person's request: workers, admin tools, partner keys, public
# pages, probes and the docs.
_NOT_SIGNED_IN = re.compile(
    r"^/(internal|admin|webhooks?|health|v1/telemetry|v1/status|mcp|docs|openapi|redoc|partner|public|dev)\b"
)
_ID = "00000000-0000-0000-0000-000000000001"
_CALLER = "00000000-0000-0000-0000-0000000000aa"

# Debt on 2026-12-24. Move a route, delete its line.
STILL_ON_ADMIN: dict[str, frozenset[str]] = {
    "/api/catalogue": frozenset({"human_checks"}),
    "/career-skill-path": frozenset({"career_target_snapshots", "cv_versions", "user_profiles"}),
    "/career-skill-path/certificates/{verification_id}": frozenset({"skill_certificates"}),
    "/cv/reservoir/profile": frozenset({"cv_dump_entries", "cv_versions"}),
    "/cv/reservoir/review": frozenset({"career_stories"}),
    "/cv/structured": frozenset({"cv_versions", "user_onboarding_state"}),
    "/cv/upload/status/{job_id}": frozenset({"cv_upload_jobs"}),
    "/human-checks": frozenset({"human_checks"}),
    "/human-checks/{check_id}/file": frozenset({"human_checks"}),
    "/jobs/{job_id}/similar-open": frozenset({"cv_versions"}),
    "/memory/persona": frozenset({
        "career_roles", "career_stories", "cv_versions", "job_applications", "myrology_intake",
        "search_queries", "user_dismissed_job_cards", "user_memory", "user_persona", "user_profiles",
    }),
    "/mentor/opener": frozenset({"cv_versions", "job_tracks", "user_profiles"}),
    "/myrology/bookings": frozenset({"user_profiles"}),
    "/myrology/intake": frozenset({"myrology_intake"}),
    "/myrology/order": frozenset({"user_profiles"}),
    "/onboarding/checklist": frozenset({
        "cv_versions", "job_applications", "user_onboarding_state", "user_profiles",
    }),
    "/onboarding/result": frozenset({"cv_versions", "user_onboarding_state", "user_profiles"}),
    "/onboarding/state": frozenset({"cv_versions", "user_onboarding_state", "user_profiles"}),
    "/profile/ninja-name/suggest": frozenset({"user_profiles"}),
}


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


def test_no_new_private_read_goes_through_the_admin_client(private_reads_through_admin) -> None:
    new = {
        path: sorted(tables - STILL_ON_ADMIN.get(path, frozenset()))
        for path, tables in private_reads_through_admin.items()
        if tables - STILL_ON_ADMIN.get(path, frozenset())
    }
    assert new == {}, (
        "These signed-in routes read a person's own data with the service-role client. "
        "Read it with the caller's token (Depends(get_user_db)); see DECISIONS OQ2."
    )


def test_the_debt_list_only_names_reads_that_still_happen(private_reads_through_admin) -> None:
    moved = {
        path: sorted(tables - private_reads_through_admin.get(path, frozenset()))
        for path, tables in STILL_ON_ADMIN.items()
        if tables - private_reads_through_admin.get(path, frozenset())
    }
    assert moved == {}, "These reads moved to the caller's token: delete them from STILL_ON_ADMIN."
