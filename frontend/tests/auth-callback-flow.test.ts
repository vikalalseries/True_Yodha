import test from "node:test"
import assert from "node:assert/strict"

import {
  authCallbackFailure,
  authFlowTypeForUrl,
  isFirstSignupCallback,
} from "../lib/auth/callback-flow"
import { AUTH_METHOD_PARAM, authCallbackUrl } from "../lib/auth/callback-url"

test("server-minted magic links use the implicit callback flow", () => {
  assert.equal(
    authFlowTypeForUrl(
      "https://www.himyro.com/auth/callback#access_token=token&refresh_token=refresh&expires_in=3600&token_type=bearer",
    ),
    "implicit",
  )
})

test("OAuth callbacks and ordinary pages keep the PKCE flow", () => {
  assert.equal(
    authFlowTypeForUrl("https://www.himyro.com/auth/callback?code=one-time-code"),
    "pkce",
  )
  assert.equal(authFlowTypeForUrl("https://www.himyro.com/login#access_token=not-a-callback"), "pkce")
})

test("malformed URLs fail closed to PKCE", () => {
  assert.equal(authFlowTypeForUrl("not a URL"), "pkce")
})

test("expired callbacks are distinguished from other authentication failures", () => {
  assert.equal(authCallbackFailure({ code: "otp_expired", message: "expired" }), "expired")
  assert.equal(authCallbackFailure({ message: "Email link is invalid or has expired" }), "expired")
  assert.equal(authCallbackFailure({ code: "access_denied", message: "User cancelled" }), "failed")
})

test("password signup callback URL carries m=password for post-confirmation handoff", () => {
  const url = new URL(authCallbackUrl("password", "https://www.himyro.com"))
  assert.equal(url.pathname, "/auth/callback")
  assert.equal(url.searchParams.get(AUTH_METHOD_PARAM), "password")
  assert.equal(url.searchParams.get("via"), null)
})

test("isFirstSignupCallback recognizes delayed email confirmation clicks while keeping returning logins false", () => {
  const nowMs = Date.parse("2026-12-20T10:05:00.000Z")

  // Instant OAuth signup (< 60s from created_at)
  assert.equal(
    isFirstSignupCallback({
      createdAt: "2026-12-20T10:04:55.000Z",
      emailConfirmedAt: "2026-12-20T10:04:55.000Z",
      nowMs,
    }),
    true,
  )

  // Email+password or magic-link signup where user opened inbox 4 minutes after form submit,
  // and GoTrue stamped email_confirmed_at when the link was clicked (< 60s ago).
  assert.equal(
    isFirstSignupCallback({
      createdAt: "2026-12-20T10:01:00.000Z",
      emailConfirmedAt: "2026-12-20T10:04:58.000Z",
      nowMs,
    }),
    true,
  )

  // Returning user signing in days after account creation & email confirmation
  assert.equal(
    isFirstSignupCallback({
      createdAt: "2026-12-10T08:00:00.000Z",
      emailConfirmedAt: "2026-12-10T08:02:00.000Z",
      nowMs,
    }),
    false,
  )
})
