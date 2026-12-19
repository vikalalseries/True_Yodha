/**
 * Busy is not disabled (ADR-0028). Call sites pass `loading` for a running
 * mutation and keep `disabled` for a control that is genuinely unavailable.
 */
import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { Button } from "../components/ui/button"

test("a loading Button states busy, stays focusable and keeps its label", () => {
  const html = renderToStaticMarkup(<Button loading>Saving</Button>)

  assert.match(html, /aria-busy="true"/)
  assert.match(html, /Saving/)
  assert.doesNotMatch(html, /\sdisabled(=|\s|>)/)
})

test("an idle Button is neither busy nor disabled", () => {
  const html = renderToStaticMarkup(<Button>Save</Button>)

  assert.doesNotMatch(html, /aria-busy/)
  assert.doesNotMatch(html, /\sdisabled(=|\s|>)/)
})

test("an unavailable Button is disabled but not busy", () => {
  const html = renderToStaticMarkup(<Button disabled>Save</Button>)

  assert.match(html, /\sdisabled(=|\s|>)/)
  assert.doesNotMatch(html, /aria-busy/)
})

test("an inline link Button keeps its words and states busy without being disabled", () => {
  const html = renderToStaticMarkup(<Button variant="inline" loading>Forgetting</Button>)

  assert.match(html, /aria-busy="true"/)
  assert.match(html, /Forgetting/)
  assert.match(html, /underline/)
  assert.doesNotMatch(html, /\sdisabled(=|\s|>)/)
})
