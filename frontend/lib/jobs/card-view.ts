import type { CompanyJobCard, JobFeedItem, JobMatch } from "@/lib/api"
import {
  isFreshAge,
  listingVenueOf,
  logisticsOf,
  type ListingVenue,
  type LogisticsItem,
} from "@/lib/jobs/card-logistics"
import { matchFitScore } from "@/lib/jobs/match-verdict"
import { isFlagged } from "@/lib/jobs/top-picks"

export { ageLabel, experienceLabel, isFreshAge } from "@/lib/jobs/card-logistics"

/**
 * A skill pill on a feed card.
 *  - `matched`  → the user's CV covers it (✓ accent).
 *  - `missing`  → the job needs it and the CV doesn't have it (✗ + Prep link).
 * A chip is exactly one of the two (or neither, for anon/no-CV browse).
 */
export interface FeedChip {
  name: string
  matched?: boolean
  missing?: boolean
}

/** How many of each kind a card face shows before overflowing to "+N". Matched
 *  leads (the reason to like it); missing is capped tighter so a 0-fit card
 *  doesn't become a wall of red and blow the #29 accent budget at 375px. */
const MAX_MATCHED_CHIPS = 3
const MAX_MISSING_CHIPS = 2

/**
 * What a card shows in its top-right fit slot. ONE canonical view-model so every
 * surface renders the same `<FitIndicator>` — the ring-vs-pill choice is decided
 * HERE in the adapter (locality), not smeared across each surface's call site.
 *
 * The two surfaces carry genuinely different fit signals: the dashboard has a
 * 0–100 match score (donut ring), the market feed has only skill-overlap counts
 * (success pill / honest nudge). Both reduce to this union.
 */
export type FitView =
  | { kind: "score"; value: number; verdict?: JobMatch["verdict"] } // Match Verdict → donut ring + word (dashboard)
  | { kind: "overlap"; count: number } // N matched skills → success pill (market, has CV)
  | { kind: "role" } // target-role match, no skill overlap → quiet pill
  | { kind: "none" } // CV present, nothing matched → "no overlap yet"
  | { kind: "nudge" } // no CV → upload prompt
  | null // nothing to show in the slot

/** Market `JobFeedItem` skill signals → FitView. Mirrors the old FeedFitPill logic. */
function marketFit(
  job: Pick<JobFeedItem, "matched_skill_count" | "target_role_match">,
  hasCv: boolean,
): FitView {
  if (!hasCv) return { kind: "nudge" }
  if (job.matched_skill_count > 0) return { kind: "overlap", count: job.matched_skill_count }
  if (job.target_role_match > 0) return { kind: "role" }
  // 0 skill overlap, CV present: no dead-end pill. The ✗ missing chips in the
  // chip row are the reason now (T3-1, Q3) — so the slot stays empty.
  return null
}

/** Build the matched-✓-then-missing-✗ chip list a card renders. Matched leads;
 *  missing fills the remainder up to its own cap. `+N` counts everything not shown. */
function composeChips(matched: string[], missing: string[]): { chips: FeedChip[]; extra: number } {
  const m = matched.slice(0, MAX_MATCHED_CHIPS).map((name) => ({ name, matched: true }))
  const g = missing.slice(0, MAX_MISSING_CHIPS).map((name) => ({ name, missing: true }))
  const shown = m.length + g.length
  const total = matched.length + missing.length
  return { chips: [...m, ...g], extra: Math.max(0, total - shown) }
}

/** Skill coverage for the unified "N/M skills" count. Undefined when the job
 *  lists no required skills (nothing to count). */
function skillCountOf(matched: string[], missing: string[]): { matched: number; total: number } | undefined {
  const total = matched.length + missing.length
  return total > 0 ? { matched: matched.length, total } : undefined
}

/**
 * The normalized shape every feed card renders from. Both the market feed
 * (`JobFeedItem`) and the dashboard feed (`JobMatch`) adapt into this one model
 * so a single presentational `<FeedCard>` serves every surface.
 */
