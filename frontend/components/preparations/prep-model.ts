/**
 * Preparations model — pure view-model both the list and the room read
 * (collections/model.ts pattern: one source, skins can't drift).
 *
 * A room exists from `saved` (ONE_PREP P5, PREP1 — one room per job you WANT;
 * this reverses the 2026-07-15 lock that kept saved jobs out, and Collections
 * still owns the saved list). `interviewing` adds the rehearse/brief layer;
 * outcomes (parallel terminal set) flip a room to closing mode.
 */
import type { ApplicationResponse, ApplicationStatus, LadderRoom } from "@/lib/api"
import { APPLICATION_OUTCOMES } from "@/lib/api"

export type RoomStage = "saved" | "applied" | "interviewing" | "closed"

/** The four steps every room walks, in order (Unified Prep v2, artboard 2b).
 *  Mirrors `prep_ladder.STEP_LABELS` on the server — the rail, the room and
 *  mobile all render THIS array so they cannot disagree about step 2's name. */
export const STEP_LABELS = ["Evidence", "Skill level", "Rehearsal", "Day-of brief"] as const

/** The rail legend keys four 4px-wide pip columns inside a 360px rail. The full
 *  names do not fit that width — 2b shortens them, and a legend that wraps or
 *  ellipsises stops keying anything. Same four steps, same order. */
export const STEP_LEGEND = ["Evidence", "Level", "Rehearse", "Brief"] as const

/** The room to send someone to when the whole board is stuck on one step:
 *  the one furthest behind on it, then the least ready overall.
 *
 *  The cross-room footer states an analysis ("the bottleneck is step 2"). A
 *  sentence that names a problem and offers nowhere to go is a report, not a
 *  surface — this is the door it needs. */
export function furthestBehind(
  rooms: LadderRoom[],
  step: number,
): LadderRoom | null {
  const index = step - 1
  if (rooms.length === 0 || index < 0) return null
  return [...rooms].sort(
    (a, b) => (a.steps[index] ?? 0) - (b.steps[index] ?? 0) || a.pct - b.pct,
  )[0] ?? null
}

/** The applications that have a room. Outcomes, applied and interviewing
 *  always do; a saved job only when the ladder made a room for it — the server
 *  (`prep_rooms`) is the one judge of a closed listing, which the client cannot
 *  always see (ONE_PREP P5). `null` = the ladder has not answered: no saved
 *  room is listed rather than a wrong one. */
export function roomApps(
  apps: ApplicationResponse[],
  ladderRooms: ReadonlySet<string> | null,
): ApplicationResponse[] {
  return apps.filter((a) => {
    const stage = roomStage(a.status)
    if (stage === null) return false
    if (stage !== "saved") return true
    return ladderRooms !== null && ladderRooms.has(a.job_id)
  })
}

/** Ordered for the rail: the rooms that can still move, hottest first, then
 *  the closed ones. 2b has one list, not three stage groups — the pips carry
 *  the state the group headers used to. */
export function ladderOrder(apps: ApplicationResponse[]): ApplicationResponse[] {
  const groups = groupForList(apps)
  return [...groups.interviewing, ...groups.applied, ...groups.saved, ...groups.closed]
}

/** The room, step and skill `/preparations[/jobId][?step=N][&skill=KEY]`
 *  names. The URL is the only place the open room lives — a rail click pushes
 *  it, a link or Back moves it — so the shell can never show a room the address
 *  bar has left. `skill` is the step-2 row a "Skills your rooms ask for" row
 *  opens on (ONE_PREP P4). */
