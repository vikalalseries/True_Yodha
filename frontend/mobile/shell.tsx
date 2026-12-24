"use client"

import { Suspense, useEffect, useState } from "react"
import Link from "next/link"
import { usePathname, useSearchParams } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { Skeleton } from "@/components/ui/skeleton"
// The mobile design system travels WITH the chrome that uses it, not with the
// app shell. It used to be imported by components/app-shell.tsx alone, so a
// signed-in visitor on a public route got .mm-root markup with no --mm-*
// declared: the top bar's Practice and avatar buttons lost their fill and
// border to `background: var(--mm-card)` resolving to nothing. Anything that
// mounts these bars now brings their tokens.
import "./redesign/redesign.css"
import { SettingsModal, type Tab as SettingsTab } from "@/components/settings-modal"
import { MyroLogo } from "@/components/myro-logo"
import { NotificationBell } from "@/components/nav/notification-bell"
import { BackgroundWorkStrip } from "@/components/shell/background-work-strip"
import { ThemeToggle } from "@/components/shell/theme-toggle"
import { TopSearch } from "@/components/shell/top-search"
import { parseHomeTab } from "@/lib/collections/home-tabs"
import { MyroMark } from "@/components/myro-mark"
import { useMentorDue } from "@/components/myro/mentor-panel"
import { firstNameOf } from "@/lib/account-initials"
import { mentorConfigured } from "@/lib/mentor"
import { useMentorStore } from "@/store/mentorStore"
import { jobs as jobsApi } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"
import { useShellModel } from "@/lib/shell/use-shell-model"
import { attentionCount } from "@/components/preparations/prep-model"
import { useMobileUI } from "./redesign/mobile-ui"
import { useViewport } from "./provider"

/**
 * Chrome-only shell skeleton. The page skeleton is passed as children so the
 * first paint is ONE frame — bars + the destination page — not a page-shaped
 * load that then grows chrome, then a second page-shaped load.
 *
 * Desktop and mobile bars both live here; CSS hides the inactive skin
 * (same contract as the live AppShell).
 */
export function AppShellSkeleton({ children }: { children: React.ReactNode }) {
  return (
    <div
      className="tm-page-canvas tm-shell-skeleton"
      style={{ display: "flex", flexDirection: "column", height: "100dvh", width: "100vw", overflow: "hidden" }}
    >
      <div className="tm-app-topbar" style={{ gap: 16 }}>
        <Skeleton style={{ width: 120, height: 28 }} />
        <div style={{ flex: 1, display: "flex", justifyContent: "center", gap: 8 }}>
          {[72, 64, 96, 56, 80, 64].map((w, i) => (
            <Skeleton key={`${i}-${w}`} style={{ width: w, height: 32, borderRadius: 8 }} />
          ))}
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <Skeleton style={{ width: 80, height: 32, borderRadius: 8 }} />
          <Skeleton style={{ width: 34, height: 34, borderRadius: "50%" }} />
        </div>
      </div>

      <header className="tm-mobile-topbar" style={{ background: "var(--tm-surface)" }}>
        <Skeleton style={{ width: 72, height: 24 }} />
        <Skeleton style={{ width: 34, height: 34, borderRadius: 10 }} />
      </header>

      <main style={{ flex: 1, overflow: "hidden", display: "flex", flexDirection: "column" }}>
        <div className="tm-main-scroll" style={{ flex: 1, overflowY: "auto", overflowX: "hidden" }}>
          {children}
        </div>
      </main>

      <nav className="tm-mobile-bottomnav" style={{ background: "var(--tm-surface)" }}>
        {[0, 1, 2, 3, 4].map((i) => (
          <div key={i} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", gap: 5 }}>
            <Skeleton style={{ width: 22, height: 22 }} />
            <Skeleton style={{ width: 34, height: 9 }} />
          </div>
        ))}
      </nav>
    </div>
  )
}

/* ── Bottom-nav icons (ported to the dot from the handoff) ─────────────────── */
type TabIcon = "jobs" | "collections" | "cv" | "prep"

function NavIcon({ name }: { name: TabIcon }) {
  const c = {
    width: 22, height: 22, viewBox: "0 0 24 24", fill: "none",
    stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const,
  }
  if (name === "jobs") {
    return <svg {...c} aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="m15.5 8.5-2.2 4.8-4.8 2.2 2.2-4.8 4.8-2.2Z" /></svg>
  }
  if (name === "collections") {
    return <svg {...c} aria-hidden="true"><path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1Z" /></svg>
  }
  if (name === "cv") {
    return <svg {...c} aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" /><path d="M14 3v5h5M9 13h6M9 17h4" /></svg>
  }
  // prep — interview mic
  return <svg {...c} aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
}

