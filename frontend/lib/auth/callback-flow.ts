export type BrowserAuthFlow = "implicit" | "pkce"
export type AuthCallbackFailure = "expired" | "failed"

const AUTH_CALLBACK_PATH = "/auth/callback"

/**
 * Myro receives two Supabase callback shapes on the same page:
 * - OAuth started by the browser returns `?code=` and needs PKCE.
 * - Server-minted magic links return `#access_token=` and need implicit flow.
 *
 * Supabase rejects a callback when the client's configured flow does not match
 * the URL, so select the flow before the singleton browser client initializes.
 */
export function authFlowTypeForUrl(href: string): BrowserAuthFlow {
  try {
    const url = new URL(href)
    if (url.pathname !== AUTH_CALLBACK_PATH) return "pkce"

    const fragment = new URLSearchParams(url.hash.startsWith("#") ? url.hash.slice(1) : url.hash)
    if (
      fragment.has("access_token") ||
      fragment.has("error") ||
      fragment.has("error_code") ||
      fragment.has("error_description")
    ) {
      return "implicit"
    }
  } catch {
    // A malformed location must not weaken the normal OAuth flow.
  }
  return "pkce"
}

export function authCallbackFailure(error: {
  code?: string | null
  message?: string | null
}): AuthCallbackFailure {
  const code = (error.code ?? "").toLowerCase()
  const message = (error.message ?? "").toLowerCase()
  return code.includes("expired") || message.includes("expired") ? "expired" : "failed"
}

const FIRST_SIGNUP_WINDOW_MS = 60_000

/**
 * True when `/auth/callback` is completing a brand-new account's first sign-in.
 *
 * OAuth creates and confirms `auth.users` seconds before the callback lands
 * (`created_at` within 60s). Email + password and magic-link signups create the
 * unconfirmed user on form submit, then stamp `email_confirmed_at` minutes later
 * when the user opens their inbox and clicks the verification link — so checking
 * `email_confirmed_at` alongside `created_at` keeps delayed inbox confirmations
 * on the first-signup `/onboarding` + attribution path while returning logins
 * (where both timestamps are in the past) stay `false`.
 */
export function isFirstSignupCallback(input: {
  createdAt?: string | null
  emailConfirmedAt?: string | null
  nowMs?: number
}): boolean {
  const now = input.nowMs ?? Date.now()
  for (const ts of [input.createdAt, input.emailConfirmedAt]) {
    if (!ts) continue
    const parsed = Date.parse(ts)
    if (!Number.isNaN(parsed) && Math.abs(now - parsed) < FIRST_SIGNUP_WINDOW_MS) {
      return true
    }
  }
  return false
}
