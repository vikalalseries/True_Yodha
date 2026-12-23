"use client"

/**
 * The one query key for the order, and the mutations both surfaces share.
 *
 * The handoff's non-negotiable: the pre-flight gate and the market bottom-sheet
 * operate on ONE targeting record. That is only true in the UI if they also
 * share a cache entry — two components each holding their own copy of "the
 * order" is exactly the split the record was introduced to close, moved one
 * layer up. So there is one key, every mutation writes the server's response
 * into it, and neither surface keeps a private copy of a line.
 *
 * Mutations are optimistic with rollback. A `yes` on a guess must feel like a
 * tap, not a request — but the server is still the one that decides, so its
 * response replaces the guess rather than confirming it.
 */

import { useRef } from "react"
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query"

import { preflight } from "@/lib/api"
import {
  createLineSequencer,
  mergeOrderState,
  optimisticRewordPatch,
  patchOrderLine,
} from "./order-controller"
import type { LineKind, LineStatus, Order, OrderState } from "./types"

export const preflightKeys = {
  order: () => ["preflight", "order"] as const,
  price: () => ["preflight", "price"] as const,
}

/** Fold a mutation's response into the cached order. The mutation routes return
 *  `OrderState` only — starters and the memory count do not move when a line is
 *  answered, so they are not re-read and not overwritten. The price is a
 *  separate query entirely (`usePreflightPrice`). */
function mergeState(client: QueryClient, next: OrderState) {
  client.setQueryData<Order>(preflightKeys.order(), (prev) => mergeOrderState(prev, next))
}

function patchLine(client: QueryClient, lineId: string, patch: Partial<Order["lines"][number]>) {
  client.setQueryData<Order>(preflightKeys.order(), (order) => patchOrderLine(order, lineId, patch))
}

/**
 * A failed write re-reads the server, it does not roll back to a snapshot.
 *
 * Under a queue, the snapshot taken when a click was made is several clicks
 * old by the time that click fails — restoring it would silently erase every
 * answer the user gave in between. The server is the only thing that knows
 * which of them landed, so ask it.
 */
function rereadTruth(client: QueryClient) {
  void client.invalidateQueries({ queryKey: preflightKeys.order() })
}

/**
 * Answers are serialised, and only the newest response is allowed to land.
 *
 * Tapping `yes` down a list of thirteen fires thirteen writes. Each one is a
 * read-modify-write of the whole `lines` array, so unserialised they race and
 * an answer disappears; and each intermediate response, merged as it arrives,
 * describes an order that predates the clicks the user has made since — which
 * is what made the UI look like it was ignoring taps.
 *
 * `scope` puts every line mutation in one queue (TanStack runs same-scope
 * mutations one at a time). The sequence number then discards a stale reply, so
 * the optimistic state the user is looking at is never rolled back to an older
 * truth. The optimistic patch itself still applies on click — the queue delays
 * the request, never the feedback.
 */
const LINE_SCOPE = { id: "preflight-order-line" }

export function useOrder(token: string | null, enabled = true) {
  return useQuery({
    queryKey: preflightKeys.order(),
    queryFn: () => preflight.order(token!),
    enabled: enabled && !!token,
    // The order changes only when this user changes it, and every mutation
    // writes the answer back — so a refetch on focus would replace what they
    // just did with the same thing, one network round trip later.
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  })
}

/**
 * What the next run costs — its own query, because it is the slow half.
 *
 * Pricing calls `count_new_jobs_for_user`, which read-timed-out at 8s four
 * times in one hour of prod logs. While it rode on `GET /preflight/order` it
 * held the plates, the say band and every edit hostage to a number that only
 * decides what the button says — the modal opened in 9.0-10.5s. The 8s is
 * fixed server-side (the RPC was fast as service_role and 8,740ms under RLS);
 * the split stays, because the price is not the order and must not be able to
 * hold it again.
 *
 * Alone, it blocks nothing but the button. `undefined` means "not priced yet",
 * which is the one state Run must refuse: pressing it would be consenting to a
 * charge nobody has been shown.
 */
export function usePreflightPrice(token: string | null, enabled = true) {
  return useQuery({
    queryKey: preflightKeys.price(),
    queryFn: () => preflight.price(token!),
    enabled: enabled && !!token,
    // New inventory lands on a scrape, not on an edit. Nothing the user does in
    // this modal moves the price, so re-reading it per open is enough.
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  })
}

export function useOrderMutations(token: string | null) {
  const client = useQueryClient()
  // Monotonic across BOTH line mutations — only the latest issued tap may
  // overwrite the optimistic cache so rapid clicks never revert visually.
  const sequencerRef = useRef<ReturnType<typeof createLineSequencer> | null>(null)
  if (!sequencerRef.current) sequencerRef.current = createLineSequencer()
  const sequencer = sequencerRef.current

  /** Merge only if nothing newer has been sent since this request left. */
  const mergeIfNewest = (seq: number, next: OrderState) => {
    if (!sequencer.shouldLand(seq)) return
    mergeState(client, next)
  }

  const answer = useMutation({
    scope: LINE_SCOPE,
    mutationFn: ({ lineId, status }: { lineId: string; status: LineStatus; seq: number }) =>
      preflight.answerLine(token!, lineId, status),
    onError: () => rereadTruth(client),
    onSuccess: (next, vars) => mergeIfNewest(vars.seq, next),
  })

  const reword = useMutation({
    scope: LINE_SCOPE,
    mutationFn: ({ lineId, text }: { lineId: string; text: string; seq: number }) =>
      preflight.rewordLine(token!, lineId, text),
    onError: () => rereadTruth(client),
    onSuccess: (next, vars) => mergeIfNewest(vars.seq, next),
  })

  /* The two callers below patch the cache SYNCHRONOUSLY, then queue the write. */
  const answerLine = (lineId: string, status: LineStatus) => {
    patchLine(client, lineId, { status })
    answer.mutate({ lineId, status, seq: sequencer.issue() })
  }

  // A reword counts as yes and re-labels the row — the server owns that rule.
  const rewordLine = (lineId: string, text: string) => {
    patchLine(client, lineId, optimisticRewordPatch(text))
    reword.mutate({ lineId, text, seq: sequencer.issue() })
  }

  const addLine = useMutation({
    mutationFn: (input: {
      kind: LineKind
      text: string
      origin?: "preflight" | "market"
      role_family?: string
    }) =>
      preflight.addLine(token!, input),
    onSuccess: (next) => mergeState(client, next),
  })

  const undo = useMutation({
    mutationFn: (entryId: string) => preflight.undo(token!, entryId),
    onSuccess: (next) => mergeState(client, next),
  })

  return { answerLine, rewordLine, addLine, undo, answer, reword }
}

/** After a run the order is stamped and the guesses are settled — both surfaces
 *  must re-read rather than keep showing pre-run counts. */
export function invalidateOrder(client: QueryClient) {
  return client.invalidateQueries({ queryKey: preflightKeys.order() })
}
