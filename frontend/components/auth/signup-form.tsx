"use client"

import { useEffect, useMemo, useState } from "react"
import Link from "next/link"
import { createClient } from "@/lib/supabase"
import { capturePendingReferral } from "@/lib/referral"
import { capturePendingAttribution } from "@/lib/attribution"
import { authCallbackUrl } from "@/lib/auth/callback-url"
import { detectInAppBrowser } from "@/lib/is-in-app-browser"
import { signupEvents } from "@/lib/analytics"
import { GoogleAuthButton } from "@/components/auth/shared/google-button"
import { LinkedInAuthButton } from "@/components/auth/shared/linkedin-button"
import { MagicLinkInput } from "@/components/auth/shared/magic-link-input"
import { CheckInboxPanel } from "@/components/auth/shared/check-inbox-panel"
import { InAppBrowserWarning } from "@/components/auth/shared/in-app-browser-warning"
import { SignupPasswordForm } from "@/components/auth/signup-password-form"

interface Props {
  /** Where the form is mounted — used for telemetry + post-auth routing. */
  surface: "page" | "modal"
  /** Whether to render an alt "Sign in" link below the form (page only). */
  showLoginLink?: boolean
  /**
   * The email already has an account. Callers that own a sign-in view (the
   * modal) hand the user straight to it; without a handler the form routes to
   * /login with the address prefilled.
   */
  onEmailTaken?: (email: string) => void
}

/**
 * ADR-0006 §14 — SignupForm.
 *
 * Four signup paths in locked order: Google → LinkedIn → password → magic-link.
 * Auth-before-file: file pickers are routed via ?upload=1 on the post-auth
 * destination, derived from carried intent, no anon state to preserve.
 */
export function SignupForm({ surface, showLoginLink = true, onEmailTaken }: Props) {
  const [pendingEmail, setPendingEmail] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [agent, setAgent] = useState<string | null>(null)
  const [mode, setMode] = useState<"password" | "magic">("password")

  useEffect(() => {
    capturePendingReferral()
    capturePendingAttribution()
    const det = detectInAppBrowser()
    if (det.inApp) setAgent(det.agent)
  }, [])

  // One URL per method: the callback cannot infer which provider was just used
  // (see lib/auth/callback-url.ts), so each button states its own.
  const origin = typeof window === "undefined" ? null : window.location.origin
  const magicRedirectTo = useMemo(
    () => (origin ? authCallbackUrl("magic_link", origin) : null),
    [origin],
  )
  const passwordRedirectTo = useMemo(
    () => (origin ? authCallbackUrl("password", origin) : null),
    [origin],
  )

  function openOAuth(provider: "google" | "linkedin_oidc") {
    if (agent && provider === "google") return // shouldn't render
    const supabase = createClient()
    setError(null)
    supabase.auth
      .signInWithOAuth({
        provider,
        options: {
          redirectTo: origin
            ? authCallbackUrl(provider === "google" ? "google" : "linkedin", origin)
            : undefined,
          scopes:
            provider === "linkedin_oidc"
              ? "openid profile email"
              : undefined,
        },
      })
      .then(({ error }) => {
        if (error) {
          signupEvents.failed({
            method: provider === "google" ? "google" : "linkedin",
            stage: "oauth_init",
            error_code: error.message.slice(0, 60),
          })
          setError(error.message)
        }
      })
  }

  if (pendingEmail) {
    return (
      <CheckInboxPanel
        email={pendingEmail}
        redirectTo={mode === "password" ? passwordRedirectTo : magicRedirectTo}
        onChangeEmail={() => setPendingEmail(null)}
      />
    )
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      {agent && <InAppBrowserWarning agent={agent} />}

      {!agent && (
        <GoogleAuthButton
          surface={surface}
          onClick={() => openOAuth("google")}
        />
      )}

      <LinkedInAuthButton
        surface={surface}
        onClick={() => openOAuth("linkedin_oidc")}
      />

      <div style={{
        display: "flex", alignItems: "center", gap: 10, margin: "2px 0",
      }}>
        <div style={{ flex: 1, height: 1, background: "var(--tm-border-soft)" }} />
        <span style={{ fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-faint)", letterSpacing: "0.04em", textTransform: "uppercase" }}>
          or
        </span>
        <div style={{ flex: 1, height: 1, background: "var(--tm-border-soft)" }} />
      </div>

      {mode === "password" && (
        <SignupPasswordForm
          surface={surface}
          onPendingEmail={(email) => setPendingEmail(email)}
          onUseMagicLink={() => { setError(null); setMode("magic") }}
          onEmailTaken={onEmailTaken}
        />
      )}

      {mode === "magic" && (
        <>
          <MagicLinkInput
            surface={surface}
            redirectTo={magicRedirectTo}
            onSent={(email) => setPendingEmail(email)}
          />
          <button
            type="button"
            onClick={() => { setError(null); setMode("password") }}
            style={{
              background: "none", border: "none", color: "var(--tm-text-faint)",
              fontSize: "var(--tm-fs-body)", cursor: "pointer", padding: 0, textAlign: "center", marginTop: 4,
            }}
          >
            <span style={{ color: "var(--tm-interactive)" }}>Use email and password</span>
          </button>
        </>
      )}

      {error && (
        <p role="alert" style={{
          fontSize: "var(--tm-fs-body)", color: "var(--tm-danger)",
          padding: "8px 12px", borderRadius: 8,
          background: "var(--tm-danger-wash)",
          border: "1px solid rgba(251,113,133,0.25)",
        }}>{error}</p>
      )}

      <p style={{ fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-faint)", lineHeight: 1.55, textAlign: "center", margin: "2px 0 0", maxWidth: 420 }}>
        By creating an account, you agree to our{" "}
        <a href="/terms" target="_blank" rel="noopener noreferrer" style={{ color: "var(--tm-interactive)", textDecoration: "none" }}>Terms</a>{" "}
        and consent to Myro processing your email, uploaded CV, extracted skills, and saved jobs to provide the Service — including processing by our AI providers. You can withdraw consent or delete your data anytime from Settings. See our{" "}
        <a href="/privacy" target="_blank" rel="noopener noreferrer" style={{ color: "var(--tm-interactive)", textDecoration: "none" }}>Privacy Policy</a>.
      </p>

      <div style={{
        display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "center",
        gap: 8, marginTop: 4,
      }}>
        <span style={{ fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-faint)", lineHeight: 1.55 }}>
          Free. Private. Yours.
        </span>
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

      {showLoginLink && surface === "page" && (
        <p style={{
          marginTop: 4, textAlign: "center", fontSize: "var(--tm-fs-body)", color: "var(--tm-text-faint)",
        }}>
          Already have an account?{" "}
          <Link
            href="/login"
            style={{ color: "var(--tm-interactive)", textDecoration: "none" }}
          >
            Sign in
          </Link>
        </p>
      )}
    </div>
  )
}
