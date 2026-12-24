"use client"

import { useState, type ReactNode } from "react"
import Link from "next/link"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Radar, Building2, ArrowRight, Target } from "lucide-react"
import { jobs as jobsApi, users as usersApi, type JobProvenance, type WeeklyGoalResponse } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { formatCount } from "@/lib/format"
import { ExtensionPromo } from "@/components/extension/extension-promo"
import { CompanySignalChip } from "@/components/companies/company-signal"
import { Button } from "@/components/ui/button"
import { useFollowCompany } from "@/lib/hooks/use-follow-company"
import "@/app/(authed)/home/mission-control.css"

/**
 * Two glanceable cards for One Home's market rail (#73): where the jobs come
 * from, and the companies you follow. Each self-fetches its own cheap read so
 * the rail degrades card by card and never blocks the feed. `enabled` lets the
 * page open them after the feed and skill demand have settled.
 */

/* ── Card frame ─────────────────────────────────────────────────── */
function PeekCard({
  icon,
  title,
  href,
  hrefLabel,
  children,
}: {
  icon: ReactNode
  title: string
  href?: string
  hrefLabel?: string
  children: ReactNode
}) {
  return (
    <section className="mc-peek-card">
      <header className="mc-peek-head">
        <span className="mc-peek-ico" aria-hidden>{icon}</span>
        <h3 className="mc-peek-title">{title}</h3>
      </header>
      <div className="mc-peek-body">{children}</div>
      {href ? (
        <Link href={href} className="mc-peek-link tm-control-focus">
          {hrefLabel} <ArrowRight size={13} aria-hidden />
        </Link>
      ) : null}
    </section>
  )
}

/* ── 1 · Where these jobs come from — the provenance card.
 *
 * Replaced the daily-loop ring in this slot (2026-08-06). The ring graded the
 * user on five "steps", two of which the platform performed for them (a match
 * existing, a score moving), then printed their streak underneath — a scoreboard
 * for a game nobody opted into, on a rail that already carries a checklist above
 * it and a Next chip in the topbar.
 *
 * This says something the user cannot get anywhere else: the pool is not a
 * magic feed, it is a crawler plus people, and we only claim a listing is alive
 * if we opened it recently. Numbers carry the pool. The extension picture
 * carries how a person adds to it. */
export function ProvenanceCard({ token, enabled = true }: { token: string; enabled?: boolean }) {
  const { data } = useQuery({
    queryKey: dataKeys.jobContributions(),
    queryFn: () => jobsApi.contributions(token),
    enabled: !!token && enabled,
    staleTime: 10 * 60 * 1000,
  })

  if (!data || data.total === 0) {
    return (
      <PeekCard icon={<Radar size={15} />} title="Where these jobs come from">
        <p className="mc-peek-empty">Myro is counting the pool. One moment.</p>
        <ExtensionPromo />
      </PeekCard>
    )
  }

  return (
    <PeekCard icon={<Radar size={15} />} title="Where these jobs come from">
      <ProvenanceBody data={data} />
      <ExtensionPromo />
    </PeekCard>
  )
}

/**
 * The numbers. `total` is every listing Myro holds, live or not, so it is only
 * ever captioned "Listings tracked". "Verified live" is claimed only once enough
 * listings were opened inside the window to defend it (100); below that the
 * handful is hidden rather than printed beside the pool, where it reads as "13
 * of 79,183 are alive".
 */
