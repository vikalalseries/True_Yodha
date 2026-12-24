"use client"

import { Fragment, useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import Link from "next/link"
import { Coins } from "lucide-react"

import { formatCount } from "@/lib/format"
import { useNavUnlocks } from "@/lib/hooks/use-nav-unlocks"
import { useShellModel, type ShellModel } from "@/lib/shell/use-shell-model"
import { MyroLogo } from "@/components/myro-logo"
import { TopbarNav, NavContentCluster } from "@/components/nav/topbar-nav"
import { CONTENT_NAV } from "@/lib/nav-items"
import { NotificationBell } from "@/components/nav/notification-bell"
import { MentorButton, MentorPanel } from "@/components/myro/mentor-panel"
import { SettingsModal, type Tab as SettingsTab } from "@/components/settings-modal"
import { MyrologyOptInPrompt } from "@/components/myrology-optin-prompt"
import { ThemeControl } from "@/components/ui/theme-control"
import { Button } from "@/components/ui/button"
import { AccountLegalLinks } from "@/components/shell/account-legal-links"
import { ThemeToggle } from "@/components/shell/theme-toggle"
import { TopSearch } from "@/components/shell/top-search"
import { BackgroundWorkStrip } from "@/components/shell/background-work-strip"
import { useIsAndroidApp } from "@/lib/platform/use-android-app"
import { FeedbackHub, openFeedbackHub, type FeedbackCategory } from "@/components/feedback"
import { Skeleton } from "@/components/ui/skeleton"
import { accountInitials, firstNameOf } from "@/lib/account-initials"
import {
  MobileBottomNav,
  MobileTopBar,
  MobileUIProvider,
  PracticeSheet,
  useViewport,
} from "@/mobile"

/**
 * AuthedTopStrip — the ONE logged-in top strip (ADR-0010). The app shell AND the
 * public bar's authed branch mount this SAME component, so a signed-in user sees
 * the identical strip on every surface (marketing + app) — one app, no drift.
 * The old split (app shell had score/bell/avatar; the public authed bar had a
 * bare "Go to app →") is retired here.
 *
 * Self-contained: the tabs (NavContentCluster + TopbarNav) self-derive active +
 * the CV→Prep split + journey counts from the route, so the two navs cannot
 * diverge again. The account-menu flows (settings, myrology, sign-out) mount
 * their own dialogs. The one cross-cutting overlay is the FeedbackHub: the app
 * shell already mounts it, so it passes `mountFeedbackHub={false}`; the public
 * standalone passes it true (no AppShell to host it).
 *
 * `model` is threaded in on app routes (AppShell already holds it — no double
 * useShellModel); AuthedTopStripStandalone sources its own for public routes.
 */

const FEEDBACK_QUICK_ACTIONS: {
  id: string; category: FeedbackCategory; icon: string; label: string; color: string; bg: string
}[] = [
  { id: "bug",    category: "bug",  icon: "⚠",  label: "Report a bug",       color: "var(--tm-warning)", bg: "var(--tm-warning-wash)" },
  { id: "praise", category: "idea", icon: "◎",  label: "Feedback and ideas", color: "var(--tm-success)",  bg: "var(--tm-success-wash)" },
]

// The old /myro "Welcome to Myro" hub is retired as the logo target (logo now
// drops the user in their feed). Its "About us" card lives here now, pointed at
// /tokens — the single page carrying everything about Myro (product + coins).
// Newsletter keeps its first-class home (a tab desktop / Profile mobile), so
// it is not re-listed here.
const LEARN_LINKS = [
  { href: "/tokens", label: "About us" },
  // /mission rendered the mission statement and nothing linked to it — the one
  // page in this group that had no door (reach gate, 2026-09-13).
  { href: "/mission", label: "Our mission" },
  // CONTENT_NAV (Intel/Newsletter/Ghost Job Index/Hiring by Sector) — globals.css
  // hides .tm-nav-content-cluster below 1080px on the claim that the account
  // menu is the fallback door. It wasn't wired here, so a signed-in desktop
  // user 768–1080px wide had no way to reach any of the four (reach gate).
  ...CONTENT_NAV.map((item) => ({ href: item.href, label: item.label })),
] as const

interface AuthedTopStripProps {
  model: ShellModel
  /** Mount the shared FeedbackHub. False on app routes (AppShell hosts it);
   *  true on public routes where nothing else does. */
  mountFeedbackHub?: boolean
}

export function AuthedTopStrip({ model, mountFeedbackHub = false }: AuthedTopStripProps) {
  const router = useRouter()
  const nav = useNavUnlocks()
  const { profile, profileLoading, signOut } = model
  const [menuOpen, setMenuOpen] = useState(false)
  const [showSettings, setShowSettings] = useState(false)
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("Account")
  const [myroPromptOpen, setMyroPromptOpen] = useState(false)
  const [signOutConfirm, setSignOutConfirm] = useState(false)
  const inApp = useIsAndroidApp()
  const fullName = profile?.full_name ?? null

  useEffect(() => {
    const h = (e: Event) => {
      const tab = (e as CustomEvent<{ tab?: string }>).detail?.tab
      if (tab) setSettingsTab(tab as SettingsTab)
      setShowSettings(true)
    }
    document.addEventListener("tm:open-settings", h)
    return () => document.removeEventListener("tm:open-settings", h)
  }, [])

  return (
    <>
      <header className="tm-app-topbar" aria-label="App navigation">
        {/* Brand — aperture + Myro wordmark. Logo → the feed (the one home;
            LinkedIn/X pattern). The old "beta" pill is gone. */}
        <Link href="/market" className="tm-topbar-brand" aria-label="Myro — home">
          <MyroLogo size={26} priority />
          <span className="tm-topbar-wordmark">Myro</span>
        </Link>

        {/* Browse cluster (Intel / Newsletter) — hugs the logo, left of the tabs */}
        <NavContentCluster nav={nav} />

        {/* Progressive-disclosure nav (grows as surfaces are earned) */}
        <TopbarNav nav={nav} />

        {/* The public bar has no app page to take Ctrl K from, so only app routes listen. */}
        <TopSearch token={model.token} hotkey={!mountFeedbackHub} />

        {/* Right cluster */}
        <div className="tm-topbar-right">
          {/* The NEXT pill and the score left the bar (#73 One Home): the left
              rail of /market carries both, beside the feed they act on. */}
          <MentorButton token={model.token} firstName={firstNameOf(fullName)} />
          <ThemeToggle />
          {/* Fresh-match notifications (Backlog #36) */}
          <NotificationBell />

          {/* Avatar */}
          <div style={{ position: "relative" }}>
            {(() => {
              const initials = accountInitials(fullName, profile?.email)
              return (
                <button
                  onClick={() => setMenuOpen((o) => !o)}
                  className="tm-topbar-avatar"
                  data-open={menuOpen}
                  aria-label={initials ? `Account menu (${initials})` : "Account menu"}
                  aria-expanded={menuOpen}
                >
                  {initials ??
                    (profileLoading
                      ? <Skeleton style={{ width: "100%", height: "100%", borderRadius: "50%" }} />
                      : "?")}
                </button>
              )
            })()}
            {menuOpen && (
              <>
                <div style={{ position: "fixed", inset: 0, zIndex: 29 }} onClick={() => setMenuOpen(false)} />
                <div className="tm-topbar-menu">
                  <div className="tm-topbar-menu-user">
                    <div style={{ fontSize: "var(--tm-fs-body)", fontWeight: 600, color: "var(--tm-text)" }}>{fullName ?? "My Account"}</div>
                    <div style={{ fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-faint)", marginTop: 2 }}>{profile?.email ?? ""}</div>
                  </div>
                  <Link
                    href="/coins"
                    onClick={() => setMenuOpen(false)}
                    className="tm-topbar-menu-item tm-topbar-menu-balance"
                    aria-label={`Myro Coins balance: ${formatCount(model.xpBalance)}. View coin history`}
                  >
                    <Coins size={15} strokeWidth={1.5} aria-hidden className="tm-topbar-menu-balance-icon" />
                    <span className="tm-topbar-menu-balance-label">Myro Coins</span>
                    <span className="tm-topbar-menu-balance-value">{formatCount(model.xpBalance)}</span>
                  </Link>
                  <div className="tm-topbar-menu-divider" />
                  {FEEDBACK_QUICK_ACTIONS.map((a) => (
                    <Fragment key={a.id}>
                      <button
                        onClick={() => { openFeedbackHub({ category: a.category }); setMenuOpen(false) }}
                        className="tm-topbar-menu-item"
                        onMouseEnter={(e) => { e.currentTarget.style.background = a.bg; e.currentTarget.style.borderColor = a.color }}
                        onMouseLeave={(e) => { e.currentTarget.style.background = "transparent"; e.currentTarget.style.borderColor = "transparent" }}
                      >
                        <span style={{ fontSize: "var(--tm-fs-body)", color: a.color, minWidth: 18, textAlign: "center" }}>{a.icon}</span>
                        <span style={{ fontSize: "var(--tm-fs-body)", color: "var(--tm-interactive-rest)" }}>{a.label}</span>
                      </button>
                      {/* Myrology sits in the old "Suggest an idea" slot (after Report a bug). */}
                      {a.id === "bug" && !inApp && (
                        <button
                          onClick={() => {
                            setMenuOpen(false)
                            if (nav.ctx.myrologyInterested) router.push("/myrology")
                            else setMyroPromptOpen(true)
                          }}
                          className="tm-topbar-menu-item"
                          onMouseEnter={(e) => { e.currentTarget.style.background = "var(--tm-int-bg-wash)"; e.currentTarget.style.borderColor = "var(--tm-interactive)" }}
                          onMouseLeave={(e) => { e.currentTarget.style.background = "transparent"; e.currentTarget.style.borderColor = "transparent" }}
                        >
                          <span style={{ fontSize: "var(--tm-fs-body)", color: "var(--tm-interactive)", minWidth: 18, textAlign: "center" }}>✦</span>
                          <span style={{ fontSize: "var(--tm-fs-body)", color: "var(--tm-interactive-rest)" }}>Myrology</span>
                        </button>
                      )}
                    </Fragment>
                  ))}
                  <div className="tm-topbar-menu-divider" />
                  <div style={{ padding: "6px 10px 8px" }}>
                    <ThemeControl fluid />
                  </div>
                  {/* Learn — the retired /myro hub's reference cards find their home
                      here, with the other secondary/reference links. */}
                  <div className="tm-topbar-menu-divider" />
                  {LEARN_LINKS.map((l) => (
                    <Link
                      key={l.href}
                      href={l.href}
                      onClick={() => setMenuOpen(false)}
                      className="tm-topbar-menu-item"
                      onMouseEnter={(e) => { e.currentTarget.style.background = "rgba(255,255,255,0.04)" }}
                      onMouseLeave={(e) => { e.currentTarget.style.background = "transparent" }}
                    >
                      <span style={{ fontSize: "var(--tm-fs-body)", color: "var(--tm-text-faint)", minWidth: 18 }}>·</span>
                      <span style={{ fontSize: "var(--tm-fs-body)", color: "var(--tm-interactive-rest)" }}>{l.label}</span>
                    </Link>
                  ))}
                  {/* Account actions close the menu. Settings, then Sign out, sit
                      under the reference links the way Claude pins them to the
                      bottom of the account menu. The legal line stays the footer. */}
                  <div className="tm-topbar-menu-divider" />
                  {[
                    { id: "settings", icon: "⚙", label: "Settings",  color: "var(--tm-interactive-rest)", hoverBg: "rgba(255,255,255,0.04)" },
                    { id: "signout",  icon: "→", label: "Sign out",   color: "rgba(255,145,145,0.95)", hoverBg: "rgba(255,80,80,0.08)"   },
                  ].map((a) => (
                    <button
                      key={a.id}
                      onClick={() => { setMenuOpen(false); if (a.id === "settings") { setSettingsTab("Account"); setShowSettings(true) } if (a.id === "signout") setSignOutConfirm(true) }}
                      className="tm-topbar-menu-item"
                      onMouseEnter={(e) => { e.currentTarget.style.background = a.hoverBg }}
                      onMouseLeave={(e) => { e.currentTarget.style.background = "transparent" }}
                    >
                      <span style={{ fontSize: "var(--tm-fs-body)", color: a.color, minWidth: 18 }}>{a.icon}</span>
                      <span style={{ fontSize: "var(--tm-fs-body)", color: a.color }}>{a.label}</span>
                    </button>
                  ))}
                  <div className="tm-topbar-menu-divider" />
                  <AccountLegalLinks />
                </div>
              </>
            )}
          </div>
        </div>
      </header>
      <BackgroundWorkStrip variant="desktop" />

      {showSettings && <SettingsModal open={showSettings} onClose={() => setShowSettings(false)} profile={profile} profileLoading={profileLoading} initialTab={settingsTab} />}
      <MyrologyOptInPrompt
        open={myroPromptOpen}
        onClose={() => setMyroPromptOpen(false)}
        onConfirmed={() => router.push("/myrology")}
      />

      {mountFeedbackHub && (
        <FeedbackHub
          open={model.feedbackHubOpen}
          onClose={() => model.setFeedbackHubOpen(false)}
          defaultCategory={model.feedbackHubCategory}
          defaultTab={model.feedbackHubTab}
          showHistory={!!model.token}
          showContext
          userName={profile.full_name}
          userEmail={profile.email}
        />
      )}

      {signOutConfirm && (
        <div style={{ position: "fixed", inset: 0, zIndex: 300, display: "flex", alignItems: "center", justifyContent: "center" }} onClick={() => setSignOutConfirm(false)}>
          <div style={{ position: "absolute", inset: 0, background: "var(--tm-scrim)", backdropFilter: "blur(10px)" }} />
          <div style={{ position: "relative", background: "var(--tm-surface)", border: "1px solid rgba(255,100,100,0.2)", borderRadius: "var(--tm-radius-lg)", padding: "28px", width: 340, zIndex: 1, textAlign: "center" }} onClick={(e) => e.stopPropagation()}>
            <div style={{ fontSize: "var(--tm-fs-display)", marginBottom: 12, color: "var(--tm-text-muted)" }}>→</div>
            <div style={{ fontSize: "var(--tm-fs-heading)", fontWeight: 600, color: "var(--tm-text)", marginBottom: 6 }}>Sign out?</div>
            <div style={{ fontSize: "var(--tm-fs-body)", color: "var(--tm-text-muted)", marginBottom: 24, lineHeight: 1.6 }}>Your progress is saved. You can sign back in anytime.</div>
            <div style={{ display: "flex", gap: 8 }}>
              <Button variant="neutral" size="md" onClick={() => setSignOutConfirm(false)} style={{ flex: 1 }}>Cancel</Button>
              <Button variant="danger" size="md" onClick={signOut} style={{ flex: 1 }}>Sign out</Button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}

/**
 * Public-route wrapper: sources its own shell model. ONLY mount when a session
 * exists — useShellModel → useAuth redirects to /login on no token, so a
 * logged-out visitor must never reach this (PublicTopNav gates on useSession).
 */
/**
 * The phone half of the standalone strip.
 *
 * A signed-in visitor who opens Newsletter or Myrology from their Profile used
 * to get the full desktop bar on a 375px screen: the Collections, CV and Prep
 * tabs sat 36, 84 and 143px past the right edge, clipped by .tm-topbar-nav's
 * own `overflow: hidden`, so nothing scrolled and nothing threw. The 4-tab bar
 * disappeared at the same time, leaving no way back into the app that wasn't
 * itself cut off.
 *
 * So on a phone the ONE logged-in chrome is the mobile chrome — the same bars
 * AppShell mounts, in the same order, with the same providers. `data-app-chrome`
 * on <html> is how the fixed bars earn their space: public routes scroll the
 * body and have no .tm-main-scroll to carry the padding.
 */
function AuthedPhoneChrome({ model }: { model: ShellModel }) {
  useEffect(() => {
    document.documentElement.dataset.appChrome = "mobile"
    return () => { delete document.documentElement.dataset.appChrome }
  }, [])

  return (
    <MobileUIProvider>
      <MobileTopBar />
      <MobileBottomNav />
      <PracticeSheet />
      <MentorPanel token={model.token} />
      {/* Public routes have no AppShell to host it (same reason the desktop
          standalone passes mountFeedbackHub). */}
      <FeedbackHub
        open={model.feedbackHubOpen}
        onClose={() => model.setFeedbackHubOpen(false)}
        defaultCategory={model.feedbackHubCategory}
        defaultTab={model.feedbackHubTab}
        showHistory={!!model.token}
        showContext
        userName={model.profile.full_name}
        userEmail={model.profile.email}
      />
    </MobileUIProvider>
  )
}

export function AuthedTopStripStandalone() {
  const model = useShellModel()
  const { isDesktop } = useViewport()
  // Same split AppShell makes, for the same reason — mirrored here so the
  // public bar cannot drift back to a desktop-only answer.
  if (!isDesktop) return <AuthedPhoneChrome model={model} />
  return (
    <>
      <AuthedTopStrip model={model} mountFeedbackHub />
      <MentorPanel token={model.token} />
    </>
  )
}
