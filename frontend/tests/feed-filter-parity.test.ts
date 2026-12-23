import test from "node:test"
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"

import { jobFeedQuery } from "../components/market/job-feed-query"
import { jobs } from "../lib/api"
import { feedScope } from "../lib/feed-scope"

import {
  DEFAULT_FILTERS, activeFilterCount, applyViewFilters, belongsInLane, hostedJobsForJobsLane, localFilters, resetFilters,
} from "../components/market/feed-types"

const read = (rel: string) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8")

/**
 * The market feed had TWO filter implementations: the desktop sheet (full
 * server-filter set) and a private mobile fork carrying two client-side filters
 * and no access to the server ones. These tests hold the single-contract line.
 *
 * There are no server filters left to reach. The list is finite, so every
 * narrowing is a view filter over cards already in hand — which makes the parity
 * question sharper, not softer: one `applyViewFilters` for both skins, or they
 * drift again.
 */

test("one filters sheet, on every screen", () => {
  // One Home is one page on every screen (#73 H5); the phone's own Jobs surface
  // and the sheet it imported are gone.
  const overlays = read("components/market/market-jobs-overlays.tsx")
  assert.match(overlays, /FiltersSheet/)
})

test("neither surface hand-rolls the legitimacy/stale filter", () => {
  for (const file of ["components/market/jobs-tab.tsx", "components/market/market-jobs-column.tsx"]) {
    assert.ok(
      !/legitimacy_tier === "caution"/.test(read(file)),
      `${file} re-implements the view filter — call applyViewFilters instead`,
    )
  }
})

test("the list is read with no filter parameters at all", async (t) => {
  // A filter on the wire would be a filter retrieval cannot honour, and silence
  // would be the answer.
  const read = t.mock.method(jobs, "feed", async () => ({ jobs: [], shortlist_size: 0, ranked_count: 0 }))
  await jobFeedQuery({ token: "t", scope: feedScope(["Gurugram"]) }).queryFn()
  assert.deepEqual(read.mock.calls[0]?.arguments, ["t"])
})

test("the feed narrows through the one pass", () => {
  assert.match(read("components/market/use-job-feed.ts"), /applyViewFilters/)
})

test("localFilters carries new filters structurally", () => {
  // A field added to FeedFilters must survive the page → tab → sheet round trip
  // without anyone hand-listing it.
  const local = localFilters(undefined)
  assert.deepEqual(Object.keys(local).sort(), Object.keys(DEFAULT_FILTERS).sort())
})

test("activeFilterCount counts work mode and listing quality", () => {
  assert.equal(activeFilterCount(DEFAULT_FILTERS), 0)
  assert.equal(activeFilterCount({ ...DEFAULT_FILTERS, locationMode: "remote" }), 1)
  assert.equal(activeFilterCount({ ...DEFAULT_FILTERS, hideLowConfidence: true }), 1)
  assert.equal(
    activeFilterCount({ ...DEFAULT_FILTERS, locationMode: "hybrid", hideLowConfidence: true }),
    2,
  )
  // The role chips are their own always-visible row, so they never count here.
  assert.equal(activeFilterCount({ ...DEFAULT_FILTERS, roleFamily: "Software Development" }), 0)
})

test("reset clears every filter, role chip included", () => {
  const cleared = resetFilters({
    ...DEFAULT_FILTERS, roleFamily: "Data", locationMode: "remote", hideLowConfidence: true,
  })
  assert.equal(activeFilterCount(cleared), 0)
  assert.equal(cleared.roleFamily, null)
  assert.equal(cleared.lane, "jobs")
})

type Card = Parameters<typeof applyViewFilters>[0][number] & { job_id: string }

const card = (job_id: string, over: Partial<Card> = {}): Card => ({
  job_id, job_title: "Engineer", company_name: "Acme", skills: ["Python"],
  legitimacy_tier: "high_confidence", is_stale: false,
  location_mode: "onsite", role_family: "Software Development", ...over,
})

test("applyViewFilters drops low-confidence and stale cards, and only when asked", () => {
  const items = [
    card("a"),
    card("b", { legitimacy_tier: "caution" }),
    card("c", { legitimacy_tier: "suspicious" }),
    card("d", { is_stale: true }),
    card("e", { legitimacy_tier: undefined, is_stale: undefined }),
  ]
  assert.equal(applyViewFilters(items, { ...DEFAULT_FILTERS }).length, 5)
  // An unevaluated listing is not evidence of a bad listing — it survives.
  assert.deepEqual(
    applyViewFilters(items, { ...DEFAULT_FILTERS, hideLowConfidence: true }).map(i => i.job_id),
    ["a", "e"],
  )
})

test("a role chip narrows to its own family", () => {
  const items = [card("a"), card("b", { role_family: "Banking Services" })]
  assert.deepEqual(
    applyViewFilters(items, { ...DEFAULT_FILTERS, roleFamily: "Software Development" }).map(i => i.job_id),
    ["a"],
  )
})

test("search looks at the list, not the corpus", () => {
  // Corpus-wide search is ⌘K (/jobs/search/global). This finds the one card among
  // forty, by title or company, and never asks the server.
  const items = [card("a", { job_title: "Data Engineer" }), card("b", { company_name: "Google" })]
  assert.deepEqual(applyViewFilters(items, DEFAULT_FILTERS, { q: "goog" }).map(i => i.job_id), ["b"])
  assert.deepEqual(applyViewFilters(items, DEFAULT_FILTERS, { q: "data" }).map(i => i.job_id), ["a"])
  assert.equal(applyViewFilters(items, DEFAULT_FILTERS, { q: "  " }).length, 2)
})

test("a skill chip keeps only cards that need that skill", () => {
  const items = [card("a"), card("b", { skills: ["Kafka"] })]
  assert.deepEqual(applyViewFilters(items, DEFAULT_FILTERS, { skill: "python" }).map(i => i.job_id), ["a"])
})

test("lane membership keeps internships under Internships, full-time Myro Supported off Internships, and Myro Supported unified", () => {
  const items = [
    card("mnc"),
    card("intern", { job_title: "SDE Intern" }),
    card("hosted_intern", { listing_venue: "myro", job_title: "QA test intern", employment_kind: "internship", stipend_low_inr: 1000 }),
    card("hosted_ft", { listing_venue: "myro", job_title: "Area Sales Manager", employment_kind: "full_time" }),
  ]
  assert.deepEqual(applyViewFilters(items, { ...DEFAULT_FILTERS, lane: "jobs" }).map(i => i.job_id), ["mnc"])
  assert.deepEqual(
    applyViewFilters(items, { ...DEFAULT_FILTERS, lane: "internships" }).map(i => i.job_id),
    ["intern", "hosted_intern"],
  )
  assert.deepEqual(
    applyViewFilters(items, { ...DEFAULT_FILTERS, lane: "hosted" }).map(i => i.job_id),
    ["hosted_intern", "hosted_ft"],
  )
  assert.deepEqual(hostedJobsForJobsLane(items).map(i => i.job_id), ["hosted_ft"])
  assert.equal(belongsInLane(items[2], "jobs"), false)
  assert.equal(belongsInLane(items[2], "internships"), true)
  assert.equal(belongsInLane(items[2], "hosted"), true)
})
