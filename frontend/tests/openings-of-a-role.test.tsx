/**
 * One role, one card (#82 R2). The card says how many openings the role has; the
 * job page lets the person pick a city; a pass says how many openings it hid.
 */
import assert from "node:assert/strict"
import test from "node:test"
import * as React from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { OpeningChoice } from "../components/jobs/opening-choice"
import { FeedCard } from "../components/jobs/feed-card"
import type { JobFeedItem, RoleOpening } from "../lib/api"
import { dataKeys } from "../lib/domain-data"
import { feedDataFromFeedItem, railJobFromFeedItem } from "../lib/jobs/card-view"
import { openingsLabel } from "../lib/jobs/openings"

const JOB: JobFeedItem = {
  job_id: "pune", job_title: "Teller", company_name: "Axis Bank", job_description: null,
  location: "Pune, India", is_active: true, skills: [], matched_skill_count: 0, target_role_match: 0,
}

function choice(places: RoleOpening[] | undefined, openings: number | null, chosenId = "pune"): string {
  const client = new QueryClient()
  if (places) client.setQueryData(dataKeys.roleOpenings("pune"), places)
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <OpeningChoice token="tok" jobId="pune" openings={openings} chosenId={chosenId} onChoose={() => {}} />
    </QueryClientProvider>,
  )
}

const PLACES: RoleOpening[] = [
  { job_id: "pune", place: "Pune", openings: 12 },
  { job_id: "mumbai", place: "Mumbai", openings: 1157 },
  { job_id: "thane", place: "Thane", openings: 1 },
]

test("a role with one opening says nothing about openings", () => {
  assert.equal(openingsLabel(1), null)
  assert.equal(openingsLabel(null), null)
  assert.equal(openingsLabel(2247), "2,247 openings")
  assert.equal(choice(undefined, 1), "")
})

test("the card says how many openings, last, never beside the city", () => {
  const html = renderToStaticMarkup(
    <FeedCard data={feedDataFromFeedItem({ ...JOB, openings: 456, min_years_experience: 2 })} />,
  )
  assert.match(html, /2\+ yrs[\s\S]*456 openings/)
  assert.doesNotMatch(html, /hiring/i)
  assert.doesNotMatch(renderToStaticMarkup(<FeedCard data={feedDataFromFeedItem({ ...JOB, openings: 1 })} />), /opening/)
})

test("the places are choices in the server's order, and the one they are on is marked", () => {
  const html = choice(PLACES, 1170)
  assert.ok(html.indexOf("Pune") < html.indexOf("Mumbai") && html.indexOf("Mumbai") < html.indexOf("Thane"))
  assert.equal((html.match(/aria-pressed="true"/g) ?? []).length, 1)
  assert.match(html, /aria-pressed="true"[^>]*>Pune/)
  assert.match(html, /1,157/)
  assert.doesNotMatch(html, /more<\/button>/)
})

test("many places show the first few, and the one picked stays in sight", () => {
  const many = Array.from({ length: 40 }, (_, i) => ({ job_id: `j${i}`, place: `City ${i}`, openings: 1 }))
  const html = choice(many, 40, "j30")
  assert.match(html, />33 more</)
  assert.match(html, /aria-pressed="true"[^>]*>City 30/)
})

test("one place is not a choice, but the count still holds", () => {
  const html = choice([PLACES[0]!], 12)
  assert.match(html, /12 openings/)
  assert.doesNotMatch(html, /<button/)
})

test("a list that sent no description does not say the company posted none", () => {
  assert.equal(railJobFromFeedItem(JOB).job_description_truncated, true)
  assert.equal(railJobFromFeedItem({ ...JOB, job_description: "Count cash." }).job_description_truncated, false)
})
