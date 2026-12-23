"use client"

/**
 * The pinned Run footer — contract sentence, one-step Undo, and the Run CTA.
 */

import Link from "next/link"

import { StepActions } from "@/components/journey/journey-chrome"
import { Button } from "@/components/ui/button"
import { formatCount } from "@/lib/format"
import { blockedLine, contractLine, missingRoleLine } from "@/lib/preflight/prose"
import { searchCostCopy } from "@/lib/preflight/say-it"
import type { Order, OrderConflict, OrderLogEntry, OrderPrice } from "@/lib/preflight/types"

export function JourneyFooter({
  order,
  conflicts,
  hasRole,
  price,
  balance,
  starting,
  pending,
  error,
  undoable,
  onUndo,
  onOpenCoins,
  onRun,
}: {
  order: Order
  conflicts: OrderConflict[]
  hasRole: boolean
  /** null until `GET /preflight/price` lands. Run waits for it so pressing it
   *  never consents to an unquoted charge. */
  price: OrderPrice | null
  balance: number
  starting: boolean
  pending: boolean
  error: string | null
  /** The one change made this session that can be taken back, or null. */
  undoable: OrderLogEntry | null
  onUndo: (entryId: string) => void
  onOpenCoins: () => void
  onRun: () => void
}) {
  const runCost = price?.run_cost ?? 0
  const free = !!price && runCost === 0
  const short = !!price && !free && balance < runCost
  const newJobs = price?.new_jobs_count ?? 0
  const blocked = conflicts.length > 0 || !hasRole

  const note = error ? (
    <span role="alert" className="pf-note-error">{error}</span>
  ) : (
    <>
      <span>
        {conflicts.length > 0
          ? blockedLine(conflicts.length)
          : hasRole
            ? contractLine(order)
            : missingRoleLine()}
      </span>
      {short ? (
        <span className="pf-note-short">
          {searchCostCopy(runCost, balance).text} ·{" "}
          <Link href="/tokens" onClick={onOpenCoins} className="tm-control-focus">
            See how Myro Coins work →
          </Link>
        </span>
      ) : null}
    </>
  )

  return (
    <div className="pf-footer">
      <StepActions
        note={note}
        before={
          undoable ? (
            <div className="pf-undo-row">
              <span className="pf-undo-sign" data-kind={undoable.kind} aria-hidden>
                {undoable.kind === "drop" ? "−" : "+"}
              </span>
              <span className="pf-undo-text">{undoable.text}</span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                loading={pending}
                onClick={() => onUndo(undoable.id)}
              >
                Undo
              </Button>
            </div>
          ) : null
        }
        primaryLabel="Run"
        primaryMeta={
          !price
            ? "pricing"
            : free
              ? newJobs > 0 ? `Free · ${formatCount(newJobs)} new roles` : "Free"
              : `${runCost} coins`
        }
        primaryDisabled={starting || blocked || short || !price}
        onPrimary={onRun}
      />
    </div>
  )
}
