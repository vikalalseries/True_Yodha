"use client"

import { useEffect, useMemo, useState } from "react"
import { useRouter } from "next/navigation"
import Link from "next/link"
import { auth } from "@/lib/api"
import { errorCode } from "@/lib/api-error"
import { setSessionTokens } from "@/lib/session"
import { createClient } from "@/lib/supabase"
import { capturePendingReferral } from "@/lib/referral"
import { capturePendingAttribution } from "@/lib/attribution"
import { authCallbackUrl } from "@/lib/auth/callback-url"
import { detectInAppBrowser } from "@/lib/is-in-app-browser"
import { signupEvents } from "@/lib/analytics"
import { hasPendingAnonCvClaim } from "@/lib/anon-cv-claim"
import { readPendingExtensionConnect } from "@/lib/extension-connect-stash"
import { hasPendingJobSaveClaim } from "@/lib/anon-job-stash"
import { hasAccountDeletionReturn } from "@/lib/account-deletion-return"
import { hasApplyPackReturn } from "@/lib/apply-pack-return"
import { hasRecruiterReturn } from "@/lib/internship-post-stash"
import { readInternshipRoleReturn } from "@/lib/internship-role-return"
import { postAuthDestination } from "@/lib/auth/post-auth-destination"
import {
  forgetDeviceAuth,
  greetableIdentity,
  highlightableLastMethod,
  readLastIdentity,
  rememberAuth,
  type GreetableIdentity,
  type HighlightableAuthMethod,
} from "@/lib/auth/last-auth"
import { sendMagicLink } from "@/lib/auth/send-magic-link"
import { CheckInboxPanel } from "@/components/auth/shared/check-inbox-panel"
import { InAppBrowserWarning } from "@/components/auth/shared/in-app-browser-warning"
import { LastUsedLabel, LoginPrimaryMethods } from "@/components/auth/shared/login-primary-methods"
import { ReturningIdentity } from "@/components/auth/shared/returning-identity"

interface Props {
  surface: "page" | "modal"
  showSignupLink?: boolean
  /**
   * Address carried in from a signup that hit an existing account (or from
   * /login?email=). Opens straight on the password form — a prefilled email
   * with the password field hidden behind a toggle reads as a dead end.
   */
  initialEmail?: string | null
}

/**
 * ADR-0006 §14 — LoginForm.
 *
 * Four login paths: Google + LinkedIn + magic-link + password (legacy).
 * Magic-link is the canonical forgot-password recovery path.
 */
