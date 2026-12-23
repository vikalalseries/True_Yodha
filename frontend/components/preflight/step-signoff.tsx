"use client"

/**
 * Sign off — the whole Order on one fast chip-and-Run screen, with
 * "Something off?" routed straight into Myro Mentor (`store/mentorStore`).
 *
 * Fast chip edits (`THE WORK`, `WHERE`, `WON'T TAKE`, `DRAWN TO`) stay 0-coin
 * taps here. Anything conversational opens the one unified Myro Mentor panel
 * pre-seeded with what's off, so there is never a second chatbot inside this modal.
 */

import Link from "next/link"

import { StepHead } from "@/components/journey/journey-chrome"
import { MyroMark } from "@/components/myro-mark"
import { Button } from "@/components/ui/button"
import { mentorConfigured } from "@/lib/mentor"
import type { StepGroup } from "@/lib/preflight/derive"
import type { SlotCopy } from "@/lib/preflight/slots"
import type { LineStatus, Order, OrderLine } from "@/lib/preflight/types"

import { Chip } from "./chip"
import { ChipGroup } from "./chip-group"
import { HeardRow } from "./heard-row"

const MENTOR_TOPICS: readonly { label: string; prompt: string }[] = [
  { label: "the work", prompt: "Something is off with the roles in my search — help me adjust them." },
  { label: "the place", prompt: "Something is off with the locations in my search — help me adjust them." },
  { label: "the level", prompt: "Something is off with the seniority level in my search — help me adjust it." },
  { label: "the pay", prompt: "Something is off with the pay or expectations in my search — help me adjust them." },
]

export function StepSignoff({
  order,
  title,
  groups,
  facts,
  guesses,
  busy,
  onAdd,
  onAnswerLine,
  onRewordLine,
  onAskMentor,
}: {
  order: Order
  /** The resolved work, in Myro's voice — "Supply Chain · Operations". */
  title: string
  groups: StepGroup[]
  facts: OrderLine[]
  /** Unanswered inferred lines waiting for yes/no. */
  guesses: OrderLine[]
  busy?: boolean
  onAdd: (kind: SlotCopy["addKind"], text: string, roleFamily?: string) => void
  onAnswerLine: (lineId: string, status: LineStatus) => void
  onRewordLine: (lineId: string, text: string) => void
  /** Closes MYRO SEARCH and opens Myro Mentor pre-seeded with this prompt. */
  onAskMentor: (prompt: string) => void
}) {
  const said = (order.said ?? "").trim()
  const cvReady = (order.cv_readiness ?? "") === "ready"
  const allLines = order.lines
  const asks = guesses.length

  return (
    <div className="pf-step" data-step="signoff">
      <StepHead
        tight
        title={title || "Myro Search"}
        recall={said && said !== title ? <span className="pf-said">“{said}”</span> : undefined}
        lede={
          <Link href="/cv" className="tm-control-focus">
            {cvReady ? "CV baseline · ready" : "no CV yet · add one"} →
          </Link>
        }
      />

      <div className="pf-step-body" data-dense="true">
        {groups.map((group) => (
          <ChipGroup
            key={group.copy.label}
            copy={group.copy}
            arity={group.arity}
            filled={group.filled}
            lines={group.lines}
            conflicts={group.conflicts}
            allLines={allLines}
            busy={busy}
            onAdd={onAdd}
            onAnswerLine={onAnswerLine}
            onRewordLine={onRewordLine}
          />
        ))}

        {facts.length > 0 ? (
          <section className="pf-group" aria-label="Not a filter">
            <div className="pf-group-head">
              <h3 className="pf-group-label">Not a filter</h3>
            </div>
            <div className="pf-chips">
              {facts.map((line) => (
                <Chip
                  key={line.id}
                  line={line}
                  busy={busy}
                  onReword={(text) => onRewordLine(line.id, text)}
                  onDrop={() => onAnswerLine(line.id, "dropped")}
                />
              ))}
            </div>
          </section>
        ) : null}

        {asks > 0 ? (
          <section className="pf-asks" aria-label="Waiting on you">
            <div className="pf-group-head">
              <h3 className="pf-group-label">
                {asks === 1 ? "One to answer" : `${asks} to answer`}
              </h3>
            </div>
            {guesses.map((line) => (
              <HeardRow
                key={line.id}
                text={line.text}
                source={line.source}
                sourceNote={line.source_note}
                answered={null}
                disableYes={line.unusable}
                onAnswer={(verdict) => onAnswerLine(line.id, verdict === "kept" ? "kept" : "dropped")}
              />
            ))}
          </section>
        ) : null}

        {mentorConfigured ? (
          <section className="pf-say" aria-label="Something off? Ask Myro Mentor">
            <h3 className="pf-say-label">Something off?</h3>
            <div className="pf-topics">
              {MENTOR_TOPICS.map((topic) => (
                <Button
                  key={topic.label}
                  type="button"
                  variant="neutral"
                  size="sm"
                  onClick={() => onAskMentor(topic.prompt)}
                >
                  {topic.label}
                </Button>
              ))}
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => onAskMentor("Help me tune my job search targets — what should we change?")}
              >
                <MyroMark size={14} aria-hidden />
                Ask Myro Mentor
              </Button>
            </div>
          </section>
        ) : null}
      </div>
    </div>
  )
}
