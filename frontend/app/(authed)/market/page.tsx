"use client"

import { useCallback, useEffect, useMemo, Suspense } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { useQuery, useQueries, useQueryClient } from "@tanstack/react-query"
import { jobs, users } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"
import type { CareerBand, JobLocationFilters } from "@/lib/api"
import { MarketJobsTab } from "@/components/market/jobs-tab"
import { useEarlyFeed } from "@/components/market/use-early-feed"
import { MissionHeroRail } from "@/components/mission-control/mission-hero-rail"
import { FirstSuccessChecklist } from "@/components/onboarding/first-success-checklist"
import { HomeRibbon } from "@/components/market/home-ribbon"
import { CollectionStageList } from "@/components/market/collection-stage-list"
import { useCollection } from "@/lib/collections/use-collection"
import { homeHref, homeTabForStage, parseHomeTab, type HomeTab } from "@/lib/collections/home-tabs"
import { MatchesRefreshBanner } from "@/components/jobs/matches-refresh-banner"
import { MarketTailorCoach } from "@/components/market/market-tailor-coach"
import { useAuth } from "@/lib/hooks/use-auth"
import { useViewport } from "@/mobile"
import { useFeedState } from "@/lib/hooks/use-feed-state"
import { useMarketReadOrder } from "@/lib/market/use-read-order"
import { useFollowCompany } from "@/lib/hooks/use-follow-company"
import { parseFeedLane, parseLocationMode, type FeedFilters } from "@/components/market/feed-types"
import { RequiresCareerTarget } from "@/components/career-path/requires-career-target"
import { MarketSkeleton } from "@/components/loading/page-skeletons"

type BrowsePatch = {
  q?: string
  skill?: string | null
  filters?: FeedFilters
}

