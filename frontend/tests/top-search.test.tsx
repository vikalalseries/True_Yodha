/** The top bar search and the phone tabs (#80), through their interfaces (ADR-0028). */
import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import type { CVVersion, GlobalJobHit } from "../lib/api"
import { SearchResultList, searchResults } from "../components/shell/top-search"
import { activeTab } from "../mobile/shell"

const version = (job_id: string | null, job_title: string, created_at: string) =>
  ({ job_id, job_title, company_name: "Acme", title: null, created_at }) as CVVersion
const none = { jobs: [], companies: [], versions: [] }

test("with nothing typed, search offers the pages", () => {
  const results = searchResults("", { ...none, versions: [version("1", "Analyst", "2026-12-01")] })

  assert.ok(results.length > 0)
  assert.ok(results.every((r) => r.group === "Pages"))
})

test("jobs, companies and your CVs each open where they live", () => {
  const results = searchResults("an", {
    jobs: [{ job_id: "9", job_title: "Data Analyst", company_name: "Acme" } as GlobalJobHit],
    companies: ["Anthill"],
    versions: [
      version("7", "Analyst", "2026-12-01"),
      version("7", "Analyst", "2026-12-05"),
      version(null, "Analyst main", "2026-12-06"),
    ],
  })
  const hrefs = results.filter((r) => r.group !== "Pages").map((r) => r.href)

  assert.deepEqual(hrefs, ["/intel?q=Data%20Analyst", "/companies/Anthill", "/cv?jobId=7"])
})

test("the list marks the row Enter will open", () => {
  const results = searchResults("cv", none)
  const html = renderToStaticMarkup(<SearchResultList results={results} active={0} onPick={() => {}} />)

  assert.match(html, /aria-selected="true"/)
  assert.match(html, /href="\/cv"/)
  assert.match(renderToStaticMarkup(<SearchResultList results={[]} active={0} onPick={() => {}} />), /Nothing matches/)
})

test("the Saved, Tailored and Applied tabs of Jobs light Collections on a phone", () => {
  assert.equal(activeTab("/market", null), "jobs")
  assert.equal(activeTab("/market", "saved"), "collections")
  assert.equal(activeTab("/market", "applied"), "collections")
  assert.equal(activeTab("/collections", null), "collections")
  assert.equal(activeTab("/cv", null), "cv")
  assert.equal(activeTab("/preparations/7", null), "prep")
  assert.equal(activeTab("/me", null), null)
})
