/**
 * Deep Pre-flight Order client controller (ADR-0028).
 *
 * Concentrates client-side Pre-flight Order invariants behind one
 * framework-free interface so rapid-tap fencing and optimistic line mutations
 * are verified directly through the interface without mounting React.
 *
 * Conversational search adjustments moved to Myro Mentor (`store/mentorStore`),
 * so this module owns line sequencing and cache merging only.
 */

import type { Order, OrderState } from "./types"

export interface LineSequencer {
  issue: () => number
  /** True only when no newer click has been issued since this request left. */
  shouldLand: (seq: number) => boolean
  currentIssued: () => number
}

/**
 * Rapid-tap fencing for serialised line mutations.
 *
 * When a user taps Yes on three guesses in a row (seq 1, 2, 3), reply 1 carries
 * the server's pre-tap-2/3 view of the `lines` array. Merging reply 1 while
 * seq 2 and 3 are still in flight visually un-clicks guesses 2 and 3. Only the
 * latest issued tap may overwrite the optimistic cache.
 */
export function createLineSequencer(): LineSequencer {
  let issued = 0
  return {
    issue: () => {
      issued += 1
      return issued
    },
    shouldLand: (seq: number) => seq === issued,
    currentIssued: () => issued,
  }
}

export function mergeOrderState(prev: Order | undefined, next: OrderState): Order | undefined {
  return prev ? { ...prev, ...next } : undefined
}

export function patchOrderLine(
  order: Order | undefined,
  lineId: string,
  patch: Partial<Order["lines"][number]>,
): Order | undefined {
  if (!order) return undefined
  return {
    ...order,
    lines: order.lines.map((line) => (line.id === lineId ? { ...line, ...patch } : line)),
  }
}

export function optimisticRewordPatch(text: string): Partial<Order["lines"][number]> {
  return {
    text,
    status: "kept",
    source: "user_reworded",
    source_note: "reworded by you — this is what Myro runs",
    unusable: false,
  }
}
