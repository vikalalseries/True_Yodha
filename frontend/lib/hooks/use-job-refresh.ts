"use client"

import { useCallback, useEffect } from "react"
import { create } from "zustand"
import { jobs, type RefreshOutcomeKind } from "@/lib/api"
import { errorCode } from "@/lib/api-error"
import { COIN_SHORTFALL } from "@/lib/coin-shortfall"
import { dataKeys } from "@/lib/domain-data"
import { JOB_MATCHES_CACHE_PARTS, LEGACY_JOB_MATCHES_CACHE_PARTS } from "@/lib/job-matches-cache"
import { clearLocalCache, userCacheKey } from "@/lib/local-cache"
import { queryClient } from "@/lib/query-client"
import { readSse, type SseEvent } from "@/lib/streaming/read-sse"
import { MYRO_COINS_POLICY } from "@/lib/xp-policy"
import { useMatchRunStore } from "@/store/matchRunStore"
import { useRefreshGateStore } from "@/store/refreshGateStore"
import { useXPGateStore } from "@/store/xpGateStore"
import { useXPStore } from "@/store/xpStore"

export const REFRESH_XP_COST = MYRO_COINS_POLICY.judgeJobCost
export type { RefreshOutcomeKind }

export type RefreshState =
  | "idle"
  | "charging"
  | "queued"
  | "computing"
  | "done"
  | "error_insufficient_xp"
  | "error_failed"

export function refreshIsLive(state: RefreshState): boolean {
  return state === "charging" || state === "queued" || state === "computing"
}

function lifecycleOf(ticketState: string | undefined): RefreshState {
  if (ticketState === "computing") return "computing"
  if (ticketState === "done") return "done"
  return "queued"
}

function tokenizedErrorMessage(message: string): string {
  return message.replace(/\bxp\b/gi, "tokens")
}

export interface RevealedJob {
  title: string | null
  company: string | null
}

export interface AttachedTicket {
  ticket_id: string
  state?: "queued" | "computing" | "done"
  progress_label: string
}

interface DoneResult {
  matches_written?: number | null
  outcome_kind?: RefreshOutcomeKind | null
  progress_label?: string | null
}

let activeStreamAbort: AbortController | null = null
let activeStreamTicketId: string | null = null

function abortActiveStream(): void {
  activeStreamAbort?.abort()
  activeStreamAbort = null
  activeStreamTicketId = null
}

function syncRankingFlag(state: RefreshState): void {
  useMatchRunStore.getState().setRanking(refreshIsLive(state))
}

export interface JobRefreshStoreState {
  state: RefreshState
  progressLabel: string | null
  matchesWritten: number | null
  outcomeKind: RefreshOutcomeKind | null
  errorMessage: string | null
  progressDone: number | null
  progressTotal: number | null
  revealed: RevealedJob[]
  dismissedBanner: boolean
  activeTicketId: string | null
  startRefresh: (token: string | null) => Promise<void>
  attachTicket: (token: string | null, ticket: AttachedTicket) => void
  ensureStreamForServerTicket: (
    token: string | null,
    ticketId: string,
    snapshot: { done: number | null; total: number | null; detail: string },
  ) => void
  dismissBanner: () => void
  reset: () => void
}

/**
 * Deep shell-persistent Job Refresh module (ADR-0009).
 *
 * Owns the SSE connection, per-job reveal tape and query-cache invalidation
 * behind one Zustand store + hook interface so navigating from `/market` to
 * `/cv` or `/preparations` never aborts an in-flight Myro Search stream.
 */
