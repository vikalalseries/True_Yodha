import assert from "node:assert/strict"
import test from "node:test"
import React from "react"
import { renderToStaticMarkup } from "react-dom/server"

import { FeedCard } from "../components/jobs/feed-card"
import type { CompanyJobCard } from "../lib/api"
import { feedDataFromCompanyJob } from "../lib/jobs/card-view"
import { companyRoleSummary, openingsLabel } from "../lib/jobs/openings"

test("openingsLabel prints 'N openings' only when a role has more than one opening (#82)", () => {
  assert.equal(openingsLabel(null), null)
  assert.equal(openingsLabel(undefined), null)
  assert.equal(openingsLabel(0), null)
  assert.equal(openingsLabel(1), null)
  assert.equal(openingsLabel(2), "2 openings")
  assert.equal(openingsLabel(456), "456 openings")
  assert.equal(openingsLabel(2247), "2,247 openings")
})

test("companyRoleSummary reads Axis Bank as '700 roles · 9,356 openings' and avoids duplicate counts", () => {
  assert.equal(companyRoleSummary(700, 9356), "700 roles · 9,356 openings")
  assert.equal(companyRoleSummary(1, 5), "1 role · 5 openings")
  assert.equal(companyRoleSummary(42, 42), "42 open roles")
  assert.equal(companyRoleSummary(null, 42), "42 open roles")
  assert.equal(companyRoleSummary(1, 1), "1 open role")
  assert.equal(companyRoleSummary(0, 0), "No open roles")
})

test("company job cards place openings last in the logistics strip and render through FeedCard", () => {
  const multi: CompanyJobCard = {
    job_id: "axis_1",
    title: "RB-LS: Business Development Associate",
    location: "Mumbai, Maharashtra, India",
    location_city: "Mumbai",
    location_country: "India",
    location_mode: "onsite",
    primary_skills: ["SQL (Programming Language)", "Sales"],
    openings: 2247,
  }
  const data = feedDataFromCompanyJob(multi)
  assert.deepEqual(
    data.logistics.map((item) => `${item.kind}:${item.label}`),
    ["location:Mumbai", "mode:On-site", "openings:2,247 openings"],
  )

  const html = renderToStaticMarkup(<FeedCard variant="compact" data={data} />)
  assert.match(html, /RB-LS: Business Development Associate/)
  assert.match(html, /Mumbai/)
  assert.match(html, /2,247 openings/)
  assert.doesNotMatch(html, /hiring\s+[\d,]+\s+people/i)

  const single: CompanyJobCard = { ...multi, job_id: "axis_2", openings: 1 }
  assert.deepEqual(
    feedDataFromCompanyJob(single).logistics.map((item) => item.kind),
    ["location", "mode"],
  )
})
