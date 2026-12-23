import assert from "node:assert/strict"
import test from "node:test"
import {
  jobApplyGuidance,
  pickRoleApplyJobs,
  pickUpskillFocus,
  roleSkillAction,
} from "../components/preparations/prep-actions-model"
import type { ShelfRow } from "../components/preparations/training-shelf"
import type { ApplicationResponse, JobFeedItem, LevelRow } from "../lib/api"
import type { SkillPathCard } from "../lib/career-skill-path"
import { FINLATICS_PROGRAMS } from "../lib/finlatics-programs"

function level(key: string, held: number, required: number, has_drill = true): LevelRow {
  return { key, name: key, held, required, has_drill }
}

function shelf(id: string, why: string | null): ShelfRow {
  const program = FINLATICS_PROGRAMS.find((p) => p.id === id) ?? FINLATICS_PROGRAMS[0]
  return { program, why }
}

function card(overrides: Partial<SkillPathCard>): SkillPathCard {
  return {
    skill_id: 1,
    taxonomy_key: "sql",
    display_name: "SQL",
    state: "not_evidenced",
    current_level: 1,
    required_level: 3,
    evidence_pointer: null,
    demand: { kind: "core", skill_job_count: 318, band_job_count: 412 },
    drillable: true,
    certificate_status: "none",
    verification_id: null,
    next_practice_level: 2,
    ...overrides,
  }
}

function appRow(overrides: Partial<ApplicationResponse>): ApplicationResponse {
  return {
    id: 1,
    job_id: "j-1",
    title: "Business Analyst",
    company: "Deloitte",
    status: "saved",
    source: "system_match",
    applied_at: null,
    response_at: null,
    checkin_sent_at: null,
    notes: null,
    created_at: "2026-12-10T00:00:00Z",
    source_url: "https://deloitte.example/jobs/1",
    listing_venue: "career_page",
    match_score: 84,
    ...overrides,
  }
}

function feedItem(overrides: Partial<JobFeedItem>): JobFeedItem {
  return {
    job_id: "f-1",
    job_title: "Product Analyst",
    company_name: "Swiggy",
    job_description: null,
    source_url: "https://swiggy.example/jobs/1",
    is_active: true,
    skills: ["SQL", "Excel"],
    matched_skill_count: 2,
    target_role_match: 1,
    match_score: 79,
    verdict: "strong",
    ...overrides,
  }
}

test("pickUpskillFocus selects top drill gap, next level, demand copy, and quick pills", () => {
  const levels: LevelRow[] = [
    level("SQL", 1, 3, true),
    level("Power BI", 0, 2, true),
    level("KPI Governance", 0, 3, false),
    level("Excel", 2, 2, true),
  ]
  const training: ShelfRow[] = [
    shelf("actualBads", "Covers SQL & KPI Governance asked by Deloitte"),
    shelf("da", "Covers reporting and dashboards"),
    shelf("fa", null),
  ]
  const cards = [card({ taxonomy_key: "SQL", display_name: "SQL" })]

  const focus = pickUpskillFocus(levels, training, cards)
  assert.deepEqual(focus.topDrill, {
    key: "SQL",
    name: "SQL",
    held: 1,
    required: 3,
    nextLevel: 2,
    demandText: "318 of 412 jobs ask for it",
  })
  assert.equal(focus.matchedCourse?.program.id, "actualBads")
  assert.deepEqual(focus.inlineCourses.map((r) => r.program.id), ["actualBads", "da"])
  assert.equal(focus.metCount, 1)
  assert.equal(focus.drillableCount, 3)
  assert.equal(focus.allDrillsMet, false)
  assert.deepEqual(focus.quickPills, [
    // KPI Governance has no drill: it is not offered a course that never named it.
    { key: "Power BI", name: "Power BI", nextLevel: 1 },
  ])
})

