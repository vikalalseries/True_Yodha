"""Family names carry slashes, so they cannot live in a path segment.

"Artificial Intelligence and Machine Learning (AI/ML)" is a real corpus family.
Encoded as %2F it still 404'd, because uvicorn unquotes the path before
Starlette routes it — the segment split and matched no route, so every AI/ML
user reached step 2 of onboarding with an empty location picker.
"""

from __future__ import annotations

from urllib.parse import parse_qs, quote, unquote, urlsplit

SLASHED_FAMILY = "Artificial Intelligence and Machine Learning (AI/ML)"
# What the frontend sends: encodeURIComponent == quote(safe="").
ENCODED = quote(SLASHED_FAMILY, safe="")


def test_family_survives_the_path_unquoting_that_broke_the_old_route() -> None:
    """Routing splits the PATH. Keeping the family out of it is the whole fix."""
    new = urlsplit(f"/roles/family-locations?family={ENCODED}")
    # The path uvicorn hands Starlette is intact — two segments, route matches.
    assert unquote(new.path) == "/roles/family-locations"
    # And the value comes back verbatim, slash and all.
    assert parse_qs(new.query)["family"] == [SLASHED_FAMILY]

    # The old shape, for contrast: uvicorn unquotes before routing, so %2F turns
    # back into a separator and the single {family} segment is torn in two.
    old_path = unquote(f"/roles/families/{ENCODED}/locations")
    assert old_path.split("/")[1:] != ["roles", "families", SLASHED_FAMILY, "locations"]


def test_route_is_registered_without_a_family_path_segment() -> None:
    from app.routers.roles import router

    paths = {route.path for route in router.routes}  # type: ignore[attr-defined]
    assert "/roles/family-locations" in paths
    assert not any("{family}" in path for path in paths)


NOTICE_CAUSE_KEY = "slow_200:slow_read:app/repositories/role_families.py:list_locations"


class _RpcCounter:
    """The admin client, as far as the locations read reaches into it."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def rpc(self, name: str, params: dict[str, object]) -> "_RpcCounter":
        assert name == "list_role_family_locations"
        self.calls.append(params)
        return self

    def execute(self) -> object:
        from types import SimpleNamespace

        return SimpleNamespace(data=[{"location": "Pune", "open_count": 41, "is_remote": False}])


def test_the_pickers_opening_list_is_read_once_a_day_for_everyone(monkeypatch) -> None:
    """Everyone choosing this family sees one list; the database builds it once."""
    from fastapi.testclient import TestClient

    import app.routers.roles as roles_router
    from app.deps import Principal, get_principal
    from app.main import app
    from app.services import shared_cache
    from app.services.background import debounce

    db = _RpcCounter()
    monkeypatch.setattr(roles_router, "get_supabase_admin", lambda: db)
    shared_cache._LOCAL_CACHE.clear()
    debounce._LOCAL_LEASES.clear()
    client = TestClient(app)
    try:
        for user in ("u-first", "u-second"):
            app.dependency_overrides[get_principal] = lambda user=user: Principal(id=user)
            response = client.get(f"/roles/family-locations?family={ENCODED}")
            assert response.json() == [{"location": "Pune", "open_count": 41, "is_remote": False}]
        assert len(db.calls) == 1

        # A typed search is the reader's own question: it stays live.
        client.get(f"/roles/family-locations?family={ENCODED}&query=Pu")
        assert [call["p_query"] for call in db.calls] == [None, "Pu"]
    finally:
        app.dependency_overrides.pop(get_principal, None)
        shared_cache._LOCAL_CACHE.clear()
        debounce._LOCAL_LEASES.clear()
