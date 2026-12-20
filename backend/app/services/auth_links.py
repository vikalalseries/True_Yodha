"""Mint Supabase verification and sign-in links for app-owned delivery.

This is the auth half of the single email pathway: it produces a one-time
verification or sign-in URL that the caller hands to ``email_service`` for
delivery via Resend. It owns only the identity dance — minting, origin-safe
redirects, and email-confirmation state — never delivery.

ADR-0006 (amended 2026-12-20, AUTH1/PV1/NU1):
- Email + password signup calls ``mint_signup_link`` (`type="signup"`), creating
  or refreshing an **unconfirmed** account and returning a confirmation link.
  Confirmed accounts raise GoTrue's ``email_exists`` / ``user_already_exists``
  error so the router maps them to ``409 email_taken``.
- Public magic-link sign-in calls ``mint_login_link``, creating unknown emails
  with ``email_confirm=False`` so an unclicked magic-link request never leaves a
  confirmed ``auth.users`` row behind. Clicking the link in the inbox confirms
  the email in GoTrue.
- Partner SSO calls ``create_user_if_absent`` directly (default
  ``email_confirm=True``) after authenticating the partner's signed API key.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from app.config import settings

_EXISTS_CODES = {"email_exists", "user_already_exists"}
_RACE_MESSAGE = "database error creating new user"


class CreateRaced(Exception):
    """GoTrue's insert for this address lost to a concurrent one.

    Its existence check passed, then the insert hit `users_email_partial_key`,
    and it answers 500 "Database error creating new user" — not
    `email_exists`. Measured 2026-09-24: two partner SSO calls for one new
    address inside one second, one 200 and one 500. The same message covers
    any database failure in that insert, so a caller confirms the account
    before acting on it.
    """


def is_email_confirmed(user: Any) -> bool:
    """True iff the Supabase Auth user has a verified email timestamp."""
    if user is None:
        return False
    if isinstance(user, dict):
        val = user.get("email_confirmed_at")
    else:
        val = getattr(user, "email_confirmed_at", None)
    return bool(val and str(val).strip())


def _trusted_origins() -> set[str]:
    origins: set[str] = set()
    if settings.public_app_url:
        origins.add(settings.public_app_url.rstrip("/"))
    for origin in settings.cors_origins:
        if origin and origin != "*":
            origins.add(origin.rstrip("/"))
    return origins


def sanitize_redirect_to(
    redirect_to: str | None,
    *,
    default_method: str,
    default_when_missing: bool = False,
) -> str | None:
    """Keep `redirect_to` only when its origin is one this deployment owns."""
    trusted = _trusted_origins()
    if redirect_to:
        candidate = redirect_to.strip()
        try:
            parsed = urlparse(candidate)
        except ValueError:
            parsed = None
        if parsed and parsed.scheme in {"http", "https"} and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if not trusted or origin in trusted:
                return candidate
        # Caller supplied a malformed or off-origin URL — steer back to our callback.
        if settings.public_app_url:
            return f"{settings.public_app_url.rstrip('/')}/auth/callback?m={default_method}"
        return None
    if default_when_missing and settings.public_app_url:
        return f"{settings.public_app_url.rstrip('/')}/auth/callback?m={default_method}"
    return None


def mint_signup_link(
    admin: Any,
    *,
    email: str,
    password: str,
    full_name: str | None = None,
    redirect_to: str | None = None,
) -> str:
    """Create (or refresh unconfirmed) password user and return a signup verification URL.

    Raises GoTrue's `email_exists` / `user_already_exists` error when a confirmed
    account already owns `email`, or `weak_password` / `email_address_invalid` on
    validation failures, so `signup_http_error` maps them cleanly.
    """
    safe_redirect = sanitize_redirect_to(
        redirect_to,
        default_method="password",
        default_when_missing=True,
    )
    options: dict[str, Any] = {}
    cleaned_name = (full_name or "").strip()
    if cleaned_name:
        options["data"] = {"full_name": cleaned_name}
    if safe_redirect:
        options["redirect_to"] = safe_redirect

    params: dict[str, Any] = {
        "type": "signup",
        "email": email,
        "password": password,
    }
    if options:
        params["options"] = options

    response = admin.auth.admin.generate_link(params)
    return response.properties.action_link


def mint_login_link(admin: Any, *, email: str, redirect_to: str | None) -> str:
    """Return a one-time Supabase sign-in URL for ``email``.

    Creates an unconfirmed account first if it does not yet exist — inbox
    ownership is only proved once the recipient clicks the emailed link.
    """
    _ensure_user(admin, email, email_confirm=False)
    safe_redirect = sanitize_redirect_to(redirect_to, default_method="magic_link")
    return mint_login_link_for_existing_user(admin, email=email, redirect_to=safe_redirect)


def mint_login_link_for_existing_user(
    admin: Any, *, email: str, redirect_to: str | None
) -> str:
    """Mint a link when the caller has already established that the user exists.

    Partner SSO reaches this function only after either creating the auth user
    itself or loading a linked seat whose foreign key still points at auth.users.
    Avoiding a second create-user probe removes one remote round trip without
    weakening the account-takeover gate.
    """
    options: dict[str, Any] = {}
    if redirect_to:
        options["redirect_to"] = redirect_to

    response = admin.auth.admin.generate_link(
        {"type": "magiclink", "email": email, "options": options}
    )
    return response.properties.action_link


def create_user_if_absent(
    admin: Any,
    email: str,
    *,
    email_confirm: bool = True,
) -> str | None:
    """Create a passwordless user if absent.

    Returns the new user's id when THIS call created the account, and None when
    the account already existed. Partner SSO keeps the default ``email_confirm=True``
    and uses the return value as its account-takeover gate; public magic-link
    requests pass ``email_confirm=False`` so unclicked requests stay unconfirmed.
    """
    try:
        created = admin.auth.admin.create_user({"email": email, "email_confirm": email_confirm})
    except Exception as exc:  # noqa: BLE001 — classified below, genuine errors re-raised
        if _is_already_exists(exc):
            return None
        if _is_create_race(exc):
            raise CreateRaced(email) from exc
        raise
    user = getattr(created, "user", None)
    return str(user.id) if user and getattr(user, "id", None) else None


def _ensure_user(admin: Any, email: str, *, email_confirm: bool = False) -> None:
    """Create the account if it does not exist; a duplicate is the expected
    returning-user case, and so is a lost race (a double-clicked send). If the
    race was really a database failure, the link minted next says so."""
    try:
        create_user_if_absent(admin, email, email_confirm=email_confirm)
    except CreateRaced:
        return


def _is_create_race(exc: Exception) -> bool:
    return getattr(exc, "status", None) == 500 and _RACE_MESSAGE in str(exc).lower()


def _is_already_exists(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code in _EXISTS_CODES:
        return True
    return getattr(exc, "status", None) == 422 and "already" in str(exc).lower()
