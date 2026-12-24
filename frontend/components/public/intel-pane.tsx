"use client"

import { useEffect, useMemo, useRef, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { useQuery } from "@tanstack/react-query"
import { jobs, scores, users, type CompanyOpenRoleItem, type JobFitItem, type JobLocationFilters } from "@/lib/api"
import { getAccessToken } from "@/lib/session"
import { dataKeys } from "@/lib/domain-data"
import { cacheKey, withLocalCache } from "@/lib/local-cache"
import { useJobsRealtime } from "@/lib/hooks/use-jobs-realtime"
import { useSignupGate } from "@/lib/hooks/use-signup-gate"
import { useGlobalJobSearch } from "@/lib/hooks/use-global-job-search"
import { useJobGenFallback } from "@/lib/hooks/use-job-gen-fallback"
import { useResultsSort, type ResultsSortKey } from "@/lib/hooks/use-results-sort"
import { JobSearchConsole } from "@/components/public/job-search-console"
import {
  buildIntelSearchHref,
  initialJobSearchValue,
  normalizeJobSearchQuery,
} from "@/components/public/job-search-console-model"
import { IntelAuthedHeader } from "./intel/intel-hero"
import { IntelIndustryExplorer } from "./intel/intel-industry-explorer"
import { IntelApplyPack } from "./intel/intel-apply-pack"
import type { JobRowFit } from "./intel/intel-rows"
import { IntelResults, ResultsTab, ResultCompany, ResultGroup, ResultJob } from "./intel/intel-results"
import { JobFitDrawer } from "./intel/job-fit-drawer"
import { CHIP_FILTER, COUNTRY_CHIP_IDS, QUICK_FILTERS, sparkFor, velocityFor } from "./intel/intel-data"
import { weekDeltaFromBins } from "./intel/intel-filters"
import "./intel-pane.css"

const ANALYTICS_TTL = 7 * 24 * 60 * 60 * 1000
const OPEN_ROLES_STALE_MS = 24 * 60 * 60 * 1000  // 24h — matches backend cache

function compareCompanies(a: ResultCompany, b: ResultCompany, sort: ResultsSortKey): number {
  switch (sort) {
    case "open":    return b.open - a.open
    case "recency": return a.ageSec - b.ageSec   // smaller ageSec = more recent
    case "alpha":   return a.name.localeCompare(b.name)
    case "velocity":
    default:        return b.velocity - a.velocity
  }
}

export function IntelPane() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const urlSearchValue = initialJobSearchValue(searchParams)
  const urlSearchRef = useRef(urlSearchValue)
  const [query, setQuery] = useState(urlSearchValue)
  const [activeChips, setActiveChips] = useState<string[]>([])
  // Landing's industry explorer links here as ?industry=<name> instead of
  // rendering its own results (grill 2026-08-14: landing pitches, /intel
  // keeps the one results grid). Seeded into initial state, not an effect —
  // an effect racing the "clear group on leaving" effect below nulled it
  // back out one render later.
  const initialIndustry = searchParams.get("industry")
  const [tab, setTab] = useState<ResultsTab>(initialIndustry ? "industries" : "companies")
  const [activeCoId, setActiveCoId] = useState<string | null>(null)
  const [activeGroup, setActiveGroup] = useState<string | null>(initialIndustry)
  const [nowMs, setNowMs] = useState(0)
  const [fitDrawer, setFitDrawer] = useState<{ job: ResultJob; companyName: string | null } | null>(null)
  const { sort, setSort } = useResultsSort("intel", "velocity")

  useJobsRealtime()

  useEffect(() => {
    const next = initialJobSearchValue(searchParams)
    if (next === urlSearchRef.current) return
    urlSearchRef.current = next
    setQuery(next)
  }, [searchParams])

  // Optional session — read WITHOUT useAuth(), which redirects anon visitors to
  // /login (this is a public, SEO-indexed route). getAccessToken() just peeks.
  const [token, setToken] = useState<string | null>(null)
  useEffect(() => { setToken(getAccessToken()) }, [])
  const authed = !!token

  // Unified capture on role rows (Intel is a loop surface). Anon → signup gate;
  // authed → optimistic save, then the pill names Tailor. Save is best-effort:
  // a role may already be saved, and a failed save never disturbs browsing.
  const signup = useSignupGate()
  const [savedJobIds, setSavedJobIds] = useState<Set<string>>(new Set())
  const openSignup = (jobId?: string) =>
    signup.open({ surface: "intel_save", pendingJobId: jobId ?? null })
  const saveJobRow = (jobId: string) => {
    if (!token) return openSignup(jobId)
    setSavedJobIds((prev) => new Set(prev).add(jobId))
    void jobs.saveJob(token, jobId).catch(() => { /* already saved / transient */ })
  }
  const tailorJob = (jobId: string) => router.push(`/cv?jobId=${encodeURIComponent(jobId)}`)

  // The public Intel header needs only the score and CV-presence facts. Reuse
  // their canonical in-memory keys rather than fetching the eight-read Home
  // dashboard bundle on an otherwise public route.
  const { data: profile } = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token as string),
    enabled: authed,
    staleTime: 10 * 60 * 1000,
  })
  const { data: score } = useQuery({
    queryKey: dataKeys.scores(),
    queryFn: () => scores.me(token as string),
    enabled: authed,
    staleTime: 5 * 60 * 1000,
    retry: false,
  })
  const personalScore = score?.total_score ?? null
  const hasCv = !!profile?.has_cv

  // Active chips → backend analytics filter. Country chips are mutually exclusive
  // (backend takes one location_country); "remote" is an independent mode toggle.
  const locationFilters: JobLocationFilters = useMemo(() => {
    const f: JobLocationFilters = {}
    for (const id of activeChips) {
      const c = CHIP_FILTER[id]
      if (!c) continue
      if (c.mode) f.locationMode = c.mode
      if (c.country) f.locationCountry = c.country
    }
    return f
  }, [activeChips])

  const filterCountry = locationFilters.locationCountry ?? ""
  const filterMode = locationFilters.locationMode ?? ""

  const { data: analytics, isLoading: analyticsLoading, isFetching: analyticsFetching } = useQuery({
    queryKey: dataKeys.jobsAnalyticsPublic("", "", filterCountry, filterMode),
    queryFn: () => withLocalCache(
      cacheKey(["analytics_public", "", "", filterCountry, filterMode]),
      ANALYTICS_TTL,
      () => jobs.analytics(undefined, locationFilters),
    ),
    staleTime: ANALYTICS_TTL,
  })

  // Global ⌘K search (real, debounced, trigram-backed).
  const globalSearch = useGlobalJobSearch(query, { limit: 12 })

  // #33 thin-market fallback — only fires once the fast search has settled on
  // zero hits (never on every keystroke; see use-job-gen-fallback.ts).
  const searchEmpty = globalSearch.isActive && !globalSearch.isLoading && globalSearch.hits.length === 0
  const closestMatch = useJobGenFallback(query, { enabled: searchEmpty })

  // Real open-roles for the active company. DB-bounded LIMIT 6.
  const { data: openRolesData, isLoading: openRolesLoading } = useQuery({
    queryKey: [...dataKeys.jobsAtCompany(activeCoId, 6), filterCountry],
    queryFn: () => jobs.listAtCompany(activeCoId as string, 6, filterCountry || null),
    enabled: !!activeCoId,
    staleTime: OPEN_ROLES_STALE_MS,
  })

  // Build company list from real backend analytics + real velocity bins + the discovery date.
  const allCompanies: ResultCompany[] = useMemo(() => {
    if (!analytics) return []
    return analytics.by_company.map((c) => {
      const realBins = c.velocity_bins && c.velocity_bins.length === 14 ? c.velocity_bins : null
      const lastSeenMs = c.last_seen_at ? new Date(c.last_seen_at).getTime() : null
      return {
        id: c.name,
        name: c.name,
        industry: c.industry ?? "",
        country: c.country ?? "",
        open: c.count,
        velocity: realBins ? weekDeltaFromBins(realBins) : velocityFor(c.name),
        sparks: realBins ?? sparkFor(c.name, c.count),
        ageSec: lastSeenMs != null && Number.isFinite(lastSeenMs)
          ? Math.max(0, Math.floor((nowMs - lastSeenMs) / 1000))
          : 0,
        lastSeenIso: c.last_seen_at ?? null,
      }
    })
  }, [analytics, nowMs])

  // Tick "now" after mount so the server/client first paint stays deterministic.
  useEffect(() => {
    const tick = () => setNowMs(Date.now())
    tick()
    const id = setInterval(tick, 30_000)
    return () => clearInterval(id)
  }, [])

  const filteredCompanies: ResultCompany[] = useMemo(() => {
    // Global ⌘K search active: surface every company that has at least one hit.
    if (globalSearch.isActive) {
      const hitCompanies = new Set(
        globalSearch.hits
          .map((h) => (h.company_name || "").trim())
          .filter(Boolean),
      )
      const filtered = allCompanies.filter((co) => hitCompanies.has(co.name))
      return filtered.slice().sort((a, b) => compareCompanies(a, b, sort))
    }
    // Quick-filter chips scope analytics server-side (locationFilters → queryKey),
    // so allCompanies is already filtered. Here we only sort.
    return allCompanies.slice().sort((a, b) => compareCompanies(a, b, sort))
  }, [allCompanies, globalSearch.isActive, globalSearch.hits, sort])

  // Set default active company once analytics loads
  useEffect(() => {
    if (!filteredCompanies.length) return
    if (!activeCoId || !filteredCompanies.find((c) => c.id === activeCoId)) {
      setActiveCoId(filteredCompanies[0].id)
    }
  }, [filteredCompanies, activeCoId])

  const industriesView: ResultGroup[] = useMemo(() => {
    if (!analytics) return []
    return analytics.by_industry.map((it) => ({
      name: it.name,
      count: it.count,
      kind: "industry" as const,
    }))
  }, [analytics])

  const industryRoles = analytics?.industry_roles ?? {}

  const citiesView: ResultGroup[] = useMemo(() => {
    if (!analytics) return []
    return analytics.by_location_city
      .filter((c) => c.name.toLowerCase() !== "unknown")
      .map((it) => ({
        name: it.name,
        count: it.count,
        kind: "city" as const,
      }))
  }, [analytics])

  // Industry drill-down uses Tier-0 role-family counts; city drill-down keeps
  // the existing top-companies read.
  const groupKind: "industry" | "city" | null =
    tab === "industries" ? "industry" : tab === "cities" ? "city" : null

  // Default active group to the first row on a group tab; clear on leaving so the
  // right panel never shows a stale company list.
  useEffect(() => {
    if (!groupKind) { setActiveGroup(null); return }
    const list = groupKind === "industry" ? industriesView : citiesView
    if (!list.length) return
    if (!activeGroup || !list.find((g) => g.name === activeGroup)) {
      setActiveGroup(list[0].name)
    }
  }, [groupKind, industriesView, citiesView, activeGroup])

  const { data: groupCompaniesData, isLoading: groupCompaniesLoading } = useQuery({
    queryKey: dataKeys.topCompaniesAt(groupKind, activeGroup),
    queryFn: () => jobs.topCompaniesAt(
      { kind: groupKind as "industry" | "city", name: activeGroup as string }, 8,
    ),
    // Industry roles are already in the Tier-0 analytics snapshot. Only the
    // city drill still needs the existing companies-at read.
    enabled: groupKind === "city" && !!activeGroup,
    staleTime: OPEN_ROLES_STALE_MS,
  })
  const groupCompanies = groupCompaniesData?.companies ?? []

  // Company row in the group panel → jump to its open-roles drill-down (Q2=A).
  function jumpToCompany(company: string) {
    setActiveCoId(company)
    setActiveGroup(null)
    setTab("companies")
  }

  const counts = {
    companies: filteredCompanies.length,
    industries: industriesView.length,
    cities: citiesView.length,
  }

  const activeCompanyName = useMemo(() => {
    const co = filteredCompanies.find((c) => c.id === activeCoId) ?? allCompanies.find((c) => c.id === activeCoId)
    return co?.name ?? null
  }, [filteredCompanies, allCompanies, activeCoId])

  const openRoleJobs: ResultJob[] = useMemo(() => {
    const items: CompanyOpenRoleItem[] = openRolesData?.jobs ?? []
    return items.map((j) => ({
      id: j.job_id,
      title: j.job_title,
      skills: [],
      city: j.location_city || "—",
      country: j.location_country || "",
      mode: humanMode(j.location_mode),
      comp: null,
      ageMin: j.created_at ? minutesSince(j.created_at, nowMs) : null,
    }))
  }, [openRolesData, nowMs])

  // Lazy fit — only the visible company's open roles (grill Q3=A). Fires on
  // company-select; never eager across the company list. Skipped without a CV
  // (header carries the upload CTA instead).
  const visibleJobIds = useMemo(() => openRoleJobs.map((j) => j.id), [openRoleJobs])
  const { data: fitData } = useQuery({
    queryKey: ["intel_fit", token, visibleJobIds],
    queryFn: () => jobs.fitBatch(token as string, visibleJobIds),
    enabled: authed && hasCv && visibleJobIds.length > 0,
    staleTime: 30 * 60 * 1000,
  })
  const fits = useMemo(() => {
    const m = new Map<string, JobRowFit>()
    for (const f of (fitData?.fits ?? []) as JobFitItem[]) {
      m.set(f.job_id, {
        overlap_score: f.overlap_score,
        matched_skills: f.matched_skills,
        matched_count: f.matched_count,
        total_skills: f.total_skills,
      })
    }
    return m
  }, [fitData])

  function toggleChip(id: string) {
    setActiveChips((c) => {
      if (c.includes(id)) return c.filter((x) => x !== id)
      // Country chips are mutually exclusive — backend takes one location_country.
      const next = COUNTRY_CHIP_IDS.includes(id)
        ? c.filter((x) => !COUNTRY_CHIP_IDS.includes(x))
        : c
      return [...next, id]
    })
  }

  function commitSearch(value: string) {
    const next = normalizeJobSearchQuery(value)
    urlSearchRef.current = next
    setQuery(next)
    router.replace(buildIntelSearchHref(next), { scroll: false })
  }

  function selectIndustry(industry: string) {
    urlSearchRef.current = ""
    setQuery("")
    router.replace("/intel", { scroll: false })
    setTab("industries")
    setActiveGroup(industry)
  }

  // ?industry= is only consumed as initial state (above) — strip it from the
  // URL once mounted so a refresh doesn't re-seed a group the user may have
  // already changed.
  const industryHandoffRef = useRef(false)
  useEffect(() => {
    if (industryHandoffRef.current) return
    industryHandoffRef.current = true
    if (initialIndustry) router.replace("/intel", { scroll: false })
  }, [initialIndustry, router])

  return (
    <div className="tm-intel-page tm-page-enter">
      {authed ? (
        <IntelAuthedHeader
          score={personalScore}
          change30d={score?.change_30d}
          hasCv={hasCv}
        />
      ) : (
        // The LLM Runner live-mirror hero moved to the landing page
        // (2026-08-14) — kept only here as the page's one <h1> for a11y/SEO.
        <h1 className="sr-only">Live public job-market mirror</h1>
      )}

      <JobSearchConsole
        variant="intel"
        value={query}
        onValueChange={setQuery}
        onSubmit={commitSearch}
        ariaLabel="Search live jobs"
        placeholder="e.g. staff infra · india · hybrid"
        chips={QUICK_FILTERS}
        activeChipIds={activeChips}
        onToggleChip={toggleChip}
        chipLabel="Quick filters"
        enableShortcut
      />

      <IntelIndustryExplorer
        industries={analytics?.by_industry ?? []}
        activeIndustry={tab === "industries" ? activeGroup : null}
        isLoading={analyticsLoading}
        onSelect={selectIndustry}
      />

      <IntelResults
        tab={tab}
        onTab={setTab}
        counts={counts}
        companies={filteredCompanies}
        industries={industriesView}
        industryRoles={industryRoles}
        cities={citiesView}
        activeCo={activeCoId}
        onActiveCo={setActiveCoId}
        activeGroup={activeGroup}
        onActiveGroup={setActiveGroup}
        groupCompanies={groupCompanies}
        isGroupCompaniesLoading={groupCompaniesLoading}
        onCompanyJump={jumpToCompany}
        jobsForActive={openRoleJobs}
        jobsForActiveTotal={openRoleJobs.length}
        activeCompanyName={activeCompanyName}
        isAnalyticsLoading={analyticsLoading}
        isFiltering={analyticsFetching && activeChips.length > 0}
        isOpenRolesLoading={openRolesLoading}
        globalSearch={{
          isActive: globalSearch.isActive,
          isLoading: globalSearch.isLoading,
          hits: globalSearch.hits.map((h) => ({
            job_id: h.job_id,
            job_title: h.job_title,
            company_name: h.company_name ?? null,
            city: h.location_city ?? null,
            mode: humanMode(h.location_mode),
          })),
          closestMatch: {
            loading: closestMatch.loading,
            relaxedLocation: closestMatch.relaxed.includes("location"),
            cards: closestMatch.cards.map((c) => ({
              job_id: c.job_id,
              job_title: c.title,
              company_name: c.company ?? null,
              city: c.location_city ?? null,
              mode: humanMode(c.location_mode),
            })),
          },
        }}
        sort={sort}
        onSortChange={setSort}
        latestBatchIso={analytics?.latest_batch ?? null}
        authed={authed}
        hasCv={hasCv}
        fits={fits}
        onCheckFit={(job, companyName) => setFitDrawer({ job, companyName })}
        savedJobIds={savedJobIds}
        onSaveJob={saveJobRow}
        onSignup={openSignup}
        onTailor={tailorJob}
      />

      <JobFitDrawer
        open={!!fitDrawer}
        job={fitDrawer?.job ?? null}
        companyName={fitDrawer?.companyName ?? null}
        token={token}
        hasCv={hasCv}
        fit={fitDrawer ? fits.get(fitDrawer.job.id) ?? null : null}
        onClose={() => setFitDrawer(null)}
      />

      {!authed && <IntelApplyPack />}
    </div>
  )
}

function humanMode(raw?: string | null): string {
  const v = (raw || "").toLowerCase().trim()
  if (v === "remote") return "Remote"
  if (v === "hybrid") return "Hybrid"
  if (v === "onsite" || v === "on-site") return "On-site"
  return "—"
}

function minutesSince(iso: string, nowMs: number): number | null {
  const t = Date.parse(iso)
  if (Number.isNaN(t) || nowMs <= 0) return null
  const minutes = Math.floor((nowMs - t) / 60_000)
  return minutes > 0 ? minutes : null
}
