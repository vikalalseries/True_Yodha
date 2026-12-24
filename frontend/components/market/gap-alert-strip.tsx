"use client"

import Link from "next/link"
import { ArrowRight } from "lucide-react"
import type { ReactNode } from "react"
import type { MatchSkillDemandItem } from "@/lib/api"
import type { GapAlert } from "@/lib/hooks/use-gap-alert"
import "./gap-alert-strip.css"
import { prepHref } from "@/lib/prep-href"

function GapAlertBanner({
  skill,
  headline,
  subline,
  showRolesLink = true,
}: {
  skill: string
  headline: ReactNode
  subline: string
  showRolesLink?: boolean
}) {
  const skillParam = encodeURIComponent(skill)
  return (
    <div className="gap-alert" role="status">
      <span className="gap-alert-dot" aria-hidden />
      <p className="gap-alert-copy">
        <strong>{headline}</strong>{" "}
        <span className="gap-alert-sub">— {subline}</span>
      </p>
      <div className="gap-alert-actions">
        {showRolesLink ? (
          <Link href={`/market?skill=${skillParam}`} className="gap-alert-link">
            See the roles
          </Link>
        ) : null}
        <Link href={prepHref({ skill })} className="gap-alert-cta">
          Practice {skill} <ArrowRight size={14} aria-hidden />
        </Link>
      </div>
    </div>
  )
}

/**
 * The /intel gap-alert strip (Signal Thread 1a Zone 3). Renders only when a
 * followed company posted new roles this week for the user's closest-to-next-
 * level skill — otherwise nothing (design-over-words). Every number is real
 * (new_roles this week from the gap-signal endpoint); the copy states the fact,
 * then points to the two next moves: see the roles, or practice the skill.
 */
export function GapAlertStrip({ alert }: { alert: GapAlert | null }) {
  if (!alert) return null
  return (
    <GapAlertBanner
      skill={alert.skill}
      headline={`${alert.company} posted ${alert.newRoles} new ${alert.skill} role${alert.newRoles === 1 ? "" : "s"} this week`}
      subline="the skill closest to your next level."
    />
  )
}

/**
 * The /market skill-gap alert (spec #80 W3). Renders the top demanded skill
 * across the user's matches where `have` is false; no such row, no card.
 * Shares the single `.gap-alert` strip seam with `/intel`.
 */
export function MatchSkillGapAlert({
  demand,
  totalMatches,
  activeSkill,
}: {
  demand?: MatchSkillDemandItem[]
  totalMatches: number
  activeSkill?: string | null
}) {
  if (!demand || demand.length === 0 || totalMatches <= 0) return null
  const topGap = demand.find((item) => !item.have)
  if (!topGap) return null
  const matchCount = Math.min(topGap.jobs, totalMatches)
  if (matchCount <= 0) return null
  const alreadyFiltered =
    !!activeSkill && activeSkill.trim().toLowerCase() === topGap.skill.trim().toLowerCase()
  return (
    <GapAlertBanner
      skill={topGap.skill}
      headline={`${topGap.skill} appears in ${matchCount} of your ${totalMatches} ${totalMatches === 1 ? "match" : "matches"}`}
      subline="closing this gap unlocks more roles."
      showRolesLink={!alreadyFiltered}
    />
  )
}
