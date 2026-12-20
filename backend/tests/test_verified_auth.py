"""Verified-inbox auth enforcement tests (ADR-0006 2026-12-20 amendment, AUTH1, PV1, NU1).

Exercises public interfaces (`auth_links`, `/auth/signup`, `/auth/login`, `/auth/magic-link-request`,
and `deps.get_current_user`) using `InMemorySupabase` (ADR-0028).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.config import settings
from app.services import auth_links


class _FakeAuthAdmin:
    def __init__(self) -> None:
        self.created_users: list[dict[str, Any]] = []
        self.generated_links: list[dict[str, Any]] = []
        self.create_error: Exception | None = None
        self.generate_error: Exception | None = None
        self.users_by_id: dict[str, Any] = {}

    def create_user(self, attributes: dict[str, Any]) -> Any:
        if self.create_error is not None:
            raise self.create_error
        self.created_users.append(dict(attributes))
        uid = attributes.get("id") or f"user-{len(self.created_users)}"
        confirmed_at = "2026-12-20T00:00:00Z" if attributes.get("email_confirm") else None
        user = SimpleNamespace(
            id=uid,
            email=attributes.get("email"),
            email_confirmed_at=confirmed_at,
            user_metadata=attributes.get("user_metadata") or {},
        )
        self.users_by_id[uid] = user
        return SimpleNamespace(user=user)

    def generate_link(self, params: dict[str, Any]) -> Any:
        if self.generate_error is not None:
            raise self.generate_error
        self.generated_links.append(dict(params))
        return SimpleNamespace(
            properties=SimpleNamespace(
                action_link="https://gipvxuugajkugntwkeiz.supabase.co/auth/v1/verify?token=abc&type="
                + str(params.get("type")),
                hashed_token="hashed-abc",
            ),
            user=SimpleNamespace(
                id="user-signup-1",
                email=params.get("email"),
                email_confirmed_at=None,
            ),
        )

    def get_user_by_id(self, uid: str) -> Any:
        user = self.users_by_id.get(uid)
        if user is None:
            raise RuntimeError("user not found")
        return SimpleNamespace(user=user)


class _AdminClientWrapper:
    def __init__(self, db: Any, auth_admin: _FakeAuthAdmin) -> None:
        self._db = db
        self.auth = SimpleNamespace(admin=auth_admin)

    def table(self, name: str) -> Any:
        return self._db.table(name)

    def rpc(self, name: str, params: dict[str, Any] | None = None) -> Any:
        return self._db.rpc(name, params)


def test_mint_signup_link_uses_signup_type_and_sanitizes_redirect_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "app_base_url", "https://www.himyro.com")
    monkeypatch.setattr(settings, "allowed_origins", "https://www.himyro.com,https://himyro.com")
    auth_admin = _FakeAuthAdmin()
    admin = SimpleNamespace(auth=SimpleNamespace(admin=auth_admin))

    link = auth_links.mint_signup_link(
        admin,
        email="student@iitb.ac.in",
        password="strong-password-123",
        full_name="Aarav Sharma",
        redirect_to="https://evil.example/steal-token",
    )

    assert "type=signup" in link
    assert len(auth_admin.generated_links) == 1
    call = auth_admin.generated_links[0]
    assert call["type"] == "signup"
    assert call["email"] == "student@iitb.ac.in"
    assert call["password"] == "strong-password-123"
    assert call["options"]["data"] == {"full_name": "Aarav Sharma"}
    # Off-origin redirect_to must fall back to our own callback URL
    assert call["options"]["redirect_to"] == "https://www.himyro.com/auth/callback?m=password"


def test_mint_login_link_does_not_preconfirm_unknown_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "app_base_url", "https://www.himyro.com")
    monkeypatch.setattr(settings, "allowed_origins", "https://www.himyro.com")
    auth_admin = _FakeAuthAdmin()
    admin = SimpleNamespace(auth=SimpleNamespace(admin=auth_admin))

    link = auth_links.mint_login_link(
        admin,
        email="newseeker@gmail.com",
        redirect_to="https://www.himyro.com/auth/callback?m=magic_link",
    )

    assert "type=magiclink" in link
    assert len(auth_admin.created_users) == 1
    assert auth_admin.created_users[0]["email_confirm"] is False
    assert auth_admin.generated_links[0]["options"]["redirect_to"] == "https://www.himyro.com/auth/callback?m=magic_link"


def test_signup_sends_confirmation_email_and_returns_no_session_or_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import auth as auth_router
    from tests.supabase_fake import InMemorySupabase

    monkeypatch.setattr(settings, "app_base_url", "https://www.himyro.com")
    monkeypatch.setattr(settings, "allowed_origins", "https://www.himyro.com")

    db = InMemorySupabase(rpcs={"count_magic_link_attempts_ip": 0})
    auth_admin = _FakeAuthAdmin()
    admin = _AdminClientWrapper(db, auth_admin)
    sent_emails: list[dict[str, Any]] = []
    provisioned: list[Any] = []

    monkeypatch.setattr(auth_router, "get_supabase_admin", lambda: admin)
    monkeypatch.setattr(
        auth_router.email_service,
        "send_email",
        lambda **kw: (sent_emails.append(kw), True)[1],
    )
    monkeypatch.setattr(
        auth_router,
        "ensure_user_provisioned",
        lambda *a, **kw: provisioned.append((a, kw)),
    )

    with TestClient(app) as client:
        resp = client.post(
            "/auth/signup",
            json={
                "email": "Riya.Sharma@gmail.com",
                "password": "secure-password-99",
                "full_name": "Riya Sharma",
                "redirect_to": "https://www.himyro.com/auth/callback?m=password",
            },
        )

    assert resp.status_code == 201
    payload = resp.json()
    assert payload["requires_email_confirmation"] is True
    assert payload["access_token"] is None
    assert payload["refresh_token"] is None
    # No profile row or welcome coins may be provisioned before inbox verification
    assert provisioned == []
    assert "user_profiles" not in db.inserted
    # Resend received the confirmation email with the one-time signup verification link
    assert len(sent_emails) == 1
    assert sent_emails[0]["to"] == "riya.sharma@gmail.com"
    assert "type=signup" in sent_emails[0]["text"]
    assert db.inserted["magic_link_attempts"][0]["outcome"] == "sent"


def test_signup_confirmed_email_collision_returns_409_email_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient
    from gotrue.errors import AuthApiError

    from app.main import app
    from app.routers import auth as auth_router
    from tests.supabase_fake import InMemorySupabase

    db = InMemorySupabase(rpcs={"count_magic_link_attempts_ip": 0})
    auth_admin = _FakeAuthAdmin()
    auth_admin.generate_error = AuthApiError("User already registered", 422, "email_exists")  # type: ignore[arg-type]
    admin = _AdminClientWrapper(db, auth_admin)

    monkeypatch.setattr(auth_router, "get_supabase_admin", lambda: admin)

    with TestClient(app) as client:
        resp = client.post(
            "/auth/signup",
            json={"email": "existing@gmail.com", "password": "secure-password-99"},
        )

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "email_taken"


def test_signup_rate_limited_per_ip_before_minting_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import auth as auth_router
    from tests.supabase_fake import InMemorySupabase

    db = InMemorySupabase(rpcs={"count_magic_link_attempts_ip": 3})
    auth_admin = _FakeAuthAdmin()
    admin = _AdminClientWrapper(db, auth_admin)
    monkeypatch.setattr(auth_router, "get_supabase_admin", lambda: admin)

    with TestClient(app) as client:
        resp = client.post(
            "/auth/signup",
            json={"email": "spammer@gmail.com", "password": "secure-password-99"},
        )

    assert resp.status_code == 429
    assert resp.json()["detail"]["code"] == "rate_limited"
    assert auth_admin.generated_links == []


def test_login_rejects_unconfirmed_user_even_if_gotrue_returns_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import auth as auth_router

    provisioned: list[Any] = []
    fake_anon = SimpleNamespace(
        auth=SimpleNamespace(
            sign_in_with_password=lambda _creds: SimpleNamespace(
                user=SimpleNamespace(
                    id="user-unconfirmed-1",
                    email="unverified@gmail.com",
                    email_confirmed_at=None,
                    user_metadata={"full_name": "Unverified Person"},
                ),
                session=SimpleNamespace(access_token="tok-1", refresh_token="ref-1"),
            )
        )
    )
    monkeypatch.setattr(auth_router, "get_supabase", lambda: fake_anon)
    monkeypatch.setattr(
        auth_router,
        "ensure_user_provisioned",
        lambda *a, **kw: provisioned.append((a, kw)),
    )

    with TestClient(app) as client:
        resp = client.post(
            "/auth/login",
            json={"email": "unverified@gmail.com", "password": "secure-password-99"},
        )

    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "email_not_confirmed"
    assert provisioned == []


@pytest.mark.asyncio
async def test_get_current_user_rejects_unconfirmed_jwt_user_before_provisioning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time
    import jwt
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    from app import deps
    from tests.supabase_fake import InMemorySupabase

    secret = "test-verified-auth-secret-32-bytes!!"
    monkeypatch.setattr(deps.settings, "supabase_jwt_secret", secret)
    deps.forget_provisioned_user("user-bypass-1")

    db = InMemorySupabase(tables={"user_profiles": []})
    auth_admin = _FakeAuthAdmin()
    auth_admin.users_by_id["user-bypass-1"] = SimpleNamespace(
        id="user-bypass-1",
        email="bypass@gmail.com",
        email_confirmed_at=None,
        user_metadata={},
    )
    admin = _AdminClientWrapper(db, auth_admin)
    monkeypatch.setattr(deps, "get_supabase_admin", lambda: admin)

    now = int(time.time())
    token = jwt.encode(
        {
            "sub": "user-bypass-1",
            "email": "bypass@gmail.com",
            "aud": "authenticated",
            "exp": now + 3600,
            "iat": now,
        },
        secret,
        algorithm="HS256",
    )

    with pytest.raises(HTTPException) as exc:
        await deps.get_current_user(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        )

    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "email_not_confirmed"
    assert db.inserted.get("user_profiles", []) == []


@pytest.mark.asyncio
async def test_get_current_user_remote_fallback_rejects_unconfirmed_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    from app import deps

    monkeypatch.setattr(deps.settings, "supabase_jwt_secret", "")
    deps.forget_provisioned_user("user-remote-unconfirmed")

    fake_anon = SimpleNamespace(
        auth=SimpleNamespace(
            get_user=lambda _tok: SimpleNamespace(
                user=SimpleNamespace(
                    id="user-remote-unconfirmed",
                    email="remote@gmail.com",
                    email_confirmed_at=None,
                    user_metadata={},
                )
            )
        )
    )
    monkeypatch.setattr(deps, "get_supabase", lambda: fake_anon)

    import jwt

    hs256_token = jwt.encode(
        {"sub": "user-remote-unconfirmed", "aud": "authenticated"},
        "thirty-two-byte-key-for-hs256-ok",
        algorithm="HS256",
    )
    with pytest.raises(HTTPException) as exc:
        await deps.get_current_user(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=hs256_token)
        )

    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "email_not_confirmed"