export interface FeedCardData {
  jobId: string
  company: string | null
  role: string
  locations: string[]
  location: string | null
  locationMode: string | null
  sourceUrl: string | null
  careerBand?: string | null
  seniority: string | null
  minYears: number | null
  maxYears: number | null
  snippet: string
  chips: FeedChip[]
  /** Skills beyond the shown chips → rendered as a `+N` overflow pill. */
  extraChipCount: number
  /** Skill coverage when the CV is known: `matched`/`total` required skills.
   *  Renders the unified "N/M skills" count (same language the playground's
   *  Skills tab speaks) in place of individual matched ✓ chips. Undefined for
   *  anon / no-CV browse (no have/haven't split → a count would be misleading). */
  skillCount?: { matched: number; total: number }
  ageIso: string | null
  /** The top-right fit slot view-model. The card renders `<FitIndicator>` from it. */
  fit: FitView
  /** The role's pay band, when the brain placed one. Never a reason to hide a card. */
  pay?: PayView | null
  /** Hunt facts under the title. Empty when the posting gave us none. */
  logistics: LogisticsItem[]
  listingVenue: ListingVenue
  /** today / 1d — the age pill is a signal, not a timestamp. */
  isFresh: boolean
  /** The person follows this company (#72 M0); the card says so. */
  followed?: boolean
  /** "Check details" (#73 H4): the posting is one Myro doubts. Then the warning
   *  is the card's one verdict, and no fit number sits beside it. */
  flagged?: boolean
  /** The company's logo, once the scraper saves one (#73 Q2). A grey letter
   *  until then. */
  logoUrl?: string | null
}

/** A pay band on a card. `estimated` is the brain's placement from company and
 *  competitor bands; otherwise the posting printed it. `belowFloor` is decided
 *  server-side (the top of the band under the person's floor), never here. */
export interface PayView {
  label: string
  estimated: boolean
  belowFloor: boolean
}

/** INR lakhs per annum → "₹36–48L", "~" in front when estimated. */
export function payView(
  job: { ctc_low_lpa?: number | null; ctc_high_lpa?: number | null; ctc_basis?: string | null; pay_below_floor?: boolean | null },
): PayView | null {
  const low = job.ctc_low_lpa
  const high = job.ctc_high_lpa
  if (low == null || high == null) return null
  const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1))
  const band = low === high ? `₹${fmt(low)}L` : `₹${fmt(low)}–${fmt(high)}L`
  const estimated = job.ctc_basis !== "stated"
  return { label: estimated ? `~${band}` : band, estimated, belowFloor: job.pay_below_floor === true }
}

/** One fading body line. Inlined here (not imported from lenses) so the card
 *  stays free of the lens module's heavy streaming/XP dependencies. */
