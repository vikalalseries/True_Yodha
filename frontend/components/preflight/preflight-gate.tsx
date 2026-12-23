"use client"

/**
 * Myro Search — one fast chip-and-Run launcher over the user's Order.
 *
 * Fast chip edits (`THE WORK`, `WHERE`, `WON'T TAKE`, `DRAWN TO`) stay 0-coin
 * taps here, and `Run` dispatches the Job Refresh. Conversational search
 * troubleshooting ("Something off?") hands off directly to the unified Myro
 * Mentor panel (`store/mentorStore`), so users meet one Myro across the app.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { createPortal } from "react-dom"
import { useQueryClient } from "@tanstack/react-query"

import { preflight } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { applyErrorMessage } from "@/lib/preflight/apply-error"
import { visibleConflicts } from "@/lib/preflight/conflicts"
import { factsFrom, groupsFrom, groupsInStepOrder } from "@/lib/preflight/derive"
import type { LineKind } from "@/lib/preflight/types"
import {
  invalidateOrder,
  useOrder,
  useOrderMutations,
  usePreflightPrice,
} from "@/lib/preflight/use-order"
import { refreshIsLive, type UseJobRefreshResult } from "@/lib/hooks/use-job-refresh"
import { useMatchRunStore } from "@/store/matchRunStore"
import { useMentorStore } from "@/store/mentorStore"
import { useRefreshGateStore } from "@/store/refreshGateStore"
import { useXPStore } from "@/store/xpStore"

import { JourneyFooter } from "./journey-footer"
import { PreflightHeader } from "./preflight-header"
import { ScreenDone, ScreenRunning } from "./screen-running"
import { StepSignoff } from "./step-signoff"

import "./preflight.css"
import "./surface.css"
import "./journey.css"
import "./screen-running.css"

type Mode = "canvas" | "running" | "done"

export function PreflightGate({
  token,
  refreshVm,
  onSeeMatches,
}: {
  token: string | null
  /** Run VM shared with the surface's own button — see `useMyroSearch`. */
  refreshVm: UseJobRefreshResult
  onSeeMatches: () => void
}) {
  const open = useRefreshGateStore((s) => s.open)
  const close = useRefreshGateStore((s) => s.closeRefreshGate)
  const setHold = useMatchRunStore((s) => s.setHold)
  const balance = useXPStore((s) => s.balance)
  const client = useQueryClient()
  const dialogRef = useRef<HTMLDivElement>(null)

  const { data: order } = useOrder(token, open)
  const { data: price } = usePreflightPrice(token, open)
  const { answerLine, rewordLine, addLine, undo } = useOrderMutations(token)

  const [mode, setMode] = useState<Mode>("canvas")
  const [logBase, setLogBase] = useState<number | null>(null)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [canExploreWhileRunning, setCanExploreWhileRunning] = useState(false)

  useEffect(() => {
    if (!open) return
    setError(null)
    setStarting(false)
    setLogBase(null)
    if (refreshVm.state === "queued" || refreshVm.state === "computing") {
      setMode("running")
      setCanExploreWhileRunning(true)
    } else if (refreshVm.state === "done") {
      setMode("done")
    } else {
      setMode("canvas")
      setCanExploreWhileRunning(false)
    }
    const t = setTimeout(() => dialogRef.current?.focus(), 30)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  useEffect(() => {
    if (!open || mode !== "running") return
    if (canExploreWhileRunning) return
    const timer = setTimeout(() => setCanExploreWhileRunning(true), 1_000)
    return () => clearTimeout(timer)
  }, [open, mode, canExploreWhileRunning])

  useEffect(() => {
    if (refreshVm.state === "queued" || refreshVm.state === "computing") setMode("running")
    else if (refreshVm.state === "done") setMode("done")
    else if (refreshVm.state === "error_failed" || refreshVm.state === "error_insufficient_xp") {
      setStarting(false)
      setError(refreshVm.errorMessage)
      setMode("canvas")
    }
  }, [refreshVm.state, refreshVm.errorMessage])

  useEffect(() => {
    setHold(open && (starting || mode === "running" || mode === "done"))
    return () => setHold(false)
  }, [open, starting, mode, setHold])

  const releaseAfterRun = useCallback(() => {
    setHold(false)
    void client.invalidateQueries({ queryKey: dataKeys.jobs() })
    void client.invalidateQueries({ queryKey: ["jobFeed"] })
  }, [client, setHold])

  const minimizeToTopStrip = useCallback(() => {
    setHold(false)
    close()
  }, [close, setHold])

  const isModalClosable =
    !starting && (!refreshIsLive(refreshVm.state) || canExploreWhileRunning)

  const requestClose = useCallback(() => {
    if (starting) return
    if (refreshIsLive(refreshVm.state)) {
      if (!canExploreWhileRunning) return
      minimizeToTopStrip()
      return
    }
    if (refreshVm.state === "done") releaseAfterRun()
    close()
  }, [canExploreWhileRunning, close, minimizeToTopStrip, refreshVm.state, releaseAfterRun, starting])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") requestClose() }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [open, requestClose])

  useEffect(() => {
    if (!open || !order) return
    setLogBase((base) => (base === null ? order.log.length : base))
  }, [open, order])

  const undoable = useMemo(() => {
    if (!order || logBase === null || order.log.length <= logBase) return null
    return order.log[order.log.length - 1] ?? null
  }, [order, logBase])

  const conflicts = useMemo(() => (order ? visibleConflicts(order) : []), [order])
  const groups = useMemo(
    () => (order ? groupsInStepOrder(groupsFrom(order, conflicts)) : []),
    [order, conflicts],
  )
  const facts = useMemo(() => (order ? factsFrom(order) : []), [order])
  const unanswered = useMemo(
    () => (order ? order.lines.filter((l) => l.status === "unanswered") : []),
    [order],
  )
  const hasRole = useMemo(
    () => !!order?.lines.some((l) => l.status === "kept" && l.kind === "role"),
    [order],
  )
  const title = useMemo(() => {
    const roles = groups[0]?.lines.map((l) => l.text) ?? []
    return roles.length > 0 ? roles.join(" · ") : "Myro Search"
  }, [groups])

  const addToSlot = useCallback(
    (kind: LineKind, text: string, roleFamily?: string) => {
      setError(null)
      addLine.mutate(
        { kind, text, origin: "preflight", role_family: roleFamily },
        {
          onError: (err) => {
            setError(applyErrorMessage(err))
            void invalidateOrder(client)
          },
        },
      )
    },
    [addLine, client],
  )

  const undoLast = useCallback(
    (entryId: string) => {
      setError(null)
      undo.mutate(entryId, {
        onError: (err) => {
          setError(applyErrorMessage(err))
          void invalidateOrder(client)
        },
      })
    },
    [client, undo],
  )

  const askMentor = useCallback(
    (prompt: string) => {
      if (!token) return
      close()
      void useMentorStore.getState().openWithPrompt(token, null, prompt)
    },
    [close, token],
  )

  const run = useCallback(async () => {
    if (!token || starting) return
    if (order && visibleConflicts(order).length > 0) return
    setStarting(true); setError(null); setCanExploreWhileRunning(false)
    try {
      const result = await preflight.run(token)
      refreshVm.attach(result)
      setMode("running")
      await invalidateOrder(client)
      void client.invalidateQueries({ queryKey: dataKeys.profile() })
    } catch (err) {
      setError((err as Error)?.message || "Couldn't start the search. Try again in a moment.")
    } finally {
      setStarting(false)
    }
  }, [client, order, refreshVm, starting, token])

  if (!open || typeof document === "undefined") return null

  const busy = addLine.isPending || undo.isPending

  return createPortal(
    <div className="pf-scrim" onClick={requestClose} role="presentation">
      <div
        ref={dialogRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label="Myro Search"
        className="pf-modal"
        onClick={(e) => e.stopPropagation()}
      >
        <PreflightHeader onClose={requestClose} closable={isModalClosable} />

        {mode === "canvas" && order ? (
          <>
            <div className="pf-body">
              <StepSignoff
                order={order}
                title={title}
                groups={groups}
                facts={facts}
                guesses={unanswered}
                busy={busy}
                onAdd={addToSlot}
                onAnswerLine={answerLine}
                onRewordLine={rewordLine}
                onAskMentor={askMentor}
              />
            </div>
            <JourneyFooter
              order={order}
              conflicts={conflicts}
              hasRole={hasRole}
              price={price ?? null}
              balance={balance}
              starting={starting}
              pending={busy}
              error={error}
              undoable={undoable}
              onUndo={undoLast}
              onOpenCoins={close}
              onRun={run}
            />
          </>
        ) : (
          <div className="pf-body">
            {mode === "canvas" ? <StepSkeleton /> : null}

            {mode === "running" ? (
              <ScreenRunning
                lifecycle={refreshVm.state === "computing" ? "computing" : "queued"}
                label={refreshVm.progressLabel}
                done={refreshVm.progressDone}
                total={refreshVm.progressTotal}
                revealed={refreshVm.revealed}
                onExplore={canExploreWhileRunning ? minimizeToTopStrip : undefined}
              />
            ) : null}

            {mode === "done" ? (
              <ScreenDone
                matches={refreshVm.matchesWritten ?? 0}
                onSeeMatches={() => {
                  releaseAfterRun()
                  close()
                  onSeeMatches()
                }}
                onRunAgain={() => {
                  refreshVm.reset()
                  setMode("canvas")
                  setError(null)
                  void invalidateOrder(client)
                }}
              />
            ) : null}
          </div>
        )}
      </div>
    </div>,
    document.body,
  )
}

/** The canvas in outline while the order is still in flight. */
function StepSkeleton() {
  return (
    <div className="pf-step" aria-hidden>
      <div className="pf-step-head">
        <div className="pf-skeleton-head" />
      </div>
      <div className="pf-chips">
        <div className="pf-skeleton-chip" data-w="mid" />
        <div className="pf-skeleton-chip" data-w="short" />
        <div className="pf-skeleton-chip" data-w="long" />
      </div>
    </div>
  )
}