export const useJobRefreshStore = create<JobRefreshStoreState>((set, get) => {
  const finishDone = (token: string | null, result: DoneResult) => {
    abortActiveStream()
    syncRankingFlag("done")
    set({
      state: "done",
      progressLabel: result.progress_label ?? null,
      matchesWritten: result.matches_written ?? 0,
      outcomeKind: result.outcome_kind ?? null,
      dismissedBanner: false,
      activeTicketId: null,
    })
    if (token) {
      clearLocalCache(userCacheKey(token, JOB_MATCHES_CACHE_PARTS))
      clearLocalCache(userCacheKey(token, LEGACY_JOB_MATCHES_CACHE_PARTS))
    }
    if (!useRefreshGateStore.getState().open) {
      useMatchRunStore.getState().setHold(false)
      void queryClient.invalidateQueries({ queryKey: dataKeys.jobs() })
      void queryClient.invalidateQueries({ queryKey: ["jobFeed"] })
    }
  }

  const finishError = (message: string) => {
    abortActiveStream()
    syncRankingFlag("error_failed")
    set({
      state: "error_failed",
      errorMessage: message,
      progressLabel: null,
      outcomeKind: null,
      activeTicketId: null,
    })
  }

  const startStream = (token: string, ticketId: string) => {
    if (activeStreamTicketId === ticketId && activeStreamAbort) return
    abortActiveStream()
    const ctrl = new AbortController()
    activeStreamAbort = ctrl
    activeStreamTicketId = ticketId

    const onEvent = (ev: SseEvent) => {
      if (ev.type === "phase") {
        const nextState: RefreshState =
          ev.phase === "computing" ? "computing" : ev.phase === "queued" ? "queued" : get().state
        syncRankingFlag(nextState)
        set({
          state: nextState,
          progressLabel: (ev.label as string) ?? null,
        })
      } else if (ev.type === "progress") {
        syncRankingFlag("computing")
        set({
          state: "computing",
          progressDone: (ev.done as number) ?? null,
          progressTotal: (ev.total as number) ?? null,
          revealed: ((ev.revealed as RevealedJob[]) ?? []).filter(
            (r) => r && (r.title || r.company),
          ),
        })
      } else if (ev.type === "done") {
        finishDone(token, (ev.result as DoneResult) ?? {})
      } else if (ev.type === "error") {
        finishError((ev.message as string) || "Refresh failed. Please try again.")
      }
    }

    void readSse(`/jobs/refresh/${ticketId}/stream`, token, onEvent, ctrl.signal).catch(
      (err: unknown) => {
        if ((err as Error)?.name === "AbortError") return
        finishError((err as Error)?.message || "Lost connection to refresh status.")
      },
    )
  }

  return {
    state: "idle",
    progressLabel: null,
    matchesWritten: null,
    outcomeKind: null,
    errorMessage: null,
    progressDone: null,
    progressTotal: null,
    revealed: [],
    dismissedBanner: false,
    activeTicketId: null,

    startRefresh: async (token) => {
      if (!token) return
      const current = get().state
      if (refreshIsLive(current)) return
      const balance = useXPStore.getState().balance
      if (balance < REFRESH_XP_COST) {
        useXPGateStore.getState().openGate({
          cost: REFRESH_XP_COST,
          balance,
          action: "match_refresh",
        })
        syncRankingFlag("error_insufficient_xp")
        set({
          state: "error_insufficient_xp",
          errorMessage: `Not enough tokens. Refresh costs ${REFRESH_XP_COST} tokens.`,
          progressLabel: null,
          outcomeKind: null,
        })
        return
      }
      syncRankingFlag("charging")
      set({
        state: "charging",
        errorMessage: null,
        matchesWritten: null,
        outcomeKind: null,
        progressDone: null,
        progressTotal: null,
        revealed: [],
        dismissedBanner: false,
        progressLabel: "Charging tokens",
      })
      try {
        const ticket = await jobs.refresh(token)
        const nextState = lifecycleOf(ticket.state)
        syncRankingFlag(nextState)
        set({
          state: nextState,
          progressLabel: ticket.progress_label,
          activeTicketId: ticket.id,
        })
        startStream(token, ticket.id)
      } catch (err) {
        const msg = (err as Error).message || ""
        if (errorCode(err) === COIN_SHORTFALL) {
          syncRankingFlag("error_insufficient_xp")
          set({
            state: "error_insufficient_xp",
            errorMessage: `Not enough tokens. Refresh costs ${REFRESH_XP_COST} tokens.`,
            progressLabel: null,
            outcomeKind: null,
          })
        } else {
          syncRankingFlag("error_failed")
          set({
            state: "error_failed",
            errorMessage: msg ? tokenizedErrorMessage(msg) : "Refresh failed. Please try again.",
            progressLabel: null,
            outcomeKind: null,
          })
        }
      }
    },

    attachTicket: (token, ticket) => {
      const nextState = lifecycleOf(ticket.state)
      syncRankingFlag(nextState)
      set({
        errorMessage: null,
        matchesWritten: null,
        outcomeKind: null,
        progressDone: null,
        progressTotal: null,
        revealed: [],
        dismissedBanner: false,
        state: nextState,
        progressLabel: ticket.progress_label,
        activeTicketId: ticket.ticket_id,
      })
      if (token) {
        startStream(token, ticket.ticket_id)
      }
    },

    ensureStreamForServerTicket: (token, ticketId, snapshot) => {
      if (!token || !ticketId) return
      const cur = get()
      if (refreshIsLive(cur.state) && cur.activeTicketId === ticketId) return
      const nextState: RefreshState =
        snapshot.done != null && snapshot.done > 0 ? "computing" : "queued"
      syncRankingFlag(nextState)
      set({
        state: nextState,
        progressLabel: snapshot.detail,
        progressDone: snapshot.done,
        progressTotal: snapshot.total,
        dismissedBanner: false,
        activeTicketId: ticketId,
      })
      startStream(token, ticketId)
    },

    dismissBanner: () => set({ dismissedBanner: true }),

    reset: () => {
      abortActiveStream()
      syncRankingFlag("idle")
      set({
        state: "idle",
        progressLabel: null,
        matchesWritten: null,
        outcomeKind: null,
        errorMessage: null,
        progressDone: null,
        progressTotal: null,
        revealed: [],
        dismissedBanner: false,
        activeTicketId: null,
      })
    },
  }
})

