"use client"

import { useEffect, useRef, type Dispatch, type SetStateAction } from "react"
import { useQuery } from "@tanstack/react-query"
import { homeHref } from "@/lib/collections/home-tabs"
import { useRouter } from "next/navigation"
import { Search, X } from "lucide-react"
import type { CollectionStage, GlobalJobHit, JobFeedItem, JobPulse, MarketJudgment } from "@/lib/api"
import { useMatchById } from "@/lib/hooks/use-job-matches"
import { MarketJudgmentNote, AspirationRead } from "./market-judgment"
import { PileScrollFoot } from "./pile-scroll-foot"
import type { UseFollowCompany } from "@/lib/hooks/use-follow-company"
import { formatCount } from "@/lib/format"
import { AgentPicksBand } from "@/components/jobs/agent-picks-band"
import { agentPicksQuery } from "@/lib/jobs/job-triage-cache"
import { openRefreshGate } from "@/store/refreshGateStore"
import { SetupNudge } from "@/components/common/setup-nudge"
import { PasteJobEntry } from "@/components/job-import/paste-job-entry"
import { VirtualFeed } from "@/components/jobs/virtual-feed"
import { JobCard, ReaderLede } from "./job-card"
import { readerLine } from "@/lib/jobs/reader-line"
import { plainSkill } from "@/lib/jobs/skill-name"
import "@/components/jobs/agent-pick-lede.css"
import { FeedControls, FilterChips, FollowedToggle, LaneChips } from "./feed-filters"
import { NewRolesLine } from "@/components/jobs/new-inventory-strip"
import { HostedBand, useHostedForYou } from "@/components/internships/hosted-band"
import { useGlobalJobSearch } from "@/lib/hooks/use-global-job-search"
import Link from "next/link"
import { EmptyHandoff, FeedSkeleton, ListEnd, LocationScopePill } from "./jobs-tab-helpers"
import { HiddenJobsDialog } from "./hidden-jobs-dialog"
import { StoryCard, type FeedStory } from "./story-card"
import type { FeedRow } from "./feed-rows"
import type { FeedFilters, FeedLane } from "./feed-types"
import type { FeedScope } from "@/lib/feed-scope"
import type { MatchSkillDemandItem } from "@/lib/api"
import { MatchSkillGapAlert } from "./gap-alert-strip"

