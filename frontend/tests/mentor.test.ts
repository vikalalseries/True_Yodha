import assert from "node:assert/strict"
import test from "node:test"

import { ApiError } from "../lib/api-error"
import { jobInView, mentor, mentorConfigured } from "../lib/mentor"
import { publicApiConnectOrigins } from "../lib/public-api"
import { asMessages, loadPersistedEntries, refreshKeysFor, savePersistedEntries, useMentorStore, type MentorEntry } from "../store/mentorStore"

const URL = "https://mentor.example"

function answering(status: number, body: string) {
  const asked: { url: string; init: RequestInit }[] = []
  return {
    asked,
    io: {
      url: URL,
      fetch: async (url: string, init: RequestInit) => {
        asked.push({ url, init })
        return new Response(body, { status })
      },
    },
  }
}

test("with no address there is no Mentor", () => {
  assert.equal(mentorConfigured, false)
})

test("the reply comes after what it looked up, even when a line arrives in two pieces", async () => {
  const lines = ['{"doing": "Opening your prep"}\n{"rep', 'ly": "Start with Deloitte.", "cards": []}\n']
  const body = new ReadableStream<Uint8Array>({
    start(stream) {
      for (const piece of lines) stream.enqueue(new TextEncoder().encode(piece))
      stream.close()
    },
  })
  const doing: string[] = []
  const io = { url: URL, fetch: async () => new Response(body) }
  const got = await mentor.ask("t", [{ role: "user", content: "Hi" }], null, (d) => doing.push(d), io)
  assert.deepEqual(doing, ["Opening your prep"])
  assert.deepEqual(got, { reply: "Start with Deloitte.", cards: [] })
})

test("a reply that breaks off is an error, never an empty answer", async () => {
  const { io } = answering(200, '{"doing": "Opening your prep"}\n')
  await assert.rejects(mentor.ask("t", [], null, () => {}, io), /stopped halfway/)
})

test("Mentor's own words reach the person", async () => {
  const { io, asked } = answering(422, '{"detail": "Say a little more: at least 15 words."}')
  await assert.rejects(mentor.mark("t", "q1", "I did it", io), (err: unknown) =>
    err instanceof ApiError && err.status === 422 && /at least 15 words/.test(err.message))
  assert.equal(asked[0]?.url, `${URL}/practice`)
})

test("the job on screen comes from the address", () => {
  const at = (pathname: string, search = "") => jobInView({ pathname, search })
  assert.equal(at("/preparations/8222299"), "8222299")
  assert.equal(at("/preparations/role"), null)
  assert.equal(at("/cv", "?jobId=P-1"), "P-1")
  assert.equal(at("/market", "?jobId=R%2F2"), "R/2")
  assert.equal(at("/newsletter", "?jobId=P-1"), null)
  assert.equal(at("/market"), null)
})

test("Mentor reads back what was said and marked, and not its own failures", () => {
  const question = { id: "q", text: "Tell me about a time." }
  const review = {
    marks: { answers_it: 1, your_part: 0, specific: 0, result: 0 }, verdict: "weak", good: "",
    fix: "Say what changed.", better: "", next_due: "2026-12-25", moved_room: false, cards: [],
  } as const
  const entries: MentorEntry[] = [
    { id: 1, kind: "question", question, lastFix: null },
    { id: 2, kind: "said", who: "me", text: "I did it." },
    { id: 3, kind: "said", who: "mentor", text: "Myro is busy.", failed: true },
    { id: 4, kind: "review", review: { ...review, cards: [] }, question, answer: "I did it." },
  ]
  assert.deepEqual(asMessages(entries), [
    { role: "assistant", content: "Tell me about a time." },
    { role: "user", content: "I did it." },
    { role: "assistant", content: "Marked weak. Say what changed." },
  ])
})

test("the page may only reach Mentor when it has an address", () => {
  const api = "https://api.himyro.com"
  assert.deepEqual(publicApiConnectOrigins({ NEXT_PUBLIC_API_URL: api }), [api])
  assert.deepEqual(publicApiConnectOrigins({ NEXT_PUBLIC_API_URL: api, NEXT_PUBLIC_MENTOR_URL: URL }), [api, URL])
})

test("confirmed Mentor cards invalidate every surface whose state moved", () => {
  const targetKeys = refreshKeysFor("update_targets").map((k) => k.join(":"))
  assert.ok(targetKeys.includes("preflight:order"), "updating targets must refresh MYRO SEARCH Order")
  assert.ok(targetKeys.includes("preflight:price"))
  assert.ok(targetKeys.includes("tracks"))

  const cvKeys = refreshKeysFor("edit_master_cv").map((k) => k.join(":"))
  assert.ok(cvKeys.includes("cvVersions"))
  assert.ok(cvKeys.includes("userMemory"))

  const memKeys = refreshKeysFor("remember").map((k) => k.join(":"))
  assert.ok(memKeys.includes("preflight:order"))
})

