import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { ScoreRing } from "../components/skills/score-ring"

test("ScoreRing draws nothing for change30d when null, undefined, or 0", () => {
  const htmlNull = renderToStaticMarkup(<ScoreRing score={75} change30d={null} />)
  assert.doesNotMatch(htmlNull, /in 30 days/)

  const htmlUndef = renderToStaticMarkup(<ScoreRing score={75} />)
  assert.doesNotMatch(htmlUndef, /in 30 days/)

  const htmlZero = renderToStaticMarkup(<ScoreRing score={75} change30d={0} />)
  assert.doesNotMatch(htmlZero, /in 30 days/)
})

test("ScoreRing renders positive change formatted as +X in 30 days with tm-success", () => {
  const html = renderToStaticMarkup(<ScoreRing score={78} change30d={4} />)
  assert.match(html, /\+4 in 30 days/)
  assert.match(html, /var\(--tm-success\)/)
})

test("ScoreRing renders negative change formatted as -X in 30 days with tm-danger", () => {
  const html = renderToStaticMarkup(<ScoreRing score={65} change30d={-3.2} />)
  assert.match(html, /-3\.2 in 30 days/)
  assert.match(html, /var\(--tm-danger\)/)
})
