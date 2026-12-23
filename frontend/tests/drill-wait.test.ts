import test from "node:test"
import assert from "node:assert/strict"
import { waitForDrill } from "../components/preparations/drill-wait"
import type { DrillState } from "../lib/api"

const now = () => Promise.resolve()
const here = () => false

function answers(...list: Array<DrillState | Error>) {
  let i = 0
  return async () => {
    const next = list[Math.min(i++, list.length - 1)]
    if (next instanceof Error) throw next
    return next
  }
}

test("the quiz opens once the drill is written", async () => {
  assert.equal(await waitForDrill(answers("building", "building", "ready"), here, now), "ready")
})

test("a build that stopped short is a failure to try again, not an endless wait", async () => {
  assert.equal(await waitForDrill(answers("building", "idle"), here, now), "failed")
  assert.equal(await waitForDrill(answers("building"), here, now), "failed")
})

test("one dropped connection does not end the wait", async () => {
  assert.equal(await waitForDrill(answers(new Error("offline"), "ready"), here, now), "ready")
})

test("closing the row stops the polling", async () => {
  let reads = 0
  const read = async () => {
    reads += 1
    return "ready" as const
  }
  // Left while the answer was on its way: even "ready" opens nothing.
  assert.equal(await waitForDrill(read, () => reads > 0, now), "left")
  assert.equal(reads, 1)
})
