import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { ScopeTable } from "../components/ghost-index/ghost-index-report"
import type { GhostIndexRow } from "../lib/api"

const row = {
  scope_key: "BFSI", still_advertised_rate: 0.58, still_advertised: 197, feed_overlap: 340,
  avg_days_still_advertised: 40, ad_pulled_after_close: 12, median_days_to_pull: 5,
} as GhostIndexRow

test("every figure carries its column name, for the phone layout", () => {
  const html = renderToStaticMarkup(<ScopeTable rows={[row]} caption="By sector" label="Sector" />)
  const columns = [...html.matchAll(/<th scope="col"[^>]*>([^<]+)<\/th>/g)].slice(1).map(m => m[1])
  const labels = [...html.matchAll(/data-label="([^"]+)"/g)].map(m => m[1])
  assert.deepEqual(labels, columns)
})