export function MarketJobsColumn({
  token,
  hasCv,
  searchOpen,
  setSearchOpen,
  searchInput,
  setSearchInput,
  setQ,
  onQueryChange,
  filters,
  onChangeFilters,
  savedCount,
  shortlistSize,
  onOpenFilters,
  q,
  skillFacet,
  setSkillFacet,
  onSkillFacetChange,
  onSave,
  onSkip,
  openTailor,
  loading,
  judgment,
  skillDemand,
  warmAccepted,
  visibleJobs,
  clearBrowse,
  total,
  scope,
  weakShortlist,
  rows,
  pulses,
  followCompany,
  onOpenJob,
  onStoryPrimary,
  onStorySecondary,
  onReadMore,
  hostedEnabled = true,
  stageOf,
}: {
  token: string
  hasCv: boolean
  searchOpen: boolean
  setSearchOpen: (open: boolean) => void
  searchInput: string
  setSearchInput: Dispatch<SetStateAction<string>>
  setQ: (q: string) => void
  onQueryChange?: (query: string) => void
  filters: FeedFilters
  onChangeFilters: (f: FeedFilters) => void
  savedCount: number
  /** What retrieval capped the list at — the response says so. */
  shortlistSize: number
  onOpenFilters: () => void
  q: string
  skillFacet: string | null
  setSkillFacet: (skill: string | null) => void
  onSkillFacetChange?: (skill: string | null) => void
  onSave: (j: JobFeedItem) => void
  onSkip: (j: JobFeedItem) => void
  openTailor: (j: JobFeedItem, surface: "market" | "agent_pick") => void
  loading: boolean
  judgment: MarketJudgment | null
  /** POST /jobs/feed/warm returned pending. Read lines wait for this. */
  warmAccepted: boolean
  visibleJobs: JobFeedItem[]
  clearBrowse: () => void
  total: number
  scope: FeedScope
  weakShortlist: boolean
  rows: FeedRow[]
  pulses: Map<string, JobPulse>
  followCompany: Pick<UseFollowCompany, "action" | "followedNames">
  onOpenJob: (job: JobFeedItem) => void
  onStoryPrimary: (s: FeedStory) => void
  onStorySecondary: (s: FeedStory) => void
  /** POST /jobs/feed/read-more, then re-read the list while it reads. */
  onReadMore: () => Promise<void>
  /** J1 gate from Market Read-Order: defers `/jobs/internships/for-you` past J0 on Jobs. */
  hostedEnabled?: boolean
  stageOf?: (jobId: string) => CollectionStage | undefined
  skillDemand?: MatchSkillDemandItem[]
}) {
  const router = useRouter()
  const matchById = useMatchById(token)
  const internLane = filters.lane !== "jobs"
  const readingEmpty = !internLane && !loading && Boolean(judgment?.reading) && visibleJobs.length === 0
  // The corpus is asked only when the person's own list has nothing for the
  // words: the box is always open now, and most searches are answered by the list.
  const corpus = useGlobalJobSearch(visibleJobs.length === 0 ? searchInput : "", { minLength: 2, limit: 8 })
  const showCorpus = q.trim().length >= 2 && visibleJobs.length === 0 && corpus.hits.length > 0
  // ⌘K asks for the box; it is always on screen, so the ask is a focus.
  const searchRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!searchOpen) return
    searchRef.current?.focus()
    setSearchOpen(false)
  }, [searchOpen, setSearchOpen])
  const hosted = useHostedForYou(token, {
    enabled: hostedEnabled || filters.lane === "hosted",
  })
  const showPicksBand = !readingEmpty && !q && !skillFacet && !filters.roleFamily && !filters.followedOnly && filters.lane === "jobs"
  // Shares the exact cache entry with AgentPicksBand / useEarlyFeed (zero extra
  // fetch). Once picks have painted above the fold, suppress the feed skeleton
  // below them so AgentPicksBand never shoves a visible 4-card skeleton down
  // the viewport (eliminating the ~0.35 CLS measured in live traces).
  const picksQuery = useQuery({
    ...agentPicksQuery(token),
    enabled: !!token && showPicksBand,
  })
  const picksPainted = showPicksBand && (picksQuery.data?.picks?.length ?? 0) > 0

  return (
    <>
      {/* One search box and one Add a job (#73 H3). The box searches the list
          the person has, and the corpus when the list holds nothing for it; the
          new-roles line under it is the one way to run Myro Search. */}
      <div className="tm-feed-bar">
        <label className="tm-feed-searchbox">
          <Search size={16} aria-hidden />
          <input
            ref={searchRef}
            value={searchInput}
            onChange={e => setSearchInput(e.target.value)}
            placeholder="Search roles, companies, skills"
            aria-label="Search jobs"
            className="tm-feed-search"
          />
          {searchInput ? (
            <button
              type="button"
              className="tm-feed-search-clear tm-control-focus"
              aria-label="Clear search"
              onClick={() => { setSearchInput(""); setQ(""); onQueryChange?.("") }}
            >
              <X size={15} aria-hidden />
            </button>
          ) : null}
        </label>
        <PasteJobEntry token={token} />
      </div>

      <div className="tm-feed-filters">
        <LaneChips filters={filters} onChange={onChangeFilters} showHosted={hosted.total > 0} />
        <FeedControls filters={filters} onOpenFilters={onOpenFilters} />
        <FollowedToggle filters={filters} onChange={onChangeFilters} followingCount={followCompany.followedNames.length} />
        <HiddenJobsDialog token={token} />
      </div>

      <SetupNudge token={token} style={{ marginTop: 12 }} />

      {showPicksBand ? (
        <AgentPicksBand token={token} hasCv={hasCv} onSave={onSave} onSkip={onSkip} openTailor={j => openTailor(j, "agent_pick")} />
      ) : null}

      {showPicksBand ? (
        <HostedBand
          token={token}
          hasCv={hasCv}
          items={hosted.fullTimeJobs}
          matchById={matchById}
          pulses={pulses}
          stageOf={stageOf}
          onOpenJob={onOpenJob}
          onSave={onSave}
          onSkip={onSkip}
          openTailor={j => openTailor(j, "market")}
        />
      ) : null}

      <div style={{ marginTop: 4 }}>
        {loading ? (
          picksPainted ? null : <FeedSkeleton summary />
        ) : readingEmpty ? (
          warmAccepted && judgment ? (
            <>
              <AspirationRead judgment={judgment} />
              <MarketJudgmentNote judgment={judgment} />
            </>
          ) : null
        ) : visibleJobs.length === 0 && showCorpus ? (
          <CorpusHits hits={corpus.hits} loading={corpus.isLoading} />
        ) : visibleJobs.length === 0 && internLane ? (
          <InternLaneEmpty lane={filters.lane} />
        ) : visibleJobs.length === 0 && !judgment?.notice ? (
          <EmptyHandoff savedCount={savedCount} onBuild={() => router.push(homeHref("saved"))} onClear={clearBrowse} onTellMyro={() => openRefreshGate("say")} />
        ) : (
          <>
            {internLane ? null : <MarketJudgmentNote judgment={judgment} />}
            {internLane ? null : (
              <MatchSkillGapAlert
                demand={skillDemand}
                totalMatches={total}
                activeSkill={skillFacet}
              />
            )}
            <div className="tm-feed-summary">
              {/* The number IS the product: out of tens of thousands of live
                  listings, these were chosen for this person. It used to read
                  "1,284 roles" off a sample's `available_total`, which was the
                  size of an arbitrary slice, not of an answer. */}
              {total > 0 ? (
                <span className="tm-feed-summary-count">
                  {formatCount(total)} {filters.lane === "jobs"
                    ? `role${total === 1 ? "" : "s"}, chosen for you`
                    : filters.lane === "hosted"
                      ? `Myro Supported opening${total === 1 ? "" : "s"}`
                      : `internship${total === 1 ? "" : "s"}`}
                </span>
              ) : null}
              <LocationScopePill scope={scope} onOpen={onOpenFilters} />
              {skillFacet ? (
                <button
                  type="button"
                  className="tm-feed-activechip"
                  onClick={() => { setSkillFacet(null); onSkillFacetChange?.(null) }}
                  aria-label={`Remove skill: ${skillFacet}`}
                >
                  <span className="tm-feed-chip-label" title={skillFacet}>{plainSkill(skillFacet)}</span> <span aria-hidden>x</span>
                </button>
              ) : null}
              {filters.roleFamily ? (
                <button
                  type="button"
                  className="tm-feed-activechip"
                  onClick={() => onChangeFilters({ ...filters, roleFamily: null })}
                  aria-label={`Remove role: ${filters.roleFamily}`}
                >
                  <span className="tm-feed-chip-label" title={filters.roleFamily}>{filters.roleFamily}</span> <span aria-hidden>x</span>
                </button>
              ) : null}
              <FilterChips filters={filters} onChange={onChangeFilters} />
              <NewRolesLine token={token} />
            </div>
            {weakShortlist && !internLane && !judgment?.notice ? (
              <div className="tm-feed-weak-note">
                <strong>No strong matches yet.</strong> Here are the closest — each card shows what would move it.
              </div>
            ) : null}
            {total > 0 && total < 5 && !judgment?.notice ? (
              <button
                type="button"
                onClick={() => openRefreshGate("say")}
                style={{
                  width: "100%", marginBottom: 12, padding: "11px 14px", textAlign: "left",
                  borderRadius: 12, border: "1px solid var(--tm-int-border)", background: "var(--tm-int-bg-wash)",
                  color: "var(--tm-text)", fontSize: "var(--tm-fs-body)", cursor: "pointer",
                }}
              >
                Only a few matches here. <strong style={{ color: "var(--tm-interactive)" }}>Tell Myro what you actually want →</strong>
              </button>
            ) : null}
            {/* One card on every screen (#73 H5): the phone reads the same list
                as desktop; the swipe card it used to get is retired. */}
            <VirtualFeed
              items={rows}
              getKey={row => (row.t === "job" ? row.job.job_id : row.id)}
              estimateSize={180}
              gap={14}
              renderItem={row =>
                row.t === "divider" ? (
                  <div className="tm-feed-expansion-divider" data-kind={row.kind}>{row.label}</div>
                ) : row.t === "story" ? (
                  <StoryCard
                    story={row.story}
                    onPrimary={() => onStoryPrimary(row.story)}
                    onSecondary={() => onStorySecondary(row.story)}
                    companyAction={row.story.kind === "company" ? followCompany.action(row.story.company) : undefined}
                  />
                ) : (
                  <JobCard job={row.job} match={matchById.get(row.job.job_id)} pulse={pulses.get(row.job.job_id)} hasCv={hasCv} lede={<ReaderLede line={readerLine(row.job)} />} token={token} stage={stageOf?.(row.job.job_id)} onOpen={() => onOpenJob(row.job)} onSave={() => onSave(row.job)} onSkip={() => onSkip(row.job)} onTailor={() => { onSave(row.job); openTailor(row.job, "market") }} />
                )
              }
            />
            <ListEnd shown={visibleJobs.length} of={total} cap={shortlistSize} />
            {/* Cached Pile scroll (#75 T4): while reading, the loom tracks progress;
                scrolling past judged cards automatically asks the drain for the next 15,
                pausing cleanly at 0 coins and naming the pile's end. */}
            {internLane ? null : judgment?.reading ? (
              <AspirationRead judgment={judgment} />
            ) : (
              <PileScrollFoot judgment={judgment} onLoadMore={onReadMore} />
            )}
          </>
        )}
      </div>
    </>
  )
}

function InternLaneEmpty({ lane }: { lane: FeedLane }) {
  return (
    <p className="tm-feed-summary" style={{ marginTop: 18 }}>
      {lane === "hosted" ? (
        <>No Myro Supported openings yet.</>
      ) : (
        <>No live internships. <Link href="/internships">Open internships</Link>.</>
      )}
    </p>
  )
}

function CorpusHits({ hits, loading }: { hits: GlobalJobHit[]; loading: boolean }) {
  return (
    <div className="tm-corpus-hits">
      <p className="tm-feed-summary-count">
        {loading ? "Searching all openings" : "From the full corpus"}
      </p>
      <ul>
        {hits.map((hit) => (
          <li key={hit.job_id}>
            <Link href={`/intel?q=${encodeURIComponent(hit.job_title)}`}>
              {hit.job_title}
              {hit.company_name ? ` · ${hit.company_name}` : ""}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  )
}
