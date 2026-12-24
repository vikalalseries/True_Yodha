/**
 * /hiring — the sector hiring panel.
 *
 * The 30-day inflow caption sits before its bar, and the withdrawn
 * `still_advertised_rate` field is never rendered even when present on the API
 * payload (withdrawn 2026-12-24, marketing/OUTREACH.md §2C).
 */
import assert from "node:assert/strict"
import test from "node:test"

import { renderToStaticMarkup } from "react-dom/server"

import { HiringPanel } from "../components/hiring/hiring-panel"
import type { HiringPanelResponse } from "../lib/api"

const data: HiringPanelResponse = {
  method: "v1",
  computed_at: "2026-12-21T00:00:00Z",
  coverage: {
    min_live_roles: 50, min_employers: 5, sectors_published: 1, sectors_tracked: 1,
    live_roles_published: 400, live_roles_tracked: 400,
  },
  sectors: [{
    sector: "IT Services", live_roles: 400, employers: 12, new_roles_30d: 120, new_share: 0.3,
    role_families: 20, top_roles: [], top_skills: [], seniority_mix: [], still_advertised_rate: 0.62,
  }],
}

test("the 30-day caption comes before its bar and after the header figures", () => {
  const html = renderToStaticMarkup(<HiringPanel data={data} />)
  const roleFamilies = html.indexOf("Role families")
  const caption = html.indexOf("30% first seen in the last 30 days")
  const bar = html.indexOf('class="hp-bar"')
  assert.ok(roleFamilies > -1 && caption > -1 && bar > -1)
  assert.ok(roleFamilies < caption, "the caption follows the header figures")
  assert.ok(caption < bar, "the bar follows its own caption")
})

test("the caption still carries the count behind the share", () => {
  const html = renderToStaticMarkup(<HiringPanel data={data} />)
  assert.match(html, /120<!-- --> of <!-- -->400|120 of 400/)
})

test("withdrawn still-advertised rate and ghost-index links never render on /hiring", () => {
  const html = renderToStaticMarkup(<HiringPanel data={data} />)
  assert.doesNotMatch(html, /Still advertised/i)
  assert.doesNotMatch(html, /62%/)
  assert.doesNotMatch(html, /\/ghost-index/)
})
