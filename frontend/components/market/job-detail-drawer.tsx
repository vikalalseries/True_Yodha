"use client"

import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { jobs, type JobFeedItem, type JobPulse } from "@/lib/api"
import { ApiError } from "@/lib/api-error"
import { usePulses } from "@/lib/hooks/use-pulses"
import { useLoopStepOnce } from "@/lib/hooks/use-loop-step-once"
import { jobCardQuery } from "@/lib/jobs/job-card-query"
import { DetailDrawer } from "@/components/jobs/detail-drawer"
import { DetailHeader } from "@/components/jobs/detail-header"
import { MyroTake } from "@/components/jobs/myro-take"
import { OpeningChoice } from "@/components/jobs/opening-choice"
import { EmployerRecordNote } from "@/components/jobs/employer-record-note"
import { ListingLiveness } from "@/components/jobs/listing-liveness"
import { JobDetailFooter } from "./job-detail-footer"
import { LocationLine, SkillChip } from "./job-card"
import { JobReadinessPanel } from "./job-readiness"

/**
 * Live job detail (discover stage). Shares the canonical drawer shell with the
 * Dashboard's build stage — same chrome, same motion, same header. Apply lives
 * HERE, after the user has read the JD. Save/Skip stay on the card; "Save &
 * tailor now" is the one-tap bridge into the build stage.
 *
 * The card stands for a role, which may be open in many cities (#82). The person
 * picks one here, and everything below the title is then about that opening: its
 * own apply link, its own save. Myro's take is about the role and stays: the same
 * role in the next city is not judged again.
 */
export function JobDetailDrawer({
  job, pulse, token, onClose, onSave,
}: {
  job: JobFeedItem
  pulse?: JobPulse
  token: string
  onClose: () => void
  onSave: (job: JobFeedItem) => void
}) {
  const [chosenId, setChosenId] = useState(job.job_id)
  const another = chosenId !== job.job_id
  const chosen = useQuery({ ...jobCardQuery(token, chosenId), enabled: !!token && another })
  const opening = another ? chosen.data : job
  // The list loads the live signal for its own cards. A city picked here, or a job
  // opened by link, is not one of them, and "not loaded" is not "may be closed".
  const listed = another ? undefined : pulse
  const loaded = usePulses(token, listed ? [] : [chosenId])

  // Opening this panel is a core-loop step no other table records.
  useLoopStepOnce(token, "panel_opened", chosenId, "market")

  return (
    <DetailDrawer
      open
      onClose={onClose}
      ariaLabel={job.job_title}
      header={
        <DetailHeader
          title={job.job_title}
          company={job.company_name}
          location={
            <div className="flex flex-col gap-3">
              <LocationLine job={opening ?? job} />
              <OpeningChoice
                token={token}
                jobId={job.job_id}
                openings={job.openings}
                chosenId={chosenId}
                onChoose={setChosenId}
              />
            </div>
          }
          onClose={onClose}
        />
      }
      footer={opening ? (
        <JobDetailFooter
          key={opening.job_id}
          job={opening}
          pulse={listed ?? loaded.get(opening.job_id)}
          token={token}
          onSave={onSave}
        />
      ) : null}
    >
      {/* Myro's take — the Matching Brain's verdict on THIS job (Consolidation D).
          Computed once on first open, cached thereafter. Renders nothing when the
          brain has nothing to say. */}
      <MyroTake token={token} jobId={job.job_id} />
      {opening ? <OpeningBody key={opening.job_id} job={opening} token={token} />
        : chosen.isError ? <p style={{ color: "var(--tm-text-muted)" }}>{gone(chosen.error) ? "This opening has closed. Pick another city." : "This opening did not load. Pick it again."}</p>
        : <BodySkeleton />}
    </DetailDrawer>
  )
}

/** The places were counted at the last rebuild; this one closed since. */
const gone = (error: unknown) => error instanceof ApiError && error.status === 404

function OpeningBody({ job, token }: { job: JobFeedItem; token: string }) {
  const [assessOpen, setAssessOpen] = useState(false)
  // A list sends no description, so its absence here is not the company's. Shares
  // the JD tab's cache entry.
  const full = useQuery({
    queryKey: ["jobDescription", job.job_id],
    queryFn: () => jobs.jobDescription(token, job.job_id),
    enabled: !!token && !job.job_description,
    staleTime: 60 * 60 * 1000,
  })
  const description = job.job_description || full.data?.job_description?.trim()

  return (
    <>
      <div style={{ marginBottom: 18 }}>
        <ListingLiveness jobId={job.job_id} />
        <EmployerRecordNote company={job.company_name} />
      </div>
      {job.skills.length > 0 ? (
        <div style={{ marginBottom: 18 }}>
          <div style={{ fontVariantNumeric: "tabular-nums", fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-muted)", marginBottom: 8 }}>Key skills</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>{job.skills.map(s => <SkillChip key={s} label={s} />)}</div>
        </div>
      ) : null}
      {/* Job-SPECIFIC readiness, inline (T2-5). The button is the discloser; the
          answer (match% + have/missing vs THIS job) opens right here — no detour
          to the generic Skills page. Lazy: nothing fetched until asked. */}
      <div style={{ marginBottom: 18 }}>
        <Button
          variant="outline"
          size="md"
          aria-expanded={assessOpen}
          onClick={() => setAssessOpen((v) => !v)}
          className="w-full justify-between"
        >
          <span>◎ Assess my readiness for this job</span>
          <span aria-hidden style={{ transform: assessOpen ? "rotate(90deg)" : "none", transition: "transform 160ms var(--tm-ease, ease)" }}>→</span>
        </Button>
        {assessOpen ? (
          <div style={{ padding: "14px", marginTop: 8, borderRadius: 10, border: "1px solid var(--tm-border-soft)", background: "var(--tm-surface)" }}>
            <JobReadinessPanel token={token} jobId={job.job_id} />
          </div>
        ) : null}
      </div>
      <div>
        <div style={{ fontVariantNumeric: "tabular-nums", fontSize: "var(--tm-fs-caption)", color: "var(--tm-text-muted)", marginBottom: 8 }}>Job description</div>
        {full.isLoading ? <BodySkeleton /> : (
          <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: "var(--tm-fs-body)", lineHeight: 1.6, color: "var(--tm-text)" }}>{description || "No description available."}</pre>
        )}
      </div>
    </>
  )
}

function BodySkeleton() {
  return (
    <div aria-hidden className="flex flex-col gap-2.5">
      {["92%", "100%", "86%", "64%"].map((width) => (
        <Skeleton key={width} style={{ width, height: 14, borderRadius: 4 }} />
      ))}
    </div>
  )
}
