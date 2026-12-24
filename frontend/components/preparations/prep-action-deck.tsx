"use client"

/**
 * RoleApplyLaneCard — matching live openings for the Target-Role room
 * (ARCHITECTURE_ONE_MAIN_BUTTON.md §3).
 *
 * Sits below the four steps with all buttons quiet (variant="outline" / variant="neutral").
 */

import * as React from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { ArrowRight, ExternalLink } from "lucide-react"
import {
  jobs as jobsApi,
  type ApplicationResponse,
} from "@/lib/api"
import { useFeedScope } from "@/lib/hooks/use-feed-scope"
import { applyLinkAttrs } from "@/lib/jobs/apply-transport"
import { displayJobTitle } from "@/lib/jobs/clean-title"
import { tailorHref } from "@/lib/jobs/stage-move"
import { CompanyAvatar } from "@/components/cv/builder/library-shared"
import { ApplyCapturePrompt } from "@/components/jobs/apply-capture-prompt"
import { useApplyCapture } from "@/components/jobs/use-apply-capture"
import { jobFeedQueryKey } from "@/components/market/job-feed-query-key"
import { Button } from "@/components/ui/button"
import {
  pickRoleApplyJobs,
  type RoleApplyJob,
} from "./prep-actions-model"

function RoleApplyRow({
  token,
  job,
  primary,
  onOpenRoom,
}: {
  token: string
  job: RoleApplyJob
  primary: boolean
  onOpenRoom?: (href: string) => void
}) {
  const capture = useApplyCapture({
    token,
    job: {
      job_id: job.job_id,
      source_url: job.source_url,
      company: job.company,
      listing_venue: job.listing_venue,
    },
    surface: "other",
    intentSurface: "other",
  })

  const roleLabel = displayJobTitle(job.title, job.company)
  const roomHref = `/preparations/${encodeURIComponent(job.job_id)}`
  const canApplyDirect = Boolean(capture.target.url && capture.target.actionLabel)

  return (
    <div className="prp-apply-row-wrap">
      <div className="prp-apply-row">
        <CompanyAvatar name={job.company ?? "?"} size={28} />
        <div className="prp-apply-row-main">
          {job.has_room && onOpenRoom ? (
            <Link
              href={roomHref}
              onClick={(event) => {
                if (
                  event.defaultPrevented || event.button !== 0 ||
                  event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
                ) return
                event.preventDefault()
                onOpenRoom(roomHref)
              }}
              className="prp-apply-row-title tm-control-focus"
            >
              {roleLabel}
            </Link>
          ) : (
            <span className="prp-apply-row-title">{roleLabel}</span>
          )}
          <span className="prp-apply-row-meta">
            <span>{job.company ?? "Company"}</span>
            {job.match_score != null ? (
              <span className="prp-match-chip" data-strong={job.match_score >= 70 ? "true" : undefined}>
                {job.match_score}% match
              </span>
            ) : job.source === "saved_room" ? (
              <span className="prp-match-chip">Saved</span>
            ) : null}
          </span>
        </div>
        <div className="prp-apply-row-cta">
          {primary && canApplyDirect ? (
            <Button
              variant="outline"
              size="sm"
              nativeButton={false}
              render={
                <a
                  {...applyLinkAttrs(capture.target)}
                  onClick={capture.onApply}
                />
              }
            >
              {capture.target.kind === "hosted" ? "Apply here" : "Apply"}
              {capture.target.kind === "hosted" ? null : (
                <ExternalLink size={12} aria-hidden strokeWidth={1.75} />
              )}
            </Button>
          ) : (
            <Button
              variant="neutral"
              size="sm"
              nativeButton={false}
              render={<Link href={tailorHref(job.job_id)} />}
            >
              Tailor &amp; Apply
            </Button>
          )}
        </div>
      </div>
      <ApplyCapturePrompt
        capture={capture}
        copyJob={{ jobId: job.job_id, jobTitle: job.title, company: job.company }}
      />
    </div>
  )
}

export function RoleApplyLaneCard({
  token,
  roleTitle,
  jobCount,
  apps,
  locations,
  onOpenRoom,
}: {
  token: string
  roleTitle: string
  jobCount: number | null
  apps: readonly ApplicationResponse[]
  locations: readonly string[] | null | undefined
  onOpenRoom?: (href: string) => void
}) {
  const scope = useFeedScope(locations)
  // Shares the exact `/market` cache key so users coming from Jobs pay 0 extra requests.
  const feedQ = useQuery({
    queryKey: jobFeedQueryKey({ token, scope }),
    queryFn: () => jobsApi.feed(token),
    enabled: !!token,
    staleTime: 30 * 60 * 1000,
    gcTime: 24 * 60 * 60 * 1000,
  })

  const picks = React.useMemo(
    () => pickRoleApplyJobs(apps, feedQ.data?.jobs ?? [], 3),
    [apps, feedQ.data?.jobs],
  )
  const loadingEmpty = picks.length === 0 && feedQ.isLoading

  return (
    <section className="prp-deck-card prp-role-apply-card" aria-label="Ready to apply">
      <div className="prp-deck-kicker-row">
        <span className="prp-deck-kicker">
          <span className="prp-deck-dot" data-tone="ok" aria-hidden />
          Ready to apply
        </span>
        <span className="prp-deck-meta">
          {jobCount ? `${jobCount} live jobs` : "Next step"}
        </span>
      </div>

      <h2 className="prp-deck-title">Apply to matching roles now</h2>
      <p className="prp-deck-sub">
        {picks.length > 0
          ? `${picks.length} live ${picks.length === 1 ? "opening matches" : "openings match"} your ${roleTitle} prep`
          : `Pick a live ${roleTitle} job to tailor your CV and apply`}
      </p>

      {loadingEmpty ? (
        <div className="prp-apply-skeleton" aria-busy="true" aria-label="Loading matching roles">
          <span />
          <span />
          <span />
        </div>
      ) : picks.length > 0 ? (
        <div className="prp-apply-list">
          {picks.map((job, index) => (
            <RoleApplyRow
              key={job.job_id}
              token={token}
              job={job}
              primary={index === 0}
              onOpenRoom={onOpenRoom}
            />
          ))}
        </div>
      ) : (
        <div className="prp-deck-actions">
          <Button variant="outline" size="sm" nativeButton={false} render={<Link href="/market" />}>
            Find {roleTitle} jobs
            <ArrowRight size={14} aria-hidden strokeWidth={1.5} />
          </Button>
        </div>
      )}

      <Link href="/market" className="prp-deck-foot-link tm-link tm-control-focus">
        {jobCount
          ? `Browse all ${jobCount} live ${roleTitle} jobs →`
          : `Browse live ${roleTitle} jobs →`}
      </Link>
    </section>
  )
}
