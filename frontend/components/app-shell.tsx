"use client"

import { usePathname } from "next/navigation"

import { XpExplainerModal } from "@/components/xp/xp-explainer-modal"
import { AuthedTopStrip } from "@/components/shell/authed-top-strip"
import { LeftMenu } from "@/components/shell/left-menu"
import { useNavUnlocks } from "@/lib/hooks/use-nav-unlocks"
import { FeedbackHub } from "@/components/feedback"
import { MentorPanel } from "@/components/myro/mentor-panel"
import { AuthRouteSkeleton } from "@/components/loading/auth-route-skeleton"
import { skeletonForPath } from "@/components/loading/page-skeletons"
import { isJobsEntry } from "@/lib/platform/cold-open"
import { isAndroidApp } from "@/lib/platform/app-shell"
import { useShellModel } from "@/lib/shell/use-shell-model"
import { usePendingJobSaveClaim } from "@/lib/hooks/use-pending-job-save-claim"
import {
  MobileBottomNav,
  MobileTopBar,
  MobileUIProvider,
  PracticeSheet,
  AppShellSkeleton,
  useViewport,
} from "@/mobile"

export type { SidebarProfile } from "@/lib/shell/contract"

/**
 * AppShell — the platform-shell SEAM (ADR-0010). Picks the chrome adapter for
 * the current surface and mounts the shared overlays. All shared state lives in
 * useShellModel; the web chrome lives in <AuthedTopStrip> (components/shell), the
 * mobile chrome in <MobileTopBar>/<MobileBottomNav> (mobile/shell). Neither
 * adapter imports the other.
 *
 * Visibility is intentionally CSS-driven (web chrome JS-gated on isDesktop,
 * mobile bars hidden by @media): useViewport resolves to mobile on first paint,
 * so swapping to JS-only mounting would flash the wrong chrome. The native APK
 * reuses useShellModel + the mobile chrome, never this file.
 */

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const { isDesktop } = useViewport()
  const m = useShellModel()
  const nav = useNavUnlocks()

  // Replay a job saved while logged out (Exception 2). Mounted on the shell, not
  // on /collections, because postAuthDestination only lands there when the job
  // save is the TOP intent — an anon CV outranks it, so a user who dropped a CV
  // and saved a role in the same session lands on /cv and would otherwise never
  // consume the stash. The replay is idempotent and clears its own stash.
  usePendingJobSaveClaim(m.token)

  // Auth bootstrap window — before chrome/profile can render. Chrome skeleton
  // + the destination page skeleton in one frame, so the load does not grow
  // bars around a page that already painted, then paint that page again.
  //
  // Gate on token too: when bootstrap finished with no session (ready && !token)
  // useAuth has fired the login redirect. Holding the skeleton during that
  // window stops authed children rendering token-less (Backlog #16 — a
  // logged-out visitor landed on a blank /tracker).
  //
  // Jobs inside the app is the exception. A cold open has already left for
  // /signup before paint. Once we know there is still no session, hold the
  // signup shape — never the jobs skeleton — while that redirect finishes.
  if (m.ready && !m.token && isAndroidApp() && isJobsEntry(pathname)) {
    return <AuthRouteSkeleton />
  }
  if (!m.ready || !m.token) {
    return <AppShellSkeleton>{skeletonForPath(pathname)}</AppShellSkeleton>
  }

  return (
    <MobileUIProvider>
    <div className="tm-page-canvas tm-shell-enter tm-frame" style={{ display: "flex", flexDirection: "column", height: "100dvh", width: "100vw", overflow: "hidden", position: "relative" }}>
      {isDesktop && (
        <>
          {/* The ONE logged-in strip — the SAME component the public bar's
              authed branch mounts (components/public/top-nav). AppShell already
              hosts the FeedbackHub below, so the strip doesn't re-mount it. */}
          <AuthedTopStrip model={m} mountFeedbackHub={false} />
          {/* The Loop Bar strip is gone (unified-structure S1): the loop lives in
              the nav itself — journey-ordered tabs + live counts + score chip. */}
        </>
      )}

      <MobileTopBar />

      <div className="tm-frame-body">
        {isDesktop && <LeftMenu token={m.token} nav={nav} />}

        <main style={{ flex: 1, minWidth: 0, overflow: "hidden", display: "flex", flexDirection: "column", position: "relative", zIndex: 2 }}>
          <div className="tm-page-enter tm-main-scroll" style={{ flex: 1, overflowY: "auto", overflowX: "hidden" }}>
            {children}
          </div>
        </main>
      </div>

      <MobileBottomNav />

      {/* Practice sheet (top-bar bolt) — mobile-only, gated on open state. */}
      {!isDesktop && <PracticeSheet />}

      <MentorPanel token={m.token} />

      <XpExplainerModal open={m.xpModalOpen} onClose={() => m.setXPModalOpen(false)} balance={m.xpBalance} />

      {/* Feedback is no longer a floating FAB — it lives in the avatar menu
          (AuthedTopStrip) + mobile drawer, opened via openFeedbackHub(). The Hub
          modal itself stays mounted here as the single event-driven surface. */}
      <FeedbackHub
        open={m.feedbackHubOpen}
        onClose={() => m.setFeedbackHubOpen(false)}
        defaultCategory={m.feedbackHubCategory}
        defaultTab={m.feedbackHubTab}
        showHistory={!!m.token}
        showContext
        userName={m.profile.full_name}
        userEmail={m.profile.email}
      />
    </div>
    </MobileUIProvider>
  )
}
