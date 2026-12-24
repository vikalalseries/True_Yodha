"use client"

// Self-contained "Good morning" hero block — greeting + daily-loop ring +
// score/streak/sessions. Owns ALL its own data so any page can drop it in
// without coupling to dashboard internals (it relocated off /home onto /market,
// where Live is now the primary daily surface). React Query dedups the shared
// keys (scores/jobs/applications/…) so mounting it beside another consumer
// costs nothing.

import "@/app/(authed)/home/mission-control.css"

import { useEffect, useMemo } from "react"
import { formatDate } from "@/lib/format"
import { useQuery } from "@tanstack/react-query"
import { CommandRail } from "@/components/mission-control/command-rail"
import { pickBestPerTrack } from "@/lib/jobs/match-verdict"
import { useTracks } from "@/lib/hooks/use-tracks"
import { deriveNextBestSteps, jobsOnPublishedFeed } from "@/lib/onboarding/next-best-steps"
import { adaptiveGreeting } from "@/lib/mission-control/greeting"
import { HeroLoading } from "@/components/mission-control/hero-loading"
import { MobileBanner } from "@/components/home/mobile-banner"
import { MobileBannerLoading } from "@/components/home/mobile-banner-loading"
import { SectionGate } from "@/components/loading/section-gate"
import { jobs, scores, upskilling, users } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import { computeStreakFromDates } from "@/lib/streak"
import { useHomeBootstrap } from "@/lib/hooks/use-home-bootstrap"
import { useJobMatches } from "@/lib/hooks/use-job-matches"
import { useViewport } from "@/mobile"
import { useFeedScope } from "@/lib/hooks/use-feed-scope"
import { jobFeedQueryKey } from "@/components/market/job-feed-query-key"
import { useLaneYields } from "@/store/matchRunStore"
import { firstNameOf } from "@/lib/account-initials"


/** The "you" rail of One Home: desktop = the pinned left rail, phone = one line
 *  above the feed (score + next move, #73 H5). */
