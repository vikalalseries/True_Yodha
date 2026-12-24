/**
 * Prep actions view-model — pure selectors turning a room's existing skill levels,
 * Finlatics matches, saved jobs, and live feed into the room's single main button
 * (`roomMove`), inline course matches, and Target-Role matching job list.
 *
 * Zero network calls, zero fabricated metrics. Both desktop and 375px views read
 * this one model so copy and priorities never drift.
 */
import type { ApplicationResponse, JobFeedItem, LadderRoom, LevelRow } from "@/lib/api"
import type { SkillPathCard } from "@/lib/career-skill-path"
import { hostedApplyPath } from "@/lib/jobs/apply-transport"
import { STAGE_MOVE, tailorHref } from "@/lib/jobs/stage-move"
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

export type RoomMoveAction =
  | { kind: "tailor"; label: string; href: string }
  | { kind: "apply"; label: string; url: string; company: string; isHosted: boolean }
  | { kind: "step"; label: string; stepNumber: number }
  | { kind: "drill"; label: string; skillKey: string; level: number }
  | { kind: "market"; label: string; href: string }

export interface JobRoomMoveOptions {
  surface: "job"
  app: ApplicationResponse
  room?: LadderRoom | undefined
  hasCv: boolean
  topDrill?: UpskillDrill | null
}

export interface RoleRoomMoveOptions {
  surface: "role"
  topDrill?: UpskillDrill | null
}

export type RoomMoveOptions = JobRoomMoveOptions | RoleRoomMoveOptions

/**
 * One main button per screen, always at top right (ARCHITECTURE_ONE_MAIN_BUTTON.md §3).
 *
 * | Where the job is                       | Main button            | It does                       |
 * |----------------------------------------|------------------------|-------------------------------|
 * | Saved, no CV for it                    | Tailor CV              | tailorHref(jobId)             |
 * | Saved, CV ready                        | Apply at {company}     | apply link, then capture      |
 * | Applied or interviewing, step 1 open   | Add evidence           | opens step 1                  |
 * | … step 2 open                          | Practice {skill} L{n}  | starts drill in place         |
 * | … step 3 open                          | Rehearse               | opens step 3                  |
 * | … step 4 open                          | Get brief              | opens step 4                  |
 * | All four clear, or closed              | Find next job          | /market                       |
 * | Target-role room                       | Practice {top} L{n}    | drill (or "Find jobs" if none)|
 */
export function roomMove(options: RoomMoveOptions): RoomMoveAction {
  if (options.surface === "role") {
    if (options.topDrill) {
      return {
        kind: "drill",
        label: `Practice ${options.topDrill.name} L${options.topDrill.nextLevel}`,
        skillKey: options.topDrill.key,
        level: options.topDrill.nextLevel,
      }
    }
    return { kind: "market", label: "Find jobs", href: "/market" }
  }

  const stage = roomStage(options.app.status)
  if (stage === "closed") {
    return { kind: "market", label: "Find next job", href: "/market" }
  }

  const company = options.app.company?.trim() || "company"

  if (stage === "saved") {
    const savedMove = STAGE_MOVE[options.hasCv ? "tailored" : "saved"]
    if (savedMove === "tailor") {
      return { kind: "tailor", label: "Tailor CV", href: tailorHref(options.app.job_id) }
    }
    const isHosted = options.app.listing_venue === "myro"
    const url = options.app.source_url
    if (url || isHosted) {
      return {
        kind: "apply",
        label: isHosted ? "Apply here" : `Apply at ${company}`,
        url: isHosted ? hostedApplyPath(options.app.job_id) : url!,
        company,
        isHosted,
      }
    }
    // If a saved job has a CV but no apply link, skip to its next open step.
  }

  const steps = options.room?.steps ?? [0, 0, 0, 0]
  if ((steps[0] ?? 0) !== 2) {
    return { kind: "step", label: "Add evidence", stepNumber: 1 }
  }
  if ((steps[1] ?? 0) !== 2) {
    if (options.topDrill) {
      return {
        kind: "drill",
        label: `Practice ${options.topDrill.name} L${options.topDrill.nextLevel}`,
        skillKey: options.topDrill.key,
        level: options.topDrill.nextLevel,
      }
    }
    return { kind: "step", label: "Practice", stepNumber: 2 }
  }
  if ((steps[2] ?? 0) !== 2) {
    return { kind: "step", label: "Rehearse", stepNumber: 3 }
  }
  if ((steps[3] ?? 0) !== 2) {
    return { kind: "step", label: "Get brief", stepNumber: 4 }
  }

  return { kind: "market", label: "Find next job", href: "/market" }
}
