"use client"

/**
 * Step 2's detail: the levels this job tests, and where the user actually is
 * (Unified Prep v2, artboard 2b).
 *
 * The rungs are the honest part. L1-L5, filled to the level the user holds,
 * outlined up to the level the job asks for, faint above it — so "You're L1 ·
 * this job asks L3" is visible before it is read.
 *
 * Every levelled skill can be practised: the first press writes its drill (#80).
 * A skill judged from stories (a trait, not a subject) has no ladder to draw and
 * no quiz to offer, so its row says that and nothing else.
 *
 * A row's Start runs that level's set right here (ONE_PREP P2) — one row open
 * at a time — instead of sending the person to /practice.
 *
 * A link may ask for a skill the room does not list — a job card's gap chip,
 * a score lever. Such a skill is a row of its own, first, with the level held
 * read from the practice ladder (ONE_PREP P7). The room never claims to ask
 * for it.
 */

import * as React from "react"
import { useQuery } from "@tanstack/react-query"
import { ExternalLink } from "lucide-react"
import { upskilling, type LevelRow } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { Button } from "@/components/ui/button"
import { askedRow, norm, type ShownRow } from "./asked-row"
import { LevelPractice } from "./level-practice"
import type { ShelfRow } from "./training-shelf"


const LADDER = [1, 2, 3, 4, 5]

function stateLine(row: ShownRow): string {
  if (!row.has_drill) return "Judged from your stories, not a quiz"
  if (row.unasked) return row.held > 0 ? `You're L${row.held}` : "No level yet"
  if (row.held >= row.required) return `You're L${row.held} · this job asks L${row.required}`
  if (row.held === 0) return `No level yet · this job asks L${row.required}`
  return `You're L${row.held} · this job asks L${row.required}`
}

function rungState(rung: number, row: LevelRow): "held" | "asked" | "beyond" {
  if (rung <= row.held) return "held"
  if (rung <= row.required) return "asked"
  return "beyond"
}

/** The level the card's CTA starts at — the FIRST open row's, not the lowest.
 *  The server sorts deepest-gap-first, and the card must name the same level
 *  as the button on the row it sits above; two labels disagreeing about which
 *  drill you are about to start is worse than no label. */
export function nextLevel(rows: LevelRow[]): number | null {
  const open = rows.find((r) => r.has_drill && r.held < r.required)
  return open ? Math.min(open.held + 1, open.required) : null
}

/** Inline matched Finlatics courses paired right alongside Step 2's drills
 *  (Option C pairing) so users never have to hunt the bottom of the rail. Each
 *  states its own match; a course never stands in for a skill it does not name. */
function InlineCoursesStrip({
  courses,
  onOpenProgram,
}: {
  courses: readonly ShelfRow[]
  onOpenProgram?: (programId: string) => void
}) {
  if (!onOpenProgram || courses.length === 0) return null
  return (
    <div className="prp-courses-inline" aria-label="Guided courses for this room">
      <div className="prp-courses-head">
        <span className="prp-courses-kicker">Guided courses · Finlatics</span>
      </div>
      <div className="prp-courses-grid">
        {courses.map((row) => (
          <div key={row.program.id} className="prp-course-card">
            <span className="prp-shelf-mark" aria-hidden>{row.program.mark}</span>
            <div className="prp-course-copy">
              <span className="prp-course-name">{row.program.title}</span>
              {row.why ? <span className="prp-course-why">{row.why}</span> : null}
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => onOpenProgram(row.program.id)}
            >
              Open
              <ExternalLink size={12} aria-hidden strokeWidth={1.5} />
            </Button>
          </div>
        ))}
      </div>
    </div>
  )
}

export interface PracticeRequest {
  key: string
  level: number
  nonce: number
}

