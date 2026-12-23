/**
 * Mentor Send. Empty text disables it (a rule about the text); a running send
 * does not (busy is not disabled): it shows the dots, keeps its name, and is
 * marked busy.
 */
import assert from "node:assert/strict"
import test from "node:test"

import { renderToStaticMarkup } from "react-dom/server"

import { ChatSendButton } from "../components/myro/chat-send-button"

const render = (hasText: boolean, pending: boolean) =>
  renderToStaticMarkup(<ChatSendButton hasText={hasText} pending={pending} onSend={() => {}} />)

test("with text and nothing running, Send is an enabled arrow button", () => {
  const html = render(true, false)
  assert.match(html, /aria-label="Send"/)
  assert.match(html, /<svg/)
  assert.doesNotMatch(html, /\sdisabled=""/)
  assert.doesNotMatch(html, /aria-busy/)
})

test("with no text, Send is disabled", () => {
  assert.match(render(false, false), /\sdisabled=""/)
})

test("while sending, Send is busy, not disabled, and shows dots instead of the arrow", () => {
  const html = render(true, true)
  assert.match(html, /aria-busy="true"/)
  assert.doesNotMatch(html, /disabled=""/)
  assert.doesNotMatch(html, /<svg/)
  assert.match(html, /aria-label="Send"/)
  assert.match(html, /·/)
})