export function MissionHeroRail({ token, onSettled }: { token: string | null; onSettled?: () => void }) {
  const { isDesktop } = useViewport()
  const yieldLane = useLaneYields()

  // One BFF round-trip seeds the leaves; each leaf falls back to its own fetch
  // on bootstrap error (same contract as /home).
  const bootstrap = useHomeBootstrap(token)
  const settled = bootstrap.settled

  const scoreQuery = useQuery({
    queryKey: dataKeys.scores(),
    queryFn: () => scores.me(token!),
    enabled: !!token && settled,
    staleTime: 5 * 60 * 1000,
  })
  const profileQuery = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token!),
    enabled: !!token && settled,
    staleTime: 10 * 60 * 1000,
  })
  // Not gated on the bootstrap, and not seeded by it: matches left the bundle
  // because the bundle waited on them (up to 12.4s in prod). They load on their
  // own clock, in parallel, and fill the job step of nextBestSteps when they land.
  const jobsQuery = useJobMatches(token, !yieldLane)
  const scope = useFeedScope(profileQuery.data?.target_locations)
  const feedQuery = useQuery({
    queryKey: token ? jobFeedQueryKey({ token, scope }) : ["jobFeed", "signed-out"],
    queryFn: () => jobs.feed(token!),
    enabled: false,
  })
  const applicationsQuery = useQuery({
    queryKey: dataKeys.applications(),
    queryFn: () => jobs.applications(token!),
    enabled: !!token && settled,
    staleTime: 5 * 60 * 1000,
  })
  const practiceActivityQuery = useQuery({
    queryKey: ["practice-activity-dates", token],
    queryFn: () => upskilling.activityDates(token!),
    enabled: !!token && settled,
    staleTime: 5 * 60 * 1000,
  })

  const scoreData = scoreQuery.data
  const profile = profileQuery.data
  const jobsData = jobsQuery.data
  const applications = applicationsQuery.data
  // Matches are deliberately NOT in this gate. It unlocks /market's next rails
  // (onSettled → heroSettled → demand → analytics), and waiting on the slowest
  // read here made every later rail wait on it too. It also never opened while
  // the lane yielded, because a disabled query never settles.
  const initialLoadSettled = settled && [
    scoreQuery,
    profileQuery,
    applicationsQuery,
    practiceActivityQuery,
  ].every((query) => query.isSuccess || query.isError)

  useEffect(() => {
    if (initialLoadSettled) onSettled?.()
  }, [initialLoadSettled, onSettled])

  // ── Derivations (faithful to the former /home hero)
  const apps = useMemo(() => applications ?? [], [applications])

  const firstName = firstNameOf(profile?.full_name)
  const dayStr = useMemo(
    () => formatDate(new Date(), "weekday"),
    [],
  )
  // Date only. Location belongs to the feed's Location chip — the ONE place it
  // is stated and the only place it can be changed. Stating it here as well
  // also under-reported scope: this read the first city only, while
  // the feed is scoped to all target locations ("Gurugram +1").
  const dateLine = dayStr
  const activeTargets = apps.filter((a) =>
    ["saved", "applied", "interviewing"].includes(a.status),
  ).length
  const score = Math.round(scoreData?.total_score ?? 0)
  // The user's searches — for the WORDS only. One search (83% of users) means
  // one job step and the generic eyebrow, exactly as before.
  const { tracks } = useTracks(token)
  const streak = computeStreakFromDates(practiceActivityQuery.data?.dates ?? [])
  const greeting = adaptiveGreeting({ streak }).text

  // First-drop "next moves" — the score-improvement triad (1 skill · 1 job · 1
  // CV) that replaced the daily-loop ring on this rail (2026-07-02). bestJob comes
  // from the single Match Verdict selector (strong first, else closest) — the SAME
  // best match /home names, so the two surfaces can never disagree.
  const nextBestSteps = useMemo(() => {
    if (!scoreData) return []
    // One per search. `pickBestPerTrack` collapses to `pickBestMatch` for the
    // 83% with a single search, so their rail is unchanged; for anyone with two,
    // the second search's strongest match gets its own step instead of being
    // hidden behind whichever search happened to score higher.
    const labels = new Map(tracks.map((t) => [t.id, t.label]))
    const best = pickBestPerTrack(jobsData?.jobs ?? [], tracks)
    const picks = best.map((job) => ({
      jobId: job.job_id,
      title: job.title,
      company: job.company,
      fit: job.match_score,
      searchLabel: tracks.length > 1 ? (labels.get(job.track_id ?? null) ?? undefined) : undefined,
    }))
    const published = feedQuery.data
      ? feedQuery.data.jobs.map((job) => ({
          jobId: job.job_id,
          title: job.job_title,
          company: job.company_name,
          fit: job.match_score ?? null,
          rereading: job.rereading ?? false,
          trackId: job.track_id ?? null,
        }))
      : null
    const railJobs = jobsOnPublishedFeed(picks, published)
    return deriveNextBestSteps({
      score,
      gapSkills: scoreData.gap_skills ?? [],
      domainScores: scoreData.domain_scores ?? {},
      bestJobs: railJobs,
      // The tailor deep-link is a job on this list. A CV tailored to a company
      // the column does not contain is the same contradiction as naming it here.
      tailorJobId: railJobs[0]?.jobId ?? null,
    })
  }, [scoreData, jobsData, score, tracks, feedQuery.data])

  const coreLoading = !settled || scoreQuery.isLoading || profileQuery.isLoading

  return (
    <SectionGate
      loading={coreLoading}
      fallback={isDesktop ? <HeroLoading /> : <MobileBannerLoading />}
      slowText="Still loading your dashboard…"
    >
      {isDesktop ? (
        <CommandRail
          greeting={greeting}
          name={firstName}
          dateLine={dateLine}
          activeTargets={activeTargets}
          score={score}
          change30d={scoreData?.change_30d}
          domainScores={scoreData?.domain_scores ?? {}}
          gapSkills={scoreData?.gap_skills ?? []}
          moves={nextBestSteps}
        />
      ) : (
        <MobileBanner score={score} next={nextBestSteps[0]} />
      )}
    </SectionGate>
  )
}
