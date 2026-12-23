import test from "node:test"
import assert from "node:assert/strict"

import { HOME_TABS, homeHref, homeTabForStage, parseHomeTab } from "../lib/collections/home-tabs"

test("the ribbon follows the person's progress, picks first (#73)", () => {
  assert.deepEqual(HOME_TABS.map((t) => t.label), ["Picked for you", "Saved", "Tailored", "Applied"])
})

test("an unknown or missing tab is the open feed, never a guess at a stage", () => {
  assert.equal(parseHomeTab(null), "picked")
  assert.equal(parseHomeTab("found"), "picked")
  assert.equal(parseHomeTab("heatmap"), "picked")
  assert.equal(parseHomeTab("saved"), "saved")
  assert.equal(parseHomeTab("applied"), "applied")
})

test("Myro's picks and closed listings open the feed; the person's stages open their tab", () => {
  assert.equal(homeTabForStage("found"), "picked")
  assert.equal(homeTabForStage("closed"), "picked")
  assert.equal(homeTabForStage("saved"), "saved")
  assert.equal(homeTabForStage("tailored"), "tailored")
  assert.equal(homeTabForStage("applied"), "applied")
})

test("old /collections links land on a real tab of /market", () => {
  assert.equal(homeHref("picked"), "/market")
  assert.equal(homeHref("saved"), "/market?tab=saved")
  assert.equal(homeHref("tailored", "4314128009"), "/market?tab=tailored&jobId=4314128009")
  // The feed has no job list to open a job in, so a job id is not carried there.
  assert.equal(homeHref("picked", "4314128009"), "/market")
})

test("Companies you follow narrows the list by name, agreeing with the server flag (#73 H3)", async () => {
  const { applyViewFilters, DEFAULT_FILTERS, followKey } = await import("../components/market/feed-types")
  const job = (company: string, flagged = false) => ({
    job_title: "Role", company_name: company, skills: [], role_family: null,
    legitimacy_tier: null, is_stale: false, location_mode: null, followed_company: flagged,
  })
  const list = [job(" Zinnov "), job("Google"), job("Brillio", true)]
  const followed = new Set(["Zinnov"].map(followKey))
  const on = { ...DEFAULT_FILTERS, followedOnly: true }
  assert.deepEqual(applyViewFilters(list, on, { followed }).map((j) => j.company_name), [" Zinnov ", "Brillio"])
  // Off, nothing is narrowed.
  assert.equal(applyViewFilters(list, { ...on, followedOnly: false }, { followed }).length, 3)
})