// Collections is a phone tab again (#80 §7): a shortcut to the Saved, Tailored
// and Applied tabs of Jobs. /collections picks which one. Profile is the avatar.
const TABS: { key: TabIcon; label: string; href: string }[] = [
  { key: "jobs", label: "Jobs", href: "/market" },
  { key: "collections", label: "Collections", href: "/collections" },
  { key: "cv", label: "CV", href: "/cv" },
  { key: "prep", label: "Preparation", href: "/preparations" },
]

/** The tab a page belongs to. `homeTab` is `?tab=` on /market. */
export function activeTab(pathname: string, homeTab: string | null): TabIcon | null {
  if (pathname.startsWith("/collections")) return "collections"
  if (pathname.startsWith("/market")) return parseHomeTab(homeTab) === "picked" ? "jobs" : "collections"
  if (pathname.startsWith("/cv")) return "cv"
  if (pathname.startsWith("/preparations")) return "prep"
  return null
}

function TabBadge({ n }: { n: number }) {
  if (n === 0) return null
  return (
    <span
      style={{
        position: "absolute", top: -3, right: -9, minWidth: 15, height: 15, borderRadius: 10,
        background: "var(--mm-accent)", color: "var(--mm-accent-fg)",
        fontSize: "var(--tm-fs-caption)", fontWeight: 600, display: "flex", alignItems: "center", justifyContent: "center",
        padding: "0 4px", fontVariantNumeric: "tabular-nums",
      }}
    >
      {n > 9 ? "9+" : n}
    </span>
  )
}

/** Journey badges on the mobile tabs — passive like desktop. Prep earns and
 *  seeds this cache; global chrome never creates a DB read. */
function useTabBadges() {
  const { token } = useAuth()
  const { data } = useQuery({
    queryKey: dataKeys.applications(),
    queryFn: () => jobsApi.applications(token!),
    enabled: false,
    staleTime: 60 * 1000,
  })
  const apps = data ?? []
  return {
    prep: attentionCount(apps, new Date()),
  }
}

/**
 * MobileTopBar — the handoff top bar: Myro wordmark (left) + Practice bolt +
 * Profile avatar (right). Profile moved here from the 4th tab when Prep took
 * its slot (unified-structure S3, lock #6) — same pattern as every consumer app.
 */
export function MobileTopBar() {
  const { openPractice } = useMobileUI()
  // This bar is mounted unconditionally (visibility is CSS-driven — see the
  // AppShell comment) so it stays in the DOM even on desktop, hidden by
  // @media. That's harmless for the visual chrome, but a document-level event
  // listener + a body-portaled modal aren't CSS-scoped: on desktop this bar
  // and <AuthedTopStrip> BOTH used to catch `tm:open-settings` and BOTH opened
  // their own <SettingsModal> (this one with a hardcoded null profile), so two
  // dialogs stacked and closing the top one revealed a second one underneath.
  // Gate the side effect on real mobile viewport so only one instance is ever
  // live at a time.
  const { isDesktop } = useViewport()
  const { token, profile, profileLoading } = useShellModel()

  // Canonical "open settings" trigger — any surface dispatches `tm:open-settings`.
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("Account")
  useEffect(() => {
    if (isDesktop) return
    const h = (e: Event) => {
      const tab = (e as CustomEvent<{ tab?: string }>).detail?.tab
      if (tab) setSettingsTab(tab as SettingsTab)
      setSettingsOpen(true)
    }
    document.addEventListener("tm:open-settings", h)
    return () => document.removeEventListener("tm:open-settings", h)
  }, [isDesktop])

  return (
    <>
    <header className="tm-mobile-topbar mm-root" style={{ alignItems: "center", background: "var(--mm-bg)", borderBottom: "1px solid var(--tm-border-faint)" }}>
      <Link href="/market" style={{ display: "flex", alignItems: "center", gap: 8, textDecoration: "none", minWidth: 0 }}>
        <MyroLogo size={24} decorative priority />
        <span style={{ fontSize: "var(--tm-fs-heading)", fontWeight: 600, letterSpacing: "-0.02em", color: "var(--mm-text)" }}>Myro</span>
      </Link>
      <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
        <TopSearch token={token} />
        <ThemeToggle />
        {/* Fresh-match notifications (Backlog #36) */}
        <NotificationBell />
        <button
          onClick={openPractice}
          aria-label="Practice"
          className="mm-press-sm"
          style={{
            position: "relative", width: 34, height: 34, borderRadius: 10,
            border: "1px solid var(--mm-border)", background: "var(--mm-card)", color: "var(--mm-text-3)",
            display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer",
          }}
        >
          <svg width={17} height={17} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round">
            <path d="M13 2 4.5 13.5H11L9.8 22 19 10h-6.5L13 2Z" />
          </svg>
          <span style={{ position: "absolute", top: -3, right: -3, width: 8, height: 8, borderRadius: 10, background: "var(--mm-accent)" }} />
        </button>
        {/* Profile — moved up from the retired 4th tab (Prep owns it now). */}
        <Link
          href="/me"
          aria-label="Profile"
          className="mm-press-sm"
          style={{
            width: 34, height: 34, borderRadius: 10,
            border: "1px solid var(--mm-border)", background: "var(--mm-card)", color: "var(--mm-text-3)",
            display: "flex", alignItems: "center", justifyContent: "center", textDecoration: "none",
          }}
        >
          <svg width={17} height={17} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <circle cx="12" cy="8" r="3.6" /><path d="M5 20c1.2-3.4 3.9-5 7-5s5.8 1.6 7 5" />
          </svg>
        </Link>
      </div>
      {!isDesktop && settingsOpen && (
        <SettingsModal
          open={settingsOpen}
          onClose={() => setSettingsOpen(false)}
          profile={profile}
          profileLoading={profileLoading}
          initialTab={settingsTab}
        />
      )}
    </header>
    <BackgroundWorkStrip variant="mobile" />
    </>
  )
}

