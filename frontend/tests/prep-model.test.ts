/** Preparations model — stage→room mapping, grouping, attention signals. */
import test from "node:test"
import assert from "node:assert/strict"
import {
  attentionCount,
  daysInStage,
  followUpLine,
  groupForList,
  interviewDaysLine,
  ladderOrder,
  roomApps,
  liveRoomCount,
  needsStageCheck,
  roomFromUrl,
  roomStage,
} from "../components/preparations/prep-model"
import type { ApplicationResponse, ApplicationStatus } from "../lib/api"

const NOW = new Date("2026-07-15T12:00:00Z")

function app(status: ApplicationStatus, daysAgo: number, extra: Partial<ApplicationResponse> = {}): ApplicationResponse {
  const when = new Date(NOW.getTime() - daysAgo * 86_400_000).toISOString()
  return {
    id: Math.floor(Math.random() * 1e6),
    job_id: `j-${status}-${daysAgo}-${Math.random().toString(36).slice(2, 6)}`,
    title: "Role",
    company: "Acme",
    status,
    source: "system_match",
    applied_at: when,
    response_at: null,
    checkin_sent_at: null,
    notes: null,
    created_at: when,
    last_stage_changed_at: when,
    ...extra,
  } as ApplicationResponse
}

test("roomStage: a saved job has a room (ONE_PREP P5); stages and outcomes map correctly", () => {
  assert.equal(roomStage("saved"), "saved")
  assert.equal(roomStage("applied"), "applied")
  assert.equal(roomStage("interviewing"), "interviewing")
  assert.equal(roomStage("offer"), "closed")
  assert.equal(roomStage("rejected"), "closed")
  assert.equal(roomStage("ghosted"), "closed")
})

test("groupForList: saved is its own group; groups sorted newest first", () => {
  const older = app("applied", 9)
  const newer = app("applied", 2)
  const saved = app("saved", 1)
  const groups = groupForList([saved, older, newer, app("interviewing", 3), app("rejected", 4)])
  assert.equal(groups.applied.length, 2)
  assert.equal(groups.applied[0].job_id, newer.job_id) // newest first
  assert.equal(groups.interviewing.length, 1)
  assert.equal(groups.saved.length, 1)
  assert.equal(groups.closed.length, 1)
})

test("ladderOrder: interviewing, applied, then saved, then closed", () => {
  const order = ladderOrder([app("rejected", 1), app("saved", 1), app("applied", 1), app("interviewing", 1)])
  assert.deepEqual(order.map((a) => a.status), ["interviewing", "applied", "saved", "rejected"])
})

test("stage-check fires at 7d applied, not before, never on interviewing", () => {
  assert.equal(needsStageCheck(app("applied", 7), NOW), true)
  assert.equal(needsStageCheck(app("applied", 6), NOW), false)
  assert.equal(needsStageCheck(app("interviewing", 30), NOW), false)
})

test("follow-up line: day 5+, suppressed once followed up", () => {
  assert.equal(followUpLine(app("applied", 4), NOW), null)
  assert.match(followUpLine(app("applied", 5), NOW) ?? "", /follow-up/)
  assert.match(followUpLine(app("applied", 12), NOW) ?? "", /overdue/)
  assert.equal(followUpLine(app("applied", 12, { followed_up_at: NOW.toISOString() }), NOW), null)
})

test("liveRoomCount + attentionCount", () => {
  const apps = [app("saved", 1), app("applied", 8), app("interviewing", 1), app("offer", 1)]
  // A saved job is a room that can still move (ONE_PREP P5).
  assert.equal(liveRoomCount(apps), 3)
  assert.equal(attentionCount(apps, NOW), 1) // only the 8d applied needs the user
})

test("daysInStage clamps garbage to 0", () => {
  assert.equal(daysInStage(app("applied", 0, { last_stage_changed_at: "not-a-date", applied_at: null, created_at: "nope" }), NOW), 0)
})

test("roomFromUrl: the URL alone names the open room and step", () => {
  assert.deepEqual(roomFromUrl("/preparations", ""), { jobId: null, step: null, skill: null })
  assert.deepEqual(roomFromUrl("/preparations/", ""), { jobId: null, step: null, skill: null })
  assert.deepEqual(roomFromUrl("/preparations/job-1", ""), { jobId: "job-1", step: null, skill: null })
  assert.deepEqual(roomFromUrl("/preparations/job-1", "step=3"), { jobId: "job-1", step: 3, skill: null })
  assert.deepEqual(roomFromUrl("/preparations/a%20b", "step=9"), { jobId: "a b", step: null, skill: null })
  // A step with no room has nothing to open.
  assert.deepEqual(roomFromUrl("/preparations", "step=2"), { jobId: null, step: null, skill: null })
})

test("roomApps: a saved job is a room only when the ladder has one for it (ONE_PREP P5)", () => {
  const live = app("saved", 1)
  const onClosedListing = app("saved", 2)
  const applied = app("applied", 3)
  const rejected = app("rejected", 4)
  const all = [live, onClosedListing, applied, rejected]
  // The ladder is the one judge of a closed listing (prep_rooms, server side).
  const rooms = roomApps(all, new Set([live.job_id, applied.job_id]))
  assert.deepEqual(rooms.map((a) => a.job_id), [live.job_id, applied.job_id, rejected.job_id])
  // Before the ladder answers, no saved job is listed rather than a wrong one.
  assert.deepEqual(roomApps(all, null).map((a) => a.job_id), [applied.job_id, rejected.job_id])
  // The headline counts what is listed.
  assert.equal(liveRoomCount(rooms), 2)
})

test("interviewDaysLine: formatting for today, tomorrow, and future days; null when past or unset", () => {
  const base = new Date(2026, 11, 24, 10, 0, 0)
  assert.equal(interviewDaysLine(null, base), null)
  assert.equal(interviewDaysLine(undefined, base), null)
  assert.equal(interviewDaysLine("2026-12-23", base), null) // past
  assert.equal(interviewDaysLine("2026-12-24", base), "Interview today")
  assert.equal(interviewDaysLine("2026-12-25", base), "Interview tomorrow")
  assert.equal(interviewDaysLine("2026-12-29", base), "Interview in 5 days")
})

test("groupForList: interviewing rooms sort upcoming interview date nearest first, ignoring past dates", () => {
  const base = new Date(2026, 11, 24, 10, 0, 0)
  const int1 = app("interviewing", 2, { interview_on: "2026-12-29" })
  const int2 = app("interviewing", 5, { interview_on: "2026-12-26" })
  const intPast = app("interviewing", 4, { interview_on: "2026-12-20" })
  const intNone = app("interviewing", 1, { interview_on: null })
  const groups = groupForList([int1, intPast, intNone, int2], base)
  assert.deepEqual(
    groups.interviewing.map((a) => a.job_id),
    [int2.job_id, int1.job_id, intNone.job_id, intPast.job_id],
  )
})