export function roomFromUrl(
  pathname: string,
  search: string,
): { jobId: string | null; step: number | null; skill: string | null } {
  const match = /^\/preparations\/([^/?#]+)/.exec(pathname)
  if (!match) return { jobId: null, step: null, skill: null }
  const params = new URLSearchParams(search)
  const step = Number(params.get("step"))
  return {
    jobId: decodeURIComponent(match[1]),
    step: Number.isInteger(step) && step >= 1 && step <= 4 ? step : null,
    skill: params.get("skill") || null,
  }
}

/** Days the application has sat in its current stage (created_at fallback). */
export function daysInStage(app: ApplicationResponse, now: Date): number {
  const since = app.last_stage_changed_at ?? app.applied_at ?? app.created_at
  const t = new Date(since).getTime()
  if (!Number.isFinite(t)) return 0
  return Math.max(0, Math.floor((now.getTime() - t) / 86_400_000))
}

/** Which room an application renders. Every status has one (ONE_PREP P5). */
export function roomStage(status: ApplicationStatus): RoomStage | null {
  if (status === "saved") return "saved"
  if (status === "applied") return "applied"
  if (status === "interviewing") return "interviewing"
  if ((APPLICATION_OUTCOMES as readonly string[]).includes(status)) return "closed"
  return null
}

/** The quiet inline stage-check: an applied room 7d+ without a stage change. */
export function needsStageCheck(app: ApplicationResponse, now: Date): boolean {
  return app.status === "applied" && daysInStage(app, now) >= 7
}

/** Follow-up nudge copy for the applied room — null before day 5. */
export function followUpLine(app: ApplicationResponse, now: Date): string | null {
  const days = daysInStage(app, now)
  if (app.status !== "applied" || days < 5) return null
  if (app.followed_up_at) return null
  return days >= 10
    ? `Applied ${days} days ago — a polite nudge is overdue.`
    : `Applied ${days} days ago — a follow-up lands well this week.`
}

/** Format a Date as local YYYY-MM-DD (never UTC-shifted). */
export function localIsoDate(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, "0")
  const day = String(d.getDate()).padStart(2, "0")
  return `${y}-${m}-${day}`
}

/** Parse a YYYY-MM-DD string as a local midnight Date without UTC timezone drift. */
function parseIsoDay(iso: string | null | undefined): Date | null {
  if (!iso) return null
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim())
  if (m) {
    const y = Number(m[1])
    const mo = Number(m[2])
    const d = Number(m[3])
    const dt = new Date(y, mo - 1, d)
    if (dt.getFullYear() === y && dt.getMonth() === mo - 1 && dt.getDate() === d) return dt
    return null
  }
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return null
  return new Date(parsed.getFullYear(), parsed.getMonth(), parsed.getDate())
}

export function interviewDaysLine(interviewOn: string | null | undefined, now: Date): string | null {
  const targetDay = parseIsoDay(interviewOn)
  if (!targetDay) return null
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const diffDays = Math.round((targetDay.getTime() - today.getTime()) / 86_400_000)
  if (diffDays < 0) return null
  if (diffDays === 0) return "Interview today"
  if (diffDays === 1) return "Interview tomorrow"
  return `Interview in ${diffDays} days`
}

export interface PrepGroups {
  interviewing: ApplicationResponse[]
  applied: ApplicationResponse[]
  saved: ApplicationResponse[]
  closed: ApplicationResponse[]
}

/** Stage-grouped list. Interviewing first (hottest, nearest upcoming interview first per W1),
 *  newest stage-change first within a group. */
export function groupForList(apps: ApplicationResponse[], now: Date = new Date()): PrepGroups {
  const todayMs = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const upcomingInterviewMs = (a: ApplicationResponse): number | null => {
    const d = parseIsoDay(a.interview_on)
    if (!d) return null
    const ms = d.getTime()
    return ms >= todayMs ? ms : null
  }
  const recency = (a: ApplicationResponse) =>
    new Date(a.last_stage_changed_at ?? a.applied_at ?? a.created_at).getTime() || 0
  const pick = (stage: RoomStage) => {
    const list = apps.filter((a) => roomStage(a.status) === stage)
    if (stage === "interviewing") {
      return list.sort((a, b) => {
        const aMs = upcomingInterviewMs(a)
        const bMs = upcomingInterviewMs(b)
        if (aMs !== null && bMs !== null) {
          if (aMs !== bMs) return aMs - bMs
        } else if (aMs !== null) {
          return -1
        } else if (bMs !== null) {
          return 1
        }
        return recency(b) - recency(a)
      })
    }
    return list.sort((a, b) => recency(b) - recency(a))
  }
  return {
    interviewing: pick("interviewing"),
    applied: pick("applied"),
    saved: pick("saved"),
    closed: pick("closed"),
  }
}

/** Live rooms = the list headline: every room that can still move — saved,
 *  applied, interviewing (ONE_PREP P5). */
export function liveRoomCount(apps: ApplicationResponse[]): number {
  return apps.filter((a) => a.status === "saved" || a.status === "applied" || a.status === "interviewing").length
}

/** "Rooms needing you" — the nav pill count: overdue stage-checks + follow-ups
 *  due. Gap counts need per-room coverage fetches, so they intentionally don't
 *  feed the pill (grill Q8: ride existing cheap signals only). */
export function attentionCount(apps: ApplicationResponse[], now: Date): number {
  return apps.filter((a) => needsStageCheck(a, now) || followUpLine(a, now) !== null).length
}
