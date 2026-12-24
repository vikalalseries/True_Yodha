"use client"

/**
 * Tailor with Mentor on a phone — the door the desktop header already has.
 *
 * Same flow, same overlays, same free-then-50-coin order: this only supplies the
 * facts the desktop playground gives them (the job's JD, coverage and versions)
 * and puts one control on the tailored CV's hub. `useTailorLanding` decides what
 * opens, so a phone and a desktop never disagree about the next step.
 */
import { useEffect, useMemo } from "react"
import dynamic from "next/dynamic"
import { useQueryClient } from "@tanstack/react-query"
import type { CVStructured, CVVersion, UserProfile } from "@/lib/api"
import "@/components/cv/builder/tailor-weave.css"
import { usePlaygroundModel } from "@/components/cv/builder/use-playground-model"

const GapSession = dynamic(() =>
  import("@/components/cv/builder/gap-session").then((m) => m.GapSession),
)
const TailorWeave = dynamic(() =>
  import("@/components/cv/builder/tailor-weave").then((m) => m.TailorWeave),
)
import { useTailorLanding } from "@/components/cv/builder/use-tailor-landing"
import { Button } from "@/components/ui/button"
import { MyroMark } from "@/components/myro-mark"
import { replaceLineText } from "@/lib/cv/line-edit"
import { tailorLabel } from "@/lib/cv/tailor-order"
import type { OpenJobCv } from "@/lib/cv/open-document"
import { buildShowcaseItems } from "@/lib/cv/weave-showcase"
import { dataKeys } from "@/lib/domain-data"

export function MobileTailorMentor({
  token,
  cv,
  profile,
  allVersions,
  job,
  primary,
  onTailoredStateChange,
}: {
  token: string
  cv: CVStructured
  profile: UserProfile | null
  allVersions?: readonly CVVersion[]
  job: OpenJobCv
  /** Explicit primary-button override from MobileCVHub (spec #80 one-main-button law). */
  primary?: boolean
  onTailoredStateChange?: (done: boolean) => void
}) {
  const queryClient = useQueryClient()
  const hiddenItems = useMemo(() => new Set(job.hiddenItems), [job.hiddenItems])
  const m = usePlaygroundModel(token, job.jobId, cv, profile, hiddenItems, { mode: "job" })
  const coverage = m.coverageQuery
  const gapCount = coverage.data ? coverage.data.weak + coverage.data.gap : null
  const tailor = useTailorLanding({
    token,
    jobId: job.jobId,
    closableGaps: gapCount,
    mentorRequested: job.mentorRequested,
    gapsRequested: job.gapsRequested,
    autoOpen: false,
  })

  // The tailored CV is a cv_versions row for this job; until that read settles
  // the gaps session does not guess whether this is a first landing.
  const firstLanding = allVersions ? !allVersions.some(v => v.job_id === job.jobId) : null
  const sections = useMemo(
    () => buildShowcaseItems(cv, hiddenItems).filter(i => i.selected).length,
    [cv, hiddenItems],
  )
  const done = tailor.tailored || gapCount === 0
  const isPrimary = primary ?? !done
  useEffect(() => {
    onTailoredStateChange?.(done)
  }, [done, onTailoredStateChange])
  const company = m.company || job.company
  const jobTitle = m.jobTitle || job.title

  return (
    <>
      <Button
        type="button"
        size="lg"
        variant={isPrimary ? "solid" : "outline"}
        className="tm-mcv-tailor"
        onClick={tailor.onHeader}
      >
        {tailor.tailored ? null : <MyroMark size={16} />} {tailorLabel(tailor.tailored, sections)}
      </Button>

      {tailor.overlay === "gaps" && (
        <GapSession
          token={token}
          jobId={job.jobId}
          proof={m.proof}
          jdText={m.jdText}
          company={company}
          jobTitle={jobTitle}
          focusRequirement={tailor.focusGap}
          firstLanding={firstLanding}
          onNothingToWalk={tailor.openWeave}
          onApplied={surfaced => {
            if (surfaced) void job.save(replaceLineText(cv, surfaced.oldText, surfaced.newText) ?? cv)
            void coverage.refetch()
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(job.jobId) })
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(null) })
            queryClient.invalidateQueries({ queryKey: dataKeys.applications() })
            queryClient.invalidateQueries({ queryKey: dataKeys.prepLadder() })
          }}
          onClose={tailor.close}
        />
      )}

      {tailor.overlay === "weave" && (
        <TailorWeave
          token={token}
          jobId={job.jobId}
          company={company}
          jobTitle={jobTitle}
          jdText={m.jdText}
          cv={cv}
          hiddenItems={hiddenItems}
          onSetItemsHidden={job.setItemsHidden}
          loomRoles={cv.experience.map(e => e.company || e.role).filter(Boolean)}
          coverageSettled={coverage.isSuccess}
          coverageFailed={coverage.isError}
          recoordinate={tailor.recoordinate}
          currentSummary={cv.summary ?? ""}
          currentSkillsLine={cv.skills_line ?? ""}
          onRetryCoverage={() => void coverage.refetch()}
          onApplied={versionId => {
            job.onTailored(versionId)
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(job.jobId) })
            queryClient.invalidateQueries({ queryKey: dataKeys.cvVersions(null) })
            tailor.refresh()
          }}
          onClose={tailor.close}
        />
      )}
    </>
  )
}