test("Mentor keeps the conversation across reloads and opens with today's question on its way", () => {
  const bag = new Map<string, string>()
  const fakeWindow = {
    location: { pathname: "/market", search: "" },
    sessionStorage: {
      getItem: (k: string) => bag.get(k) ?? null,
      setItem: (k: string, v: string) => { bag.set(k, v) },
    },
  }
  const prevWindow = (globalThis as { window?: unknown }).window
  ;(globalThis as { window?: unknown }).window = fakeWindow
  try {
    const entries: MentorEntry[] = [
      { id: 1, kind: "said", who: "mentor", text: "Hi Namitha." },
      { id: 2, kind: "said", who: "me", text: "Switch me to Strategy & Marketing" },
      { id: 3, kind: "said", who: "mentor", text: "That did not go through.", failed: true, retry: () => {} },
    ]
    savePersistedEntries("user-namitha", entries)
    const restored = loadPersistedEntries("user-namitha")
    assert.equal(restored.length, 2, "a failure without its Try again is a dead end, so it is not kept")
    assert.equal(restored[1]?.kind === "said" ? restored[1].text : "", "Switch me to Strategy & Marketing")

    // The question comes on its own, and the box is never locked while it does.
    const fakeToken = `hdr.${Buffer.from(JSON.stringify({ sub: "user-fresh-toggle" })).toString("base64url")}.sig`
    useMentorStore.setState({ open: false, entries: [], doing: null, answering: null, draft: "" })
    useMentorStore.getState().toggle(fakeToken, "Namitha")
    assert.equal(useMentorStore.getState().open, true)
    assert.equal(useMentorStore.getState().finding, true)
    assert.equal(useMentorStore.getState().doing, null)
    assert.equal(useMentorStore.getState().entries.length, 1)
  } finally {
    if (prevWindow === undefined) delete (globalThis as { window?: unknown }).window
    else (globalThis as { window?: unknown }).window = prevWindow
  }
})

test("mentor.due calls GET /due with bearer auth and returns the due-question status", async () => {
  const payload = { due: true, due_count: 1, done_today: 0, next_due: "2026-12-24" }
  const { io, asked } = answering(200, JSON.stringify(payload))
  const got = await mentor.due("tok-123", io)
  assert.deepEqual(got, payload)
  assert.equal(asked[0]?.url, `${URL}/due`)
  assert.equal(asked[0]?.init.method, "GET")
  assert.deepEqual(asked[0]?.init.headers, { Authorization: "Bearer tok-123", "Content-Type": "application/json" })
})

test("apply_job cards stream with apply destination metadata and invalidate prep + applications on submit", async () => {
  const payload = JSON.stringify({
    reply: "Go ahead and apply directly on Sanofi.",
    cards: [
      {
        kind: "apply_job",
        title: "Apply at Sanofi",
        job_id: "J8",
        job_title: "Manager",
        company: "Sanofi",
        source_url: "https://sanofi.wd3.myworkdayjobs.com/jobs/J8",
        listing_venue: "career_page",
        listing_confidence: "active",
        primary: true,
      },
      { kind: "open", title: "Tailor CV for Sanofi", href: "/cv?jobId=J8" },
      { kind: "open", title: "Quiz: SQL L2", href: "/preparations/J8?step=2&skill=SQL" },
    ],
  })
  const { io } = answering(200, `${payload}\n`)
  const got = await mentor.ask("t", [{ role: "user", content: "No I directly want to apply" }], null, () => {}, io)
  assert.equal(got.cards.length, 3)
  assert.equal(got.cards[0]?.kind, "apply_job")
  assert.equal(got.cards[0]?.primary, true)
  const applyKeys = refreshKeysFor("apply_job").map((k) => k.join(":"))
  assert.ok(applyKeys.includes("prep-ladder"))
  assert.ok(applyKeys.includes("applications"))
})

test("job-scoped practise cards pass their explicit jobId even when opened from /market", async () => {
  const { io, asked } = answering(200, JSON.stringify({ question: { id: "q1", text: "Tell me about Sanofi." }, next_due: null }))
  const got = await mentor.today("t", "J8", true, io)
  assert.equal(got.question?.id, "q1")
  assert.equal(asked[0]?.url, `${URL}/today?job_id=J8&another=true`)
})
