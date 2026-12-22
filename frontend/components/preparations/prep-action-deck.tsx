"use client"

/**
 * PrepActionDeck — the above-the-fold Two-Lane Action Workstation for
 * `/preparations` (approved Option B + Option C inline drills/courses pairing
 * + Option A bottom Apply dock).
 *
 * Answers the two questions every user arrives with, without hunting through
 * collapsed accordions:
 *   1. Left lane  — Upskill Next: #1 drillable gap (L1–L5 bar + 1-click inline
 *                   drill + matched Finlatics course + quick skill pills).
 *   2. Right lane — Ready to Apply: live matching jobs with 1-click Apply /
 *                   Tailor & Apply (RoleRoom) or direct Apply + Tailor CV +
 *                   "Did you submit?" capture (JobRoom).
 */

import * as React from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { ArrowRight, CheckCircle2, ExternalLink, Play } from "lucide-react"
import {
  jobs as jobsApi,
  type ApplicationResponse,
  type LadderRoom,
} from "@/lib/api"
import { useFeedScope } from "@/lib/hooks/use-feed-scope"
import { applyLinkAttrs } from "@/lib/jobs/apply-transport"
import { displayJobTitle } from "@/lib/jobs/clean-title"
import { tailorHref } from "@/lib/jobs/stage-move"
import { formatDate } from "@/lib/format"
import { CompanyAvatar } from "@/components/cv/builder/library-shared"
import { ApplyCapturePrompt } from "@/components/jobs/apply-capture-prompt"
import { useApplyCapture } from "@/components/jobs/use-apply-capture"
import { jobFeedQueryKey } from "@/components/market/job-feed-query-key"
import { Button } from "@/components/ui/button"
import {
  jobApplyGuidance,
  pickRoleApplyJobs,
  type RoleApplyJob,
  type UpskillFocus,
} from "./prep-actions-model"
import { STEP_LABELS } from "./prep-model"

const LEVELS = [1, 2, 3, 4, 5] as const

function levelSegState(rung: number, held: number, required: number): "held" | "target" | "beyond" {
  if (rung <= held) return "held"
  if (rung <= required) return "target"
  return "beyond"
}

