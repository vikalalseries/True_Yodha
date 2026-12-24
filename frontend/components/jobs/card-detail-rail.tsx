"use client"

import * as React from "react"
import Link from "next/link"
import { useQuery } from "@tanstack/react-query"
import { Crosshair, CheckCheck, Users, FileText } from "lucide-react"
import { jobs as jobsApi, type JobMatch } from "@/lib/api"
import { prepHref } from "@/lib/prep-href"
import { plainSkill } from "@/lib/jobs/skill-name"
import { ReachDeskLinks } from "@/components/reach/reach-due-strip"

/**
 * CardDetailRail — the per-section disclosure on a collection card. Four chips
 * (Why fit · Match · Reach · JD); clicking one opens ONLY its panel inline, one
 * at a time (never the whole drawer, never all sections). Fills the card's dead
 * space with CTAs, not filler.
 *
 * Why and Match render from the cached brain fields already on the JobMatch (no
 * fetch); Reach lazy-loads the free deterministic search (ADR-0018) on first
 * open; JD paints its 600-char snippet instantly and fetches the remainder only
 * when the text was actually truncated. Every panel handles missing data
 * honestly — a card the brain hasn't ranked shows a "run a search" nudge, never
 * an empty shell.
 */

type Tab = "why" | "match" | "reach" | "jd"

/** What the rail reads. A collected job carries the whole JobMatch; a feed job
 *  carries its skills and description, and the brain's read when the matches
 *  list holds it (`railJobFromFeedItem`). */
export type RailJob = Pick<JobMatch, "company"> &
  Partial<Pick<JobMatch,
    "matched_skills" | "missing_skills" | "summary" | "strengths" | "application_angle" |
    "grade" | "job_summary" | "job_description" | "job_description_truncated">>

const TABS: { key: Tab; label: string; icon: React.ReactNode }[] = [
  { key: "why", label: "Why you fit", icon: <Crosshair size={15} aria-hidden /> },
  { key: "match", label: "Skills", icon: <CheckCheck size={15} aria-hidden /> },
  { key: "reach", label: "Reach", icon: <Users size={15} aria-hidden /> },
  { key: "jd", label: "JD", icon: <FileText size={15} aria-hidden /> },
]

export function CardDetailRail({
  token,
  jobId,
  job,
  /** Open one panel on mount. Agent Picks pass "why": the reason Myro chose the
   *  role IS the band, so it must not sit one click behind a closed rail. */
  defaultTab,
}: {
  token: string
  jobId: string
  job: RailJob
  defaultTab?: Tab
}) {
  const [tab, setTab] = React.useState<Tab | null>(defaultTab ?? null)
  const matched = job.matched_skills ?? []
  const missing = job.missing_skills ?? []
  const matchCount = matched.length + missing.length

  return (
    <div className="fc-rail" onClick={(e) => e.stopPropagation()}>
      <div className="fc-rail-tabs">
        {TABS.map((t) => {
          const count = t.key === "match" && matchCount > 0 ? ` ${matched.length}/${matchCount}` : ""
          return (
            <button
              key={t.key}
              type="button"
              className={`fc-rail-tab tm-control-focus${tab === t.key ? " is-on" : ""}`}
              aria-expanded={tab === t.key}
              onClick={() => setTab((cur) => (cur === t.key ? null : t.key))}
            >
              {t.icon}
              {t.label}
              {count}
            </button>
          )
        })}
      </div>
      {tab ? (
        <div className="fc-rail-panel" role="region">
          {tab === "why" ? <WhyPanel job={job} /> : null}
          {tab === "match" ? <MatchPanel jobId={jobId} matched={matched} missing={missing} /> : null}
          {tab === "reach" ? <ReachPanel token={token} jobId={jobId} job={job} /> : null}
          {tab === "jd" ? <JdPanel token={token} jobId={jobId} job={job} /> : null}
        </div>
      ) : null}
    </div>
  )
}

function WhyPanel({ job }: { job: RailJob }) {
  const strengths = job.strengths ?? []
  if (!job.summary && strengths.length === 0 && !job.application_angle && !job.grade) {
    return <p style={{ color: "var(--tm-text-muted)" }}>Run a Myro Search to see why this role fits you.</p>
  }
  return (
    <>
      <h4>
        Why you fit
        {/* The brain grade lives HERE, not beside the ring. On the face it was a
            second "how good" competing with the verdict — the collision the
            Jobs face locked out; Collections had the same one. */}
        {job.grade ? <span className="fc-rail-grade">{job.grade}</span> : null}
      </h4>
      {job.summary ? <p>{job.summary}</p> : null}
      {strengths.length > 0 ? (
        <ul>
          {strengths.slice(0, 4).map((s, i) => (
            <li key={i}>{s}</li>
          ))}
        </ul>
      ) : null}
      {job.application_angle ? (
        <p style={{ marginTop: 8, color: "var(--tm-text-muted)" }}>
          <span style={{ color: "var(--tm-text)", fontWeight: 500 }}>How to position: </span>
          {job.application_angle}
        </p>
      ) : null}
    </>
  )
}