test("pickUpskillFocus marks allDrillsMet when every drillable skill meets required level", () => {
  const focus = pickUpskillFocus(
    [level("SQL", 3, 3, true), level("Excel", 3, 2, true)],
    [shelf("actualBads", null)],
  )
  assert.equal(focus.topDrill, null)
  assert.equal(focus.allDrillsMet, true)
  assert.equal(focus.metCount, 2)
  assert.equal(focus.drillableCount, 2)
  assert.equal(focus.matchedCourse, null)
  assert.deepEqual(focus.inlineCourses, [])
})

test("pickRoleApplyJobs prioritizes live saved rooms, deduplicates feed, and drops closed/suspicious/skip jobs", () => {
  const apps = [
    appRow({ job_id: "saved-1", status: "saved", company: "Deloitte", match_score: 84 }),
    appRow({ job_id: "applied-1", status: "applied", company: "Meesho", match_score: 88 }),
  ]
  const feed = [
    feedItem({ job_id: "saved-1", company_name: "Deloitte", match_score: 84 }),
    feedItem({ job_id: "applied-1", company_name: "Meesho", match_score: 88 }),
    feedItem({ job_id: "bad-1", company_name: "ScamCo", legitimacy_tier: "suspicious", match_score: 95 }),
    feedItem({ job_id: "skip-1", company_name: "SkipCo", recommendation: "Skip", match_score: 91 }),
    feedItem({ job_id: "inactive-1", company_name: "OldCo", is_active: false, match_score: 90 }),
    feedItem({ job_id: "live-2", company_name: "Razorpay", job_title: "BI Analyst", match_score: 76 }),
    feedItem({ job_id: "live-1", company_name: "Swiggy", job_title: "Product Analyst", match_score: 79 }),
    feedItem({ job_id: "live-3", company_name: "Zepto", job_title: "Data Analyst", match_score: 72 }),
  ]

  const picks = pickRoleApplyJobs(apps, feed, 3)
  assert.deepEqual(
    picks.map((j) => [j.job_id, j.source, j.has_room, j.match_score]),
    [
      ["saved-1", "saved_room", true, 84],
      ["live-1", "live_feed", false, 79],
      ["live-2", "live_feed", false, 76],
    ],
  )
})

test("roleSkillAction practises what a quiz can test and sends the rest to the CV", () => {
  assert.deepEqual(
    roleSkillAction(card({ state: "not_evidenced", drillable: true, current_level: 1, required_level: 3 })),
    { kind: "practice", label: "Practice L2", level: 2 },
  )
  assert.deepEqual(
    roleSkillAction(card({ state: "not_evidenced", drillable: false, required_level: 3 })),
    { kind: "add_cv", label: "Add to CV" },
  )
  assert.deepEqual(
    roleSkillAction(card({ state: "practised", drillable: true, current_level: 3, required_level: 3 })),
    { kind: "add_cv", label: "Add to CV" },
  )
  assert.equal(roleSkillAction(card({ state: "on_cv" })), null)
})

test("jobApplyGuidance surfaces direct Apply for saved rooms and next prep step once applied", () => {
  const saved = jobApplyGuidance(
    appRow({ status: "saved", company: "Deloitte" }),
    { job_id: "j-1", steps: [2, 1, 0, 0], pct: 38, current_step: 2, levels: [] },
    true,
  )
  assert.equal(saved.phase, "apply")
  assert.equal(saved.canApplyNow, true)
  assert.match(saved.headline, /Deloitte/)
  assert.match(saved.subline, /tailored CV/i)

  const applied = jobApplyGuidance(
    appRow({ status: "applied", company: "Deloitte" }),
    { job_id: "j-1", steps: [2, 2, 0, 0], pct: 50, current_step: 3, levels: [] },
    true,
  )
  assert.equal(applied.phase, "prep_applied")
  assert.equal(applied.canApplyNow, false)
  assert.equal(applied.nextPrepStep, 3)

  const closed = jobApplyGuidance(appRow({ status: "rejected" }), undefined, false)
  assert.equal(closed.phase, "closed")
  assert.equal(closed.canApplyNow, false)
})