export function LoginForm({ surface, showSignupLink = true, initialEmail }: Props) {
  const router = useRouter()
  const [email, setEmail] = useState(initialEmail ?? "")
  const [password, setPassword] = useState("")
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [pendingEmail, setPendingEmail] = useState<string | null>(null)
  const [agent, setAgent] = useState<string | null>(null)
  const [mode, setMode] = useState<"returning" | "primary" | "password">(
    initialEmail ? "password" : "primary",
  )
  const [lastMethod, setLastMethod] = useState<HighlightableAuthMethod | null>(null)
  const [identity, setIdentity] = useState<GreetableIdentity | null>(null)

  useEffect(() => {
    capturePendingReferral()
    capturePendingAttribution()
    const det = detectInAppBrowser()
    if (det.inApp) setAgent(det.agent)
    const record = readLastIdentity()
    setLastMethod(highlightableLastMethod(record?.method ?? null, { inAppBrowser: det.inApp }))
    // An address carried in from a bounced signup names the person this screen
    // is for. It outranks whoever used the device last, so no card opens.
    if (initialEmail) return
    if (record?.email) setEmail(record.email)
    const greetable = greetableIdentity(record, { inAppBrowser: det.inApp })
    setIdentity(greetable)
    if (greetable) setMode("returning")
    else if (record?.method === "password") setMode("password")
  }, [initialEmail])

  // One URL per method: the callback cannot infer which provider was just used
  // (see lib/auth/callback-url.ts), so each button states its own.
  const origin = typeof window === "undefined" ? null : window.location.origin
  const magicRedirectTo = useMemo(
    () => (origin ? authCallbackUrl("magic_link", origin) : null),
    [origin],
  )

  function openOAuth(provider: "google" | "linkedin_oidc") {
    if (agent && provider === "google") return
    const supabase = createClient()
    setError(null)
    supabase.auth
      .signInWithOAuth({
        provider,
        options: {
          redirectTo: origin
            ? authCallbackUrl(provider === "google" ? "google" : "linkedin", origin)
            : undefined,
        },
      })
      .then(({ error }) => {
        if (error) setError(error.message)
      })
  }

  /**
   * The card's magic-link path. The address is the one this device already
   * signed in with, so nothing is typed — but an email still has to be SENT,
   * which is why the button never promises an instant sign-in.
   */
  async function continueWithMagicLink() {
    if (!identity) return
    setError(null)
    setLoading(true)
    try {
      setPendingEmail(await sendMagicLink({ email: identity.email, redirectTo: magicRedirectTo, surface }))
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't send the link.")
    } finally {
      setLoading(false)
    }
  }

  /** Someone else's turn on this device. Drop the hint before showing a stack. */
  function forgetThisDevice() {
    forgetDeviceAuth()
    setIdentity(null)
    setLastMethod(null)
    setEmail("")
    setError(null)
    setMode("primary")
  }

  async function submitPassword(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    setLoading(true)
    try {
      signupEvents.methodTapped({ method: "password", surface })
      const res = await auth.login(email, password)
      if (!res.access_token) {
        setError(res.message ?? "Login failed.")
        return
      }
      rememberAuth("password", email)
      setSessionTokens({ accessToken: res.access_token, refreshToken: res.refresh_token })
      router.push(postAuthDestination({
        firstSignup: false,
        hasPendingAnonCv: hasPendingAnonCvClaim(),
        hasPendingJobSave: hasPendingJobSaveClaim(),
        recruiterReturning: hasRecruiterReturn(),
        accountDeletionReturn: hasAccountDeletionReturn(),
        applyPackReturn: hasApplyPackReturn(),
        internshipRoleReturn: readInternshipRoleReturn(),
        pendingExtensionConnect: readPendingExtensionConnect(),
        completingPartnerLink: false,
      }))
    } catch (err) {
      const code = errorCode(err)
      signupEvents.failed({ method: "password", stage: "login", error_code: code ?? "auth_failed" })

      // An unconfirmed email cannot be fixed by retyping the password — this
      // used to come back as "Invalid email or password", which sends the user
      // to reset a password that was never wrong. Put them on the magic link.
      if (code === "email_not_confirmed") {
        setMode("primary")
        setError(err instanceof Error ? err.message : "Confirm your email to sign in.")
        return
      }

      setError(err instanceof Error ? err.message : "Login failed.")
    } finally {
      setLoading(false)
    }
  }

  if (pendingEmail) {
    return (
      <CheckInboxPanel
        email={pendingEmail}
        redirectTo={magicRedirectTo}
        onChangeEmail={() => setPendingEmail(null)}
      />
    )
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {agent && <InAppBrowserWarning agent={agent} />}

      {mode === "returning" && identity && (
        <ReturningIdentity
          identity={identity}
          surface={surface}
          busy={loading}
          onGoogle={() => openOAuth("google")}
          onLinkedIn={() => openOAuth("linkedin_oidc")}
          onMagicLink={continueWithMagicLink}
          onPassword={() => setMode("password")}
          onNotYou={forgetThisDevice}
          onOtherOptions={() => setMode("primary")}
        />
      )}

      {mode !== "returning" && (
        <LoginPrimaryMethods
          agent={agent}
          lastMethod={lastMethod}
          surface={surface}
          includeMagic={mode === "primary"}
          email={email}
          initialEmail={initialEmail}
          redirectTo={magicRedirectTo}
          onGoogle={() => openOAuth("google")}
          onLinkedIn={() => openOAuth("linkedin_oidc")}
          onSent={(next) => setPendingEmail(next)}
        />
      )}

      {mode === "primary" && (
        <button
          type="button"
          onClick={() => setMode("password")}
          style={{
            background: "none", border: "none", color: "var(--tm-text-faint)",
            fontSize: "var(--tm-fs-body)", cursor: "pointer", padding: 0, textAlign: "center", marginTop: 4,
          }}
        >
          Prefer a password?{" "}
          <span style={{ color: "var(--tm-interactive)" }}>Sign in</span>
        </button>
      )}

      {mode === "password" && (
        <form onSubmit={submitPassword} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {lastMethod === "password" ? <LastUsedLabel /> : null}
          <input
            type="email" required value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@email.com"
            autoComplete="username"
            className="tm-auth-magic-input"
          />
          <div style={{ position: "relative" }}>
            <input
              type={showPassword ? "text" : "password"}
              required minLength={8} value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Password"
              autoComplete="current-password"
              className="tm-auth-magic-input"
              style={{ paddingRight: 64 }}
            />
            <button
              type="button"
              onClick={() => setShowPassword((v) => !v)}
              aria-label={showPassword ? "Hide password" : "Show password"}
              style={{
                position: "absolute", right: 8, top: "50%", transform: "translateY(-50%)",
                background: "none", border: "none", color: "var(--tm-text-faint)",
                fontSize: "var(--tm-fs-caption)", cursor: "pointer", padding: "4px 8px",
              }}
            >
              {showPassword ? "Hide" : "Show"}
            </button>
          </div>
          <button
            type="submit"
            className="tm-auth-provider-btn tm-auth-provider-btn--primary"
            disabled={loading}
          >
            {loading ? "Signing in…" : "Sign in"}
          </button>
          <button
            type="button"
            onClick={() => setMode("primary")}
            style={{
              background: "none", border: "none", color: "var(--tm-text-faint)",
              fontSize: "var(--tm-fs-body)", cursor: "pointer", padding: 0, textAlign: "center",
            }}
          >
            <span style={{ color: "var(--tm-interactive)" }}>← Back to all sign-in options</span>
            {" "}(or email me a link)
          </button>
        </form>
      )}

      {error && (
        <p role="alert" style={{
          fontSize: "var(--tm-fs-body)", color: "var(--tm-danger)",
          padding: "8px 12px", borderRadius: 8,
          background: "var(--tm-danger-wash)",
          border: "1px solid rgba(251,113,133,0.25)",
        }}>{error}</p>
      )}

      <div style={{ display: "flex", justifyContent: "center", marginTop: 4 }}>
        <a
          href="/privacy"
          target="_blank"
          rel="noopener noreferrer"
          className="tm-auth-privacy-link"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 2 4 5v6c0 4.4 3.1 8.5 8 9.7 4.9-1.2 8-5.3 8-9.7V5l-8-3Z" />
            <path d="m9 12 2 2 4-4" />
          </svg>
          Privacy policy
        </a>
      </div>

      {showSignupLink && surface === "page" && (
        <p style={{
          marginTop: 4, textAlign: "center", fontSize: "var(--tm-fs-body)", color: "var(--tm-text-faint)",
        }}>
          New here?{" "}
          <Link
            href="/signup"
            style={{ color: "var(--tm-interactive)", textDecoration: "none" }}
          >
            Create an account
          </Link>
        </p>
      )}
    </div>
  )
}
