"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import { useRouter } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { emitLoopStep, jobs, type JobFeedItem } from "@/lib/api"
import { announceBackgroundWorkCheck } from "@/components/shell/background-work-strip"
import { useJobFeed } from "./use-job-feed"
import { useFeedWarm } from "./use-feed-warm"
import { usePulses } from "@/lib/hooks/use-pulses"
import { useMarketIntel } from "@/lib/hooks/use-market-intel"
import { useSkillDemand } from "@/lib/hooks/use-skill-demand"
import { useFeedScope } from "@/lib/hooks/use-feed-scope"
import { useTracks } from "@/lib/hooks/use-tracks"
import { trackDividers, unreadBoundary } from "@/lib/jobs/track-sections"
import { MarketRail } from "./market-rail"
import { ProvenanceCard, FollowedCard, WeeklyGoalCard } from "@/components/mission-control/peek-surfaces"
import { MarketFeedFrame } from "./market-feed-frame"
import { MarketJobsColumn } from "./market-jobs-column"
import { MarketJobsOverlays } from "./market-jobs-overlays"
import { type FeedStory } from "./story-card"
import { interleaveStories } from "./feed-rows"
import { DEFAULT_FILTERS, applyViewFilters, followKey, localFilters, type FeedFilters } from "./feed-types"
import { type MarketJobsTabProps } from "./market-jobs-tab-props"
import { useCollection } from "@/lib/collections/use-collection"
import { jobCardQuery } from "@/lib/jobs/job-card-query"
import "./market.css"
import "./market-intel.css"
import { prepHref } from "@/lib/prep-href"

export type { MarketJobsTabProps } from "./market-jobs-tab-props"