function IntelPageInner() {
  const { token } = useAuth()
  const queryClient = useQueryClient()
  const { isDesktop } = useViewport()

  const router = useRouter()
  const searchParams = useSearchParams()
  const selectedCluster = searchParams.get("cluster") || null
  // Intel/heatmap analytics stay on the FULL market (facets are unscoped); the
  // job feed is scoped server-side from the user's saved location prefs. The UI
  // no longer re-asks for geo, so these are fixed empty here.
  const locationCity = ""
  const locationCountry = ""
  const locationMode = ""
  const activeTab: "jobs" | "heatmap" = searchParams.get("tab") === "heatmap" ? "heatmap" : "jobs"
  const jobSkillFacet = searchParams.get("skill") || null
  // One Home (#73): the ribbon tab and a deep-linked job inside it.
  const homeTab = parseHomeTab(searchParams.get("tab"))
  const deepJobId = searchParams.get("jobId")
  const collection = useCollection(token)

  // The intel heatmap moved to its own home at /intel (Signal Thread L2). Any
  // old ?tab=heatmap link redirects there, carrying a skill facet through.
  useEffect(() => {
    if (activeTab === "heatmap") {
      router.replace(jobSkillFacet ? `/intel?skill=${encodeURIComponent(jobSkillFacet)}` : "/intel")
    }
  }, [activeTab, jobSkillFacet, router])

  // Profile — needed for target_roles.
  // Uses the CANONICAL dataKeys.profile() key so this shares one cache entry
  // with the app shell and with the /home/bootstrap seed. It previously used a
  // bare ["profile"] key, which is a different entry: the bootstrap seed never
  // reached it and every login paid for a third redundant GET /users/me.
  const { data: profileData, isFetched: profileSettled } = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token!),
    enabled: !!token,
    staleTime: 5 * 60 * 1000,
  })
  // Product-locked cascade & Match Run lane yield owned by one deep module.
  const {
    j0Settled,
    heroEnabled,
    demandEnabled,
    analyticsEnabled,
    chipCountsEnabled,
    feedStateEnabled,
    hostedEnabled,
    onFeedSettled,
    onHeroSettled,
    onDemandSettled,
    onAnalyticsSettled,
  } = useMarketReadOrder(token, profileSettled)

  // Feed publication sensing is J1: starts after J0 settles and yields during a Match Run.
  useFeedState(feedStateEnabled)
  const targetRoles: string[] = useMemo(
    () => profileData?.direction?.families ?? [],
    [profileData?.direction?.families]
  )
  // Three URL params went with the server filters they carried: `sort`,
  // `min_skills` and `stretch`. A link someone saved still opens /market and the
  // params are simply ignored. `following` is back as a view filter (#73 H3):
  // Companies you follow, over the list #72 M0 fills with their jobs.
  const browseFilters = useMemo<FeedFilters>(() => ({
    roleFamily: selectedCluster,
    locationMode: parseLocationMode(searchParams.get("mode")),
    hideLowConfidence: searchParams.get("quality") === "1",
    lane: parseFeedLane(searchParams.get("lane")),
    followedOnly: searchParams.get("following") === "1",
  }), [searchParams, selectedCluster])
  const browseQuery = searchParams.get("q") || ""

  const updateBrowse = useCallback((patch: BrowsePatch) => {
    const next = new URLSearchParams(searchParams.toString())
    const set = (key: string, value: string | null | undefined) => {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    if (patch.q !== undefined) set("q", patch.q.trim() || null)
    if (patch.skill !== undefined) set("skill", patch.skill?.trim() || null)
    if (patch.filters) {
      set("cluster", patch.filters.roleFamily)
      set("mode", patch.filters.locationMode)
      set("quality", patch.filters.hideLowConfidence ? "1" : null)
      set("lane", patch.filters.lane === "jobs" ? null : patch.filters.lane)
      set("following", patch.filters.followedOnly ? "1" : null)
    }
    // Search and filters narrow the Picked for you feed. Set from the market
    // rail while Saved, Tailored or Applied is open, they bring that feed back.
    if (patch.q || patch.skill || patch.filters) {
      next.delete("tab")
      next.delete("jobId")
    }
    const query = next.toString()
    router.replace(`/market${query ? `?${query}` : ""}`, { scroll: false })
  }, [router, searchParams])

  // A tab keeps the browse filters; only the job it opened stays behind.
  const tabHref = useCallback((tab: HomeTab) => {
    const next = new URLSearchParams(searchParams.toString())
    next.delete("jobId")
    if (tab === "picked") next.delete("tab")
    else next.set("tab", tab)
    const query = next.toString()
    return `/market${query ? `?${query}` : ""}`
  }, [searchParams])

  const forgetLinkedJob = useCallback(() => {
    const next = new URLSearchParams(searchParams.toString())
    next.delete("jobId")
    const query = next.toString()
    router.replace(`/market${query ? `?${query}` : ""}`, { scroll: false })
  }, [router, searchParams])

  // A deep link names a job, and the record decides its stage. When they
  // disagree (the job moved on since the link was made), follow the job, or a
  // bell prompt opens a list that does not hold it.
  useEffect(() => {
    if (!deepJobId || homeTab === "picked") return
    const entry = collection.byId.get(deepJobId)
    if (!entry) return
    const owner = homeTabForStage(entry.stage)
    if (owner !== homeTab) router.replace(homeHref(owner, deepJobId), { scroll: false })
  }, [deepJobId, homeTab, collection.byId, router])

  const locFilters = useMemo(
    () => ({
      locationCity: locationCity || null,
      locationCountry: locationCountry || null,
      locationMode: (locationMode || null) as JobLocationFilters["locationMode"],
    }),
    [locationCity, locationCountry, locationMode]
  )

  // Per-chip counts - one lightweight call per target role
  const chipCountQueries = useQueries({
    queries: targetRoles.map(role => ({
      queryKey: ["intel-chip-count", token ?? "", role, locationCity, locationCountry, locationMode],
      queryFn: () => jobs.analyticsForMe(token!, role, locFilters),
      // The last automatic stage, on every screen (#73 H5: the phone has the
      // rails now). No interaction is required.
      enabled: !!token && targetRoles.length > 0 && chipCountsEnabled,
      staleTime: 30 * 60 * 1000,
    })),
  })

  const chipCountMap = useMemo(() => {
    const map: Record<string, number> = {}
    targetRoles.forEach((role, i) => {
      const q = chipCountQueries[i]
      if (q?.data?.total_jobs != null) map[role] = q.data.total_jobs
    })
    return map
  }, [targetRoles, chipCountQueries])

  // Optimistic follow/unfollow + IH2 gating, shared with Settings.
  // Needed by company-signal controls; starts with the demand stage so it is
  // warm before company signals render.
  const following = useFollowCompany(token, { enabled: demandEnabled })

  // Explored career bands persist on the profile — shared by both surfaces so
  // the filters sheet behaves identically wherever it is opened.
  const onExploredCareerBandsChange = useCallback((bands: CareerBand[]) => {
    if (!token) return
    void users.updateProfile(token, { explored_career_bands: bands }).then(() => {
      void queryClient.invalidateQueries({ queryKey: dataKeys.profile() })
    })
  }, [token, queryClient])

  // One page on every screen (#73 H5). The phone used to swap in a separate
  // swipe-triage surface; it now gets this page, with the "you" rail as one
  // line above the feed and the market rail below it (`.oh-home` stacks).
  // Heatmap moved to /intel — render nothing while the effect above redirects,
  // so the retired HeatmapTab never mounts and fires its queries.
  if (activeTab === "heatmap") return null

  return (
    <div className="tm-intel-page tm-feed-page">
      <MarketJobsTab
        token={token ?? ""}
        hasCv={!!profileData?.has_cv}
        targetRoles={targetRoles}
        chipCountMap={chipCountMap}
        selectedCluster={selectedCluster}
        onSelectCluster={(roleFamily) => updateBrowse({ filters: { ...browseFilters, roleFamily } })}
        initialFilters={browseFilters}
        initialQuery={browseQuery}
        onFiltersChange={(filters) => updateBrowse({ filters })}
        onQueryChange={(q) => updateBrowse({ q })}
        onBrowse={updateBrowse}
        initialSkillFacet={jobSkillFacet}
        onSkillFacetChange={(skill) => updateBrowse({ skill })}
        exploredCareerBands={profileData?.explored_career_bands ?? []}
        onExploredCareerBandsChange={onExploredCareerBandsChange}
        targetLocations={profileData?.target_locations ?? []}
        followCompany={following}
        analyticsEnabled={analyticsEnabled}
        demandEnabled={demandEnabled}
        hostedEnabled={hostedEnabled}
        onFeedSettled={onFeedSettled}
        onDemandSettled={onDemandSettled}
        onAnalyticsSettled={onAnalyticsSettled}
        linkedJobId={homeTab === "picked" ? deepJobId : null}
        onLinkedJobClosed={forgetLinkedJob}
        header={
          <>
            {token && j0Settled ? <MatchesRefreshBanner token={token} /> : null}
            <MarketTailorCoach enabled={profileData?.direction?.is_set ?? false} />
          </>
        }
        ribbon={<HomeRibbon active={homeTab} counts={collection.counts} hrefFor={tabHref} />}
        body={
          homeTab === "picked" ? undefined : (
            <CollectionStageList key={homeTab} token={token ?? ""} stage={homeTab} initialJobId={deepJobId} />
          )
        }
        you={
          <>
            <MissionHeroRail token={heroEnabled ? token : null} onSettled={onHeroSettled} />
            {/* The phone's rail is one line (#73 H5): the strip's next move
                carries the first step; the checklist would push the feed off
                the first screen. */}
            {heroEnabled && token && isDesktop ? <FirstSuccessChecklist token={token} /> : null}
          </>
        }
      />
    </div>
  )
}

function MarketRoute() {
  useEarlyFeed()
  return (
    <RequiresCareerTarget>
      {/* The tabs name the page for sighted readers; a screen reader needs one heading. */}
      <h1 className="sr-only">Jobs</h1>
      <IntelPageInner />
    </RequiresCareerTarget>
  )
}

export default function IntelPage() {
  return (
    <Suspense fallback={<MarketSkeleton />}>
      <MarketRoute />
    </Suspense>
  )
}
