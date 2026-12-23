/**
 * Interface tests for the Market Read-Order and Lane-Yield module (ADR-0028).
 */
import assert from "node:assert/strict"
import test from "node:test"

import {
  createReadOrderState,
  deriveMarketGates,
  markStageSettled,
} from "../lib/market/read-order"

test("no secondary stage opens before J0 (token + profile + feed) settles", () => {
  const s0 = createReadOrderState()
  assert.deepEqual(
    deriveMarketGates(s0, { token: null, profileSettled: true, laneYielding: false }),
    {
      j0Settled: false,
      heroEnabled: false,
      demandEnabled: false,
      analyticsEnabled: false,
      chipCountsEnabled: false,
      feedStateEnabled: false,
      hostedEnabled: false,
      laneYielding: false,
    },
  )

  // Profile alone does not open hero.
  const profileOnly = deriveMarketGates(s0, { token: "t1", profileSettled: true, laneYielding: false })
  assert.equal(profileOnly.j0Settled, false)
  assert.equal(profileOnly.heroEnabled, false)

  // Feed alone (without profile) does not open hero.
  const sFeed = markStageSettled(s0, "feed", "t1")
  const feedOnly = deriveMarketGates(sFeed, { token: "t1", profileSettled: false, laneYielding: false })
  assert.equal(feedOnly.j0Settled, false)
  assert.equal(feedOnly.heroEnabled, false)
})

test("stages advance strictly monotonically: J0 -> hero -> demand -> analytics -> chipCounts", () => {
  let s = createReadOrderState()
  // Even if demand/analytics settle out-of-order, nothing unlocks out of sequence.
  s = markStageSettled(s, "demand", "t1")
  s = markStageSettled(s, "analytics", "t1")
  const blocked = deriveMarketGates(s, { token: "t1", profileSettled: true, laneYielding: false })
  assert.equal(blocked.heroEnabled, false)
  assert.equal(blocked.demandEnabled, false)
  assert.equal(blocked.analyticsEnabled, false)
  assert.equal(blocked.chipCountsEnabled, false)

  // Once feed settles, J0 + hero open (still waiting on hero for demand).
  s = markStageSettled(s, "feed", "t1")
  const afterJ0 = deriveMarketGates(s, { token: "t1", profileSettled: true, laneYielding: false })
  assert.equal(afterJ0.j0Settled, true)
  assert.equal(afterJ0.heroEnabled, true)
  assert.equal(afterJ0.feedStateEnabled, true)
  assert.equal(afterJ0.hostedEnabled, true)
  assert.equal(afterJ0.demandEnabled, false)

  // Settling hero unblocks the already-settled downstream chain cleanly.
  s = markStageSettled(s, "hero", "t1")
  const afterHero = deriveMarketGates(s, { token: "t1", profileSettled: true, laneYielding: false })
  assert.equal(afterHero.demandEnabled, true)
  assert.equal(afterHero.analyticsEnabled, true)
  assert.equal(afterHero.chipCountsEnabled, true)
})

test("switching session token resets all settled latches immediately", () => {
  let s = createReadOrderState()
  for (const stage of ["feed", "hero", "demand", "analytics"] as const) {
    s = markStageSettled(s, stage, "user_a")
  }
  const forUserB = deriveMarketGates(s, { token: "user_b", profileSettled: true, laneYielding: false })
  assert.equal(forUserB.j0Settled, false)
  assert.equal(forUserB.heroEnabled, false)
  assert.equal(forUserB.chipCountsEnabled, false)
})

test("Match Run lane yield pauses secondary J1/J2 stages and resumes once ranking clears", () => {
  let s = createReadOrderState()
  for (const stage of ["feed", "hero", "demand", "analytics"] as const) {
    s = markStageSettled(s, stage, "t1")
  }
  const duringRun = deriveMarketGates(s, { token: "t1", profileSettled: true, laneYielding: true })
  assert.equal(duringRun.j0Settled, true)
  assert.equal(duringRun.feedStateEnabled, false, "feed state polling must yield during a Match Run")
  assert.equal(duringRun.hostedEnabled, false, "hosted lane read must yield during a Match Run")
  assert.equal(duringRun.chipCountsEnabled, false, "chip count analytics must yield during a Match Run")

  const afterRun = deriveMarketGates(s, { token: "t1", profileSettled: true, laneYielding: false })
  assert.equal(afterRun.feedStateEnabled, true)
  assert.equal(afterRun.hostedEnabled, true)
  assert.equal(afterRun.chipCountsEnabled, true)
})
