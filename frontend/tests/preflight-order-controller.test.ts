/**
 * Deep Pre-flight Order controller interface tests (ADR-0028).
 *
 * Tests rapid-tap fencing and optimistic line mutations directly through the
 * framework-free controller module.
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  createLineSequencer,
  mergeOrderState,
  optimisticRewordPatch,
  patchOrderLine,
} from "../lib/preflight/order-controller"
import type { Order, OrderState } from "../lib/preflight/types"

const BASE_ORDER: Order = {
  said: "supply chain",
  lines: [
    {
      id: "l1",
      kind: "role",
      text: "Supply Chain Manager",
      source: "myro_inferred",
      origin: "memory_import",
      status: "unanswered",
    },
    {
      id: "l2",
      kind: "location",
      text: "Mumbai",
      source: "user_said",
      origin: "preflight",
      status: "kept",
    },
  ],
  log: [],
  memory_count: 1,
  cv_readiness: "ready",
}

test("line sequencer only lets the latest issued tap overwrite the optimistic cache", () => {
  const seq = createLineSequencer()
  const first = seq.issue()
  const second = seq.issue()
  const third = seq.issue()

  assert.equal(seq.currentIssued(), 3)
  assert.equal(seq.shouldLand(first), false)
  assert.equal(seq.shouldLand(second), false)
  assert.equal(seq.shouldLand(third), true)
})

test("patchOrderLine updates only the targeted line optimistically", () => {
  const patched = patchOrderLine(BASE_ORDER, "l1", optimisticRewordPatch("Operations Lead"))
  assert.ok(patched)
  assert.equal(patched.lines[0]?.text, "Operations Lead")
  assert.equal(patched.lines[0]?.status, "kept")
  assert.equal(patched.lines[0]?.source, "user_reworded")
  assert.equal(patched.lines[1]?.text, "Mumbai")
})

test("mergeOrderState preserves opening-only fields while folding server updates", () => {
  const next: OrderState = {
    said: "supply chain",
    lines: [BASE_ORDER.lines[1]!],
    log: [{ id: "e1", kind: "drop", line_id: "l1", text: "Supply Chain Manager" }],
    updated_at: "2026-12-24T00:00:00Z",
  }
  const merged = mergeOrderState(BASE_ORDER, next)
  assert.ok(merged)
  assert.equal(merged.lines.length, 1)
  assert.equal(merged.cv_readiness, "ready")
  assert.equal(merged.memory_count, 1)
})