export interface UseJobRefreshResult {
  state: RefreshState
  progressLabel: string | null
  cost: number
  canAfford: boolean
  matchesWritten: number | null
  outcomeKind: RefreshOutcomeKind | null
  errorMessage: string | null
  progressDone: number | null
  progressTotal: number | null
  revealed: RevealedJob[]
  refresh: () => void
  attach: (ticket: AttachedTicket) => void
  reset: () => void
}

export function useJobRefresh(token: string | null): UseJobRefreshResult {
  const balance = useXPStore((s) => s.balance)
  const state = useJobRefreshStore((s) => s.state)
  const progressLabel = useJobRefreshStore((s) => s.progressLabel)
  const matchesWritten = useJobRefreshStore((s) => s.matchesWritten)
  const outcomeKind = useJobRefreshStore((s) => s.outcomeKind)
  const errorMessage = useJobRefreshStore((s) => s.errorMessage)
  const progressDone = useJobRefreshStore((s) => s.progressDone)
  const progressTotal = useJobRefreshStore((s) => s.progressTotal)
  const revealed = useJobRefreshStore((s) => s.revealed)
  const startRefresh = useJobRefreshStore((s) => s.startRefresh)
  const attachTicket = useJobRefreshStore((s) => s.attachTicket)
  const reset = useJobRefreshStore((s) => s.reset)

  useEffect(() => {
    if (!token && state !== "idle") {
      reset()
    }
  }, [token, state, reset])

  const refresh = useCallback(() => {
    void startRefresh(token)
  }, [startRefresh, token])

  const attach = useCallback(
    (ticket: AttachedTicket) => {
      attachTicket(token, ticket)
    },
    [attachTicket, token],
  )

  return {
    state,
    progressLabel,
    cost: REFRESH_XP_COST,
    canAfford: balance >= REFRESH_XP_COST,
    matchesWritten,
    outcomeKind,
    errorMessage,
    progressDone,
    progressTotal,
    revealed,
    refresh,
    attach,
    reset,
  }
}
