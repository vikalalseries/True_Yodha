"use client"

import { useState } from "react"
import { ScoreRing } from "@/components/skills/score-ring"
import { ScoreBreakdown } from "@/components/skills/score-breakdown"
import { TargetRolesChips } from "@/components/target-role/target-roles-chips"
import { CompactMoves } from "./compact-moves"
import type { NextBestStep } from "@/lib/onboarding/next-best-steps"
import type { GapSkill } from "@/lib/api"

interface CommandRailProps {
  greeting: string
  /** null for an account with no name: the greeting stands alone. */
  name: string | null
  dateLine: string
  activeTargets: number
  score: number
  change30d?: number | null
  domainScores: Record<string, number>
  gapSkills: GapSkill[]
  moves: NextBestStep[]
}

export function RailGreeting({ greeting, name }: { greeting: string; name: string | null }) {
  return <span className="mc-rail-hi">{greeting}{name && <>, <strong>{name}</strong></>}</span>
}

/**
 * First-drop rail (/market) — the score screen's Command Center, compact. The
 * daily-loop ring was retired here: a new user needs the score-improvement plan,
 * not a habit tracker. Order = how am I → why → what next:
 *   1. ScoreRing — tap unfolds the personal breakdown in place (T2-3)
 *   2. Per-role Readiness — editable at point of use
 *   3. Three ranked moves — terse, one accent, all clickable (CompactMoves)
 * Mirrors SkillIntelHeader so the two score surfaces stay one product.
 */
export function CommandRail({
  greeting, name, dateLine, activeTargets, score, change30d, domainScores, gapSkills, moves,
}: CommandRailProps) {
  const [open, setOpen] = useState(false)
  const canExplain = score > 0 && Object.keys(domainScores).length > 0
  // "active targets" read as a third unexplained number beside the feed's
  // "N roles", and "target" already means target role / location elsewhere.
  // This counts the jobs the person is tracking (saved + applied +
  // interviewing); Collections, the surface it used to name, is a set of tabs
  // on One Home now (#73).
  const targets = `${activeTargets} tracked`

  return (
    <div className="mc-rail cmd-rail">
      <div className="mc-rail-meta">
        <RailGreeting greeting={greeting} name={name} />
        <span className="mc-rail-sub">{dateLine} <span className="sep">·</span> {targets}</span>
      </div>

      <ScoreRing
        score={score}
        change30d={change30d}
        onExpand={canExplain ? () => setOpen((o) => !o) : undefined}
        expanded={open}
        controls="rail-score-breakdown"
      />

      {canExplain && open && (
        <ScoreBreakdown
          id="rail-score-breakdown"
          score={score}
          domainScores={domainScores}
          gapSkills={gapSkills}
        />
      )}

      {/* Score is CV-intrinsic; roles show per-role Readiness %, editable here. */}
      <div className="cmd-rail-role">
        <TargetRolesChips editable showReadiness />
      </div>

      <CompactMoves steps={moves} />
    </div>
  )
}