function snippetOf(text: string | null | undefined, max = 200): string {
  if (!text) return ""
  // Strip Markdown emphasis/heading marks — raw scraper summaries carry `**bold**`,
  // `_em_`, `` `code` ``, leading `#`/`>` that otherwise leak into the card body.
  const plain = text
    .replace(/[*_`~]+/g, "")
    .replace(/^\s*[#>\-]+\s?/gm, "")
  const flat = plain.replace(/\s+/g, " ").trim()
  return flat.length > max ? `${flat.slice(0, max).trimEnd()}…` : flat
}

/** Dashboard `JobMatch` (+ feed wrapper fields) → FeedCardData. */
export function feedDataFromMatch(
  src: { jobId: string; company: string | null; role: string; job: JobMatch; fit?: number | null },
  opts: { maxChips?: number; snippetMax?: number } = {},
): FeedCardData {
  const { job } = src
  const matchedSkills = job.matched_skills ?? []
  const missingSkills = job.missing_skills ?? []
  const { chips, extra } = composeChips(matchedSkills, missingSkills)
  return {
    jobId: src.jobId,
    company: src.company,
    role: src.role,
    locations: (job.locations ?? []).filter((c) => c && c.trim()),
    location: job.location?.trim() || null,
    locationMode: normalizeMode(job.location_mode, job.work_mode),
    sourceUrl: job.source_url ?? null,
    careerBand: null,
    seniority: job.seniority_level?.trim() || null,
    minYears: job.min_years_experience ?? null,
    maxYears: job.max_years_experience ?? null,
    snippet: snippetOf(job.job_summary?.trim() || job.job_description, opts.snippetMax),
    chips,
    extraChipCount: extra,
    skillCount: skillCountOf(matchedSkills, missingSkills),
    ageIso: job.first_seen ?? null,
    fit: src.fit != null ? { kind: "score", value: src.fit, verdict: job.verdict } : null,
    flagged: isFlagged(job),
    pay: payView(job),
    ...listingOf(job, {
      role: src.role,
      locations: (job.locations ?? []).filter((c) => c && c.trim()),
      location: job.location?.trim() || null,
      locationMode: normalizeMode(job.location_mode, job.work_mode),
      pay: payView(job),
      ageIso: job.first_seen ?? null,
    }),
  }
}

/**
 * What a feed job's detail rail reads (#73 H2: one card everywhere). The skills
 * are the feed row's, split into have and missing exactly as the card face splits
 * them, so the rail and the face never count differently. The brain's "why you
 * fit" comes from the person's matches row when there is one. The list sends no
 * description, which is not the same as the company posting none: the JD tab
 * fetches it when it is opened.
 */
export function railJobFromFeedItem(
  job: JobFeedItem,
  match?: Partial<Pick<JobMatch, "grade" | "summary" | "strengths" | "application_angle" | "job_summary">>,
): Pick<JobMatch, "company"> & Partial<JobMatch> {
  const have = new Set((job.matched_skills ?? []).map((s) => s.toLowerCase()))
  return {
    company: job.company_name,
    matched_skills: job.skills.filter((s) => have.has(s.toLowerCase())),
    missing_skills: job.skills.filter((s) => !have.has(s.toLowerCase())),
    grade: match?.grade ?? job.grade ?? null,
    summary: match?.summary ?? null,
    strengths: match?.strengths ?? [],
    application_angle: match?.application_angle ?? null,
    job_summary: match?.job_summary ?? null,
    job_description: job.job_description,
    job_description_truncated: !job.job_description,
  }
}


/** Market `JobFeedItem` → FeedCardData. */
export function feedDataFromFeedItem(
  job: JobFeedItem,
  opts: { maxChips?: number; snippetMax?: number; hasCv?: boolean } = {},
): FeedCardData {
  const maxChips = opts.maxChips ?? 3
  const hasCv = opts.hasCv ?? false
  // With a CV we can split this job's skills into ✓have / ✗missing; without one
  // they're just the role's required skills (plain), never marked as gaps.
  let chips: FeedChip[]
  let extra: number
  let skillCount: { matched: number; total: number } | undefined
  if (hasCv) {
    const matchedSet = new Set((job.matched_skills ?? []).map((s) => s.toLowerCase()))
    const matched = job.skills.filter((s) => matchedSet.has(s.toLowerCase()))
    const missing = job.skills.filter((s) => !matchedSet.has(s.toLowerCase()))
    ;({ chips, extra } = composeChips(matched, missing))
    skillCount = skillCountOf(matched, missing)
  } else {
    chips = job.skills.slice(0, maxChips).map((name) => ({ name }))
    extra = Math.max(0, job.skills.length - maxChips)
  }
  return {
    jobId: job.job_id,
    company: job.company_name,
    role: job.job_title,
    locations: (job.locations ?? []).filter((c) => c && c.trim()),
    location: job.location?.trim() || null,
    locationMode: normalizeMode(job.location_mode, null),
    sourceUrl: job.source_url ?? null,
    careerBand: job.career_band?.trim() || null,
    seniority: job.seniority_level?.trim() || null,
    minYears: job.min_years_experience ?? null,
    maxYears: job.max_years_experience ?? null,
    snippet: snippetOf(job.job_description, opts.snippetMax),
    chips,
    extraChipCount: extra,
    skillCount,
    ageIso: job.first_seen ?? null,
    followed: job.followed_company ?? false,
    flagged: isFlagged(job),
    // When the brain has ranked this card it carries a verdict → show the score
    // ring + verdict word (the "judge"); otherwise fall back to the overlap signal.
    fit: job.verdict && job.verdict !== "checking"
      ? { kind: "score", value: matchFitScore(job), verdict: job.verdict }
      : marketFit(job, hasCv),
    pay: payView(job),
    ...listingOf(job, {
      role: job.job_title,
      locations: (job.locations ?? []).filter((c) => c && c.trim()),
      location: job.location?.trim() || null,
      locationMode: normalizeMode(job.location_mode, null),
      pay: payView(job),
      ageIso: job.first_seen ?? null,
    }),
  }
}

function normalizeMode(
  scalar: JobMatch["location_mode"],
  work: string | null | undefined,
): string | null {
  if (scalar && scalar !== "unknown") return scalar
  const w = work?.trim().toLowerCase()
  return w && w !== "unknown" ? w : null
}

/* ── Compact-surface adapters (Intel + company pages) ─────────────────────────
 * These surfaces render the SAME <FeedCard> as market/collections, at compact
 * density (`variant="compact"`): the company is the page/pane context, so the
 * per-row identity tile is suppressed and the role leads. Same normalized shape
 * → same role type, ✓/✗ evidence chips, context line, and capture pill. This is
 * what makes a job read as ONE object across every surface. */

/** Company-page `CompanyJobCard` → FeedCardData. No CV context on the public page,
 *  so skills render as plain required-skill chips (no ✓/✗ split); fit is left to
 *  the surface (none on the anonymous company page). */
export function feedDataFromCompanyJob(job: CompanyJobCard, maxChips = 4): FeedCardData {
  const skills = job.primary_skills ?? []
  return {
    jobId: job.job_id,
    company: null, // the company IS the page — no redundant per-row identity
    role: job.title,
    locations: [],
    location: job.location_city?.trim() || job.location?.trim() || job.location_country?.trim() || null,
    locationMode: normalizeMode(job.location_mode as JobMatch["location_mode"], null),
    sourceUrl: null,
    careerBand: null,
    seniority: null,
    minYears: null,
    maxYears: null,
    snippet: "",
    chips: skills.slice(0, maxChips).map((name) => ({ name })),
    extraChipCount: Math.max(0, skills.length - maxChips),
    ageIso: null,
    fit: null,
    ...listingOf({ openings: job.openings }, {
      role: job.title,
      locations: [],
      location: job.location_city?.trim() || job.location?.trim() || job.location_country?.trim() || null,
      locationMode: normalizeMode(job.location_mode as JobMatch["location_mode"], null),
      pay: null,
      ageIso: null,
    }),
  }
}

/** Intel role-row source → FeedCardData. Structural params (not the `ResultJob`
 *  component type) so this stays in the lib layer with no back-import. When a fit
 *  is known its `matched_skills` split the chips into ✓have / ✗missing exactly
 *  like the market card; otherwise skills render plain. The fit SLOT itself stays
 *  the surface's own <FitSlot> (it carries the anon "check fit" states the market
 *  card has no concept of) — passed to FeedCard as a `fit` node override. */
export function feedDataFromIntelJob(
  job: { id: string; title: string; skills: string[]; city: string | null; mode: string | null; ageMin: number | null },
  fit: { matched_skills: string[]; total_skills: number } | null,
  maxChips = 4,
): FeedCardData {
  const skills = job.skills ?? []
  let chips: FeedChip[]
  let extra: number
  let skillCount: { matched: number; total: number } | undefined
  if (fit) {
    const matchedSet = new Set(fit.matched_skills.map((s) => s.toLowerCase()))
    const matched = skills.filter((s) => matchedSet.has(s.toLowerCase()))
    const missing = skills.filter((s) => !matchedSet.has(s.toLowerCase()))
    ;({ chips, extra } = composeChips(matched, missing))
    skillCount = skillCountOf(matched, missing)
  } else {
    chips = skills.slice(0, maxChips).map((name) => ({ name }))
    extra = Math.max(0, skills.length - maxChips)
  }
  return {
    jobId: job.id,
    company: null, // the selected company is the pane context
    role: job.title,
    locations: [],
    location: job.city?.trim() || null,
    locationMode: normalizeMode((job.mode ?? null) as JobMatch["location_mode"], job.mode),
    sourceUrl: null,
    careerBand: null,
    seniority: null,
    minYears: null,
    maxYears: null,
    snippet: "",
    chips,
    extraChipCount: extra,
    skillCount,
    // ageMin (minutes) → an ISO the shared ageLabel understands (day-granular).
    ageIso: job.ageMin != null ? new Date(Date.now() - job.ageMin * 60_000).toISOString() : null,
    fit: null, // the surface passes its own <FitSlot> node (has anon "check fit" states)
    ...listingOf({}, {
      role: job.title,
      locations: [],
      location: job.city?.trim() || null,
      locationMode: normalizeMode((job.mode ?? null) as JobMatch["location_mode"], job.mode),
      pay: null,
      ageIso: job.ageMin != null ? new Date(Date.now() - job.ageMin * 60_000).toISOString() : null,
    }),
  }
}

type ListingJob = {
  seniority_level?: string | null
  employment_kind?: string | null
  listing_venue?: string | null
  min_years_experience?: number | null
  max_years_experience?: number | null
  stipend_low_inr?: number | null
  stipend_high_inr?: number | null
  duration_months?: number | null
  ppo?: boolean | null
  openings?: number | null
}

function listingOf(
  job: ListingJob,
  extra: {
    role: string
    locations: string[]
    location: string | null
    locationMode: string | null
    pay: PayView | null
    ageIso: string | null
  },
): Pick<FeedCardData, "logistics" | "listingVenue" | "isFresh"> {
  const venue = listingVenueOf(job.listing_venue)
  return {
    logistics: logisticsOf({
      role: extra.role,
      locations: extra.locations,
      location: extra.location,
      locationMode: extra.locationMode,
      seniority: job.seniority_level,
      employmentKind: job.employment_kind,
      listingVenue: venue,
      minYears: job.min_years_experience,
      maxYears: job.max_years_experience,
      pay: extra.pay,
      stipendLowInr: job.stipend_low_inr,
      stipendHighInr: job.stipend_high_inr,
      durationMonths: job.duration_months,
      ppo: job.ppo,
      openings: job.openings,
    }),
    listingVenue: venue,
    isFresh: isFreshAge(extra.ageIso),
  }
}