export function ProvenanceBody({ data }: { data: JobProvenance }) {
  const { total, agent, community, verified_live: verifiedLive, mine } = data
  const showRecentVerified = verifiedLive >= 100
  const verifiedPct = Math.min((verifiedLive / total) * 100, 100)
  const agentPct = (agent / total) * 100

  return (
    <>
      <div className="mc-prov-hero">
        <span className="mc-prov-num">{formatCount(showRecentVerified ? verifiedLive : total)}</span>
        <span className="mc-prov-cap">
          {showRecentVerified ? `Verified live · ${data.verified_window_days}d` : "Listings tracked"}
        </span>
      </div>

      {/* Checked vs unchecked. Hide the micro-bar when only a handful were re-checked
          in the 7d window so the tracked pool doesn't read as empty. */}
      {showRecentVerified ? (
        <>
          <div className="mc-prov-bar" role="img" aria-label={`${verifiedLive} of ${total} listings verified live in the last ${data.verified_window_days} days`}>
            <span className="mc-prov-fill" style={{ width: `${verifiedPct}%` }} />
          </div>
          <p className="mc-prov-sub">of {formatCount(total)} tracked</p>
        </>
      ) : null}

      {/* Same denominator, cut by who put the job here. */}
      <div className="mc-prov-bar" role="img" aria-label={`${agent} listings from the Myro agent, ${community} from people using Myro`}>
        <span className="mc-prov-seg-agent" style={{ width: `${agentPct}%` }} />
        <span className="mc-prov-seg-community" style={{ flex: 1 }} />
      </div>
      <div className="mc-prov-key">
        <span className="mc-prov-key-item">
          <span className="mc-prov-dot mc-prov-dot--agent" aria-hidden />
          Myro agent <b>{formatCount(agent)}</b>
        </span>
        <span className="mc-prov-key-item">
          <span className="mc-prov-dot mc-prov-dot--community" aria-hidden />
          People like you <b>{formatCount(community)}</b>
        </span>
      </div>

      {mine > 0 ? (
        <p className="mc-prov-mine">
          You added <b>{formatCount(mine)}</b>
        </p>
      ) : null}
    </>
  )
}

/* ── 2 · Followed companies (absorbed the old "Live intel" card — both linked
 * to the same heatmap from the same demand read, so they were one surface
 * wearing two frames; the top-demand line now lives here). ─────────────── */
export function FollowedCard({
  token,
  enabled = true,
  onCompany,
}: {
  token: string
  enabled?: boolean
  /** One Home (#73 H3): a tap narrows the feed to that company's jobs under
   *  Companies you follow. */
  onCompany: (name: string) => void
}) {
  const following = useFollowCompany(token, { enabled })
  const { data: demand } = useQuery({
    queryKey: dataKeys.userSkillDemand(),
    queryFn: () => jobsApi.mySkillDemand(token),
    enabled: !!token && enabled,
    staleTime: 10 * 60 * 1000,
  })
  const companies = following.companies
  const top = [...(demand?.skills ?? [])].sort((a, b) => b.weighted_demand - a.weighted_demand)[0]
  return (
    <PeekCard icon={<Building2 size={15} />} title="Followed companies" href="/intel" hrefLabel={companies.length ? "Open Intel" : "Browse companies"}>
      {companies.length === 0 ? (
        <p className="mc-peek-empty">Follow a company to compare which skills it hires for most.</p>
      ) : (
        <div className="mc-peek-chips">
          {companies.slice(0, 6).map((c) => (
            <CompanySignalChip
              key={c.company_name}
              name={c.company_name}
              followed
              onClick={() => onCompany(c.company_name)}
            />
          ))}
        </div>
      )}
      {top ? (
        <p className="mc-peek-intel">
          Most in-demand right now: <strong>{top.display_name}</strong>
          {top.job_count_30d ? <span className="mc-peek-intel-meta"> · {top.job_count_30d} open roles</span> : null}
        </p>
      ) : null}
    </PeekCard>
  )
}

/* ── 3 · Weekly application goal (W2 — ARCHITECTURE_ONE_MAIN_BUTTON.md §8) ── */
export const WEEKLY_GOAL_CHOICES = [3, 5, 10] as const

