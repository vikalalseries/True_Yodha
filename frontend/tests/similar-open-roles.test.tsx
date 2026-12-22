/**
 * A gone role says so and hands over what is still open like it, on every Apply
 * surface (Shivam, 2026-12-23). The band renders the server's pick; it never
 * wires its own "find similar".
 */
import assert from "node:assert/strict"
import test from "node:test"
import * as React from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { ApplyCapturePrompt } from "../components/jobs/apply-capture-prompt"
import type { ApplyCapture } from "../components/jobs/use-apply-capture"
import type { SimilarOpen } from "../lib/api"

function closedBand(similar: SimilarOpen): string {
  const client = new QueryClient()
  client.setQueryData(["similarOpen", "8288466"], similar)
  const capture = { state: "closed", pending: false, jobId: "8288466", token: "tok" } as unknown as ApplyCapture
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <ApplyCapturePrompt capture={capture} />
    </QueryClientProvider>,
  )
}

test("a closed role lists the open roles like it, each opening on the market", () => {
  const html = closedBand({
    cluster: "Sales & Marketing",
    roles: [
      { job_id: "526629", job_title: "Account Manager", company_name: "Siemens", location: "Mumbai" },
      { job_id: "1205889", job_title: "Commercial Account Manager", company_name: "HP (HPE)", location: "Bengaluru" },
    ],
  })

  assert.match(html, /Account Manager/)
  assert.match(html, /href="\/market\?jobId=526629"/)
  assert.match(html, /Siemens · Mumbai/)
  assert.match(html, /href="\/market\?cluster=Sales%20%26%20Marketing"[^>]*>More like it/)
  assert.doesNotMatch(html, /Find live alternatives/)
})

test("with nothing open like it, the band still leads somewhere", () => {
  const html = closedBand({ cluster: null, roles: [] })

  assert.match(html, /href="\/market"[^>]*>Open roles like it/)
})