function MatchPanel({ jobId, matched, missing }: { jobId: string; matched: string[]; missing: string[] }) {
  if (matched.length === 0 && missing.length === 0) {
    return <p style={{ color: "var(--tm-text-muted)" }}>No skill data for this role yet.</p>
  }
  return (
    <>
      <h4>You already match {matched.length}/{matched.length + missing.length}</h4>
      <div className="fc-rail-chips">
        {matched.map((s) => (
          <span key={s} className="fc-chip is-have" title={s}>{plainSkill(s)}</span>
        ))}
        {missing.map((s) => (
          <Link key={s} href={prepHref({ jobId, skill: s })} className="fc-chip is-gap" title={`Practice ${plainSkill(s)}`}>
            {plainSkill(s)}
          </Link>
        ))}
      </div>
    </>
  )
}

function ReachPanel({ token, jobId, job }: { token: string; jobId: string; job: RailJob }) {
  const q = useQuery({
    queryKey: ["reachSearch", jobId],
    queryFn: () => jobsApi.reachSearch(token, jobId),
    staleTime: 30 * 60 * 1000,
  })
  if (q.isLoading) return <p className="fc-rail-loading">Finding the people to reach…</p>
  if (q.isError || !q.data) return <p style={{ color: "var(--tm-text-muted)" }}>People search for {job.company ?? "this company"} isn’t ready yet.</p>
  const links = [q.data.primary, ...q.data.alternates].filter(Boolean) as { label: string; url: string; kind: string }[]
  if (links.length === 0) return <p style={{ color: "var(--tm-text-muted)" }}>No reach search for this role.</p>
  return (
    <>
      <h4>Reach the people</h4>
      <div className="fc-rail-reach">
        {links.map((l, i) => (
          <a key={i} href={l.url} target="_blank" rel="noopener noreferrer">
            <span>{l.label}</span>
            <span className="fc-rail-reach-kind">{l.kind === "linkedin" ? "in ↗" : "web ↗"}</span>
          </a>
        ))}
      </div>
      <ReachDeskLinks token={token} jobId={jobId} />
    </>
  )
}

function JdPanel({ token, jobId, job }: { token: string; jobId: string; job: RailJob }) {
  // List payloads carry a 600-char JD snippet or none, not the full text (it
  // averaged 3,734 chars and was ~60% of the /jobs/matches payload). This panel is the
  // ONLY consumer that wants the whole thing, and it only mounts when the user
  // opens the JD tab — so the full fetch happens exactly then, never on load.
  // A present job_summary is preferred and already complete, so it needs no fetch.
  const summary = job.job_summary?.trim() ?? ""
  const needsFull = !summary && !!job.job_description_truncated
  const full = useQuery({
    queryKey: ["jobDescription", jobId],
    queryFn: () => jobsApi.jobDescription(token, jobId),
    enabled: !!token && needsFull,
    staleTime: 60 * 60 * 1000,
  })

  // Show the snippet immediately while the rest loads — never a blank panel or
  // a spinner replacing text the user can already read.
  const snippet = job.job_description?.trim() ?? ""
  const text = summary || full.data?.job_description?.trim() || snippet
  if (!text && needsFull && full.isLoading) return <p className="fc-rail-loading">Loading the description…</p>
  if (!text) return <p style={{ color: "var(--tm-text-muted)" }}>No description on file for this role.</p>
  return (
    <>
      <h4>Job description</h4>
      <div className="fc-rail-jd">{text}</div>
      {needsFull && full.isLoading ? (
        <p style={{ color: "var(--tm-text-faint)", fontSize: "var(--tm-fs-caption)", marginTop: 6 }}>Loading the rest…</p>
      ) : null}
      {needsFull && full.isError ? (
        <p style={{ color: "var(--tm-text-faint)", fontSize: "var(--tm-fs-caption)", marginTop: 6 }}>
          Showing the opening section — the full description didn’t load.
        </p>
      ) : null}
    </>
  )
}
