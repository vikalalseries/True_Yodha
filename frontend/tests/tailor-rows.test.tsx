import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { TailorRows } from "../components/cv/builder/reservoir-profile"

const targets = [
  { job_id: "1", title: "Data intern", company: "Acme" },
  { job_id: "2", title: "Analyst", company: "Beta" },
]
const rows = (tailoring: string | null) =>
  renderToStaticMarkup(<TailorRows targets={targets} tailoring={tailoring} onPick={() => {}} />)
    .match(/<button[^>]*>/g) ?? []
const busy = (tag: string) => tag.includes('aria-busy="true"')
const off = (tag: string) => / disabled(=""|>| )/.test(tag)

test("only the pressed row is busy, and no second run can start", () => {
  assert.deepEqual(rows("2").map(tag => [busy(tag), off(tag)]), [[false, true], [true, false]])
})

test("every row can be picked while nothing is running", () => {
  assert.deepEqual(rows(null).map(tag => [busy(tag), off(tag)]), [[false, false], [false, false]])
})