export function MarketJobsTab(props: MarketJobsTabProps) {
  const {
    token, hasCv, targetRoles, chipCountMap, selectedCluster, onSelectCluster,
    initialFilters, initialQuery = "", onFiltersChange, onQueryChange, onBrowse,
    targetLocations, followCompany, initialSkillFacet, onSkillFacetChange,
    exploredCareerBands, onExploredCareerBandsChange,
    analyticsEnabled = true, demandEnabled = true, hostedEnabled = true,
    onFeedSettled, onDemandSettled, onAnalyticsSettled,
    header, you, ribbon, body, linkedJobId, onLinkedJobClosed,
  } = props
  const router = useRouter()
  const collection = useCollection(token)
  // Where this list is looking. Every place-naming surface below reads it —
  // the pill, the divider, the rail, the story card, the filters sheet.
  const scope = useFeedScope(targetLocations)

  const [searchInput, setSearchInput] = useState(initialQuery)
  const [searchOpen, setSearchOpen] = useState(false)
  const [q, setQ] = useState(initialQuery)
  const [skillFacet, setSkillFacet] = useState<string | null>(initialSkillFacet ?? null)
  const [local, setLocal] = useState<FeedFilters>(() => localFilters(initialFilters))
  const [openJob, setOpenJob] = useState<JobFeedItem | null>(null)
  const [filtersOpen, setFiltersOpen] = useState(false)

  // `/market?jobId=` for a job on none of their lists (a similar role that is
  // still open): open it here. Until 2026-12-24 that link opened the list alone.
  const linked = useQuery({ ...jobCardQuery(token, linkedJobId ?? ""), enabled: !!token && !!linkedJobId })
  useEffect(() => { if (linked.data) setOpenJob(linked.data) }, [linked.data])
  const closeJob = useCallback(() => {
    setOpenJob(null)
    if (linkedJobId) onLinkedJobClosed?.()
  }, [linkedJobId, onLinkedJobClosed])

  useEffect(() => {
    const id = setTimeout(() => {
      const next = searchInput.trim()
      if (next !== q) {
        setQ(next)
        onQueryChange?.(next)
      }
    }, 350)
    return () => clearTimeout(id)
  }, [searchInput, q, onQueryChange])

  useEffect(() => {
    const next = initialQuery.trim()
    setSearchInput(next)
    setQ(next)
  }, [initialQuery])

  useEffect(() => {
    if (initialSkillFacet) {
      setSkillFacet(initialSkillFacet)
      setSearchInput("")
      setQ("")
    }
  }, [initialSkillFacet])

  useEffect(() => {
    setLocal(localFilters(initialFilters))
  }, [initialFilters])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "k") return
      const t = e.target
      if (t instanceof HTMLElement && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable)) return
      e.preventDefault()
      setSearchOpen(true)
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])

  // Companies you follow (#73 H3), keyed the way the view filter compares them.
  const followed = useMemo(
    () => new Set(followCompany.followedNames.map(followKey)),
    [followCompany.followedNames],
  )

  const filters: FeedFilters = useMemo(
    () => ({ ...local, roleFamily: selectedCluster }),
    [local, selectedCluster],
  )

  const onChangeFilters = useCallback((f: FeedFilters) => {
    if (f.roleFamily !== selectedCluster && !onFiltersChange) onSelectCluster(f.roleFamily)
    setLocal(localFilters(f))
    onFiltersChange?.(f)
  }, [selectedCluster, onSelectCluster, onFiltersChange])

  const { allJobs, internLane, visibleJobs, total, shortlistSize, rankedCount, judgment, skillDemand, loading, settled, triage, undo, pending, savedCount } =
    useJobFeed({ token, filters, q, skill: skillFacet, scope, followed })
  useEffect(() => {
    if (settled) onFeedSettled?.()
  }, [settled, onFeedSettled])
  // User-pulled search (ADR-0027 amended): arrival on /market serves the $0
  // deterministic feed (Followed Companies -> Deterministic Pile -> Verified MNCs)
  // and never auto-starts a background LLM drain on mount. `watchWarm` remains
  // wired for an explicit user-clicked `readMore`.
  const { accepted: warmAccepted, watch: watchWarm } = useFeedWarm({
    token,
    scope,
  })
  // Read more (ADR-0027): a full list stopped reading; the person asks for the
  // next list's worth, and the feed is re-read while that drain runs.
  const readMore = useCallback(async () => {
    const res = await jobs.readMore(token)
    if (res.pending) {
      announceBackgroundWorkCheck()
      watchWarm()
    }
  }, [token, watchWarm])

  // The brain's picks sit at the top; a quiet divider marks where the ranked
  // shortlist ends and the deterministic browse feed begins (so the verdicts
  // stopping reads as intentional, not a glitch). Counted over the SURVIVING
  // shortlist — a view filter that hides two picks must move the divider up two,
  // not point at whatever now sits at that index.
  // The WORDS for each search, and the gate on opening another. Not a J0 read:
  // the feed already carries `track_id`, and a single-track user renders
  // identically whether this has landed or not.
  const { tracks } = useTracks(token)

  const visibleRanked = useMemo(
    () => (internLane || rankedCount <= 0
      ? 0
      : applyViewFilters(allJobs.slice(0, rankedCount), filters, { q, skill: skillFacet, followed }).length),
    [internLane, rankedCount, allJobs, filters, q, skillFacet, followed],
  )
  const picksDivider = useMemo(() => {
    if (visibleRanked <= 0) return []
    if (visibleJobs.length <= visibleRanked) return []
    return [{
      beforeJobId: visibleJobs[visibleRanked].job_id,
      label: scope.city ? `More roles in ${scope.city}` : "More roles",
      kind: "scope" as const,
    }]
  }, [visibleRanked, visibleJobs, scope])
  // ranked_count 0: every visible row is unread. The divider goes before the
  // first one. Omitting it is how retrieval order was presented as a ranking.
  const unreadDivider = useMemo(
    () => unreadBoundary(visibleJobs, visibleRanked),
    [visibleJobs, visibleRanked],
  )

  /**
   * Where each of the user's searches begins, and where the brain stopped
   * reading inside it. Empty for the 83% with one search — their screen is the
   * one it was before tracks existed.
   *
   * Over the VISIBLE ranked head, like the picks divider above it: a view
   * filter that hides three cards must move the boundaries with them, not point
   * at whatever now sits at that index.
   */
  const searchDividers = useMemo(
    () => trackDividers(visibleJobs.slice(0, visibleRanked), tracks),
    [visibleJobs, visibleRanked, tracks],
  )

  // Honest weak-shortlist header (Q7): when the engineer's picks are all stretches,
  // say so and point at the path — never fake a strong.
  const weakShortlist = useMemo(
    () => rankedCount > 0 && !allJobs.slice(0, rankedCount).some(j => j.verdict === "strong" || j.verdict === "worth_it"),
    [rankedCount, allJobs],
  )

  // One batched pulse request for the visible feed (not one-per-card).
  const pulses = usePulses(token, visibleJobs.map(j => j.job_id))

  const intel = useMarketIntel(scope.city, "roles", analyticsEnabled)
  const { skills: demandSkills } = useSkillDemand(scope.city, "30d", demandEnabled, 1)
  const stories = useMemo<FeedStory[]>(() => {
    const out: FeedStory[] = []
    const topSkill = demandSkills[0]
    if (hasCv && topSkill) {
      out.push({
        kind: "skill",
        skill: topSkill.skill,
        roles: topSkill.roles,
        companies: topSkill.companies,
        city: scope.city,
      })
    }
    const topCo = intel.trending[0]
    if (topCo) {
      out.push({ kind: "company", company: topCo.name, openCount: topCo.openCount, location: scope.city, followed: followCompany.followedNames.includes(topCo.name) })
    }
    return out
  }, [demandSkills, intel.trending, hasCv, followCompany.followedNames, scope])

  const rows = useMemo(
    // No expansion dividers: the three-tier ladder ("more remote roles in India")
    // existed because the feed ran dry, which it did because it filtered a sample.
    () => interleaveStories(visibleJobs, stories, [...searchDividers, ...unreadDivider, ...picksDivider]),
    [visibleJobs, stories, searchDividers, unreadDivider, picksDivider],
  )

  const onSeeRoles = useCallback((query: string) => {
    setSkillFacet(null)
    onSkillFacetChange?.(null)
    setSearchInput(query)
    setQ(query)
    onQueryChange?.(query)
  }, [onSkillFacetChange, onQueryChange])
  const onFilterSkill = useCallback((skill: string) => {
    setSearchInput("")
    setQ("")
    onQueryChange?.("")
    setSkillFacet(skill)
    onSkillFacetChange?.(skill)
  }, [onQueryChange, onSkillFacetChange])
  const clearBrowse = useCallback(() => {
    setSkillFacet(null)
    onSkillFacetChange?.(null)
    setSearchInput("")
    setQ("")
    onQueryChange?.("")
    onChangeFilters({ ...DEFAULT_FILTERS })
  }, [onSkillFacetChange, onQueryChange, onChangeFilters])
  // A followed company tapped in the rail: Companies you follow, narrowed to it.
  const onFollowedCompany = useCallback((name: string) => {
    const next = { ...filters, followedOnly: true }
    setLocal(localFilters(next))
    setSkillFacet(null)
    setSearchInput(name)
    setQ(name)
    onBrowse?.({ q: name, skill: null, filters: next })
  }, [filters, onBrowse])
  const onStoryPrimary = useCallback((s: FeedStory) => {
    if (s.kind === "skill") router.push(prepHref({ skill: s.skill }))
    else onSeeRoles(s.company)
  }, [router, onSeeRoles])
  const onStorySecondary = useCallback((s: FeedStory) => {
    if (s.kind === "skill") onFilterSkill(s.skill)
    else if (s.company) followCompany.action(s.company).toggle()
  }, [followCompany, onFilterSkill])

  const onSave = (j: JobFeedItem) => triage(j, "saved")
  const onSkip = (j: JobFeedItem) => triage(j, "skipped")
  // A card's Tailor CV: the caller saves through its own triage (feed or Agent
  // Picks, each with its own undo), then this opens the CV editor for THIS job.
  // One click from a best job to tailoring; on 2026-09-28 the path went
  // card -> drawer -> editor, and 44 people shown a best job became 6 who
  // tailored one.
  const openTailor = (j: JobFeedItem, surface: "market" | "agent_pick") => {
    emitLoopStep(token, "card_tailor", j.job_id, surface)
    router.push(`/cv?jobId=${encodeURIComponent(j.job_id)}`)
  }

  const railProps = {
    token, scope, feed: allJobs, pulses, cvReady: hasCv,
    onSeeRoles, onFilterSkill, onOpenJob: setOpenJob, analyticsEnabled, demandEnabled, followCompany,
    onDemandSettled, onAnalyticsSettled,
  }

  return (
    <MarketFeedFrame
      you={you}
      top={<>{ribbon}{body ? null : header}</>}
      rail={
        <>
          <WeeklyGoalCard token={token} enabled={analyticsEnabled} />
          <ProvenanceCard token={token} enabled={analyticsEnabled} />
          <MarketRail {...railProps} />
          <FollowedCard token={token} enabled={analyticsEnabled} onCompany={onFollowedCompany} />
        </>
      }
      extras={
        <MarketJobsOverlays
          openJob={openJob}
          pulses={pulses}
          token={token}
          onCloseJob={closeJob}
          onSaveOpenJob={(job) => { onSave(job); closeJob() }}
          filtersOpen={filtersOpen}
          filters={filters}
          onChangeFilters={onChangeFilters}
          onCloseFilters={() => setFiltersOpen(false)}
          targetRoles={targetRoles}
          chipCountMap={chipCountMap}
          hasCv={hasCv}
          scope={scope}
          exploredCareerBands={exploredCareerBands}
          onExploredCareerBandsChange={onExploredCareerBandsChange}
          pending={pending}
          undo={undo}
          savedCount={savedCount}
        />
      }
    >
      {body ?? <MarketJobsColumn
        token={token}
        hasCv={hasCv}
        searchOpen={searchOpen}
        setSearchOpen={setSearchOpen}
        searchInput={searchInput}
        setSearchInput={setSearchInput}
        setQ={setQ}
        onQueryChange={onQueryChange}
        filters={filters}
        onChangeFilters={onChangeFilters}
        savedCount={savedCount}
        onOpenFilters={() => setFiltersOpen(true)}
        q={q}
        skillFacet={skillFacet}
        setSkillFacet={setSkillFacet}
        onSkillFacetChange={onSkillFacetChange}
        onSave={onSave}
        onSkip={onSkip}
        openTailor={openTailor}
        loading={loading}
        judgment={judgment}
        skillDemand={skillDemand}
        warmAccepted={warmAccepted}
        visibleJobs={visibleJobs}
        clearBrowse={clearBrowse}
        total={total}
        shortlistSize={shortlistSize}
        scope={scope}
        weakShortlist={weakShortlist}
        rows={rows}
        pulses={pulses}
        followCompany={followCompany}
        onOpenJob={setOpenJob}
        onStoryPrimary={onStoryPrimary}
        onStorySecondary={onStorySecondary}
        onReadMore={readMore}
        hostedEnabled={hostedEnabled}
        stageOf={id => collection.byId.get(id)?.stage}
      />}
    </MarketFeedFrame>
  )
}
