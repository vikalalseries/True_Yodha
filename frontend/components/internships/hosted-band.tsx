"use client"

import { useMemo } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { jobs, type CollectionStage, type JobFeedItem, type JobMatch, type JobPulse } from "@/lib/api"
import { JobCard } from "@/components/market/job-card"
import { hostedJobsForJobsLane } from "@/components/market/feed-types"
import "@/components/jobs/agent-picks-band.css"

export const HOSTED_FOR_YOU_KEY = ["internships-for-you"] as const

/**
 * Live Myro Supported openings (`listing_venue = 'myro'`) and the total count
 * of live hosted roles (which gates the `Myro Supported` lane chip).
 *
 * Governed by `Market Read-Order` on `/market` (`enabled`) so it does not
 * compete with J0 feed/picks reads or shift layout above the fold.
 */
export function useHostedForYou(
  token: string | null | undefined,
  opts: { enabled?: boolean } = {},
) {
  const { enabled = true } = opts
  const q = useQuery({
    queryKey: HOSTED_FOR_YOU_KEY,
    queryFn: () => jobs.internshipsForYou(token as string),
    enabled: Boolean(token) && enabled,
    staleTime: 5 * 60_000,
  })
  const allJobs = useMemo(() => q.data?.jobs ?? [], [q.data?.jobs])
  const fullTimeJobs = useMemo(() => hostedJobsForJobsLane(allJobs), [allJobs])
  return { jobs: allJobs, fullTimeJobs, total: q.data?.total ?? 0 }
}

/**
 * Full-time Myro Supported openings on the Jobs lane, rendered through the
 * canonical One Home `<JobCard>` (`CardDetailRail` + Cast & Stamped
 * `<StageActions>` + drawer + shared triage).
 *
 * Myro Supported internships never render here — they lead under the
 * `Internships` lane and appear under `Myro Supported`.
 */
export function HostedBand({
  token,
  hasCv = true,
  items,
  matchById,
  pulses,
  stageOf,
  onOpenJob,
  onSave,
  onSkip,
  openTailor,
}: {
  token: string
  hasCv?: boolean
  /** Pre-loaded hosted jobs; when omitted, reads `useHostedForYou(token)`. */
  items?: JobFeedItem[]
  matchById?: ReadonlyMap<string, JobMatch>
  pulses?: ReadonlyMap<string, JobPulse>
  stageOf?: (jobId: string) => CollectionStage | undefined
  onOpenJob?: (job: JobFeedItem) => void
  onSave?: (job: JobFeedItem) => void
  onSkip?: (job: JobFeedItem) => void
  openTailor?: (job: JobFeedItem) => void
}) {
  const query = useHostedForYou(token, { enabled: items === undefined })
  const qc = useQueryClient()
  const shown = useMemo(
    () => hostedJobsForJobsLane(items ?? query.jobs),
    [items, query.jobs],
  )
  if (shown.length === 0) return null

  const dropFromCache = (jobId: string) => {
    qc.setQueryData<{ total: number; jobs: JobFeedItem[] }>(HOSTED_FOR_YOU_KEY, (prev) =>
      prev ? { ...prev, jobs: prev.jobs.filter((j) => j.job_id !== jobId) } : prev,
    )
  }

  const handleSkip = (job: JobFeedItem) => {
    dropFromCache(job.job_id)
    if (onSkip) {
      onSkip(job)
      return
    }
    void jobs.skipJob(token, job.job_id).catch(() => qc.invalidateQueries({ queryKey: HOSTED_FOR_YOU_KEY }))
  }

  const handleSave = (job: JobFeedItem) => {
    if (onSave) {
      onSave(job)
      return
    }
    void jobs.saveJob(token, job.job_id)
  }

  const handleTailor = (job: JobFeedItem) => {
    handleSave(job)
    openTailor?.(job)
  }

  return (
    <section className="tm-agentpicks" aria-label="Myro Supported">
      <header className="tm-agentpicks-head">
        <div className="tm-agentpicks-title">
          <h2>Myro Supported</h2>
        </div>
        <p className="tm-agentpicks-sub">
          Direct full-time openings on Myro. Apply here with your CV and tailor for free.
        </p>
      </header>
      <div className="tm-agentpicks-list">
        {shown.map((job) => (
          <JobCard
            key={job.job_id}
            job={job}
            match={matchById?.get(job.job_id)}
            pulse={pulses?.get(job.job_id)}
            hasCv={hasCv}
            token={token}
            stage={stageOf?.(job.job_id)}
            onOpen={() => onOpenJob?.(job)}
            onSave={() => handleSave(job)}
            onSkip={() => handleSkip(job)}
            onTailor={() => handleTailor(job)}
          />
        ))}
      </div>
    </section>
  )
}
