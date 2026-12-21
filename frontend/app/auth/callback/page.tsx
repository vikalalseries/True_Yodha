"use client"

import { Suspense, useEffect, useRef, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { PostAuthHandoffSkeleton } from "@/components/loading/post-auth-handoff-skeleton"
import { AuthRouteSkeleton } from "@/components/loading/auth-route-skeleton"
import { AuthPageShell } from "@/components/auth/auth-page-shell"
import { createClient } from "@/lib/supabase"
import {
  authCallbackFailure,
  isFirstSignupCallback,
  type AuthCallbackFailure,
} from "@/lib/auth/callback-flow"
import { setSessionTokens } from "@/lib/session"
import { auth } from "@/lib/api"
import { signupEvents, type SignupMethod } from "@/lib/analytics"
import { getStoredReferral } from "@/lib/referral"
import { hasPendingAnonCvClaim } from "@/lib/anon-cv-claim"
import { readPendingExtensionConnect } from "@/lib/extension-connect-stash"
import { hasPendingJobSaveClaim } from "@/lib/anon-job-stash"
import { hasAccountDeletionReturn } from "@/lib/account-deletion-return"
import { hasRecruiterReturn } from "@/lib/internship-post-stash"
import { readInternshipRoleReturn } from "@/lib/internship-role-return"
import { postAuthDestination } from "@/lib/auth/post-auth-destination"
import { identityFromUserMetadata, methodFromCallback, rememberAuth } from "@/lib/auth/last-auth"
import { AUTH_METHOD_PARAM } from "@/lib/auth/callback-url"
import {
  captureAttributionFromCallback,
  clearStoredAttribution,
  readStoredAttribution,
} from "@/lib/attribution"

/**
 * ADR-0006 §5 — single consumer for OAuth (`?code=`) AND magic-link
 * (`#access_token=`). On success we call POST /auth/post-signin so the
 * backend can:
 *   - preserve SH7 referral attribution on OAuth path
 *   - persist LinkedIn metadata + grant the one-time +50 XP
 *   - run the welcome XP grant via the BEFORE INSERT trigger
 *
 * Then postAuthDestination picks the landing from carried intent (there is no
 * deep-link return): /market, except for brand-new users and a partner consent
 * completion (`link_partner`), who land on /onboarding. That page sends a
 * finished journey on to /market. /welcome was merged into the public landing
 * (/), so first-run users go straight to the stepper.
 */

function CallbackInner() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const handled = useRef(false)
  const routed = useRef(false)
  const [failure, setFailure] = useState<AuthCallbackFailure | null>(null)

  useEffect(() => {
    const supabase = createClient()
    if (typeof window !== "undefined") captureAttributionFromCallback(window.location.href)
    type SbSession = NonNullable<
      Awaited<ReturnType<typeof supabase.auth.getSession>>["data"]["session"]
    >
    const arrivedAt = Date.now()
    const isMagicLink = typeof window !== "undefined" && window.location.hash.includes("access_token")

    function routeOnce(dest: string) {
      if (routed.current) return
      routed.current = true
      router.replace(dest)
    }

    function failOnce(kind: AuthCallbackFailure) {
      if (handled.current || routed.current) return
      routed.current = true
      setFailure(kind)
    }

    /**
     * Best-effort post-auth side effects. Fired AFTER the redirect, so it must
     * never block the user reaching the dashboard. `auth.postSignin` carries
     * `keepalive: true` (see lib/api.ts) so the navigation can't cancel it —
     * referral attribution (SH7) + LinkedIn XP survive the page unload. Profile
     * provisioning is backstopped server-side on the first authed request
     * (deps.py `_ensure_profile_provisioned`), so even total failure here only
     * risks a lost referral, never a broken account.
     */
    function backgroundPostSignin(
      session: SbSession,
      provider: string | null,
      resolvedMethod: SignupMethod,
      firstSignup: string,
    ) {
      const user = session.user
      let linkedinVanity: string | null = null
      let linkedinHeadline: string | null = null
      let linkedinVerified: boolean | null = null
      if (user && ((provider ?? "") === "linkedin_oidc" || (provider ?? "") === "linkedin")) {
        const ident = (user.identities ?? []).find(
          (i) => i.provider === "linkedin_oidc" || i.provider === "linkedin",
        )
        const claims = (ident?.identity_data ?? {}) as Record<string, unknown>
        // Only write a real vanity URL. Standard OIDC `sub` for LinkedIn is
        // `urn:li:person:<id>` — NOT a vanity slug — so falling back would
        // persist a broken /in/<id> URL. Leave it empty; user sets it in Settings.
        if (typeof claims.vanityName === "string" && claims.vanityName.length > 0) {
          linkedinVanity = claims.vanityName
        }
        if (typeof claims.headline === "string") linkedinHeadline = claims.headline
        if (typeof claims.email_verified === "boolean") linkedinVerified = claims.email_verified as boolean
      }

      // Partner SSO completion — present only on the link a partner's user was
      // emailed when their address already had a Myro account. Forwarding is all
      // the frontend does: the backend re-checks the signed-in email against the
      // seat, so a hand-typed param links nothing.
      const linkPartner = searchParams.get("link_partner")
      const partnerExternalId = searchParams.get("partner_external_id")
      auth
        .postSignin(session.access_token, {
          provider,
          myro_ref: getStoredReferral(),
          attribution: readStoredAttribution(),
          is_new_signup: firstSignup === "1",
          linkedin_vanity: linkedinVanity,
          linkedin_headline: linkedinHeadline,
          linkedin_verified: linkedinVerified,
          link_partner: linkPartner,
          partner_external_id: partnerExternalId,
        })
        .then((result) => {
          clearStoredAttribution()
          signupEvents.oauthCallbackReturned({ success: "1", provider: provider ?? resolvedMethod })
          signupEvents.completed({
            method: resolvedMethod,
            first_signup: firstSignup,
            ref_attributed: result.referral_attributed ? "1" : "0",
            surface: "callback",
          })
        })
        .catch(() => {
          signupEvents.oauthCallbackReturned({
            success: "0",
            provider: provider ?? resolvedMethod,
            error_code: "post_signin_failed",
          })
        })
      if (isMagicLink) {
        signupEvents.magicLinkConsumed({ latency_ms: Date.now() - arrivedAt })
      }
    }

    function finish(session: SbSession) {
      if (handled.current) return
      handled.current = true

      const provider =
        (session.user?.app_metadata?.provider as string | undefined) ??
        (session.user?.identities?.[0]?.provider as string | undefined) ??
        null

      const callbackMethod = methodFromCallback({
        provider,
        via: searchParams.get("via"),
        marker: searchParams.get(AUTH_METHOD_PARAM),
      })

      setSessionTokens({ accessToken: session.access_token, refreshToken: session.refresh_token })
      // The device remembers the PERSON, not just the method — this callback is
      // the only path that ever sees a name and a face, so it is the only place
      // they can be recorded.
      rememberAuth(
        callbackMethod,
        session.user?.email ?? null,
        identityFromUserMetadata(session.user?.user_metadata),
      )

      // Route the instant auth is in hand. `created_at` and `email_confirmed_at`
      // live on the session user already — no extra getUser() round-trip needed
      // to tell a brand-new signup (OAuth or delayed inbox confirmation) from a
      // returning login. Everything else is best-effort and runs AFTER the redirect.
      const firstSignup = isFirstSignupCallback({
        createdAt: session.user?.created_at ?? null,
        emailConfirmedAt: session.user?.email_confirmed_at ?? null,
      })
        ? "1"
        : "0"
      const telemetryMethod: SignupMethod =
        callbackMethod === "partner" ? "magic_link" : callbackMethod
      // Returning users land on /market (Live = the primary daily surface);
      // brand-new signups still run the first-run onboarding stepper.
      routeOnce(postAuthDestination({
        firstSignup: firstSignup === "1",
        hasPendingAnonCv: hasPendingAnonCvClaim(),
        hasPendingJobSave: hasPendingJobSaveClaim(),
        recruiterReturning: hasRecruiterReturn(),
        accountDeletionReturn: hasAccountDeletionReturn(),
        internshipRoleReturn: readInternshipRoleReturn(),
        pendingExtensionConnect: readPendingExtensionConnect(),
        // Present on the connect screen's Google return and on the emailed
        // fallback. Both are a consent completion, not a daily return.
        completingPartnerLink: Boolean(searchParams.get("link_partner")),
      }))

      backgroundPostSignin(session, provider, telemetryMethod, firstSignup)
    }

    const { data: { subscription } } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === "SIGNED_IN" && session) finish(session)
    })

    // The constructor initializes automatically, but calling initialize again
    // returns the same promise and exposes callback errors that were previously
    // swallowed. That keeps an expired or invalid link from masquerading as a
    // request to sign in again.
    supabase.auth.initialize()
      .then(({ error }) => {
        if (error) failOnce(authCallbackFailure(error))
      })
      .catch(() => failOnce("failed"))

    supabase.auth.getSession()
      .then(({ data: { session }, error }) => {
        if (session) finish(session)
        else if (error) failOnce(authCallbackFailure(error))
      })
      .catch(() => failOnce("failed"))

    // Safety net: a callback that produced neither a session nor a classified
    // auth error is still a failed handoff. Keep it on the callback surface so
    // it cannot look as if Myro deliberately asked the partner user to log in.
    const noSignInTimeout = setTimeout(() => {
      failOnce("failed")
    }, 6000)

    return () => {
      subscription.unsubscribe()
      clearTimeout(noSignInTimeout)
    }
  }, [router, searchParams])

  if (failure) {
    const expired = failure === "expired"
    return (
      <AuthPageShell title={expired ? "This link has expired" : "Sign-in didn’t finish"}>
        <p style={{ fontSize: "var(--tm-fs-body)", lineHeight: 1.55, color: "var(--tm-text-muted)" }}>
          {expired ? "Open Myro again from where you started." : "Go back and try again."}
        </p>
      </AuthPageShell>
    )
  }

  // Destination-shaped skeleton — same visual language as /market (or carried
  // intent) so OAuth never paints a full-screen accent field before the app shell.
  return <PostAuthHandoffSkeleton />
}

export default function AuthCallbackPage() {
  return (
    <Suspense fallback={<AuthRouteSkeleton />}>
      <CallbackInner />
    </Suspense>
  )
}
