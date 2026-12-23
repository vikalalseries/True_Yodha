"use client"

import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useMatchById } from "@/lib/hooks/use-job-matches"
import { useCollection } from "@/lib/collections/use-collection"
import { topPicks } from "@/lib/jobs/top-picks"
import { jobs as jobsApi, type AgentPickItem, type JobFeedItem } from "@/lib/api"
import { JobCard } from "@/components/market/job-card"
import { JobDetailDrawer } from "@/components/market/job-detail-drawer"
import { NotInterestedUndo } from "@/components/jobs/not-interested-undo"
import { AgentPickLede } from "@/components/jobs/agent-pick-lede"
import { agentPicksQuery, agentPicksQueryKey } from "@/lib/jobs/job-triage-cache"
import { useAgentPickTriage } from "@/components/jobs/use-agent-pick-triage"
import "./agent-picks-band.css"

/* ══════════════════════════════════════════════════════════════════════════
   Myro Agent Picks — the surface's own card, carrying Myro's reason for the
   pick INSIDE it (`lede`). The reason used to sit above the card with its own
   rank marker and a tier pill, so one job read as two objects and the pill made
   a second claim about how good it was, beside a ring already making that claim.

   The card is the undecided JobCard (Skip · Save · Share) used below the
   divider, with the reason Myro picked it riding inside as its lede. The Ops
   folder that once rendered picks with its own card is a tab of One Home now
   (#73), and its picks are these.
   ══════════════════════════════════════════════════════════════════════════ */

export interface AgentPicksBandProps {
  token: string
  hasCv?: boolean
  /** Jobs tab passes its feed triage so one undo slot covers pick and feed. */
  onSave?: (job: JobFeedItem) => void
  onSkip?: (job: JobFeedItem) => void
  /** Open the CV editor for a pick. The band saves it first, through its own
   *  triage. */
  openTailor: (job: JobFeedItem) => void
}

export function AgentPicksBand({
  token, hasCv = true, onSave, onSkip, openTailor,
}: AgentPicksBandProps) {
  const [openJob, setOpenJob] = React.useState<AgentPickItem | null>(null)
  const qc = useQueryClient()
  const triage = useAgentPickTriage({ token, onSave, onSkip })
  const matchById = useMatchById(token)
  const collection = useCollection(token)
  const clearPassedOn = React.useCallback(
    () => jobsApi.clearPassedOn(token).then(() => qc.invalidateQueries({ queryKey: agentPicksQueryKey(token) })),
    [qc, token],
  )

  const q = useQuery({
    ...agentPicksQuery(token),
    enabled: !!token,
  })

  // The band is Myro's promise: no flagged posting, one job per company (#73 H4).
  const allPicks = q.data?.picks ?? []
  const kept = topPicks(allPicks, allPicks.length)
  const picks = kept.jobs.slice(0, kept.rankedCount)
  const passedOn = q.data?.passed_on ?? []
  const showPassedOn = passedOn.length > 0
  // No picks and nothing to explain → no band. No picks BECAUSE the rule
  // emptied it → the band still renders, or the rule is invisible and the way
  // back is unreachable at the moment it is wanted.
  if (!picks.length && !showPassedOn) return null

  return (
    <section className="tm-agentpicks" aria-label="Myro Agent picks">
      <header className="tm-agentpicks-head">
        <div className="tm-agentpicks-title">
          <span aria-hidden className="tm-agentpicks-mark">✦</span>
          <h2>Myro Agent Picks</h2>
        </div>
        <p className="tm-agentpicks-sub">
          {picks.length > 0
            ? "Hand-vetted by Myro’s career brain for your level, goals and city. Start here."
            : /* Promising a hand-vetted shortlist above an empty band is the
                 apology-shaped state design-over-words exists to stop. Say what
                 is true: nothing cleared the bar, and here is why. */
              "Nothing cleared the bar this scan."}
        </p>
        {showPassedOn ? (
          <p className="tm-agentpicks-passed">
            Not picking {passedOn.join(", ")} — you skipped that work twice.
            <button type="button" className="tm-link" onClick={() => void clearPassedOn()}>
              Show these again
            </button>
          </p>
        ) : null}
      </header>

      {picks.length === 0 ? null : (
      <div className="tm-agentpicks-list">
        {picks.map((pick) => (
          <JobCard
            key={pick.job_id}
            job={pick}
            hasCv={hasCv}
            onOpen={() => setOpenJob(pick)}
            onSave={() => triage.save(pick)}
            onSkip={() => triage.skip(pick)}
            onTailor={() => { triage.save(pick); openTailor(pick) }}
            token={token}
            match={matchById.get(pick.job_id)}
            stage={collection.byId.get(pick.job_id)?.stage}
            lede={<AgentPickLede pick={pick} />}
          />
        ))}
      </div>
      )}

      {picks.length === 0 ? null : (
      <div className="tm-agentpicks-divider" role="separator">
        <span className="tm-agentpicks-divider-line" aria-hidden />
        <p className="tm-agentpicks-divider-copy">
          <strong>That’s the end of your Agent picks.</strong> Everything below is matched by
          algorithm alone — ranked on skill overlap, not hand-checked. Browse and save what you
          like, but the picks above are the ones worth your application time. Fresh picks land
          after the next market scan.
        </p>
      </div>
      )}

      {openJob ? (
        <JobDetailDrawer
          job={openJob}
          token={token}
          onClose={() => setOpenJob(null)}
          onSave={() => { triage.save(openJob); setOpenJob(null) }}
        />
      ) : null}

      {triage.pending ? (
        <NotInterestedUndo
          kind={triage.pending.kind}
          jobId={triage.pending.jobId}
          token={token}
          onUndo={triage.undo}
          surface="market"
        />
      ) : null}
    </section>
  )
}
