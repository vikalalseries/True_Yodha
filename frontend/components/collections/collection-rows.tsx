"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { FeedCard, feedCardConfidenceClass } from "@/components/jobs/feed-card"
import { CardDetailRail } from "@/components/jobs/card-detail-rail"
import { feedDataFromMatch } from "@/lib/jobs/card-view"
import { PulseRow } from "@/components/dashboard/card-atoms"
import { LegitimacyBadge } from "@/components/jobs/match-brain"
import { StageActions } from "@/components/jobs/stage-actions"
import { cardStage, tailorHref } from "@/lib/jobs/stage-move"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { jobs as jobsApi } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { ORIGIN_LABEL } from "@/lib/collections/model"
import { EMPLOYER_STATUS_WORD } from "@/lib/jobs/employer-status"
import type { CollectionEntry, JobPulse } from "@/lib/api"
import { Button } from "@/components/ui/button"

/* ── ONE row, staged chrome (CONTEXT.md → Collection Record) ──────────────────
 * There used to be three row components — MyroFoundRow, CollectionRow, ClosedRow
 * — with three different action sets, two different meanings for the same ×, and
 * a brain grade printed beside the ring on one of them. A card is a decision
 * instrument: the slots are
 * identical everywhere and the STAGE changes only the hero verb and which quiet
 * controls are present. Origin is a chip, never a second template.
 * ────────────────────────────────────────────────────────────────────────── */

export interface CollectionRowActions {
  onOpen: () => void
  /** Remove from this list. ONE meaning at every stage, always undoable. */
  onRemove: () => void
  onSaveNote: (note: string) => void
  /** Answer the unanswered apply click — "did you actually submit?". */
  onAnswerPending?: (submitted: boolean) => void
}

export function CollectionRow({
  entry,
  token,
  open,
  pulse,
  /** Picks open their Why panel — the reason Myro chose it is the point of the
   *  band, so it must not be one more click behind a closed rail. */
  openWhy = false,
  actions,
}: {
  entry: CollectionEntry
  token: string
  open: boolean
  pulse?: JobPulse
  openWhy?: boolean
  actions: CollectionRowActions
}) {
  const [noteOpen, setNoteOpen] = React.useState(false)
  const [note, setNote] = React.useState(entry.notes ?? "")
  // An extension import is extracted from an arbitrary page, so it sometimes
  // lands with a tagline as the company ("Accelerate Your Hiring Process") or a
  // requisition number. The correction endpoint existed but its only caller was
  // the CV playground — a surface you reach by choosing to tailor. The fix has
  // to be where the wrong name is, which is here.
  const editable = entry.job_id.startsWith("ext_")
  const [fixOpen, setFixOpen] = React.useState(false)
  const [leaving, setLeaving] = React.useState(false)
  const router = useRouter()
  const job = entry.job
  const canRemove = entry.stage !== "applied"

  const removeThen = () => {
    setLeaving(true)
    window.setTimeout(actions.onRemove, 230)
  }

  return (
    <div>
      <FeedCard
        // A 0 is not a fit — it is the absence of one. `match_score` is 0 on
        // every job the brain has never evaluated (extension imports, manual
        // adds), and passing it through painted a "0" ring on 22 of this
        // board's 22 applied cards, reading as "0% match". Both old adapters
        // guarded this; the rewrite dropped the guard.
        data={feedDataFromMatch({
          jobId: entry.job_id,
          company: job.company,
          role: job.title,
          job,
          fit: job.match_score > 0 ? job.match_score : null,
        })}
        variant="row"
        open={open}
        leaving={leaving}
        extraClass={feedCardConfidenceClass(pulse) || (entry.liveness === "down" ? " fc-conf-closed" : "")}
        onOpen={actions.onOpen}
        badges={
          <>
            {/* Origin is a LABEL. It never decides which list this is in. */}
            <span className="db-sourcechip">{ORIGIN_LABEL[entry.origin]}</span>
            {entry.stage === "applied" && entry.status && entry.status !== "applied" ? (
              <span className="db-statuschip">{STATUS_WORD[entry.status] ?? entry.status}</span>
            ) : null}
            {/* The company's answer, beside his own stage — never instead of it. */}
            {entry.employer_status ? (
              <span className="db-statuschip">{EMPLOYER_STATUS_WORD[entry.employer_status]}</span>
            ) : null}
            {/* Grade is NOT here. It is a second "how good" beside the ring —
                the same collision the Jobs face locked out. It lives in Why. */}
            {job.title_only ? <span className="fc-titleonly" title="The company posted no description">Title only</span> : null}
            <LegitimacyBadge tier={job.legitimacy_tier} reason={job.legitimacy_reason} />
          </>
        }
        pulse={
          <>
            <PulseRow pulse={pulse} />
            {/* The ask the 1.2s inline band never got to make: they left for the
                ATS and came back to a card that had moved on. */}
            {entry.pending_apply && actions.onAnswerPending ? (
              <div className="tm-pending-apply" role="status" onClick={(event) => event.stopPropagation()}>
                <span>You opened this application. Did you submit it?</span>
                <button type="button" className="tm-triage-btn tm-triage-tailor" onClick={() => actions.onAnswerPending?.(true)}>
                  Yes, applied
                </button>
                <button type="button" className="tm-triage-btn tm-triage-skip" onClick={() => actions.onAnswerPending?.(false)}>
                  Not yet
                </button>
              </div>
            ) : null}
          </>
        }
        rail={<CardDetailRail token={token} jobId={entry.job_id} job={job} defaultTab={openWhy ? "why" : undefined} />}
        actions={
          // The one action row (#73 H2): the main button follows the stage, the
          // same as the feed card's.
          <StageActions
            token={token}
            stage={cardStage(entry.stage)}
            job={{
              job_id: entry.job_id,
              title: job.title,
              company: job.company,
              source_url: job.source_url,
              listing_venue: job.listing_venue,
              listing_confidence: entry.liveness === "down" ? "closed" : entry.liveness === "live" ? "active" : "uncertain",
            }}
            surface="dashboard"
            intentSurface="collections"
            onTailor={() => router.push(tailorHref(entry.job_id))}
            onRemove={canRemove ? removeThen : undefined}
            extra={
              <>
                {entry.stage === "saved" || entry.stage === "tailored" ? (
                  <button
                    type="button"
                    className="tm-triage-btn tm-triage-skip"
                    aria-expanded={noteOpen}
                    onClick={() => setNoteOpen((v) => !v)}
                  >
                    Note
                  </button>
                ) : null}
                {editable ? (
                  <button
                    type="button"
                    className="tm-triage-btn tm-triage-skip"
                    aria-expanded={fixOpen}
                    onClick={() => setFixOpen((v) => !v)}
                  >
                    Fix name
                  </button>
                ) : null}
              </>
            }
          />
        }
      />
      {fixOpen ? (
        <FixImportedDetails
          token={token}
          jobId={entry.job_id}
          company={job.company ?? ""}
          role={job.title}
          onDone={() => setFixOpen(false)}
        />
      ) : null}
      {noteOpen ? (
        <textarea
          aria-label={`Note for ${job.title}`}
          value={note}
          onChange={(event) => setNote(event.target.value)}
          onBlur={() => actions.onSaveNote(note)}
          placeholder="Why this role is worth applying to…"
          rows={2}
          style={{ width: "100%", marginTop: 8, padding: "9px 10px", borderRadius: 8, border: "1px solid var(--tm-border)", background: "var(--tm-surface-2)", color: "var(--tm-text)", resize: "vertical" }}
        />
      ) : null}
    </div>
  )
}

