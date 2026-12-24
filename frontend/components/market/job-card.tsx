"use client"

import type { CollectionStage, JobFeedItem, JobMatch, JobPulse } from "@/lib/api"
import { PulseRow } from "@/components/dashboard/card-atoms"
import { FeedCard, feedCardConfidenceClass, feedCardRereadClass } from "@/components/jobs/feed-card"
import { CardDetailRail } from "@/components/jobs/card-detail-rail"
import { StageActions } from "@/components/jobs/stage-actions"
import { LegitimacyBadge } from "@/components/jobs/match-brain"
import { ageLabel, feedDataFromFeedItem, railJobFromFeedItem } from "@/lib/jobs/card-view"
import { cardStage } from "@/lib/jobs/stage-move"
import { MODE_LABEL } from "@/lib/jobs/card-logistics"

// ── shared helpers (used by card, drawer, mobile feed) ───────────────────────

export function jdSnippet(text: string | null | undefined, max = 180): string {
  if (!text) return ""
  const flat = text.replace(/\s+/g, " ").trim()
  return flat.length > max ? `${flat.slice(0, max).trimEnd()}…` : flat
}

export { ageLabel }

export function SkillChip({ label }: { label: string }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", padding: "3px 9px", borderRadius: 10, fontSize: "var(--tm-fs-caption)", background: "var(--tm-surface-2, var(--tm-surface))", border: "1px solid var(--tm-border-soft)", color: "var(--tm-text-muted)", whiteSpace: "nowrap" }}>
      {label}
    </span>
  )
}

export function LocationLine({ job }: { job: JobFeedItem }) {
  const loc = job.location?.trim() || null
  const mode = job.location_mode && job.location_mode !== "unknown" ? job.location_mode : null
  const showMode = mode && (!loc || !loc.toLowerCase().includes(mode))
  const cities = (job.locations ?? []).filter(c => c && c.trim())
  if (!loc && cities.length === 0 && !showMode) return null
  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: "var(--tm-fs-body)", color: "var(--tm-text-muted)", flexWrap: "wrap" }}>
      {cities.length > 0 ? cities.map(c => <span key={c}>{c}</span>) : loc ? <span>{loc}</span> : null}
      {showMode ? (
        <span style={{ fontVariantNumeric: "tabular-nums", fontSize: "var(--tm-fs-caption)", padding: "2px 7px", borderRadius: 10, border: "1px solid var(--tm-border-soft)", color: "var(--tm-text-faint)" }}>
          {MODE_LABEL[mode!] ?? mode}
        </span>
      ) : null}
    </div>
  )
}

/** Cached Matching-Brain badges on the card header. The judge is the fit ring
 *  (Match Verdict). Grade is a second "how good" and lives in Why, not here.
 *  This slot holds what the verdict was read from: a title alone, and the
 *  posting-trust warning (caution / suspicious). */
export function CardBrainBadges({ job }: { job: JobFeedItem }) {
  const warn = job.legitimacy_tier === "caution" || job.legitimacy_tier === "suspicious"
  if (!warn && !job.title_only) return null
  return (
    <>
      {job.title_only ? <span className="fc-titleonly" title="The company posted no description">Title only</span> : null}
      {warn ? <LegitimacyBadge tier={job.legitimacy_tier} reason={job.legitimacy_reason} /> : null}
    </>
  )
}

/** Myro's one line to the reader on a feed card, held to two lines; the full
 *  read lives in the card's "Why you fit" tab. */
export function ReaderLede({ line }: { line: string | null }) {
  return line ? <p className="fc-reason">{line}</p> : null
}

// ── the card (web list) ──────────────────────────────────────────────────────

/**
 * The feed's card on One Home (#73 H2): the same face, the same Why you fit ·
 * Skills · Reach · JD rail and the same action row as a saved job's card. The
 * main button follows the job's own stage, so a tailored job in the feed offers
 * Apply, exactly as it does in the Tailored tab.
 */
export function JobCard({
  job, match, pulse, hasCv, onOpen, onSave, onSkip, onTailor, lede, token, stage,
}: {
  job: JobFeedItem
  /** The person's matches row for this job, when it has one: the rail's "why". */
  match?: JobMatch
  pulse?: JobPulse
  hasCv: boolean
  onOpen: () => void
  onSave: () => void
  onSkip: () => void
  onTailor: () => void
  lede?: React.ReactNode
  token: string
  stage?: CollectionStage
}) {
  return (
    <FeedCard
      data={feedDataFromFeedItem(job, { hasCv })}
      variant="row"
      extraClass={`${feedCardConfidenceClass(pulse)}${feedCardRereadClass(job)}`}
      onOpen={onOpen}
      badges={<CardBrainBadges job={job} />}
      pulse={<PulseRow pulse={pulse} bare />}
      rail={<CardDetailRail token={token} jobId={job.job_id} job={railJobFromFeedItem(job, match)} />}
      actions={
        <StageActions
          token={token}
          stage={cardStage(stage)}
          job={{
            job_id: job.job_id,
            title: job.job_title,
            company: job.company_name,
            source_url: job.source_url,
            listing_venue: job.listing_venue,
          }}
          surface="market"
          intentSurface="market"
          onTailor={onTailor}
          onSkip={onSkip}
          onSave={onSave}
          shareJob={job}
        />
      }
      lede={lede}
    />
  )
}
