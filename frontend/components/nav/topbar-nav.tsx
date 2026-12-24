"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { jobs as jobsApi } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"
import { Badge } from "@/components/ui/badge"
import { attentionCount } from "@/components/preparations/prep-model"
import { useJourneyCounts } from "@/components/nav/journey-counts"
import type { NavItem } from "@/lib/nav-items"
import type { NavUnlocksVm } from "@/lib/hooks/use-nav-unlocks"

/** Instrument-readout count on a stage tab — quiet mono numeral, state not alert
 *  (the Prep AttentionBadge keeps alert semantics). Hidden at 0 — an empty stage
 *  tab stays quiet; the surface's own empty state does the talking. */
function TabCount({ n }: { n: number | undefined }) {
  if (!n) return null
  return <span className="tm-topbar-count">{n}</span>
}

function AttentionBadge() {
  // "Rooms needing you" (Preparations grill Q8): overdue stage-checks +
  // follow-ups due, computed from the shared applications cache — the pill
  // finally counts something the click resolves.
  const { token } = useAuth()
  const { data } = useQuery({
    queryKey: dataKeys.applications(),
    queryFn: () => jobsApi.applications(token!),
    enabled: false, // passive: Prep/Collections own and seed this read
    staleTime: 60 * 1000,
  })
  const n = attentionCount(data ?? [], new Date())
  if (n === 0) return null
  return (
    <Badge variant="neutral" style={{ marginLeft: 4, fontVariantNumeric: "tabular-nums" }}>
      {n > 9 ? "9+" : n}
    </Badge>
  )
}

export function TopbarNav({ nav }: { nav: NavUnlocksVm }) {
  const pathname = usePathname()
  const counts = useJourneyCounts()

  // Split the merged CV workspace into two sibling tabs — CV and Preparation.
  // Preparation (2026-07-15 grill; renamed from "Prep" 2026-11-22, Shivam) is the
  // post-apply prep surface at its own route; the old /cv?view=active
  // Applications tab redirects there. renderKey disambiguates the two cv slots;
  // the coachmark and NEW pill stay on the primary (CV) slot only so they don't
  // fire twice.
  type RenderItem = NavItem & { renderKey: string }
  const items = nav.visibleDesktop.reduce<RenderItem[]>((acc, item) => {
    if (item.id !== "cv") return [...acc, { ...item, renderKey: item.id }]
    return [
      ...acc,
      { ...item, renderKey: "cv", href: "/cv?view=cv", label: "CV", desc: "Your CV, stories, and score", stalePill: false },
      {
        ...item,
        renderKey: "preparations",
        href: "/preparations",
        label: "Preparation",
        desc: "A room for every job you want",
        stalePill: true,
      },
    ]
  }, [])

  // Journey counts (unified-structure S1): the nav IS the pipeline read.
  const countFor = (r: RenderItem): number | undefined => {
    if (!counts) return undefined
    if (r.renderKey === "cv") return counts.tailored
    if (r.renderKey === "preparations") return counts.liveRooms ?? undefined
    return undefined
  }

  return (
    <nav className="tm-topbar-nav" aria-label="Primary navigation">
      {items.map((item) => {
        const active = item.renderKey === "cv"
          ? pathname === "/cv"
          : item.renderKey === "preparations"
            ? pathname.startsWith("/preparations")
            : pathname.startsWith(item.href)
        return (
          <div key={item.renderKey} className="tm-nav-slot">
            <Link
              href={item.href}
              title={item.desc}
              className={`tm-topbar-link${item.special ? " tm-topbar-link-myrology" : ""}`}
              data-active={active}
              // `data-active` styles the tab; it says nothing to a screen
              // reader. Without aria-current the nav announces five identical
              // links and never which one you are on.
              aria-current={active ? "page" : undefined}
            >
              {item.id === "market" && <span className="tm-nav-live-dot" aria-hidden />}
              {item.special ? `✦ ${item.label}` : item.label}
              <TabCount n={countFor(item)} />
              {item.stalePill && <AttentionBadge />}
            </Link>
          </div>
        )
      })}
    </nav>
  )
}

/**
 * Shared-content cluster (intel-authed grill Q11–13) — Intel / Newsletter /
 * Hiring by Sector persist across login as a secondary, lighter-weight group. Folded into one "Explore" dropdown (2026-09-25) — four-plus text links
 * sitting inline next to the workspace tabs read as clutter the moment a second
 * public-verification surface joined Intel/Newsletter. Rendered in the header
 * right of the logo. Desktop-only (CSS); on mobile they live in the account menu.
 */
export function NavContentCluster({ nav }: { nav: NavUnlocksVm }) {
  const pathname = usePathname()
  const [open, setOpen] = useState(false)
  useEffect(() => { setOpen(false) }, [pathname])
  if (nav.content.length === 0) return null
  const active = nav.content.some((item) => pathname.startsWith(item.href))
  return (
    <div className="tm-nav-content-cluster" aria-label="Browse">
      <div style={{ position: "relative" }}>
        <button
          type="button"
          className="tm-topbar-link tm-topbar-link-content"
          data-active={active}
          aria-expanded={open}
          aria-haspopup="menu"
          onClick={() => setOpen((v) => !v)}
        >
          Explore
          <span aria-hidden style={{ fontSize: "0.7em", opacity: 0.7, marginLeft: 2 }}>{open ? "▴" : "▾"}</span>
        </button>
        {open && (
          <>
            <div style={{ position: "fixed", inset: 0, zIndex: 29 }} onClick={() => setOpen(false)} />
            <div className="tm-topbar-menu tm-topbar-menu--left" role="menu">
              {nav.content.map((item) => {
                const itemActive = pathname.startsWith(item.href)
                return (
                  <Link
                    key={item.id}
                    href={item.href}
                    title={item.desc}
                    role="menuitem"
                    onClick={() => setOpen(false)}
                    className="tm-topbar-menu-item"
                    data-active={itemActive}
                    aria-current={itemActive ? "page" : undefined}
                    style={item.special ? { color: "var(--my-amethyst-rest)" } : undefined}
                  >
                    {item.special ? `✦ ${item.label}` : item.label}
                  </Link>
                )
              })}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
