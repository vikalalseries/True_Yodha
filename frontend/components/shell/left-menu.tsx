"use client"

/**
 * The desktop left menu (#80): where you can go, then what Myro knows about you
 * and what to do next. A block with nothing to say draws nothing.
 */
import { useEffect, useState } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { useQuery } from "@tanstack/react-query"

import { jobs, preparations, scores, users } from "@/lib/api"
import type { ApplicationResponse, LadderRoom, UserSkillsByDomain } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { prepHref } from "@/lib/prep-href"
import { useFollowCompany } from "@/lib/hooks/use-follow-company"
import type { NavUnlocksVm } from "@/lib/hooks/use-nav-unlocks"
import { TopbarNav } from "@/components/nav/topbar-nav"
import { companyHref } from "@/components/companies/company-link"
import { interviewDaysLine, roomStage } from "@/components/preparations/prep-model"
import { WeeklyGoalCard } from "@/components/mission-control/peek-surfaces"
import { ScoreRing } from "@/components/skills/score-ring"
import "./left-menu.css"

/** Below this width the menu would squeeze the page, so the top bar keeps the tabs. */
export const LEFT_MENU_QUERY = "(min-width: 1100px)"

export interface NextPrep {
  jobId: string
  title: string
  company: string | null
  step: number
}

export function topSkills(skills: UserSkillsByDomain | undefined, limit = 5) {
  const byKey = new Map(
    Object.values(skills?.by_cluster ?? {})
      .flat()
      .map((s) => [s.key, s]),
  )
  return [...byKey.values()].sort((a, b) => b.level - a.level).slice(0, limit)
}

/** The room to open next: applied or interviewing with a step still open,
 *  the nearest interview first. */
export function nextPrep(apps: ApplicationResponse[], rooms: LadderRoom[], now: Date): NextPrep | null {
  const interview = (a: ApplicationResponse) =>
    (interviewDaysLine(a.interview_on, now) ? a.interview_on : null) ?? "9999"
  const live = apps
    .filter((a) => {
      const stage = roomStage(a.status)
      return stage === "applied" || stage === "interviewing"
    })
    .sort((a, b) => interview(a).localeCompare(interview(b)))
  for (const app of live) {
    const room = rooms.find((r) => r.job_id === app.job_id)
    if (!room) continue
    const open = room.steps.findIndex((s) => s !== 2)
    if (open >= 0) return { jobId: app.job_id, title: app.title, company: app.company, step: open + 1 }
  }
  return null
}

export function LeftMenuSkills({ skills }: { skills: ReturnType<typeof topSkills> }) {
  if (skills.length === 0) return null
  return (
    <section className="tm-lm-block" aria-label="Your skills">
      <h2 className="tm-lm-title">Your skills</h2>
      <ul className="tm-lm-list">
        {skills.map((s) => (
          <li key={s.key} className="tm-lm-skill">
            <span>{s.display_name}</span>
            <span className="tm-lm-level">L{s.level}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function LeftMenuCompanies({ names }: { names: string[] }) {
  if (names.length === 0) return null
  return (
    <section className="tm-lm-block" aria-label="Companies you follow">
      <h2 className="tm-lm-title">Companies you follow</h2>
      <ul className="tm-lm-list">
        {names.slice(0, 5).map((name) => (
          <li key={name}>
            <Link href={companyHref(name)} className="tm-lm-link tm-control-focus">{name}</Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function LeftMenuNextPrep({ next }: { next: NextPrep | null }) {
  if (!next) return null
  return (
    <section className="tm-lm-block" aria-label="Prep next up">
      <h2 className="tm-lm-title">Prep next up</h2>
      <Link href={prepHref({ jobId: next.jobId })} className="tm-lm-link tm-control-focus">
        <strong>{next.title}</strong>
        <span className="tm-lm-meta">
          {next.company ? `${next.company} · ` : ""}Step {next.step} of 4
        </span>
      </Link>
    </section>
  )
}

/** False until mounted, so the server and the first paint agree. */
function useWideScreen(): boolean {
  const [wide, setWide] = useState(false)
  useEffect(() => {
    const mq = window.matchMedia(LEFT_MENU_QUERY)
    const update = () => setWide(mq.matches)
    update()
    mq.addEventListener("change", update)
    return () => mq.removeEventListener("change", update)
  }, [])
  return wide
}

export function LeftMenu({ token, nav }: { token: string; nav: NavUnlocksVm }) {
  // Narrower screens never see the menu, so they never pay for its reads.
  const enabled = useWideScreen()
  const score = useQuery({
    queryKey: dataKeys.scores(),
    queryFn: () => scores.me(token),
    enabled,
    staleTime: 5 * 60 * 1000,
  })
  const skills = useQuery({
    queryKey: dataKeys.userSkills(),
    queryFn: () => users.mySkills(token),
    enabled,
    staleTime: 5 * 60 * 1000,
  })
  const apps = useQuery({
    queryKey: dataKeys.applications(),
    queryFn: () => jobs.applications(token),
    enabled,
    staleTime: 60 * 1000,
  })
  const ladder = useQuery({
    queryKey: dataKeys.prepLadder(),
    queryFn: () => preparations.ladder(token),
    enabled,
    staleTime: 60 * 1000,
  })
  const following = useFollowCompany(token, { enabled })
  // Jobs shows the score in its own panel, with the breakdown behind it.
  const onJobs = usePathname() === "/market"

  if (!enabled) return null
  const total = Math.round(score.data?.total_score ?? 0)

  return (
    <aside className="tm-left-menu" aria-label="Main">
      <TopbarNav nav={nav} />
      {total > 0 && !onJobs ? <ScoreRing score={total} change30d={score.data?.change_30d} /> : null}
      <LeftMenuSkills skills={topSkills(skills.data)} />
      <LeftMenuCompanies names={following.companies.map((c) => c.company_name)} />
      <LeftMenuNextPrep
        next={nextPrep(apps.data ?? [], ladder.data?.rooms ?? [], new Date())}
      />
      <WeeklyGoalCard token={token} />
    </aside>
  )
}
