import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { DecisionButtons } from "../components/internships/decision-buttons"

function buttons(deciding: "clear" | "refuse" | null, settled = false) {
  const html = renderToStaticMarkup(
    <DecisionButtons
      options={[{ value: "clear", label: "Clear", settled }, { value: "refuse", label: "Refuse" }]}
      deciding={deciding}
      onDecide={() => {}}
    />,
  )
  return html.match(/<button[^>]*>/g) ?? []
}

const busy = (tag: string) => tag.includes('aria-busy="true"')
const off = (tag: string) => / disabled(=""|>| )/.test(tag)

test("both can be pressed while nothing is saving", () => {
  assert.deepEqual(buttons(null).map(tag => [busy(tag), off(tag)]), [[false, false], [false, false]])
})

test("the pressed one is busy and keeps focus, the other is unavailable", () => {
  assert.deepEqual(buttons("clear").map(tag => [busy(tag), off(tag)]), [[true, false], [false, true]])
  assert.deepEqual(buttons("refuse").map(tag => [busy(tag), off(tag)]), [[false, true], [true, false]])
})

test("a choice already made cannot be made again", () => {
  assert.deepEqual(buttons(null, true).map(off), [true, false])
})
