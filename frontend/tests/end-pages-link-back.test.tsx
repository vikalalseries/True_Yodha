/**
 * UX-17. An end page with nothing left to do must not strand the visitor: the
 * expired and finished unsubscribe states, and the extension handshake's error,
 * each carry a way back to Myro. The pending state keeps only its one decision.
 */
import assert from "node:assert/strict"
import test from "node:test"

import { renderToStaticMarkup } from "react-dom/server"

import { ConnectError } from "../components/loading/extension-connect-error"
import { UnsubscribeButton } from "../app/unsubscribe/unsubscribe-button"

test("an expired unsubscribe link says so and links back to Myro", () => {
  const html = renderToStaticMarkup(<UnsubscribeButton token="" />)
  assert.match(html, /This link has expired/)
  assert.match(html, /href="\/"/)
  assert.match(html, /Back to Myro/)
})

test("a live unsubscribe link offers the one decision, not an exit", () => {
  const html = renderToStaticMarkup(<UnsubscribeButton token="abc" />)
  assert.match(html, /Unsubscribe/)
  assert.doesNotMatch(html, /Back to Myro/)
})

test("a failed extension handshake keeps its message and links back to Myro", () => {
  const html = renderToStaticMarkup(<ConnectError message="This connect link is invalid." />)
  assert.match(html, /This connect link is invalid\./)
  assert.match(html, /href="\/"/)
  assert.match(html, /Back to Myro/)
})
