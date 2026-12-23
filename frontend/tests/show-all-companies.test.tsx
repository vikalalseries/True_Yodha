import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { ShowAllCompanies } from "../components/companies/show-all-companies"

const render = (total: number, folded: boolean) =>
  renderToStaticMarkup(<ShowAllCompanies total={total} folded={folded} onShow={() => {}} />)

test("offers the rest of a folded directory, with its size", () => {
  assert.match(render(276, true), /Show all 276 companies/)
})

test("offers nothing when the list is open or already short", () => {
  assert.equal(render(276, false), "")
  assert.equal(render(30, true), "")
})