/** Correct a mis-extracted company or role on an imported job.
 *  `PATCH /applications/{job_id}/imported-details` — server-validated, and only
 *  `ext_` jobs are editable (scraped rows are scraper-owned and shared). */
function FixImportedDetails({
  token,
  jobId,
  company,
  role,
  onDone,
}: {
  token: string
  jobId: string
  company: string
  role: string
  onDone: () => void
}) {
  const qc = useQueryClient()
  const [nextCompany, setNextCompany] = React.useState(company)
  const [nextRole, setNextRole] = React.useState(role)
  const [error, setError] = React.useState<string | null>(null)
  const save = useMutation({
    mutationFn: () => jobsApi.updateImportedDetails(token, jobId, { title: nextRole.trim(), company: nextCompany.trim() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: dataKeys.collection() })
      onDone()
    },
    // The server owns what a valid role/company is; surface ITS reason rather
    // than mirroring the rule here, where the two would drift.
    onError: (e: Error) => setError(e.message || "That didn’t look right — try again."),
  })
  const dirty = nextCompany.trim() !== company.trim() || nextRole.trim() !== role.trim()
  return (
    <div className="db-fiximport" onClick={(event) => event.stopPropagation()}>
      <label>
        <span>Company</span>
        <input value={nextCompany} onChange={(e) => { setNextCompany(e.target.value); setError(null) }} placeholder="Who is hiring" />
      </label>
      <label>
        <span>Role</span>
        <input value={nextRole} onChange={(e) => { setNextRole(e.target.value); setError(null) }} placeholder="The job title" />
      </label>
      {error ? <p className="db-fiximport-error" role="alert">{error}</p> : null}
      <div className="db-fiximport-actions">
        <Button type="button" variant="neutral" onClick={onDone}>Cancel</Button>
        <Button type="button" disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving" : "Save"}
        </Button>
      </div>
    </div>
  )
}

/** The post-apply words. `stage` is `applied` for all of them — this names WHICH
 *  outcome, which the old folder could not say at all: rejected, ghosted and
 *  offer all rendered as an undifferentiated "Applied". */
const STATUS_WORD: Record<string, string> = {
  interviewing: "Interviewing",
  offer: "Offer",
  rejected: "Rejected",
  ghosted: "No reply",
}
