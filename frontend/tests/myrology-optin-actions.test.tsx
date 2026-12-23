import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { OptInActions } from "../components/myrology-optin-prompt"

const render = (saving: boolean, failed = false) =>
  renderToStaticMarkup(<OptInActions saving={saving} failed={failed} onLater={() => {}} onConfirm={() => {}} />)
const buttons = (html: string) => html.match(/<button[^>]*>/g) ?? []
const off = (tag: string) => / disabled(=""|>| )/.test(tag)

test("while saving, the pressed answer is busy and the other is unavailable", () => {
  const [later = "", confirm = ""] = buttons(render(true))
  assert.equal(off(later), true)
  assert.equal(off(confirm), false)
  assert.match(confirm, /aria-busy="true"/)
})

test("both can be pressed otherwise", () => {
  assert.deepEqual(buttons(render(false)).map(off), [false, false])
})

test("a failed save says so", () => {
  assert.match(render(false, true), /role="alert"/)
  assert.doesNotMatch(render(false), /role="alert"/)
})
