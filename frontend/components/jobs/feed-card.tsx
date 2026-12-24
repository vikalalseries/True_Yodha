"use client"

import * as React from "react"
import type { JobMatch, JobPulse } from "@/lib/api"
import { Skeleton } from "@/components/ui/skeleton"
import { fitTier } from "@/lib/dashboard/feed-model"
import { ageLabel, type FeedCardData, type FitView } from "@/lib/jobs/card-view"
import { verdictLabel } from "@/lib/jobs/match-verdict"
import { CompanyLink, companyHref } from "@/components/companies/company-link"
import "./feed-card.css"
import Image from "next/image"
import Link from "next/link"
import { prepHref } from "@/lib/prep-href"
import { plainSkill } from "@/lib/jobs/skill-name"

/* ── Fit indicator (the top-right slot — ONE component, every surface) ──────── */

/** Donut fit ring (0–100). Arc colour tracks the VERDICT (strong/worth_it/
 *  stretch), NOT the raw number — so the ring hue and the verdict word below it
 *  always agree and never disagree the way a green ring + orange word did. The
 *  number lives inside as detail. Falls back to the fit tier only when the brain
 *  hasn't ranked the card (no verdict). Internal — surfaces render <FitIndicator>. */
function FeedFitRing({ fit, size, verdict }: { fit: number; size: number; verdict?: JobMatch["verdict"] }) {
  const r = (size - 8) / 2
  const c = 2 * Math.PI * r
  const off = c * (1 - Math.max(0, Math.min(100, fit)) / 100)
  const toneClass = verdict ? `verdict-${verdict}` : `fit-${fitTier(fit)}`
  return (
    <svg className={`fc-ring ${toneClass}`} width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${fit} percent fit`}>
      <circle className="fc-ring-track" cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth="3" />
      <circle className="fc-ring-arc" cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth="3" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={off} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      <text className="fc-ring-num" x="50%" y="50%" dominantBaseline="central" textAnchor="middle">{fit}</text>
    </svg>
  )
}

/**
 * The ONE fit slot. Every surface (dashboard ring, market skill-pill, upload
 * nudge) renders through here, driven by the `FitView` view-model the adapters
 * compute in `card-view.ts`. The ring-vs-pill choice lives in the data, not at
 * the call site — so adding a surface is one adapter, no new renderer.
 */
export function FitIndicator({ fit, size = 40 }: { fit: FitView; size?: number }) {
  if (!fit) return null
  switch (fit.kind) {
    case "score":
      // The ONE number + the verdict word — same template every surface reads.
      return (
        <span className="fc-fit-score">
          <FeedFitRing fit={fit.value} size={size} verdict={fit.verdict} />
          {fit.verdict ? (
            <span className={`fc-verdict fc-verdict-${fit.verdict}`}>{verdictLabel(fit.verdict)}</span>
          ) : null}
        </span>
      )
    case "overlap": {
      // Green wash is the *strong* fit signal — reserve it for 3+ overlaps so a
      // thin 1-skill match doesn't shout success (ND1) or clash with the company
      // monogram colour. 1–2 overlaps read in the quiet style.
      const strong = fit.count >= 3
      return (
        <span className={`fc-fitpill${strong ? " fc-fitpill-on" : ""}`}>
          ◉ {fit.count} skill{fit.count === 1 ? "" : "s"}
        </span>
      )
    }
    case "role":
      return <span className="fc-fitpill fc-fitpill-on">◉ your role</span>
    case "none":
      return <span className="fc-fitpill">no overlap yet</span>
    case "nudge":
      return (
        <Link href="/onboarding" onClick={(e) => e.stopPropagation()} className="fc-fitpill fc-fitpill-nudge">
          Upload CV →
        </Link>
      )
  }
}

/* ── Listing-confidence dim (D1) — surface-neutral, styled by feed-card.css ── */
export function feedCardConfidenceClass(pulse?: JobPulse): string {
  switch (pulse?.listing_confidence) {
    case "uncertain":
      return " fc-conf-uncertain"
    case "likely_closed":
    case "closed":
      return " fc-conf-closed"
    default:
      return ""
  }
}

/* ── Rereading (Verdict Currency, stale) — a motion state on the ring, never a word ── */
export function feedCardRereadClass(job: { rereading?: boolean }): string {
  return job.rereading ? " fc-rereading" : ""
}

/* ── The one card ─────────────────────────────────────────────────────────── */

export interface FeedCardProps {
  data: FeedCardData
  /** Top-right slot override. Normally omitted — the card renders <FitIndicator>
   *  from `data.fit`. Pass a node only to override (rare). */
  fit?: React.ReactNode
  /** Fit-ring diameter when the card auto-renders from `data.fit` (mobile = 44). */
  fitSize?: number
  /** Status chips beside the company (Applied / You added). */
  badges?: React.ReactNode
  /** Trust row above the actions — pass the live <PulseRow>. */
  pulse?: React.ReactNode
  /** Bottom action row — triage (market) or like/skip/tailor (dashboard). */
  actions?: React.ReactNode
  /** A card used as a single-choice control keeps skill evidence visible but
   * leaves the whole card as its only action. */
  allowGapActions?: boolean
  /** Per-section disclosure rail (Why fit · Match · Reach · JD) — rendered
   *  between the trust row and the actions. Fills the card's dead space with
   *  CTAs, not filler; each opens only its own panel inline. Row variant only. */
  rail?: React.ReactNode
  /** "row" = list card (identity tile + bottom actions); "compact" = role-led
   *  dense row for surfaces where the company is context (Intel, company pages). */
  variant?: "row" | "compact"
  open?: boolean
  leaving?: boolean
  /** Extra class — listing-confidence dim, hint shake, etc. */
  extraClass?: string
  onOpen?: () => void
  /** The card's first line, above the identity row — Myro speaking about THIS
   *  card (Agent Picks). A pick used to render its reason as a separate object
   *  above the card, which read as two things about one job. */
  lede?: React.ReactNode
}

export function FeedCard({
  data, fit, fitSize, badges, pulse, actions, rail, allowGapActions = true, variant = "row", open, leaving, extraClass = "", onOpen, lede,
}: FeedCardProps) {
  const age = ageLabel(data.ageIso)
  const compact = variant === "compact"
  const hasLogistics = data.logistics.length > 0 || (compact && !!age)
  // One verdict per card (#73 H4): the "check details" warning, else the fit
  // ring, else the skill count. A fit number never sits beside the warning, and
  // a count never sits beside the ring: the brain's 84 and "0 of 8" once shared
  // a card and contradicted each other. An explicit `fit` node overrides the
  // derived slot.
  const flagged = data.flagged === true
  const ringFit = data.fit?.kind === "score"
  const showCount = !!data.skillCount && !ringFit && !flagged
  const fitNode = fit ?? <FitIndicator fit={data.fit} size={fitSize} />
  const hasFit = (fit != null || data.fit != null) && !flagged
  // Pill-shaped fits read as part of the header line; the ring keeps its own
  // column. An overlap pill beside the count chip would be the count twice.
  const countInPill = data.fit?.kind === "overlap" && showCount
  const fitInTop = hasFit && fit == null && data.fit != null && !ringFit && !countInPill

  // A card is only a button when the whole row does something: opens a drawer,
  // or on a company page opens a CV for the job. Without that it renders as a
  // plain container, not a misleading focusable "button".
  const interactive = !!onOpen

  return (
    <article
      className={`fc-card fc-${variant}${interactive ? "" : " fc-static"}${open ? " is-open" : ""}${leaving ? " is-leaving" : ""}${extraClass}`}
      {...(interactive
        ? {
            role: "button",
            tabIndex: 0,
            "aria-expanded": open,
            onClick: onOpen,
            onKeyDown: (e: React.KeyboardEvent) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault()
                onOpen!()
              }
            },
          }
        : {})}
    >
      {lede}
      <div className="fc-main">
        {/* Identity tile — dropped in compact density (company is the context). */}
        {compact ? null : data.company ? (
          <a
            href={companyHref(data.company)}
            target="_blank"
            rel="noopener noreferrer"
            className="fc-mono tm-company-link"
            aria-hidden
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
          >
            {/* The company's logo once the scraper saves one (#73 Q2); a grey
                letter until then. One colour for every company: a hue per name
                said nothing and competed with the verdict. */}
            {data.logoUrl ? <Image src={data.logoUrl} alt="" width={40} height={40} unoptimized className="fc-logo-img" /> : data.company.slice(0, 1)}
          </a>
        ) : (
          <span className="fc-mono" aria-hidden>—</span>
        )}
        <div className="fc-body">
          {compact ? (
            // Role-led head: role · fit · capture on one line. Same fc-role type
            // as every other surface — only the arrangement is denser.
            <div className="fc-chead">
              <h3 className="fc-role">{data.role}</h3>
              {badges}
              {hasFit ? <span className="fc-chead-fit">{fitNode}</span> : null}
              {actions ? (
                <span className="fc-chead-actions" onClick={(e) => e.stopPropagation()}>{actions}</span>
              ) : null}
            </div>
          ) : (
            <>
              <div className={`fc-top${fitInTop ? " fc-top-inlinefit" : ""}`}>
                <CompanyLink company={data.company} className="fc-co" />
                {data.followed ? <span className="fc-followed">You follow</span> : null}
                {badges}
                {age ? <span className={`fc-age${data.isFresh ? " is-fresh" : ""}`}>{age}</span> : null}
                {fitInTop ? fitNode : null}
              </div>
              <h3 className="fc-role">{data.role}</h3>
            </>
          )}

          {hasLogistics ? (
            <div className="fc-logistics">
              {data.logistics.map((item, i) => (
                <span key={`${item.kind}-${item.label}`}>
                  {i > 0 ? <span className="fc-log-dot" aria-hidden>·</span> : null}
                  <span className={`fc-log${item.tone === "warning" ? " is-below" : ""}`}>{item.label}</span>
                </span>
              ))}
              {compact && age ? <span className={`fc-loc-age${data.isFresh ? " is-fresh" : ""}`}>{age}</span> : null}
            </div>
          ) : null}

          {data.chips.length > 0 ? (
            <div
              className="fc-chips"
              style={{ touchAction: "pan-x pan-y" }}
              onPointerDown={(e) => e.stopPropagation()}
            >
              {showCount && data.skillCount ? (
                <span
                  className="fc-chip fc-chip-count"
                  title={`Your CV covers ${data.skillCount.matched} of ${data.skillCount.total} required skills`}
                >
                  {/* No tick at zero: a tick says "you have this". */}
                  {data.skillCount.matched > 0 ? <Check8 /> : null}
                  {data.skillCount.matched}/{data.skillCount.total} skills
                </span>
              ) : null}
              {/* What the person has first, then what is missing (#73 H4). */}
              {data.chips.map((c) => (
                c.missing && allowGapActions ? (
                  <Link
                    key={c.name}
                    href={prepHref({ skill: c.name })}
                    className="fc-chip is-gap"
                    title={`Practice ${plainSkill(c.name)}`}
                    aria-label={`Missing: ${plainSkill(c.name)}. Practice it`}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <Cross8 />
                    <span className="fc-chip-name">{plainSkill(c.name)}</span>
                  </Link>
                ) : (
                  <span key={c.name} className={`fc-chip${c.matched ? " is-have" : c.missing ? " is-gap" : ""}`}>
                    {c.matched ? <Check8 /> : c.missing ? <Cross8 /> : null}
                    <span className="fc-chip-name">{plainSkill(c.name)}</span>
                  </span>
                )
              ))}
              {data.extraChipCount > 0 ? (
                <span className="fc-chip fc-chip-more">+{data.extraChipCount} more</span>
              ) : null}
            </div>
          ) : null}
        </div>
        {!compact && hasFit && !fitInTop ? <div className="fc-fit">{fitNode}</div> : null}
      </div>

      {pulse}
      {!compact && rail ? rail : null}
      {/* In compact density the capture lives in the head, not a bottom row. */}
      {/* The action row never opens the card: a press on Apply, Note or Share is
          that control's, not a second "open this job" under it. */}
      {!compact && actions ? <div className="fc-actions" onClick={(e) => e.stopPropagation()}>{actions}</div> : null}
    </article>
  )
}

/**
 * Loading shape for <FeedCard variant="row">. Co-located beside the real card so
 * a layout change forces this to move with it (the dashboard-loading grill Q13
 * doctrine — no central skeleton to orphan). Reuses the real `fc-*` classes, so
 * the live card lands in the exact same box with no reflow. The ONE feed-card
 * loading shape — every surface (market, dashboard, bootstrap) renders this, not
 * a hand-rolled box. Decorative; aria-hidden.
 */
export function FeedCardSkeleton() {
  return (
    <article className="fc-card fc-row" aria-hidden="true">
      <div className="fc-main">
        <Skeleton style={{ width: 34, height: 34, borderRadius: 10, flex: "0 0 auto" }} />
        <div className="fc-body">
          <Skeleton style={{ width: 110, height: 13, borderRadius: 4 }} />
          <Skeleton style={{ width: "72%", height: 17, borderRadius: 6 }} />
          <Skeleton style={{ width: 150, height: 12, borderRadius: 4 }} />
          <div className="fc-chips" style={{ display: "flex", gap: 6, marginTop: 2 }}>
            <Skeleton style={{ width: 88, height: 22, borderRadius: "var(--tm-radius-pill)" }} />
            <Skeleton style={{ width: 116, height: 22, borderRadius: "var(--tm-radius-pill)" }} />
          </div>
        </div>
        <div className="fc-fit">
          <span className="fc-fit-score">
            <Skeleton style={{ width: 40, height: 40, borderRadius: "50%" }} />
            <Skeleton style={{ width: 44, height: 10, borderRadius: 4 }} />
          </span>
        </div>
      </div>
      <div className="fc-actions">
        <Skeleton style={{ height: 32, borderRadius: 8, flex: 1 }} />
        <Skeleton style={{ height: 32, borderRadius: 8, flex: 1 }} />
        <Skeleton style={{ width: 36, height: 32, borderRadius: 8, flex: "0 0 auto" }} />
      </div>
    </article>
  )
}

function Check8() {
  return (
    <svg width="8" height="8" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M4 12.5l5 5L20 7" />
    </svg>
  )
}

function Cross8() {
  return (
    <svg width="8" height="8" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  )
}
