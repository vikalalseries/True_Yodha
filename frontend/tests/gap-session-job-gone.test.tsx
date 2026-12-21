/**
 * A saved job Myro has delisted answers 404 from /cv/{id}/gap-plan for ever.
 * "Couldn't read your gaps. Try again." was a dead end there (live, QA account,
 * 2026-12-21: Genpact and Qualcomm saved jobs). Only a failure a retry can fix
 * may offer Try again.
 */
import assert from "node:assert/strict"
import test from "node:test"

import { gapLoadFailure } from "../components/cv/builder/gap-session"
import { ApiError } from "../lib/api-error"

test("a job that is gone says so and offers no retry", () => {
  const out = gapLoadFailure(new ApiError("Job not found", { kind: "http", status: 404 }))
  assert.equal(out.retryable, false)
  assert.match(out.message, /no longer listed/)
})

test("a server failure keeps the retry", () => {
  const out = gapLoadFailure(new ApiError("boom", { kind: "http", status: 500 }))
  assert.equal(out.retryable, true)
  assert.match(out.message, /Try again/)
})

test("a timeout keeps the retry", () => {
  const out = gapLoadFailure(new ApiError("slow", { kind: "timeout" }))
  assert.equal(out.retryable, true)
})

test("a missing CV (409) is not reported as a delisted job", () => {
  const out = gapLoadFailure(new ApiError("Upload a CV", { kind: "http", status: 409 }))
  assert.doesNotMatch(out.message, /no longer listed/)
})

test("a non-API error keeps the retry", () => {
  assert.equal(gapLoadFailure(new Error("x")).retryable, true)
})
