import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"
import { MarketStatsCard } from "../app/signup/institutions/market-stats"
import type { PublicStatsResponse } from "../lib/api"

const stats = {
  jobs_tracked: 79183,
  companies_monitored: 271,
  total_industries: 24,
  as_of: "2026-12-23T09:41:00Z",
} as PublicStatsResponse

test("shows the counts the server sent, with their own timestamp", () => {
  const html = renderToStaticMarkup(<MarketStatsCard stats={stats} />)
  assert.match(html, /79,183/)
  assert.match(html, /271/)
  assert.match(html, /24/)
  assert.match(html, /UPDATED 09:41 UTC/)
})

test("draws nothing before the counts are read", () => {
  assert.equal(renderToStaticMarkup(<MarketStatsCard stats={null} />), "")
})

test("draws nothing rather than a zero", () => {
  const empty = { ...stats, companies_monitored: 0 }
  assert.equal(renderToStaticMarkup(<MarketStatsCard stats={empty} />), "")
})