export function LevelRows({
  rows,
  token,
  jobId,
  focusKey = null,
  requestedPractice = null,
  inlineCourses = [],
  onOpenProgram,
  onPractisingChange,
}: {
  rows: LevelRow[]
  token: string
  /** The job room the rows belong to; null in the target-role room. */
  jobId: string | null
  /** The row a link opened on (ONE_PREP P4, P7): marked, scrolled to, its
   *  Start focused — one press from practising, never started by the link
   *  itself (a set is a write). */
  focusKey?: string | null
  /** Explicit click from the room main button or a Step 1 skill button:
   *  starts the inline quiz immediately without requiring a second click. */
  requestedPractice?: PracticeRequest | null
  /** Matched Finlatics courses to surface inline under the skills. */
  inlineCourses?: readonly ShelfRow[]
  onOpenProgram?: (programId: string) => void
  /** Notifies parent room whether an inline drill is currently active. */
  onPractisingChange?: (active: boolean) => void
}) {
  const [practising, setPractising] = React.useState<{ key: string; level: number } | null>(null)
  const practiceRef = React.useRef<HTMLDivElement>(null)
  const lastNonce = React.useRef<number>(0)
  React.useEffect(() => {
    onPractisingChange?.(practising !== null)
  }, [practising, onPractisingChange])
  React.useEffect(() => {
    return () => onPractisingChange?.(false)
  }, [onPractisingChange])
  React.useEffect(() => {
    if (!requestedPractice || requestedPractice.nonce === lastNonce.current) return
    lastNonce.current = requestedPractice.nonce
    const match = rows.find(
      (r) => norm(r.key) === norm(requestedPractice.key) || norm(r.name) === norm(requestedPractice.key),
    )
    setPractising({
      key: match?.key ?? requestedPractice.key,
      level: requestedPractice.level,
    })
  }, [requestedPractice, rows])
  React.useEffect(() => {
    if (!practising || !practiceRef.current) return
    practiceRef.current.scrollIntoView({ block: "center", behavior: "smooth" })
  }, [practising])

  const wanted = focusKey?.trim() ? focusKey : null
  const ownRow = wanted
    ? rows.some((r) => norm(r.key) === norm(wanted) || norm(r.name) === norm(wanted))
    : true
  // Read only when a link named a skill this room does not hold.
  const ladderQ = useQuery({
    queryKey: dataKeys.upskillingSkills(),
    queryFn: () => upskilling.skills(token),
    enabled: !!token && !ownRow,
    staleTime: 5 * 60 * 1000,
  })
  const asked = askedRow(rows, wanted, ladderQ.isError ? [] : ladderQ.data)
  const focusRowKey = asked?.key ?? null
  const shown: ShownRow[] = asked?.extra ? [asked.extra, ...rows] : rows
  const focusRef = React.useRef<HTMLDivElement>(null)
  React.useEffect(() => {
    const row = focusRef.current
    if (!focusRowKey || !row) return
    row.scrollIntoView({ block: "center", behavior: "smooth" })
    row.querySelector<HTMLElement>("button, a")?.focus({ preventScroll: true })
  }, [focusRowKey])
  if (shown.length === 0) {
    return (
      <div className="prp-levels">
        <p className="prp-quiet">
          This job lists no levelled skills, so there is no gap to close here.
        </p>
        <InlineCoursesStrip courses={inlineCourses} onOpenProgram={onOpenProgram} />
      </div>
    )
  }
  return (
    <div className="prp-levels">
      {shown.map((row) => {
        const next = Math.min(row.held + 1, row.required)
        const open = practising?.key === row.key
        return (
          <React.Fragment key={row.key}>
            <div
              className="prp-level"
              data-focus={row.key === focusRowKey ? "true" : undefined}
              ref={row.key === focusRowKey ? focusRef : undefined}
            >
              <span className="prp-level-copy">
                <span className="prp-level-name">{row.name}</span>
                <span className="prp-level-state">{stateLine(row)}</span>
              </span>
              {row.has_drill ? (
                <>
                  <span className="prp-level-rungs" aria-hidden>
                    {LADDER.map((rung) => (
                      <span key={rung} data-state={rungState(rung, row)}>L{rung}</span>
                    ))}
                  </span>
                  {row.held >= row.required ? (
                    <span className="prp-level-met">met</span>
                  ) : open ? null : (
                    <Button
                      variant="neutral"
                      size="sm"
                      onClick={() => setPractising({ key: row.key, level: next })}
                    >
                      Practice L{next}
                    </Button>
                  )}
                </>
              ) : null}
            </div>
            {open && practising ? (
              <div className="prp-level-practice" ref={practiceRef}>
                <LevelPractice
                  token={token}
                  skillKey={row.key}
                  skillName={row.name}
                  level={practising.level}
                  jobId={jobId}
                  onClose={() => setPractising(null)}
                />
              </div>
            ) : null}
          </React.Fragment>
        )
      })}
      <InlineCoursesStrip courses={inlineCourses} onOpenProgram={onOpenProgram} />
    </div>
  )
}
