import type { JobFeedItem } from "@/lib/api"
import { isInternRole, listingVenueOf } from "@/lib/jobs/card-logistics"

/**
 * The narrowing the user can do to their own list. One object so the
 * orchestrator, the filters sheet and the query hook share a single source of
 * truth — and, since 2026-07-22, so that desktop and mobile narrow through the
 * SAME contract. (Mobile used to carry a private two-filter fork that could not
 * reach the server filters at all.)
 *
 * **Every filter here is a VIEW filter now**, applied to cards already in hand.
 * That is not a downgrade, it is what a finite list makes true: retrieval returns
 * about fifteen jobs chosen for this person, so narrowing them is instant and needs
 * no round trip. It also removes the thing that made the old sheet dishonest —
 * server filters implied corpus-wide counts while the feed underneath them was a
 * 500-row sample of one shared date.
 *
 * What went, and why it is not missing:
 *   * `sort` — a chosen list has one order. "Best fit ⇄ Newest" was ranking a
 *     sample, and the fit composite that powered it is deleted.
 *   * `roleDomain` — the cluster pin the server resolved to a `jobs.role_domain`.
 *     The role chips remain, narrowing by `role_family` in the browser: the same
 *     affordance, no round trip, and no second vocabulary to keep in step.
 *   * `minSkillMatches` — every card already shares a skill or a direction.
 *   * `includeStretch` — level is a range-overlap rule in SQL, not a toggle.
 *   * `followingOnly` — a card does not know whether you follow its company, and
 *     inventing a second read to narrow fifteen cards is the wrong trade. If it
 *     comes back it comes back as a field on the card.
 *
 * Location (city/country) is NOT here either — it is fixed-from-settings, scoped
 * inside retrieval, surfaced read-only in the sheet, never a per-session filter.
 */
export type LocationMode = "onsite" | "hybrid" | "remote"
/** Jobs = the chosen list. Internships = the intern lane. Hosted = Myro Supported. */
export type FeedLane = "jobs" | "internships" | "hosted"

export interface FeedFilters {
  /** One of the user's own target roles, narrowing the list to that family. The
   *  chips are written in the same vocabulary as `jobs.role_family`, which is what
   *  retrieval matched on, so the chip and the card agree by construction. */
  roleFamily: string | null
  locationMode: LocationMode | null  // null = any work mode
  hideLowConfidence: boolean         // drop caution/suspicious/stale cards
  lane: FeedLane
  /** Companies you follow (#73 H3): a view over the list, which holds their
   *  jobs because #72 M0 reads followed companies first. */
  followedOnly: boolean
}

export const DEFAULT_FILTERS: FeedFilters = {
  roleFamily: null,
  locationMode: null,
  hideLowConfidence: false,
  lane: "jobs",
  followedOnly: false,
}

export const FEED_LANES: ReadonlyArray<readonly [FeedLane, string]> = [
  ["jobs", "Jobs"],
  ["internships", "Internships"],
  ["hosted", "Myro Supported"],
] as const

/** Apply here only appears when at least one is live — an empty tab tells him
 *  the app has nothing, every visit. Kept while he is on it, so he is never
 *  stranded on a lane with no chip. */
export function visibleLanes(current: FeedLane, hostedLive: boolean): ReadonlyArray<readonly [FeedLane, string]> {
  return FEED_LANES.filter(([lane]) => lane !== "hosted" || hostedLive || current === "hosted")
}

/** The work-mode segmented control. "Any" is the null state, not a value. */
export const WORK_MODES: ReadonlyArray<readonly [LocationMode | null, string]> = [
  [null, "Any"],
  ["onsite", "On-site"],
  ["hybrid", "Hybrid"],
  ["remote", "Remote"],
] as const

export function parseLocationMode(raw: string | null | undefined): LocationMode | null {
  const v = (raw ?? "").trim().toLowerCase()
  return v === "onsite" || v === "hybrid" || v === "remote" ? v : null
}

export function parseFeedLane(raw: string | null | undefined): FeedLane {
  const v = (raw ?? "").trim().toLowerCase()
  return v === "internships" || v === "hosted" ? v : "jobs"
}

/**
 * The filter set, built structurally off DEFAULT_FILTERS so a newly added filter
 * is carried by every consumer automatically. Hand-listing the fields here is how
 * mobile ended up unable to reach half of them.
 */
export function localFilters(source: Partial<FeedFilters> | undefined): FeedFilters {
  return { ...DEFAULT_FILTERS, ...(source ?? {}) }
}

/** Count of active filters — drives the "Filters · N" badge. The role chips are
 *  their own always-visible row, so they are not counted here. */
export function activeFilterCount(f: FeedFilters): number {
  let n = 0
  if (f.locationMode) n += 1
  if (f.hideLowConfidence) n += 1
  return n
}

