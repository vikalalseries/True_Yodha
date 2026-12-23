import assert from "node:assert/strict"
import test from "node:test"
import React from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import type { JobFeedItem } from "../lib/api"
import { HostedBand } from "../components/internships/hosted-band"
import { InternshipsSurface } from "../components/internships/internships-surface"
import { hostedJobsForJobsLane, visibleLanes } from "../components/market/feed-types"

function hostedItem(overrides: Partial<JobFeedItem> = {}): JobFeedItem {
  return {
    job_id: "myro_1",
    job_title: "QA test intern",
    company_name: "Myro QA (test, ignore)",
    location: null,
    location_mode: "remote",
    locations: [],
    listing_venue: "myro",
    employment_kind: "internship",
    seniority_level: "intern",
    stipend_low_inr: 1000,
    stipend_high_inr: 1000,
    duration_months: 1,
    skills: ["testing"],
    matched_skills: [],
    matched_skill_count: 0,
    target_role_match: 0,
    ...overrides,
  } as JobFeedItem
}

function renderBand(items: JobFeedItem[]): string {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderToStaticMarkup(
    <QueryClientProvider client={qc}>
      <HostedBand token="t1" hasCv items={items} />
    </QueryClientProvider>,
  )
}

test("Myro Supported lane appears only when one is live, and never strands the user on it", () => {
  assert.deepEqual(visibleLanes("jobs", false).map(([l]) => l), ["jobs", "internships"])
  assert.deepEqual(visibleLanes("jobs", true).map(([l]) => l), ["jobs", "internships", "hosted"])
  assert.deepEqual(visibleLanes("hosted", false).map(([l]) => l), ["jobs", "internships", "hosted"])
})

test("HostedBand on the Jobs lane never renders Myro Supported internships", () => {
  const intern = hostedItem()
  assert.deepEqual(hostedJobsForJobsLane([intern]), [])
  assert.equal(renderBand([intern]), "")
})

test("HostedBand renders full-time Myro Supported roles through the unified One Home JobCard and StageActions", () => {
  const fullTime = hostedItem({
    job_id: "myro_ft_1",
    job_title: "Area Sales Manager",
    company_name: "Acme India",
    employment_kind: "full_time",
    seniority_level: null,
    stipend_low_inr: null,
    stipend_high_inr: null,
    duration_months: null,
    min_years_experience: 3,
    max_years_experience: 6,
    skills: ["Sales", "CRM"],
  })
  const html = renderBand([fullTime])

  // Sentence-case One Home section header, no legacy uppercase kicker
  assert.match(html, /<h2>Myro Supported<\/h2>/)
  assert.doesNotMatch(html, /intern-kicker|intern-band/)

  // Canonical One Home JobCard rail + Cast & Stamped StageActions strip
  assert.match(html, /Why you fit/)
  assert.match(html, /Skills/)
  assert.match(html, /Reach/)
  assert.match(html, />JD</)
  assert.match(html, /tm-triage-btn/)
  assert.match(html, /Apply here/)
  assert.match(html, /Tailor CV/)
  assert.match(html, /Skip/)
  assert.match(html, /Save/)

  // Legacy broken strip is completely retired
  assert.doesNotMatch(html, /CV for this role/)
  assert.doesNotMatch(html, /Not for me/)
  assert.doesNotMatch(html, /intern-submit|intern-secondary/)
})

test("InternshipsSurface reserves FeedCardSkeleton space while loading and keeps valid heading order", () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const html = renderToStaticMarkup(
    <QueryClientProvider client={qc}>
      <InternshipsSurface />
    </QueryClientProvider>,
  )
  assert.match(html, /<h1 class="intern-title">Internships<\/h1>/)
  assert.match(html, /<h2 class="sr-only">Open internships<\/h2>/)
  assert.match(html, /aria-busy="true"/)
  assert.match(html, /fc-card fc-row/)
})
