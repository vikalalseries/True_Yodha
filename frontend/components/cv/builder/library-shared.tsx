/**
 * Shared atoms for the CV Library Atelier layout.
 */
"use client"

import type { ApplicationStatus } from "@/lib/api"

// ── Company color palette (fixed — hash mod 6) ────────────────────
const COMPANY_COLORS = ["#3DBEFF", "#1F8FE0", "#FF5A5F", "#7B41B1", "#0696D7", "#A100FF"]

function companyColor(name: string): string {
  let h = 0
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0
  return COMPANY_COLORS[h % COMPANY_COLORS.length]
}

export function companyInitials(name: string): string {
  return name.slice(0, 2).toUpperCase()
}

// ── Stage meta ────────────────────────────────────────────────────
export const STAGE_META: Record<ApplicationStatus, { label: string; color: string }> = {
  saved:        { label: "Saved",        color: "var(--tm-text-muted)" },
  applied:      { label: "Applied",      color: "var(--tm-info)" },
  interviewing: { label: "Interviewing", color: "var(--tm-interactive)" },
  offer:        { label: "Offer",        color: "var(--tm-success)" },
  ghosted:      { label: "Ghosted",      color: "var(--tm-text-faint)" },
  rejected:     { label: "Rejected",     color: "var(--tm-danger)" },
}

// ── CompanyAvatar ─────────────────────────────────────────────────
export function CompanyAvatar({ name, size = 32 }: { name: string; size?: number }) {
  const color = companyColor(name)
  const initials = companyInitials(name)
  return (
    <div
      className="tm-lib-company-avatar"
      style={{
        width: size, height: size,
        background: `linear-gradient(135deg, ${color}38, ${color}18)`,
        border: `1px solid ${color}55`,
        fontSize: "var(--tm-fs-caption)",
        color: "var(--tm-text)",
      }}
    >
      {initials}
    </div>
  )
}

// ── Pill ──────────────────────────────────────────────────────────
export function Pill({ children, accent = false }: { children: React.ReactNode; accent?: boolean }) {
  return (
    <span className={`tm-lib-pill${accent ? " accent" : ""}`}>{children}</span>
  )
}
