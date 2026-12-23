import assert from "node:assert/strict"
import test from "node:test"

import { ApiError } from "../lib/api-error"
import { coach, coachConfigured } from "../lib/coach"
import { publicApiConnectOrigins } from "../lib/public-api"

const URL = "https://coach.example"

function answering(status: number, body: unknown) {
  const asked: { url: string; init: RequestInit }[] = []
  return {
    asked,
    io: {
      url: URL,
      fetch: async (url: string, init: RequestInit) => {
        asked.push({ url, init })
        return new Response(JSON.stringify(body), { status })
      },
    },
  }
}

test("with no address there is no coach", () => {
  assert.equal(coachConfigured, false)
})

test("a person it is not open to is told no, not shown an error", async () => {
  assert.equal(await coach.isOpen("t", answering(403, { detail: "Not yet" }).io), false)
  assert.equal(await coach.isOpen("t", answering(200, { open: true }).io), true)
})

test("a coach that is down is an error, never a no", async () => {
  await assert.rejects(coach.isOpen("t", answering(503, {}).io), (err: unknown) =>
    err instanceof ApiError && err.status === 503)
})

test("the coach's own words reach the person", async () => {
  const { io, asked } = answering(422, { detail: "Say a little more: at least 15 words." })
  await assert.rejects(coach.practise("t", "q1", "I did it", io), /at least 15 words/)
  assert.equal(asked[0]?.url, `${URL}/practice`)
  assert.equal(asked[0]?.init.body, JSON.stringify({ question: "q1", answer: "I did it" }))
})

test("the page may only reach the coach when it has an address", () => {
  const api = "https://api.himyro.com"
  assert.deepEqual(publicApiConnectOrigins({ NEXT_PUBLIC_API_URL: api }), [api])
  assert.deepEqual(publicApiConnectOrigins({ NEXT_PUBLIC_API_URL: api, NEXT_PUBLIC_COACH_URL: URL }), [api, URL])
})
