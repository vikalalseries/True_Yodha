"""Magic-link sign-in mints the link app-side and delivers via Resend.

Covers the auth_links mint (create-unconfirmed-or-existing + generate_link) and
the router wiring: success records "sent"; any failure records "failed" while
returning the success-shaped, non-enumerable response.

Uses shared `InMemorySupabase` (ADR-0028) for PostgREST/RPC assertions.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.config import settings
from app.routers import auth as auth_router
from app.services import auth_links
from tests.supabase_fake import InMemorySupabase


# ── auth_links.mint_login_link ──────────────────────────────────────────────


class _AdminApi:
    def __init__(self, *, create_exc: Exception | None = None, link: str = "https://link") -> None:
        self._create_exc = create_exc
        self._link = link
        self.created: list[dict[str, Any]] = []
        self.linked: list[dict[str, Any]] = []

    def create_user(self, attrs: dict[str, Any]) -> Any:
        self.created.append(attrs)
        if self._create_exc is not None:
            raise self._create_exc
        return SimpleNamespace()

    def generate_link(self, params: dict[str, Any]) -> Any:
        self.linked.append(params)
        return SimpleNamespace(properties=SimpleNamespace(action_link=self._link))


class _Admin:
    def __init__(self, api: _AdminApi) -> None:
        self.auth = SimpleNamespace(admin=api)


def test_mint_creates_unconfirmed_then_links_for_new_email(monkeypatch: Any) -> None:
    monkeypatch.setattr(settings, "app_base_url", "https://himyro.com")
    monkeypatch.setattr(settings, "allowed_origins", "https://himyro.com")
    api = _AdminApi(link="https://himyro.com/verify?token=abc")
    link = auth_links.mint_login_link(_Admin(api), email="new@x.com", redirect_to="https://himyro.com/cb")

    assert link == "https://himyro.com/verify?token=abc"
    assert api.created == [{"email": "new@x.com", "email_confirm": False}]
    assert api.linked[0]["type"] == "magiclink"
    assert api.linked[0]["options"]["redirect_to"] == "https://himyro.com/cb"


def test_mint_swallows_duplicate_and_still_links() -> None:
    api = _AdminApi(create_exc=_FakeAuthError("already registered", status=422, code="email_exists"))
    link = auth_links.mint_login_link(_Admin(api), email="old@x.com", redirect_to=None)

    assert link == "https://link"
    assert api.linked[0]["options"] == {}  # no redirect_to passed through


def test_mint_for_existing_user_skips_the_create_probe() -> None:
    api = _AdminApi(link="https://link")

    link = auth_links.mint_login_link_for_existing_user(
        _Admin(api), email="existing@x.com", redirect_to="https://himyro.com/cb"
    )

    assert link == "https://link"
    assert api.created == []
    assert api.linked == [{
        "type": "magiclink",
        "email": "existing@x.com",
        "options": {"redirect_to": "https://himyro.com/cb"},
    }]


def test_mint_reraises_genuine_create_error() -> None:
    api = _AdminApi(create_exc=_FakeAuthError("boom", status=500, code="unexpected_failure"))
    try:
        auth_links.mint_login_link(_Admin(api), email="x@x.com", redirect_to=None)
    except _FakeAuthError as exc:
        assert exc.status == 500
    else:  # pragma: no cover
        raise AssertionError("expected the genuine error to propagate")


def test_a_lost_insert_race_is_named_not_a_bare_500() -> None:
    """GoTrue's existence check passed, then its insert lost to a concurrent one
    on users_email_partial_key. It answers 500, not email_exists (2026-09-24)."""
    api = _AdminApi(create_exc=_FakeAuthError(
        "Database error creating new user", status=500, code="unexpected_failure",
    ))
    try:
        auth_links.create_user_if_absent(_Admin(api), "new@x.com")
    except auth_links.CreateRaced:
        pass
    else:  # pragma: no cover
        raise AssertionError("a lost insert race must be named")


def test_mint_after_a_lost_race_still_links() -> None:
    """A double-clicked 'email me a link': the sibling made the account."""
    api = _AdminApi(create_exc=_FakeAuthError(
        "Database error creating new user", status=500, code="unexpected_failure",
    ))
    assert auth_links.mint_login_link(_Admin(api), email="new@x.com", redirect_to=None) == "https://link"


def test_is_already_exists_classification() -> None:
    assert auth_links._is_already_exists(_FakeAuthError("dup", 422, "email_exists"))
    assert auth_links._is_already_exists(_FakeAuthError("user already registered", 422, "other"))
    assert not auth_links._is_already_exists(_FakeAuthError("nope", 500, "unexpected_failure"))
    assert not auth_links._is_already_exists(_FakeAuthError("bad", 422, "weak_password"))


# ── router wiring ────────────────────────────────────────────────────────────


class _FakeAuthError(Exception):
    def __init__(self, message: str, status: int, code: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _router_db(attempts: int = 0) -> InMemorySupabase:
    return InMemorySupabase(rpcs={"count_magic_link_attempts_ip": attempts})


def _request() -> Any:
    return SimpleNamespace(
        headers={"x-forwarded-for": "9.9.9.9"},
        client=SimpleNamespace(host="9.9.9.9"),
        scope={
            "headers": [(b"x-forwarded-for", b"9.9.9.9")],
            "client": ("9.9.9.9", 443),
        },
    )


def _outcomes(db: InMemorySupabase) -> list[str]:
    return [r["outcome"] for r in db.inserted.get("magic_link_attempts", [])]


def test_router_success_records_sent(monkeypatch: Any) -> None:
    db = _router_db()
    sent: dict[str, Any] = {}

    monkeypatch.setattr(auth_router, "get_supabase_admin", lambda: db)
    monkeypatch.setattr(auth_router.auth_links, "mint_login_link", lambda *a, **k: "https://himyro.com/v?t=1")

    def _send(*, to: str, subject: str, text: str) -> bool:
        sent.update(to=to, subject=subject, text=text)
        return True

    monkeypatch.setattr(auth_router.email_service, "send_email", _send)

    resp = auth_router.magic_link_request(
        SimpleNamespace(email="USER@x.com", redirect_to="https://himyro.com/cb"),
        _request(),
        user_agent="pytest",
    )

    assert resp.sent is True
    assert sent["to"] == "user@x.com"  # lowercased
    assert "https://himyro.com/v?t=1" in sent["text"]
    assert _outcomes(db) == ["sent"]


def test_router_send_failure_is_failed_but_success_shaped(monkeypatch: Any) -> None:
    db = _router_db()
    monkeypatch.setattr(auth_router, "get_supabase_admin", lambda: db)
    monkeypatch.setattr(auth_router.auth_links, "mint_login_link", lambda *a, **k: "https://link")
    monkeypatch.setattr(auth_router.email_service, "send_email", lambda **k: False)

    resp = auth_router.magic_link_request(
        SimpleNamespace(email="user@x.com", redirect_to=None), _request(), user_agent=None
    )

    assert resp.sent is True  # never leak that delivery failed
    assert _outcomes(db) == ["failed"]


def test_router_mint_failure_is_failed_but_success_shaped(monkeypatch: Any) -> None:
    db = _router_db()
    monkeypatch.setattr(auth_router, "get_supabase_admin", lambda: db)

    def _boom(*a: Any, **k: Any) -> str:
        raise _FakeAuthError("supabase down", 500, "unexpected_failure")

    monkeypatch.setattr(auth_router.auth_links, "mint_login_link", _boom)
    monkeypatch.setattr(auth_router.email_service, "send_email", lambda **k: True)

    resp = auth_router.magic_link_request(
        SimpleNamespace(email="user@x.com", redirect_to=None), _request(), user_agent=None
    )

    assert resp.sent is True
    assert _outcomes(db) == ["failed"]