export function UpskillLaneCard({
  focus,
  onStartDrill,
  onOpenProgram,
  onOpenStep,
}: {
  focus: UpskillFocus
  /** Immediately starts the inline LevelPractice quiz for (skillKey, level). */
  onStartDrill: (skillKey: string, level: number) => void
  /** Opens a matched Finlatics course in the main column. */
  onOpenProgram?: (programId: string) => void
  /** Opens a specific step card (1-based) when no drillable gaps remain. */
  onOpenStep?: (step: number) => void
}) {
  const { topDrill, quickPills, matchedCourse, allDrillsMet, metCount, drillableCount } = focus

  return (
    <section className="prp-deck-card" aria-label="Upskill next">
      <div className="prp-deck-kicker-row">
        <span className="prp-deck-kicker">
          <span
            className="prp-deck-dot"
            data-tone={topDrill ? "warn" : "ok"}
            aria-hidden
          />
          Upskill next
        </span>
        <span className="prp-deck-meta">
          {topDrill
            ? "Close top gap"
            : allDrillsMet
              ? `${metCount}/${drillableCount} met`
              : matchedCourse
                ? "Guided course"
                : "No gaps"}
        </span>
      </div>

      {topDrill ? (
        <>
          <h2 className="prp-deck-title">{topDrill.name}</h2>
          <p className="prp-deck-sub">
            {topDrill.held > 0 ? `You're L${topDrill.held}` : "No level yet"} · asks L{topDrill.required}
            {topDrill.demandText ? ` · ${topDrill.demandText}` : ""}
          </p>

          <div
            className="prp-seg-bar"
            role="img"
            aria-label={`${topDrill.name}: level ${topDrill.held} of ${topDrill.required} asked`}
          >
            {LEVELS.map((rung) => {
              const state = levelSegState(rung, topDrill.held, topDrill.required)
              return (
                <span key={rung} className="prp-seg-col" data-state={state}>
                  <span className="prp-seg-track" />
                  <span className="prp-seg-label">L{rung}</span>
                </span>
              )
            })}
          </div>

          <div className="prp-deck-actions">
            <Button
              variant="solid"
              size="sm"
              onClick={() => onStartDrill(topDrill.key, topDrill.nextLevel)}
            >
              <Play size={13} aria-hidden strokeWidth={1.75} />
              Start 5-min drill · L{topDrill.nextLevel}
            </Button>
            {matchedCourse && onOpenProgram ? (
              <Button
                variant="outline"
                size="sm"
                onClick={() => onOpenProgram(matchedCourse.program.id)}
              >
                Finlatics course
                <ExternalLink size={13} aria-hidden strokeWidth={1.5} />
              </Button>
            ) : null}
          </div>

          {quickPills.length > 0 ? (
            <div className="prp-deck-pills" aria-label="More skills to upskill">
              {quickPills.map((pill) => (
                <Button
                  key={pill.key}
                  variant="neutral"
                  size="sm"
                  className="prp-deck-pill"
                  onClick={() => {
                    if (pill.kind === "drill" && pill.nextLevel != null) {
                      onStartDrill(pill.key, pill.nextLevel)
                    } else if (pill.programId && onOpenProgram) {
                      onOpenProgram(pill.programId)
                    }
                  }}
                >
                  <span className="prp-deck-pill-name">{pill.name}</span>
                  <span className="prp-deck-pill-tag">
                    {pill.kind === "drill" && pill.nextLevel != null
                      ? `L${pill.nextLevel} →`
                      : "Course →"}
                  </span>
                </Button>
              ))}
            </div>
          ) : null}
        </>
      ) : matchedCourse && onOpenProgram ? (
        <>
          <h2 className="prp-deck-title">
            {allDrillsMet ? "All skill drills met" : matchedCourse.program.title}
          </h2>
          <p className="prp-deck-sub">
            {allDrillsMet
              ? `You cleared all ${drillableCount} levelled skills. Build deeper case proof with ${matchedCourse.program.title}.`
              : matchedCourse.why ?? matchedCourse.program.blurb}
          </p>
          <div className="prp-deck-actions">
            <Button
              variant={allDrillsMet ? "outline" : "solid"}
              size="sm"
              onClick={() => onOpenProgram(matchedCourse.program.id)}
            >
              Open {matchedCourse.program.title}
              <ArrowRight size={14} aria-hidden strokeWidth={1.5} />
            </Button>
            {onOpenStep ? (
              <Button variant="neutral" size="sm" onClick={() => onOpenStep(2)}>
                View skills
              </Button>
            ) : null}
          </div>
        </>
      ) : (
        <>
          <h2 className="prp-deck-title">
            <CheckCircle2 size={16} className="prp-deck-ok-icon" aria-hidden strokeWidth={1.75} />
            {allDrillsMet ? "All skill levels met" : "No skill drills open"}
          </h2>
          <p className="prp-deck-sub">
            {allDrillsMet
              ? `Every levelled skill for this room is met (${metCount}/${drillableCount}).`
              : "Review your evidence and move straight to applying."}
          </p>
          {onOpenStep ? (
            <div className="prp-deck-actions">
              <Button variant="outline" size="sm" onClick={() => onOpenStep(1)}>
                Review evidence
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  )
}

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
  const canApplyDirect = Boolean(capture.target.url && capture.target.actionLabel)

  return (
    <div className="prp-apply-row-wrap">
      <div className="prp-apply-row">
        <CompanyAvatar name={job.company ?? "?"} size={28} />
        <div className="prp-apply-row-main">
          {job.has_room && onOpenRoom ? (
            <Link
              href={`/preparations/${encodeURIComponent(job.job_id)}`}
              onClick={(event) => {
                if (
                  event.defaultPrevented || event.button !== 0 ||
                  event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
                ) return
                event.preventDefault()
                onOpenRoom(`/preparations/${encodeURIComponent(job.job_id)}`)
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
              variant="solid"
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
              variant="outline"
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
    <section className="prp-deck-card" aria-label="Ready to apply">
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
          <Button variant="solid" size="sm" nativeButton={false} render={<Link href="/market" />}>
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

export function JobApplyLaneCard({
  token,
  app,
  room,
  cvVersionNumber,
  ring,
  onOpenStep,
}: {
  token: string
  app: ApplicationResponse
  room: LadderRoom | undefined
  cvVersionNumber: number | null
  ring: React.ReactNode
  onOpenStep: (step: number) => void
}) {
  const guidance = jobApplyGuidance(app, room, cvVersionNumber !== null)
  const capture = useApplyCapture({
    token,
    job: {
      job_id: app.job_id,
      source_url: app.source_url,
      company: app.company,
      listing_venue: app.listing_venue,
    },
    surface: "other",
    intentSurface: "other",
  })

  const company = app.company?.trim() || "company portal"
  const cvHref = tailorHref(app.job_id)
  const applyLabel = capture.target.kind === "hosted"
    ? "Apply here"
    : capture.target.kind === "discovery"
      ? `Find ${company} opening`
      : `Apply at ${company}`
  const nextStepName = STEP_LABELS[guidance.nextPrepStep - 1] ?? `step ${guidance.nextPrepStep}`

  return (
    <section className="prp-deck-card" aria-label="Apply and readiness">
      <div className="prp-deck-kicker-row">
        <span className="prp-deck-kicker">
          <span
            className="prp-deck-dot"
            data-tone={guidance.canApplyNow ? "ok" : "accent"}
            aria-hidden
          />
          {guidance.kicker}
        </span>
        <span className="prp-deck-meta">
          {cvVersionNumber ? `CV v${cvVersionNumber}` : app.match_score ? `${Math.round(app.match_score)}% match` : "Next step"}
        </span>
      </div>

      <div className="prp-job-apply-head">
        {ring}
        <div className="prp-job-apply-copy">
          <h2 className="prp-deck-title">{guidance.headline}</h2>
          <p className="prp-deck-sub">{guidance.subline}</p>
        </div>
      </div>

      <div className="prp-deck-actions">
        {guidance.canApplyNow && capture.target.url ? (
          <>
            <Button
              variant="solid"
              size="sm"
              nativeButton={false}
              render={
                <a
                  {...applyLinkAttrs(capture.target)}
                  onClick={capture.onApply}
                />
              }
            >
              {applyLabel}
              {capture.target.kind === "hosted" ? null : (
                <ExternalLink size={13} aria-hidden strokeWidth={1.75} />
              )}
            </Button>
            <Button variant="outline" size="sm" nativeButton={false} render={<Link href={cvHref} />}>
              {cvVersionNumber ? `Open CV v${cvVersionNumber}` : "Tailor CV"}
            </Button>
          </>
        ) : (
          <>
            <Button variant="solid" size="sm" onClick={() => onOpenStep(guidance.nextPrepStep)}>
              Continue: {nextStepName}
              <ArrowRight size={14} aria-hidden strokeWidth={1.5} />
            </Button>
            <Button variant="outline" size="sm" nativeButton={false} render={<Link href={cvHref} />}>
              {cvVersionNumber ? `Open CV v${cvVersionNumber}` : "Tailor CV"}
            </Button>
            {capture.target.url ? (
              <Button
                variant="ghost"
                size="sm"
                nativeButton={false}
                render={
                  <a
                    {...applyLinkAttrs(capture.target)}
                    onClick={capture.onApply}
                  />
                }
              >
                View posting
                <ExternalLink size={12} aria-hidden strokeWidth={1.5} />
              </Button>
            ) : null}
          </>
        )}
      </div>

      {app.applied_at && !guidance.canApplyNow ? (
        <p className="prp-deck-foot-note">Applied {formatDate(app.applied_at, "short")}</p>
      ) : null}

      <div className="prp-deck-capture">
        <ApplyCapturePrompt
          capture={capture}
          copyJob={{ jobId: app.job_id, jobTitle: app.title, company: app.company }}
        />
      </div>
    </section>
  )
}

/** Bottom Apply progression dock (Option A) for saved Job Rooms so finishing
 *  Steps 1–4 lands on an unmistakable Tailor + Apply control. */
export function JobApplyBottomDock({
  token,
  app,
  room,
  cvVersionNumber,
}: {
  token: string
  app: ApplicationResponse
  room: LadderRoom | undefined
  cvVersionNumber: number | null
}) {
  const capture = useApplyCapture({
    token,
    job: {
      job_id: app.job_id,
      source_url: app.source_url,
      company: app.company,
      listing_venue: app.listing_venue,
    },
    surface: "other",
    intentSurface: "other",
  })

  if (app.status !== "saved" || !capture.target.url) return null

  const company = app.company?.trim() || "company portal"
  const roleLabel = displayJobTitle(app.title, app.company)
  const cleared = (room?.steps ?? []).filter((s) => s === 2).length
  const cvHref = tailorHref(app.job_id)

  return (
    <section className="prp-apply-dock" aria-label="Next step: apply">
      <div className="prp-apply-dock-row">
        <CheckCircle2 size={18} className="prp-apply-dock-icon" aria-hidden strokeWidth={1.75} />
        <div className="prp-apply-dock-copy">
          <strong className="prp-apply-dock-title">
            {cleared >= 2 ? `Prepared for ${roleLabel}` : `Next step: Apply to ${roleLabel}`}
          </strong>
          <span className="prp-apply-dock-sub">
            {cvVersionNumber
              ? `Tailored CV v${cvVersionNumber} ready · submit on ${company} and track status here`
              : `Tailor your CV or apply directly on ${company}`}
          </span>
        </div>
        <div className="prp-apply-dock-actions">
          <Button variant="neutral" size="sm" nativeButton={false} render={<Link href={cvHref} />}>
            {cvVersionNumber ? `Open CV v${cvVersionNumber}` : "Tailor CV"}
          </Button>
          <Button
            variant="solid"
            size="sm"
            nativeButton={false}
            render={
              <a
                {...applyLinkAttrs(capture.target)}
                onClick={capture.onApply}
              />
            }
          >
            {capture.target.kind === "hosted" ? "Apply here" : `Apply at ${company}`}
            {capture.target.kind === "hosted" ? null : (
              <ExternalLink size={13} aria-hidden strokeWidth={1.75} />
            )}
          </Button>
        </div>
      </div>
      <ApplyCapturePrompt
        capture={capture}
        copyJob={{ jobId: app.job_id, jobTitle: app.title, company: app.company }}
      />
    </section>
  )
}