export function WeeklyGoalBody({
  data,
  editing,
  savingTarget,
  error,
  onPick,
  onToggleEdit,
}: {
  data: WeeklyGoalResponse
  editing: boolean
  savingTarget: number | "clear" | null
  error: string | null
  onPick: (goal: number | null) => void
  onToggleEdit: () => void
}) {
  if (data.goal === null || editing) {
    return (
      <>
        {data.goal === null ? (
          <p className="mc-peek-empty">
            Applications sent each week.{data.done > 0 ? ` ${data.done} sent this week.` : ""}
          </p>
        ) : null}
        <div className="mc-peek-chips">
          {WEEKLY_GOAL_CHOICES.map((n) => (
            <Button
              key={n}
              variant={data.goal === n ? "outline" : "neutral"}
              size="sm"
              loading={savingTarget === n}
              onClick={() => onPick(n)}
            >
              {n} / wk
            </Button>
          ))}
          {editing && data.goal !== null ? (
            <Button
              variant="ghost"
              size="sm"
              loading={savingTarget === "clear"}
              onClick={() => onPick(null)}
            >
              Clear
            </Button>
          ) : null}
        </div>
        {editing && data.goal !== null ? (
          <div>
            <Button variant="inline" onClick={onToggleEdit}>Cancel</Button>
          </div>
        ) : null}
        {error ? (
          <p className="mc-peek-empty" role="alert" style={{ color: "var(--tm-danger)" }}>
            {error}
          </p>
        ) : null}
      </>
    )
  }

  const goal = data.goal
  const pct = Math.min((data.done / goal) * 100, 100)
  const hit = data.done >= goal

  return (
    <>
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 8 }}>
        <span style={{ fontSize: "var(--tm-fs-body)", fontWeight: 600, color: "var(--tm-text)", fontVariantNumeric: "tabular-nums" }}>
          Weekly goal {data.done} of {goal}
        </span>
        <Button variant="inline" onClick={onToggleEdit}>Change</Button>
      </div>
      <div
        className="mc-prov-bar"
        role="img"
        aria-label={`Weekly goal: ${data.done} of ${goal} applications sent`}
      >
        <span
          className="mc-prov-fill"
          style={{
            width: `${pct}%`,
            background: hit ? "var(--tm-success)" : undefined,
          }}
        />
      </div>
      {error ? (
        <p className="mc-peek-empty" role="alert" style={{ color: "var(--tm-danger)" }}>
          {error}
        </p>
      ) : null}
    </>
  )
}

export function WeeklyGoalCard({ token, enabled = true }: { token: string; enabled?: boolean }) {
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [savingTarget, setSavingTarget] = useState<number | "clear" | null>(null)

  const { data } = useQuery({
    queryKey: dataKeys.weeklyGoal(),
    queryFn: () => usersApi.weeklyGoal(token),
    enabled: !!token && enabled,
    staleTime: 5 * 60 * 1000,
    retry: false,
  })

  const mutation = useMutation({
    mutationFn: (nextGoal: number | null) => usersApi.setWeeklyGoal(token, nextGoal),
    onMutate: (nextGoal) => {
      setError(null)
      setSavingTarget(nextGoal === null ? "clear" : nextGoal)
    },
    onSuccess: (updated) => {
      qc.setQueryData(dataKeys.weeklyGoal(), updated)
      setEditing(false)
    },
    onError: () => {
      setError("Could not save your weekly goal. Try again.")
    },
    onSettled: () => {
      setSavingTarget(null)
    },
  })

  if (!data) return null

  return (
    <PeekCard
      icon={<Target size={15} />}
      title={data.goal === null ? "Set a weekly goal" : "Weekly goal"}
    >
      <WeeklyGoalBody
        data={data}
        editing={editing}
        savingTarget={mutation.isPending ? savingTarget : null}
        error={error}
        onPick={(nextGoal) => mutation.mutate(nextGoal)}
        onToggleEdit={() => {
          setError(null)
          setEditing((v) => !v)
        }}
      />
    </PeekCard>
  )
}
