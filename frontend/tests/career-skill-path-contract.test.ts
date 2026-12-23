import test from "node:test"
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { resolve } from "node:path"

import { careerTargetGateDecision, targetAsk, type CareerSkillPath } from "../lib/career-skill-path"

const read = (p: string) => readFileSync(resolve(process.cwd(), p), "utf8")

function path(extra: Partial<CareerSkillPath> = {}): CareerSkillPath {
  return {
    needs_target: false,
    snapshot: null,
    lower: null,
    anchor: null,
    higher: null,
    next_action: null,
    target_flow: null,
    ...extra,
  }
}

test("retired practice-skills demand overlay is gone", () => {
  let missing = false
  try {
    read("lib/practice-skills.ts")
  } catch {
    missing = true
  }
  assert.equal(missing, true)
})

test("personal job-count demand heuristic is gone; corpus taxonomy helper remains", () => {
  const demand = read("lib/demand-band.ts")
  assert.doesNotMatch(demand, /export function bandFromJobCount/)
  assert.match(demand, /export function bandFromCorpusJobCount/)
})

test("a role with no level is asked the level, nothing else", () => {
  assert.equal(targetAsk(path({ needs_target: true, missing: "level" })), "level")
})

test("no role runs the whole Direction journey", () => {
  assert.equal(targetAsk(path({ needs_target: true, missing: "role" })), "direction")
  // A payload from before `missing` existed still gets the journey.
  assert.equal(targetAsk(path({ needs_target: true })), "direction")
})

test("a set target asks nothing", () => {
  assert.equal(targetAsk(path({ needs_target: false, missing: null })), null)
  assert.equal(targetAsk(undefined), null)
})

test("the gate skips /career-skill-path when /users/me already has a canonical direction or no CV", () => {
  const withDirection = careerTargetGateDecision({
    ready: true,
    token: "t1",
    profile: {
      has_cv: true,
      direction: {
        titles: ["Product Management"],
        families: ["Product Management"],
        primary_title: "Product Management",
        is_set: true,
        is_runnable: true,
        scope_mode: "targeted",
        level: "senior",
        missing: null,
      },
    },
    profileLoading: false,
    path: undefined,
    pathLoading: false,
  })
  assert.deepEqual(withDirection, { state: "pass", needsPath: false })

  const noCv = careerTargetGateDecision({
    ready: true,
    token: "t1",
    profile: { has_cv: false, direction: null },
    profileLoading: false,
    path: undefined,
    pathLoading: false,
  })
  assert.deepEqual(noCv, { state: "pass", needsPath: false })

  const awaitingLevel = careerTargetGateDecision({
    ready: true,
    token: "t1",
    profile: {
      has_cv: true,
      direction: {
        titles: ["Product Management"],
        families: ["Product Management"],
        primary_title: "Product Management",
        is_set: true,
        is_runnable: true,
        scope_mode: "targeted",
        level: null,
        missing: "level",
      },
    },
    profileLoading: false,
    path: path({
      needs_target: true,
      missing: "level",
      target_flow: { kind: "awaiting_target", resume_skills: [], suggested_roles: [], suggested_locations: [] } as unknown as CareerSkillPath["target_flow"],
    }),
    pathLoading: false,
  })
  assert.equal(awaitingLevel.state, "ask")
  if (awaitingLevel.state === "ask") assert.equal(awaitingLevel.ask, "level")
})

test("the gate renders the level ask, and it saves through the level door", () => {
  const gate = read("components/career-path/requires-career-target.tsx")
  assert.match(gate, /careerTargetGateDecision\(/)
  assert.match(gate, /<LevelAsk\b/)
  const ask = read("components/career-path/level-ask.tsx")
  assert.match(ask, /onboarding\.saveLevel\(/)
  assert.match(ask, /<LevelStep\b/)
  assert.doesNotMatch(ask, /<RoleStep\b|<BandStep\b/, "the role is not asked again")
})

test("the onboarding action bar sits on the phone nav, not under it", () => {
  // Measured 2026-10-27 at 375px: both bars fixed at z-30, the nav later in the
  // DOM — Continue and Save were covered and could not be tapped.
  assert.match(read("components/onboarding/sticky-action-bar.tsx"), /tm-onboarding-action-bar/)
  const css = read("app/globals.css")
  assert.match(
    css,
    /\.tm-main-scroll \.tm-onboarding-action-bar \{\s*bottom: calc\(var\(--tm-mobile-bottomnav-h\)/,
  )
})
