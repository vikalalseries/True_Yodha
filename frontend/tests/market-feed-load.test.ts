import assert from "node:assert/strict"
import test from "node:test"
import { nextStalled, warmPollInterval, type WarmSnapshot } from "../components/market/use-feed-warm"

const snapshot: WarmSnapshot = { ranked: 0, reading: true, read: 22, stalled: 0 }

test("re-reads while jobs are still being read", () => {
  assert.equal(warmPollInterval(1, snapshot), 15_000)
})

test("stops once the batch is done", () => {
  assert.equal(warmPollInterval(1, { ...snapshot, reading: false, ranked: 13 }), false)
})

test("stops when the read count has not moved for two minutes", () => {
  let data = snapshot
  for (let poll = 1; poll <= 8; poll += 1) {
    assert.equal(warmPollInterval(poll, data), 15_000)
    data = { ...data, stalled: nextStalled(data, 22) }
  }
  assert.equal(warmPollInterval(9, data), false)
})

test("progress restarts the stall count", () => {
  assert.equal(nextStalled({ ...snapshot, stalled: 5 }, 23), 0)
})