/** Mentor's tab. It opens over the page you are on, so it is a button, not a link. */
function MentorTab() {
  const { token } = useAuth()
  const { profile } = useShellModel()
  const open = useMentorStore((s) => s.open)
  const toggle = useMentorStore((s) => s.toggle)
  const due = useMentorDue(token)
  if (!mentorConfigured || !token) return null
  const isDue = Boolean(due?.due)
  return (
    <button
      type="button"
      className="mm-press"
      aria-expanded={open}
      aria-controls="myro-mentor"
      aria-label={isDue ? "Mentor — interview question due today" : undefined}
      onClick={() => toggle(token, firstNameOf(profile?.full_name))}
      style={{
        flex: 1, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
        gap: 3, border: 0, background: "none", cursor: "pointer", minHeight: 44,
        color: open ? "var(--mm-accent)" : "var(--mm-dim)",
      }}
    >
      <span style={{ position: "relative", display: "inline-flex" }}>
        <MyroMark size={22} aria-hidden />
        {isDue ? (
          <span
            aria-hidden="true"
            style={{
              position: "absolute", top: -2, right: -4, width: 7, height: 7, borderRadius: "50%",
              background: "var(--mm-accent)", border: "1.5px solid var(--mm-bg)",
            }}
          />
        ) : null}
      </span>
      <span style={{ fontSize: "var(--tm-fs-caption)", fontWeight: 600, letterSpacing: "0.01em" }}>Mentor</span>
    </button>
  )
}

function CurrentTabLinks() {
  return <TabLinks homeTab={useSearchParams().get("tab")} />
}

function TabLinks({ homeTab }: { homeTab: string | null }) {
  const current = activeTab(usePathname(), homeTab)
  const badges = useTabBadges()
  const mentorOpen = useMentorStore((s) => s.open)
  const closeMentor = useMentorStore((s) => s.close)
  return (
    <>
      {TABS.map(tab => {
        // Mentor covers the page, so while it is open it is the active tab.
        const active = !mentorOpen && current === tab.key
        const color = active ? "var(--mm-accent)" : "var(--mm-dim)"
        return (
          <Link
            key={tab.key}
            href={tab.href}
            onClick={closeMentor}
            className="mm-press"
            // Colour alone carries the active tab, which is invisible to a
            // screen reader and to anyone who cannot separate accent from dim.
            aria-current={active ? "page" : undefined}
            style={{
              flex: 1, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
              gap: 3, textDecoration: "none", color, position: "relative", minHeight: 44,
            }}
          >
            <span style={{ position: "relative", display: "inline-flex" }}>
              <NavIcon name={tab.key} />
              {tab.key === "prep" && <TabBadge n={badges.prep} />}
            </span>
            <span style={{ fontSize: "var(--tm-fs-caption)", fontWeight: 600, letterSpacing: "0.01em" }}>{tab.label}</span>
          </Link>
        )
      })}
    </>
  )
}

/**
 * MobileBottomNav — the fixed tab bar (Jobs · Collections · CV · Preparation · Mentor).
 * Handoff: active = accent colour only, no pill; labels are sentence-case.
 * Replaces the old progressive-disclosure nav (full IA swap, mobile only).
 */
export function MobileBottomNav() {
  const closeMentor = useMentorStore((s) => s.close)
  return (
    <nav
      className="tm-mobile-bottomnav mm-root"
      style={{
        // OPAQUE, not translucent. The bar only renders <=768px, and globals.css
        // force-disables backdrop-filter there ("expensive on mobile GPUs") — so
        // a 94%-alpha bar had no blur behind it and simply let page text ghost
        // through as a smudge. Tracks [data-surface] via the token.
        background: "var(--tm-bg)",
        borderTop: "1px solid var(--tm-border-faint)",
        gap: 0,
      }}
    >
      {/* `?tab=` is only known in the browser; the fallback draws the same bar. */}
      <Suspense fallback={<TabLinks homeTab={null} />}>
        <CurrentTabLinks />
      </Suspense>
      <MentorTab />
    </nav>
  )
}