/** The filters, cleared. The settings-owned location scope is untouched. */
export function resetFilters(f: FeedFilters): FeedFilters {
  return { ...f, roleFamily: null, locationMode: null, hideLowConfidence: false }
}

/** Free text and an active skill chip. Separate from `FeedFilters` because the
 *  page owns them in the URL, not the sheet — but they narrow the same way. */
export interface ViewQuery {
  q?: string
  skill?: string | null
  /** The companies the person follows, trimmed and lower-cased. The ranked
   *  picks carry `followed_company` from the server; the browse rows below them
   *  do not, so the names are the rule and the flag only agrees with them. */
  followed?: ReadonlySet<string>
}

/** One spelling of a company name for the followed-company match. */
export function followKey(name: string | null | undefined): string {
  return (name ?? "").trim().toLowerCase()
}

/**
 * The ONE client-side pass over the list, so both skins inherit it — a skin that
 * filtered locally is how desktop and mobile drifted apart.
 *
 * Everything here is honestly view-scoped, and the sheet says so rather than
 * implying a corpus-wide count. `hideLowConfidence` reads `legitimacy_tier` from
 * the cached brain eval joined onto the cards AFTER retrieval, plus `is_stale`
 * derived from the listing marker at read time — neither exists in the corpus to
 * filter on. The rest could be SQL predicates, but narrowing fifteen cards the
 * browser already holds does not deserve a round trip.
 *
 * `q` searches the list, not the corpus: "find the Google one among my fifteen".
 * Corpus-wide search is a different act and it is ⌘K (`/jobs/search/global`,
 * trigram over title + company). Sending this `q` to retrieval would have meant
 * filtering a chosen list by title and calling the remainder a shortlist.
 */
export function belongsInLane(
  job: Pick<JobFeedItem, "job_title"> &
    Partial<Pick<JobFeedItem, "seniority_level" | "employment_kind" | "listing_venue" | "stipend_low_inr" | "stipend_high_inr">>,
  lane: FeedLane,
): boolean {
  const hosted = listingVenueOf(job.listing_venue) === "myro"
  const intern = isInternRole({
    role: job.job_title,
    seniority: job.seniority_level,
    employmentKind: job.employment_kind,
    stipendLowInr: job.stipend_low_inr,
    stipendHighInr: job.stipend_high_inr,
  })
  if (lane === "hosted") return hosted
  if (lane === "internships") return intern
  return !intern && !hosted
}

/**
 * Only full-time Myro Supported roles belong on the Jobs lane. Myro Supported
 * internships belong under Internships (and Myro Supported), never on Jobs.
 */
export function hostedJobsForJobsLane<
  T extends Pick<JobFeedItem, "job_title"> &
    Partial<Pick<JobFeedItem, "seniority_level" | "employment_kind" | "listing_venue" | "stipend_low_inr" | "stipend_high_inr">>,
>(items: T[]): T[] {
  return items.filter(
    (job) =>
      listingVenueOf(job.listing_venue) === "myro" &&
      !isInternRole({
        role: job.job_title,
        seniority: job.seniority_level,
        employmentKind: job.employment_kind,
        stipendLowInr: job.stipend_low_inr,
        stipendHighInr: job.stipend_high_inr,
      }),
  )
}

export function applyViewFilters<
  T extends Pick<
    JobFeedItem,
    "legitimacy_tier" | "is_stale" | "location_mode" | "role_family"
    | "job_title" | "company_name" | "skills"
  > & Partial<Pick<JobFeedItem, "seniority_level" | "employment_kind" | "listing_venue" | "stipend_low_inr" | "stipend_high_inr" | "followed_company">>,
>(items: T[], f: FeedFilters, view: ViewQuery = {}): T[] {
  let out = items.filter((j) => belongsInLane(j, f.lane))
  if (f.hideLowConfidence) {
    out = out.filter(
      j => !(j.legitimacy_tier === "caution" || j.legitimacy_tier === "suspicious" || j.is_stale),
    )
  }
  if (f.locationMode) out = out.filter(j => j.location_mode === f.locationMode)
  if (f.roleFamily) out = out.filter(j => j.role_family === f.roleFamily)
  if (f.followedOnly) {
    const followed = view.followed ?? new Set<string>()
    out = out.filter(j => j.followed_company === true || followed.has(followKey(j.company_name)))
  }
  if (view.skill) {
    const want = view.skill.toLowerCase()
    out = out.filter(j => (j.skills ?? []).some(s => s.toLowerCase() === want))
  }
  const term = (view.q ?? "").trim().toLowerCase()
  if (term) {
    out = out.filter(
      j =>
        j.job_title.toLowerCase().includes(term) ||
        (j.company_name ?? "").toLowerCase().includes(term),
    )
  }
  return out
}
