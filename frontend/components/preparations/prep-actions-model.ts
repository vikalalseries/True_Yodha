/**
 * Prep action deck view-model — pure selectors turning a room's existing
 * skill levels, Finlatics matches, saved jobs, and live feed into the two
 * above-the-fold decisions every user needs on `/preparations`:
 *
 *   1. Upskill Next  — top drillable gap + quick-click skill pills + matched course
 *   2. Ready to Apply — live matching openings (RoleRoom) or direct apply state (JobRoom)
 *
 * Zero network calls, zero fabricated metrics. Both desktop and 375px views read
 * this one model so copy and priorities never drift.
 */
import type { ApplicationResponse, JobFeedItem, LadderRoom, LevelRow } from "@/lib/api"
import type { SkillPathCard } from "@/lib/career-skill-path"
import { roomStage } from "./prep-model"
import type { ShelfRow } from "./training-shelf"

export interface UpskillDrill {
  key: string
  name: string
  held: number
  required: number
  nextLevel: number
  demandText: string | null
}

export interface UpskillChip {
  key: string
  name: string
  nextLevel: number
}

export interface UpskillFocus {
  /** Top drillable skill gap (deepest gap first), or null when none remain. */
  topDrill: UpskillDrill | null
  /** Up to 4 more open skills, one press from their drill. */
  quickPills: UpskillChip[]
  /** Best matched Finlatics course (matched-only; never promotes an unmatched ad). */
  matchedCourse: ShelfRow | null
  /** Up to 2 matched Finlatics courses paired inline with Step 2. */
  inlineCourses: ShelfRow[]
  metCount: number
  drillableCount: number
  allDrillsMet: boolean
}

export interface RoleApplyJob {
  job_id: string
  title: string
  company: string | null
  source_url: string | null
  listing_venue: "career_page" | "myro" | null
  match_score: number | null
  source: "saved_room" | "live_feed"
  has_room: boolean
}

export type RoleSkillMove =
  | { kind: "practice"; label: string; level: number }
  | { kind: "add_cv"; label: string }

export type JobApplyPhase = "apply" | "prep_applied" | "prep_interviewing" | "closed"

export interface JobApplyState {
  phase: JobApplyPhase
  kicker: string
  headline: string
  subline: string
  canApplyNow: boolean
  /** 1-based next incomplete step (1..4) when already applied or interviewing. */
  nextPrepStep: number
}

function normKey(value: string): string {
  return value.trim().toLowerCase()
}

function demandCopy(card: SkillPathCard | undefined): string | null {
  if (!card?.demand || card.demand.band_job_count <= 0) return null
  return `${card.demand.skill_job_count} of ${card.demand.band_job_count} jobs ask for it`
}

/** Pick the #1 upskilling action, remaining quick pills, and matched courses. */
export function pickUpskillFocus(
  levels: readonly LevelRow[],
  training: readonly ShelfRow[],
  cards: readonly SkillPathCard[] = [],
): UpskillFocus {
  const matchedCourses = training.filter((row) => Boolean(row.why))
  const matchedCourse = matchedCourses[0] ?? null
  const inlineCourses = matchedCourses.slice(0, 2)

  const cardByKey = new Map<string, SkillPathCard>()
  for (const card of cards) {
    cardByKey.set(normKey(card.taxonomy_key), card)
    cardByKey.set(normKey(card.display_name), card)
  }

  const drillable = levels.filter((row) => row.has_drill)
  const metCount = drillable.filter((row) => row.held >= row.required).length
  const openDrills = drillable
    .filter((row) => row.held < row.required)
    .sort((a, b) => (b.required - b.held) - (a.required - a.held))

  const lead = openDrills[0] ?? null
  const topDrill: UpskillDrill | null = lead
    ? {
        key: lead.key,
        name: lead.name,
        held: lead.held,
        required: lead.required,
        nextLevel: Math.min(lead.held + 1, lead.required),
        demandText: demandCopy(cardByKey.get(normKey(lead.key)) ?? cardByKey.get(normKey(lead.name))),
      }
    : null

  const quickPills: UpskillChip[] = []
  for (const row of openDrills.slice(1)) {
    if (quickPills.length >= 4) break
    quickPills.push({
      key: row.key,
      name: row.name,
      nextLevel: Math.min(row.held + 1, row.required),
    })
  }

  return {
    topDrill,
    quickPills,
    matchedCourse,
    inlineCourses,
    metCount,
    drillableCount: drillable.length,
    allDrillsMet: drillable.length > 0 && metCount === drillable.length,
  }
}

/** Pick up to `limit` live openings to apply to from the Target-Role room.
 *  Live saved rooms lead (already chosen by the user), filled by active,
 *  non-suspicious, non-Skip live feed openings ranked by match score. */
export function pickRoleApplyJobs(
  apps: readonly ApplicationResponse[],
  feedJobs: readonly JobFeedItem[],
  limit = 3,
): RoleApplyJob[] {
  const trackedIds = new Set(apps.map((app) => app.job_id))
  const savedRooms: RoleApplyJob[] = apps
    .filter((app) => app.status === "saved")
    .sort((a, b) => (b.match_score ?? -1) - (a.match_score ?? -1))
    .map((app) => ({
      job_id: app.job_id,
      title: app.title,
      company: app.company ?? null,
      source_url: app.source_url ?? null,
      listing_venue: app.listing_venue ?? null,
      match_score: typeof app.match_score === "number" ? Math.round(app.match_score) : null,
      source: "saved_room" as const,
      has_room: true,
    }))

  const feedPicks: RoleApplyJob[] = feedJobs
    .filter((job) => {
      if (!job.is_active) return false
      if (trackedIds.has(job.job_id)) return false
      if (job.legitimacy_tier === "suspicious") return false
      if (job.recommendation === "Skip") return false
      return true
    })
    .sort((a, b) => {
      const scoreDiff = (b.match_score ?? -1) - (a.match_score ?? -1)
      if (scoreDiff !== 0) return scoreDiff
      const roleDiff = (b.target_role_match ?? 0) - (a.target_role_match ?? 0)
      if (roleDiff !== 0) return roleDiff
      return (b.matched_skill_count ?? 0) - (a.matched_skill_count ?? 0)
    })
    .map((job) => ({
      job_id: job.job_id,
      title: job.job_title,
      company: job.company_name ?? null,
      source_url: job.source_url ?? null,
      listing_venue: job.listing_venue ?? null,
      match_score: typeof job.match_score === "number" ? Math.round(job.match_score) : null,
      source: "live_feed" as const,
      has_room: false,
    }))

  return [...savedRooms, ...feedPicks].slice(0, limit)
}

/** Direct 1-click move for a Step 1 skill row in the Target-Role room. */
export function roleSkillAction(card: SkillPathCard): RoleSkillMove | null {
  if (card.state === "on_cv") return null
  const held = card.current_level ?? 0
  const required = card.required_level
  if (card.drillable && required != null && held < required) {
    const next = Math.min(held + 1, required)
    return { kind: "practice", label: `Practice L${next}`, level: next }
  }
  return { kind: "add_cv", label: "Add to CV" }
}

/** Right-lane apply & progression guidance for a Job Room. */
export function jobApplyGuidance(
  app: ApplicationResponse,
  room: LadderRoom | undefined,
  hasCvVersion: boolean,
): JobApplyState {
  const stage = roomStage(app.status)
  const company = app.company?.trim() || "this company"
  const nextPrepStep = room?.current_step ?? 1

  if (stage === "closed") {
    return {
      phase: "closed",
      kicker: "CLOSED",
      headline: "Application closed",
      subline: "Your stories and skill levels stay banked for your next role.",
      canApplyNow: false,
      nextPrepStep: 4,
    }
  }

  if (stage === "saved") {
    const cleared = (room?.steps ?? []).filter((s) => s === 2).length
    const headline = cleared >= 2 || hasCvVersion
      ? `Ready to apply at ${company}`
      : `Apply at ${company}`
    const subline = hasCvVersion
      ? "Tailored CV ready. Submit on the company portal and track your status here."
      : "Tailor your CV in one click or apply directly on the company portal."
    return {
      phase: "apply",
      kicker: "READY TO APPLY",
      headline,
      subline,
      canApplyNow: true,
      nextPrepStep,
    }
  }

  if (stage === "interviewing") {
    return {
      phase: "prep_interviewing",
      kicker: "INTERVIEWING",
      headline: `Prepare for ${company}`,
      subline: nextPrepStep === 3
        ? "Rehearse your banked answers before the call."
        : nextPrepStep === 4
          ? "Generate your one-page day-of interview brief."
          : `Continue step ${nextPrepStep} of 4 before your interview.`,
      canApplyNow: false,
      nextPrepStep,
    }
  }

  return {
    phase: "prep_applied",
    kicker: "APPLIED",
    headline: `Applied to ${company}`,
    subline: nextPrepStep >= 3
      ? "Stay sharp while waiting. Rehearse likely interview questions now."
      : `Keep building readiness on step ${nextPrepStep} of 4 while waiting for a callback.`,
    canApplyNow: false,
    nextPrepStep,
  }
}
