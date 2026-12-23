/**
 * Typed API client for the Mirror FastAPI backend.
 * All server state should be fetched through this file.
 * Never call fetch() directly in components — use TanStack Query + these functions.
 */

import { getAnonSessionId } from "@/lib/anon-cv-stash"
import { appShell } from "@/lib/platform/app-shell"
import {
  LLM_REQUEST_TIMEOUT_MS,
  REQUEST_TIMEOUT_MS,
  defaultTransport,
  extractError,
  type ApiRequestInit,
} from "./transport"
import {
  type CVUploadInitial,
  type CVUploadPolledStatus,
  type CVUploadResultShape,
  CVUploadFailureBase,
  resolveCVUploadResult,
} from "./cv-upload-state"
import { preflightCVUploadFile } from "./cv-file-detect"
import type {
  LineKind,
  LineStatus,
  Order,
  OrderEffect,
  OrderPrice,
  OrderProposals,
  OrderRunResult,
  OrderState,
} from "./preflight/types"
import { ApiError } from "./api-error"
import { openVisitorLimit, visitorHeaders } from "./visitor-limit"
import { getTurnstileToken } from "./turnstile"
import type { AcquisitionAttribution } from "./attribution"
import {
  clearCVUploadPersistence,
  createCVUploadIdempotencyKey,
  persistCVUploadIdempotencyKey,
  persistCVUploadJob,
  readCVUploadIdempotencyKey,
  readCVUploadJob,
} from "./cv-upload-storage"
import {
  clearPendingCVUpload,
  readPendingCVUpload,
  stashPendingCVUpload,
} from "./cv-upload-queue"
import {
  jwtSub,
  resumableUploadSupported,
  uploadCVToStorage,
} from "./cv-resumable-upload"

const BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  process.env.NEXT_PUBLIC_API_URL ??
  ""

const { request, requestConditional, tryRefreshToken, forceLogout } = defaultTransport

export { request as backendRequest, REQUEST_TIMEOUT_MS, LLM_REQUEST_TIMEOUT_MS, type ApiRequestInit }

// ── Auth ──────────────────────────────────────────────────────────────────────

export interface AuthResponse {
  access_token: string | null
  refresh_token: string | null
  token_type: string
  requires_email_confirmation: boolean
  message: string | null
}

export interface PostSigninResponse {
  provider: string | null
  referral_attributed: boolean
  attribution_recorded: boolean
  linkedin_xp_granted: boolean
  linkedin_url_set: boolean
  partner_linked: boolean
}

export interface PostSigninRequestBody {
  provider?: string | null
  myro_ref?: string | null
  attribution?: AcquisitionAttribution | null
  is_new_signup?: boolean
  linkedin_vanity?: string | null
  linkedin_headline?: string | null
  linkedin_verified?: boolean | null
  /**
   * Partner SSO completion. Present when the sign-in landed from a partner
   * verification link. The backend re-checks that this account's email matches
   * the seat the partner named, so forwarding them proves nothing on its own —
   * signing in is the proof.
   */
  link_partner?: string | null
  partner_external_id?: string | null
}

export interface MagicLinkResponse {
  sent: boolean
  message: string
  retry_after_seconds?: number | null
}

/**
 * The partner consent screen. A partner's user whose email already has a Myro
 * account is sent here instead of being signed straight in — the account owner
 * approves the connection themselves. The token in the url names the seat; it
 * grants nothing on its own.
 */
export interface PartnerConnectContext {
  partner_name: string
  partner_slug: string
  external_id: string
  email_masked: string
  /**
   * The consent link lapsed, but the seat is real and still inside the recovery
   * window. Offer a fresh link — never the approve button; the server refuses
   * an approve on a lapsed token regardless.
   */
  expired: boolean
}

export interface PartnerConnectApproveResponse {
  linked: boolean
  message: string
}

export interface PartnerConnectEmailResponse {
  sent: boolean
  message: string
}

export const partnerConnect = {
  context: (token: string) =>
    request<PartnerConnectContext>(`/partner-connect/context?t=${encodeURIComponent(token)}`),
  approve: (accessToken: string, token: string) =>
    request<PartnerConnectApproveResponse>("/partner-connect/approve", {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify({ token }),
    }),
  emailLink: (token: string) =>
    request<PartnerConnectEmailResponse>("/partner-connect/email", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
}

export interface IntegrationRevokeResponse {
  provider: string
  revoked: boolean
  message: string
}

export interface ExtensionSessionResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_at: number | null
}

export const auth = {
  signup: (
    email: string,
    password: string,
    fullName?: string | null,
    myroRef?: string | null,
    attribution?: AcquisitionAttribution | null,
    redirectTo?: string | null,
  ) =>
    request<AuthResponse>("/auth/signup", {
      method: "POST",
      body: JSON.stringify({
        email,
        password,
        full_name: fullName,
        myro_ref: myroRef ?? null,
        attribution: attribution ?? null,
        redirect_to: redirectTo ?? null,
      }),
    }),
  login: (email: string, password: string) =>
    request<AuthResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  /** ADR-0006 — runs after Supabase returns the session. */
  postSignin: (token: string, body: PostSigninRequestBody) =>
    request<PostSigninResponse>("/auth/post-signin", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
      // keepalive: the auth callback fires this AFTER it has already redirected
      // to /home, so the page is navigating away. Without keepalive the browser
      // cancels the in-flight request on navigation and referral attribution
      // (SH7) + LinkedIn XP grant are silently lost. Body is tiny — well under
      // the 64KB keepalive ceiling.
      keepalive: true,
    }),
  magicLinkRequest: (email: string, redirectTo?: string | null) =>
    request<MagicLinkResponse>("/auth/magic-link-request", {
      method: "POST",
      body: JSON.stringify({ email, redirect_to: redirectTo ?? null }),
    }),
  revokeIntegration: (token: string, provider: "google" | "linkedin_oidc") =>
    request<IntegrationRevokeResponse>(`/auth/integrations/${provider}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Mint a fresh, independent Supabase session for the browser extension. */
  extensionSession: (token: string) =>
    request<ExtensionSessionResponse>("/auth/extension-session", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
}

// ── User ──────────────────────────────────────────────────────────────────────

/** What this person is aiming at — the ONE answer, computed by the backend.
 *
 *  Nine surfaces used to rebuild this from the raw columns below and five of
 *  them disagreed: two fell back to `target_roles`, Practice stopped at
 *  the single stored title, `/market` read `target_roles` alone, and the CV page
 *  answered "needs a target?" from whether the scoping key was empty — so
 *  someone whose scope was blank was told to pick a target their own Career
 *  Path page was showing them. Read this; never the raw columns. */
export interface Direction {
  /** Shown to humans. */
  titles: string[]
  /** What the matcher scopes on. Corpus families — the SAME strings as
   *  `titles` for anyone the role picker wrote. Never render these. */
  families: string[]
  primary_title: string | null
  /** The one answer to "does this person need a target?". Titles alone count. */
  is_set: boolean
  /** A role-targeted search will scope on something. */
  is_runnable: boolean
  /** What a search can honestly promise. `skills_only` must be SAID on the
   *  surface — the run matched on skills, not on their role. */
  scope_mode: "targeted" | "skills_only" | "none"
  /** One of the six bands, or null — legacy `any` is not a level. */
  level?: Exclude<TargetSeniority, "any"> | null
  /** What a direction still needs: the role, the level, or nothing. */
  missing?: "role" | "level" | null
}

export interface UserProfile {
  email: string
  full_name: string | null
  linkedin_url: string | null
  /** Read this instead of the four raw target fields below. */
  direction?: Direction | null
  target_roles: string[]
  target_role_titles?: string[]
  target_seniority?: "intern" | "entry" | "mid" | "senior" | "lead" | "executive" | "any" | null
  /** Null is not 0: most accounts have never said. */
  years_experience?: number | null
  target_career_band?: CareerBand | null
  explored_career_bands?: CareerBand[]
  target_locations: string[]
  deal_breakers: string[]
  cv_url: string | null
  ninja_name: string | null
  has_cv: boolean
  /** Latest baseline CV has had its skills confirmed. Decides which step the
   *  re-entry nudge names: 262 of 300 users with a CV and no target are stalled
   *  here, not at the direction step. */
  skills_confirmed?: boolean
  cv_readiness?: "ready" | "missing" | "processing" | "failed"
  cv_upload_job_id?: string | null
  cv_upload_error_code?: string | null
  myrology_unlocked?: boolean
  myrology_interested?: boolean
  accent_pref?: "signal" | "forge"
  /** Renamed CV section headings; an absent key reads as the default. */
  cv_section_titles?: Partial<Record<string, string>> | null
  /** A direction is set and no Match Run has landed for it. Carried here because
   *  `users.me` already reads the two columns it compares — asking /jobs/matches
   *  for the same fact would be a new round trip on the hottest authed path. */
  match_run_outstanding?: boolean
}

export interface ProfileUpdateResponse extends UserProfile {
  coins_earned: number
  new_coin_balance: number | null
}

export interface ProfileUpdate {
  full_name?: string | null
  linkedin_url?: string | null
  target_roles?: string[] | null
  /** Human titles — the canonical role write. Backend derives the
   *  `target_roles` cluster union; never send raw clusters alongside. */
  target_role_titles?: string[] | null
  target_seniority?: "intern" | "entry" | "mid" | "senior" | "lead" | "executive" | "any" | null
  explored_career_bands?: CareerBand[] | null
  target_locations?: string[] | null
  deal_breakers?: string[] | null
  /** Routed server-side to the authored-preference writer — there is no
   *  `lean` column to set. Sending `[]` clears; omitting preserves. */
  lean?: string[] | null
  myrology_interested?: boolean
  accent_pref?: "signal" | "forge"
  /** The whole map; the server normalises it. `{}` resets every heading. */
  cv_section_titles?: Partial<Record<string, string>>
}

export interface UserSkillItem {
  key: string
  display_name: string
  level: number
  proficiency_title: string
  description?: string | null   // Lightcast definition (skills.description); null until enriched
  evidence_text: string | null
}

export interface UserSkillsByDomain {
  by_domain: Record<string, UserSkillItem[]>    // L1 domain — for radar drill-down
  by_cluster: Record<string, UserSkillItem[]>   // L2 cluster — for CV page
}

export interface FollowedCompany {
  company_name: string
  created_at: string
}

export interface FollowedCompaniesResponse {
  companies: FollowedCompany[]
  total: number
}

/** One live opening on a company's public jobs page. */
export interface CompanyJobCard {
  job_id: string
  title: string
  location: string | null
  location_city: string | null
  location_country: string | null
  location_mode: string | null
  primary_skills: string[]
}

export interface CompanyJobsResponse {
  company_name: string
  total: number
  jobs: CompanyJobCard[]
  page: number
  page_size: number
  has_next: boolean
}

/** MYRO_MENTOR's seam. One endpoint, one voice, four surfaces — `surface`
 *  selects the task framing and which proposals are possible, never the
 *  personality. `proposed_diff` is null on every surface without an accept path,
 *  so a caller never has to guess whether a proposal is actionable. */
export type MentorSurface = "cv" | "skills" | "job_intent" | "prep"

export interface MentorConverseResponse {
  reply: string
  proposed_diff: IntentFilterDiff | null
}

export const mentor = {
  converse: (token: string, surface: MentorSurface, messages: IntentChatMessage[]) =>
    request<MentorConverseResponse>("/mentor/converse", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ surface, messages }),
    }),
}

/** The pre-flight order. ONE record behind two surfaces — the gate and the
 *  market bottom-sheet — so a change applied from the market is in the gate's
 *  brief without a reload. Both callers use `preflightKeys.order()`.
 *  See `lib/preflight/types.ts` and `backend/app/routers/preflight.py`. */
export const preflight = {
  order: (token: string) =>
    request<Order>("/preflight/order", { headers: { Authorization: `Bearer ${token}` } }),

  /** What the next run costs. Its own call because it is the slow half. */
  price: (token: string) =>
    request<OrderPrice>("/preflight/price", { headers: { Authorization: `Bearer ${token}` } }),

  /** Screen 1's one question, stored verbatim. */
  setSaid: (token: string, said: string) =>
    request<OrderState>("/preflight/order/said", {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ said }),
    }),

  /** yes / no / undo. A reword goes through `rewordLine` — the server stamps it
   *  `user_reworded` and counts it as yes. */
  answerLine: (token: string, lineId: string, status: LineStatus) =>
    request<OrderState>(`/preflight/order/lines/${encodeURIComponent(lineId)}`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ status }),
    }),

  rewordLine: (token: string, lineId: string, text: string) =>
    request<OrderState>(`/preflight/order/lines/${encodeURIComponent(lineId)}`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ text }),
    }),

  addLine: (
    token: string,
    /** `role_family` only on a `role` — the corpus family the picker resolved
     *  alongside the title, which is what makes `target_roles` refreshable. */
    input: { kind: LineKind; text: string; origin?: "preflight" | "market"; role_family?: string },
  ) =>
    request<OrderState>("/preflight/order/lines", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(input),
    }),

  /** Reverse one logged change. Restores the line's prior state whole. */
  undo: (token: string, entryId: string) =>
    request<OrderState>("/preflight/order/undo", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ entry_id: entryId }),
    }),

  /** Accept a proposal. The effects sent back are the ones the user saw. */
  apply: (token: string, effects: OrderEffect[], origin: "preflight" | "market" = "market") =>
    request<OrderState>("/preflight/order/apply", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ effects, origin }),
    }),

  /** Propose only — nothing lands until `apply`. One of the three inputs. */
  proposals: (
    token: string,
    input: { utterance?: string; topic?: string },
  ) =>
    request<OrderProposals>("/preflight/proposals", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(input),
      // The utterance goes through the mentor, so this is an LLM turn, not a
      // read. The default timeout is tuned for reads and cuts it off mid-think.
      timeoutMs: 45_000,
    }),

  /** Sign off and dispatch. The server drops unanswered lines before it
   *  projects the payload, so a client that forgets cannot widen the run.
   *
   *  Not a read: this projects the order onto the profile, rewrites the lean
   *  facts, charges, and dispatches. The 15s default is tuned for reads and cut
   *  it off mid-write — the user saw "Request timed out", pressed Run again, and
   *  was charged again. The server now refuses to charge twice inside its
   *  dedupe window; this stops the client abandoning a request that is working. */
  run: (token: string) =>
    request<OrderRunResult>("/preflight/run", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      timeoutMs: 45_000,
    }),
}

export interface Track {
  /** null on the profile track — track 1 has no row and never gets one. */
  id: number | null
  label: string
  role_titles: string[]
  position: number
  is_profile: boolean
}

export interface TracksState {
  tracks: Track[]
  can_open: boolean
  /** The next step, in words. Never a lock. */
  blocked_reason: string | null
  max_tracks: number
}

/**
 * The user's searches. `tracks[0]` is always the profile track — no row, no id
 * — so a caller never reads the profile and the table separately and stitches
 * them.
 *
 * `can_open` is false until the user has uploaded a CV, and
 * `blocked_reason` is the next step in words. Render the reason. Never a
 * padlock, never "Pro", never the word "locked" — there is a server-side test
 * asserting the string never contains it, and the UI must not say what the API
 * refuses to.
 */
export const tracks = {
  list: (token: string) =>
    request<TracksState>("/tracks", { headers: { Authorization: `Bearer ${token}` } }),

  /** 201, or 409 with the reason — the gate is re-checked at write time. */
  open: (token: string, input: { label: string; role_titles: string[] }) =>
    request<TracksState>("/tracks", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(input),
    }),
}

export interface TitleFilter {
  track_id: number | null
  positive: string[]
  negative: string[]
  seniority_boost: string[]
  direction_hash: string
  filter_hash: string
  source: "judge" | "user" | "fallback"
  model: string | null
  status: "ready" | "drafting" | "none"
}

export interface UpdateTitleFilterPayload {
  track_id?: number | null
  positive: string[]
  negative: string[]
  seniority_boost: string[]
}

export interface ActiveWorkItem {
  kind: string
  job_type: string
  title: string
  detail: string
  href: string
  done: number | null
  total: number | null
  latest: string | null
  ticket_id: string | null
}

export interface ActiveWorkResponse {
  items: ActiveWorkItem[]
}

export const users = {
  me: (token: string) =>
    request<UserProfile>("/users/me", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  activeWork: (token: string) =>
    request<ActiveWorkResponse>("/users/me/active-work", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  deleteAccount: (token: string) =>
    request<{ deleted: boolean }>("/users/me", {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  mySkills: (token: string) =>
    request<UserSkillsByDomain>("/users/me/skills", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  // The skills this user took off, each as Restore would bring it back.
  removedSkills: (token: string) =>
    request<UserSkillItem[]>("/users/me/skills/removed", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  // Drop a wrongly-extracted skill, or restore one. Recomputes the score, so the
  // response carries the new number rather than promising a later refresh.
  correctSkill: (token: string, skillKey: string, included: boolean) =>
    request<{ skill_key: string; included: boolean; total_score: number; skills_assessed: number }>(
      "/users/me/skills/correction",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ skill_key: skillKey, included }),
      },
    ),
  updateProfile: (token: string, data: ProfileUpdate) =>
    request<ProfileUpdateResponse>("/users/me/profile", {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(data),
    }),
  followedCompanies: (token: string) =>
    request<FollowedCompaniesResponse>("/users/me/following/companies", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  followCompany: (token: string, companyName: string) =>
    request<{ company_name: string }>("/users/me/following/companies", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ company_name: companyName }),
    }),
  unfollowCompany: (token: string, companyName: string) =>
    request<void>(`/users/me/following/companies/${encodeURIComponent(companyName)}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  updateNinjaName: (token: string, ninjaName: string) =>
    request<{ ninja_name: string }>("/profile/ninja-name", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ ninja_name: ninjaName }),
    }),
  /** `claimed` false means the name is still the slug we generated at signup,
   *  so the naming moment has something to offer. True means never ask again. */
  suggestNinjaName: (token: string) =>
    request<{ ninja_name: string; claimed: boolean }>("/profile/ninja-name/suggest", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  getTitleFilter: (token: string, trackId?: number | null) => {
    const qs = trackId != null ? `?track_id=${encodeURIComponent(String(trackId))}` : ""
    return request<TitleFilter>(`/users/me/title-filter${qs}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
  },
  updateTitleFilter: (token: string, payload: UpdateTitleFilterPayload) =>
    request<TitleFilter>("/users/me/title-filter", {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(payload),
    }),
  redraftTitleFilter: (token: string, trackId?: number | null) => {
    const qs = trackId != null ? `?track_id=${encodeURIComponent(String(trackId))}` : ""
    return request<{ queued: boolean; track_id: number | null }>(`/users/me/title-filter/redraft${qs}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    })
  },
}

// ── Notifications (Backlog #36 Slice 2) ─────────────────────────────────────

/** One inbox row. `read_at` null = unread. For 'fresh_matches', `job_id` is the
 *  top match carried in the ping and `match_count` how many landed. */
/** One subject in the bell (Notifications v2). `ids` are the stored rows behind
 *  it: empty for In progress, which is derived and never stored. */
export interface BellEntry {
  key: string
  kind: string
  title: string
  body: string | null
  action_url: string | null
  unread: boolean
  ids: number[]
  state: "processing" | "ready" | "failed" | null
  /** Several closed roles rolled into one entry: each role and where it leads. */
  items: { title: string; action_url: string | null }[]
  at: string
}

export interface BellPrefs {
  new_matches: boolean
  submit_reminders: boolean
}

export interface BellResponse {
  /** What changed for you, rolled up per subject. Counted in the badge. */
  new: BellEntry[]
  /** What you started and left. Derived on open; never counted. */
  in_progress: BellEntry[]
  unread_count: number
  prefs: BellPrefs
}

export const notifications = {
  /** Cheap badge poll — the bell reads this often; the inbox loads only on open. */
  unreadCount: (token: string) =>
    request<{ count: number }>("/notifications/unread-count", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  list: (token: string) =>
    request<BellResponse>("/notifications", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  prefs: (token: string) =>
    request<BellPrefs>("/notifications/prefs", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  savePrefs: (token: string, changes: Partial<BellPrefs>) =>
    request<BellPrefs>("/notifications/prefs", {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(changes),
    }),
  /** Mark specific notifications read, or all unread when `ids` is omitted. */
  markRead: (token: string, ids?: number[]) =>
    request<void>("/notifications/read", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(ids ? { ids } : {}),
    }),
}

// ── Trustworthy onboarding ──────────────────────────────────────────────────

/** Where the user is, DERIVED server-side from the journey's own facts — never a
 *  stored column. `experience` = nothing started · `result` = work in flight or
 *  done · `completed` = finished, belongs in the product. */
export type JourneyPosition = "experience" | "result" | "direction" | "completed"
export type TargetSeniority = "intern" | "entry" | "mid" | "senior" | "lead" | "executive" | "any"

export interface OnboardingState {
  user_id: string
  position: JourneyPosition
  entry_mode?: "uploaded_cv" | "description" | null
  upload_job_id?: string | null
  accepted_file_metadata?: { name: string; mime: string; size_bytes: number }
  generator_step: number
  generator_answers: Record<string, Record<string, unknown>>
  generated_draft?: string | null
  checklist_dismissed_at?: string | null
}

export interface OnboardingTarget {
  // Single role (back-compat) OR role_titles for multi-role chips (up to 5).
  // Provide one of the two; role_titles wins when present.
  role_title?: string
  role_titles?: string[]
  /** Canonical corpus family chosen with the rendered title. */
  role_family?: string
  role_families?: string[]
  // Optional for point-of-use "edit role" (issue #145): omit to keep the user's
  // existing seniority/location; the backend preserves them via save_target.
  seniority?: TargetSeniority
  /** Years in the craft — the quantity retrieval matches against an employer's
   *  "3+ years", where the band alone cannot (`mid` admits entry AND mid alike).
   *  Sending it marks the number `user`, which outranks every later CV parse.
   *  Omit on a role-only edit: the backend preserves it rather than resetting the
   *  number her matches depend on. */
  years_experience?: number
  location?: string
  // Plural form. `[]` is a real answer ("Anywhere"); omitting the field
  // means "leave my saved locations alone".
  locations?: string[]
  // The direction axis: what to rank away from and what to rank toward. Same
  // omitted-vs-empty rule as locations — `[]` clears, absent preserves.
  avoid?: string[]
  lean?: string[]
  /** The Career Bands chosen at the journey's first step. Same rule again:
   *  omitted preserves the stored answer, `[]` clears it back to the band Myro
   *  derives from the titles. Travels in THIS call because Direction asks five
   *  things and saves once. */
  career_bands?: CareerBand[]
  /** Direction final CTA only — Market role edits must omit this. */
  finish_onboarding?: boolean
}

/** Myro's current reading of what you want, and which halves are still a guess. */
export interface OnboardingDirection {
  avoid: string[]
  lean: string[]
  /** Halves gap-filled from Myro's reading rather than confirmed by the user. */
  proposed: Array<"lean">
}

/** Where the user stands on the skills their target roles actually ask for.
    A COUNT, not a percentage: the number it replaced divided by every skill the
    market had ever demanded, so clearing a whole skill moved it 0.3% and the
    user could never see their own work land. `total` 0 → render nothing. */
export interface CoreSkillStanding {
  taxonomy_key: string
  level: number
  evidence: "on_cv" | "proven" | "none"
  required_level: number
  clears: boolean
}

export interface RoleStanding {
  cleared: number
  total: number
  core: CoreSkillStanding[]
}

export interface RoleFamily {
  /** The identity. The L2 cluster the matcher scopes on, and what the person chooses. */
  family: string
  /** The cluster's most common job title. An EXAMPLE, never the name: twenty
   *  families share "Custom Software Engineer". */
  label: string
  open_count: number
  matched_skill_count: number
  /** What this cluster hires for, most characteristic first. */
  top_skills?: string[]
  /** Which of them the user's CV already covers — same sense as JobFeedItem. */
  matched_skills?: string[]
  /** A residual bucket ("Business Operations"). Offerable, never auto-proposed. */
  is_catch_all?: boolean
  /** The Career Bands this direction belongs to. Search is never band-scoped, so
   *  picking one from outside your chosen fields WIDENS them rather than being
   *  refused — that box is how half of the last fourteen finishers got here. */
  bands?: CareerBand[]
}

/** What `POST /onboarding/direction-read` proposes. Nothing is saved until the
 *  person confirms it with `saveTarget`. */
/** `GET /jobs/{id}/similar-open`: open roles like a gone one, best first for
 *  this person (their own list, then the freshest in the same family). */
export interface SimilarOpen {
  roles: { job_id: string; job_title: string; company_name: string; location: string }[]
  /** The gone role's domain: the `/market?cluster=` scope for "More like it". */
  cluster: string | null
}

export interface DirectionRead {
  baseline_version_id: number
  families: RoleFamily[]
  /** Read the way the score reads it; `null` when the CV does not say, and the card asks. */
  seniority: Exclude<TargetSeniority, "any"> | null
  /** The CV's city, only where the role is open. Empty searches everywhere. */
  locations: string[]
  /** One concrete thing from the CV the read rests on. May be empty. */
  reason: string
}

/** `?query=…&band=…&band=…` — repeated params, because a band is a closed
 *  vocabulary of four and each value round-trips as itself. */
function buildRoleFamilyQuery(query?: string, bands?: string[]): string {
  const params = new URLSearchParams()
  if (query) params.set("query", query)
  for (const band of bands ?? []) params.append("band", band)
  const search = params.toString()
  return search ? `?${search}` : ""
}

/** One of the four Career Bands, as the band step shows it.
 *
 *  `job_count` is live work in the band; `family_count` is how many directions
 *  the band holds under the same >= 25% rule that scopes the suggestions on the
 *  next screen. Both, because 234 jobs over 8 directions and 17,960 over 235 are
 *  not the same offer. `fit` orders the options server-side and is never
 *  rendered — a band is not a score. */
export interface CareerBandOption {
  band: CareerBand
  job_count: number
  family_count: number
  fit: number
  /** How many skills the CV holds. `null` = no CV to read, never 0. */
  cv_skill_count?: number | null
  /** How many of them a family in this band lists among the twelve it most
   *  demands. `0` is a finding ("none asked here"); `null` is no CV. */
  matched_count?: number | null
  /** The most widely asked of those, at most three. */
  matched_skills?: string[] | null
}

export interface RoleFamilyLocation {
  location: string
  open_count: number
  is_remote: boolean
}

export interface FirstSuccessChecklist {
  dismissed: boolean
  complete: boolean
  items: Array<{ id: string; label: string; href: string; done: boolean }>
}

export interface OnboardingProofSkill {
  taxonomy_key: string
  name: string
  level?: number
  /** Present on candidates awaiting confirmation — same ladder as UserSkillItem. */
  proficiency_title?: string
  evidence: string
}

/**
 * How far the user has actually GOT, which is not the same as what they are
 * looking at. The journey used to derive its step from its facts — skills
 * confirmed, target set — so the only way back was to erase a decision. This is
 * the ceiling a view cursor may move under; 0 means nothing is behind them yet.
 */
export type OnboardingReach = { furthest_step?: 0 | 1 | 2 }

export type OnboardingResult = OnboardingReach & (
  // journey_step is authored by the backend: CV analysis is step 1; Direction
  // (step 2) completes onboarding and lands on Market.
  | { kind: "full_result_processing"; target: OnboardingTarget; phase: string; journey_step?: 1 | 2 }
  | { kind: "first_role_saved"; job_id: string; title: string; company: string; tailor_href: string }
  | { kind: "onboarding_complete"; redirect_to: "/market"; journey_step?: 1 | 2 }
  | { kind: "awaiting_job_choice"; baseline_version_id: number; journey_step?: 1 | 2 }
  | { kind: "terminal_failure"; target: OnboardingTarget; error_code?: string; message?: string; xp_refunded: boolean }
  | {
      kind: "awaiting_skill_confirmation"
      baseline_version_id: number
      skills: OnboardingProofSkill[]
      journey_step?: 1 | 2
    }
  | {
      // A target must exist before Myro renders a score cohort.
      kind: "awaiting_target"
      baseline_version_id: number
      families: RoleFamily[]
      seniority: { value: TargetSeniority | null; years?: number; title?: string; source: "experience_years" | "title" | "unknown"; needs_choice: boolean }
      /** What they already chose, when arriving here from further along. Empty
       *  on the first visit — one shape, seeded the same way either way. */
      selected: {
        families: RoleFamily[]
        seniority: TargetSeniority | null
        /** The quantity behind the band — the number retrieval actually matches
         *  against an employer's "3+ years". `null` is "we could not read it",
         *  never zero: zero would make every "2+ years" listing ineligible. */
        years_experience: number | null
        /** Where the number above came from. `user` outranks any later CV parse,
         *  forever; `cv` is a reading she has not corrected yet; `null` means
         *  nothing has been read or set. */
        years_experience_source: "user" | "cv" | null
        locations: string[]
        /** Empty means NOBODY HAS BEEN ASKED — never "chose none". The step
         *  order below opens on the band only for the first of those. */
        career_bands: CareerBand[]
      }
      /** The four bands with their counts, best fit first. */
      bands: CareerBandOption[]
      /** What you're drawn to and away from. `avoid` is always your own words.
       *  `proposed` says when `lean` is Myro's reading of your CV instead — the
       *  step says so, so a guess is never shown as a decision. */
      direction: OnboardingDirection
      /** Claimed public identity. Required before Direction can complete. */
      ninja: { ninja_name: string; claimed: boolean }
      journey_step?: 1 | 2
    }
)

export const onboarding = {
  state: (token: string) => request<OnboardingState>("/onboarding/state", {
    headers: { Authorization: `Bearer ${token}` },
  }),
  saveExperience: (token: string, body: {
    entry_mode: "uploaded_cv"
    upload_job_id: string | null
    file_metadata: { name: string; mime: string; size_bytes: number }
  }) => request<void>("/onboarding/experience", {
    method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify(body),
  }),
  saveTarget: (token: string, body: OnboardingTarget) => request<void>("/onboarding/target", {
    method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify(body),
  }),
  /** The level alone, for a role already chosen. `any` is not a level. */
  saveLevel: (token: string, body: { seniority: Exclude<TargetSeniority, "any">; years_experience?: number }) =>
    request<void>("/onboarding/target/level", {
      method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify(body),
    }),
  /** Years alone, asked once on a Myro Supported job that states years. */
  saveYears: (token: string, years_experience: number) =>
    request<void>("/onboarding/target/years", {
      method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ years_experience }),
    }),
  resetTarget: (token: string) => request<void>("/onboarding/target", {
    method: "DELETE", headers: { Authorization: `Bearer ${token}` },
  }),
  roleStanding: (token: string) => request<RoleStanding>("/skills/role-standing", {
    headers: { Authorization: `Bearer ${token}` },
  }),
  /** The four bands, best fit first. Both counts are snapshot reads — the live
   *  equivalent is a 7-second scan of the jobs heap. */
  careerBands: (token: string) => request<CareerBandOption[]>("/roles/bands", {
    headers: { Authorization: `Bearer ${token}` },
  }),
  // `bands` narrows SUGGESTIONS only; the server ignores it whenever `query` is
  // present. Seven of the fourteen most recent people to finish Direction found
  // their family through search alone, so that box stays global.
  roleFamilies: (token: string, query?: string, bands?: string[]) => request<RoleFamily[]>(
    `/roles/families${buildRoleFamilyQuery(query, bands)}`,
    { headers: { Authorization: `Bearer ${token}` } },
  ),
  // family goes in the QUERY, never a path segment: real family names contain
  // slashes ("… (AI/ML)") and uvicorn unquotes %2F before routing, which split
  // the path and 404'd. See backend app/routers/roles.py.
  roleFamilyLocations: (token: string, family: string, query?: string) => request<RoleFamilyLocation[]>(`/roles/family-locations?family=${encodeURIComponent(family)}${query ? `&query=${encodeURIComponent(query)}` : ""}`, {
    headers: { Authorization: `Bearer ${token}` },
  }),
  /** `step` LOOKS BACK at completed ground only; the server ignores a value at
   *  or beyond the user's furthest, so it can never skip work. */
  result: (token: string, step?: number) => request<OnboardingResult>(
    step ? `/onboarding/result?step=${step}` : "/onboarding/result",
    { headers: { Authorization: `Bearer ${token}` } },
  ),
  /** Myro's read of the CV as a direction, confirmed in one tap. `null`: no
   *  honest read, so Direction opens on the wizard. A POST because the first read
   *  of a CV version spends a model call; later ones are the cached answer. */
  directionRead: (token: string) => request<DirectionRead | null>("/onboarding/direction-read", {
    method: "POST", headers: { Authorization: `Bearer ${token}` },
  }),
  saveAnswer: (token: string, step: number, answer: Record<string, unknown>) =>
    request<void>(`/onboarding/baseline/answers/${step}`, {
      method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ answer }),
    }),
  generateBaseline: (token: string) => request<{ draft: string; source_ids: string[] }>("/onboarding/baseline/generate", {
    method: "POST", headers: { Authorization: `Bearer ${token}` },
  }),
  saveDraft: (token: string, draft: string) => request<void>("/onboarding/baseline/draft", {
    method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ draft }),
  }),
  approveBaseline: (token: string, draft: string, idempotencyKey: string) => request<CVUploadResponse>("/onboarding/baseline/approve", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Idempotency-Key": idempotencyKey },
    body: JSON.stringify({ draft }),
  }),
  saveSkillOverrides: (token: string, baselineId: number, overrides: Array<{
    skill_id: number; action: "include" | "exclude"; evidence_text: string; source_location?: Record<string, unknown>
  }>) => request<{ status: "done"; total_score: number }>(`/onboarding/baseline/${baselineId}/skill-overrides`, {
    method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ overrides }),
  }),
  // Identify a skill by taxonomy_key (what every skill payload already carries)
  // or by skill_id. The key form means no caller has to pull the skill catalog.
  confirmSkills: (token: string, baselineId: number, overrides: Array<{
    skill_id?: number; taxonomy_key?: string
    action: "include" | "exclude"; evidence_text?: string; source_location?: Record<string, unknown>
  }>) => request<
    // `result` is the next step, already assembled — produced by the same
    // `get_result` the screen reads, so there is one definition of what comes
    // next. Seed the cache with it instead of re-asking: measured on prod
    // 2026-08-04, confirming took 8.4s and the refetch that discarded this
    // answer took another 8.2s, for one button press.
    { status: "confirmed"; next: "job_choice" | "target" | "shortlist_processing"; result: OnboardingResult }
  >(`/onboarding/baseline/${baselineId}/confirm-skills`, {
    method: "POST", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ overrides }),
  }),
  acceptFirstJob: (token: string, jobId: string) => request<{
    kind: "first_role_saved"
    job_id: string
    title: string
    company: string
    tailor_href: string
  }>("/onboarding/first-job", {
    method: "POST", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ job_id: jobId }),
  }),
  dismissChecklist: (token: string) => request<void>("/onboarding/checklist/dismiss", {
    method: "POST", headers: { Authorization: `Bearer ${token}` },
  }),
  checklist: (token: string) => request<FirstSuccessChecklist>("/onboarding/checklist", {
    headers: { Authorization: `Bearer ${token}` },
  }),
  startOver: (token: string) => request<void>("/onboarding/start-over", {
    method: "POST", headers: { Authorization: `Bearer ${token}` },
  }),
}

// ── Public profile (Shareability v1) ──────────────────────────────────────────

export interface PublicProfile {
  ninja_name: string
  mirror_score: number | null
  domain_scores: Record<string, number> | null
  tier_label: string | null
  tracker_count: number
}

export interface JobOverlapRow {
  job_id: string
  role: string | null
  company_name: string | null
  viewer_match_pct: number | null
  owner_match_pct: number | null
  viewer_status: string | null
  owner_status: string | null
}

export interface JobOverlapResponse {
  rows: JobOverlapRow[]
}

export const profile = {
  public: (ninjaName: string) =>
    request<PublicProfile>(`/profile/${encodeURIComponent(ninjaName)}`),
  overlap: (ninjaName: string, token: string) =>
    request<JobOverlapResponse>(`/profile/${encodeURIComponent(ninjaName)}/overlap`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
}

// ── CV ────────────────────────────────────────────────────────────────────────

/** ADR-0004 — POST /cv/upload returns a discriminated union (see cv-upload-state). */
export type CVUploadResponse = CVUploadInitial
export type CVUploadStatusResponse = CVUploadPolledStatus
export type CVUploadResult = CVUploadResultShape
export const CVUploadFailure = CVUploadFailureBase


export interface CVEducationItem {
  institution: string
  degree: string
  dates: string
  grade: string
  location: string
  bullets?: string[]
}

export interface CVExperienceItem {
  company: string
  role: string
  dates: string
  location: string
  bullets: string[]
}

export interface CVProjectItem {
  name: string
  dates: string
  bullets: string[]
}

export interface CVContact {
  name: string
  title: string
  email: string
  phone: string
  location: string
  linkedin: string
}

export interface CVStructured {
  /** Printed CV identity. Optional only for legacy rows created before 2026-06-19. */
  contact?: CVContact
  summary: string | null
  education: CVEducationItem[]
  experience: CVExperienceItem[]
  projects: CVProjectItem[]
  skills_line: string | null
  achievements?: string[]
  certs: string[]
}

export interface MasterSaveResponse {
  baseline_id: number
  user_version_number: number
  recompute_pending: boolean
}

export interface MasterRevision {
  id: number
  revision_number: number
  created_at: string
  cv_structured: CVStructured
}

/** One entry in the Delta-4 version history — a CV the user APPLIED with. */
export interface AppliedVersion {
  id: string
  job_id: string | null
  cv_version_id: number | null
  cv_snapshot: {
    text?: string
    title?: string
    company?: string
    score?: number
    bullets?: number
    words?: number
    structured?: CVStructured
    hidden?: string[]
  }
  applied_url: string | null
  submitted_at: string | null
}

export type CVVersionKind = "baseline_upload" | "deterministic" | "polished" | "edited"

export interface CVVersion {
  id: number
  user_version_number: number
  kind: CVVersionKind
  job_id: string | null
  parent_version_id: number | null
  baseline_version_id: number | null
  title: string | null
  hidden_items: string[]
  edited_items: Record<string, string>
  cv_structured?: CVStructured | null
  body_text: string
  polished_text: string | null
  ai_polished: boolean
  created_at: string
  job_title: string | null
  company_name: string | null
  footer_mark_hidden: boolean
  section_order?: string[] | null
}

export interface SkillEditRequest {
  skill_key: string
  new_text: string
  section_hint?: string
  item_index?: number
  bullet_index?: number
}

export interface SkillEditCandidate {
  section: string
  item_index: number
  bullet_index: number
  text: string
  label: string
}

export interface SkillEditResponse {
  baseline_id: number
  user_version_number: number
  body_text: string
  title: string
  dropped_skill_keys: string[]
  recompute_pending: boolean
  conflict?: false
}

export interface SkillEditConflictDetail {
  code: "multi_match"
  skill_key: string
  candidates: SkillEditCandidate[]
}

export type SkillEditConflict = SkillEditConflictDetail & { conflict: true }

export interface CVUploadFallbackSubmissionRequest {
  attempts: number
  reason_code: string
  last_error?: string
  file_name?: string
  file_mime?: string
  file_size_bytes?: number
  route?: string
  assignment_deadline?: string
}

export interface CVUploadFallbackSubmissionResponse {
  ticket_id: string
  support_token: string
  alternate_submission_url: string
  sla_hours: number
}

export interface RewriteBulletResponse {
  mode: "rewrite" | "question" | "suggest_metric" | "error"
  rewritten_text?: string | null
  question?: string | null
  rationale?: string | null
  // A real number found in the user's own stories (suggest_metric) — offered with
  // provenance so they confirm before it lands, never invented, never silent.
  candidate_value?: string | null
  candidate_source?: string | null
  // Internal grounding record — not shown on the card (grounding is method, not
  // the user's concern).
  citations?: string[]
}

export interface RewriteVariant {
  angle: "metric" | "impact" | "scope" | "weave"
  label: string
  text: string
  // Plain candidate-facing reason this framing is strong ("leads with the 40% result").
  why?: string
}

// Recommended + alternates rewrite: framings of the same real facts, strongest-first
// (variants[0] = the Mentor's recommendation).
export interface RewriteVariantsResponse {
  mode: "variants" | "question" | "suggest_metric" | "error"
  variants: RewriteVariant[]
  question?: string | null
  rationale?: string | null
  candidate_value?: string | null
  candidate_source?: string | null
  citations?: string[]
}

// Skills-section refresh — keep the CV SKILLS line current with the living skill
// graph, primary-first. FREE + stateless; the kept line is applied into the
// living-master autosave draft (no new baseline, no charge).
export interface SkillsRefreshAdded { display_name: string; reason: string }
export interface SkillsRefreshResponse {
  primary: string[]
  secondary: string[]
  added: SkillsRefreshAdded[]
  proposed_skills_line: string
  changed: boolean
  job_title?: string | null
}

// Gap-driven rewrite session (Tailor Order Gaps). The plan endpoint
// classifies each job-skill gap and returns the honest session: surface a latent
// skill onto its host bullet, route an absent one to practice, surface a shallow one
// ONE level (capped), and the flywheel upgrade when practice out-paced the CV.
export interface GapSkillRef { skill: string; display_name: string }
export interface HostBulletCard {
  order: number
  section: string
  item_index: number
  bullet_index: number
  bullet_text: string
  skills: GapSkillRef[]
  jd_excerpts?: string[]
}
export interface GapHostBullet {
  section: string
  item_index: number
  bullet_index: number
  bullet_text: string
}
export interface BelowLevelCard {
  order: number
  skill: string
  display_name: string
  current_level: number
  required_level: number
  surface_to: number
  is_primary: boolean
  // Located host bullet when the skill's evidence can be surfaced one notch;
  // null → practice-only (earn the level in a Prep room, flywheel surfaces it later).
  host: GapHostBullet | null
  /** Highest level /practice can actually serve. 0 → do not offer practice. */
  ladder_max_level: number
  jd_excerpts?: string[]
}
export interface AbsentSkill {
  skill: string
  display_name: string
  is_primary: boolean
  required_level: number
  /** Highest level /practice can actually serve. 0 → do not offer practice. */
  ladder_max_level: number
}
export interface UpgradeOffer {
  skill: string
  display_name: string
  from_level: number
  to_level: number
  // Located host bullet when CV evidence exists → claim it one-tap in the closing
  // panel; null → no evidence on the CV yet, the offer routes to practice instead.
  host: GapHostBullet | null
  /** Highest level /practice can actually serve. 0 → do not offer practice. */
  ladder_max_level: number
}
export interface GapPlanResponse {
  job_id: string
  job_title: string
  company: string | null
  job_description?: string | null
  host_bullet_cards: HostBulletCard[]
  below_level_cards: BelowLevelCard[]
  absent_skills: AbsentSkill[]
  upgrade_offers: UpgradeOffer[]
  total_actionable: number
  shown: number
  remaining: number
}

// Career Story Reservoir — the comprehensive profile built from the user's dump
// (old CVs, LinkedIn export, notes): roles → STAR stories → canonical pointers.
export interface CareerStoryMetric { value: string; what: string }
/** One way an achievement has been written; the canonical one leads. */
export interface Phrasing {
  id: string
  text: string
  is_canonical: boolean
}
export interface CareerStory {
  id: string
  kind: "project" | "achievement" | "accolade" | "education" | "research" | "other"
  title: string
  narrative: Partial<Record<"situation" | "task" | "action" | "result", string>>
  metrics: CareerStoryMetric[]
  skills: string[]
  status: "active" | "archived"
  /** Canonical CV line projected from this story ("" when none yet). */
  pointer: string
  variant_count: number
  /** Every phrasing of it, canonical first. */
  phrasings: Phrasing[]
}
export interface CareerProfileRole {
  id: string
  company: string
  title: string
  location: string
  date_label: string
  kind: "work" | "education" | "leadership" | "volunteer" | "other"
  stories: CareerStory[]
}
/** One bullet's open question. The SAME object the job room asks when a job
 *  needs that bullet (#13 L3) — answering in either place improves the one
 *  story, so it is never asked twice. */
export interface StoryQuestion {
  story_id: string
  title: string
  role_label: string
  pointer: string
  /** "number" = no figure anywhere; "substance" = never actually told. */
  kinds: ("number" | "substance")[]
  /** What is missing, in the user's terms. */
  missing: string[]
  prompt: string
}
export interface CareerProfile {
  roles: CareerProfileRole[]
  /** Role-less stories: accolades, olympiads, competitions. */
  highlights: CareerStory[]
  competencies: string[]
  story_count: number
  /** Dumped files still being read — poll while > 0. */
  pending_inflows: number
  /** The standing completion queue, capped; `questions_total` is the real count. */
  questions: StoryQuestion[]
  questions_total: number
  /** Bullets the user said have no number to give — ADR-0016 forbids inventing one. */
  questions_set_aside: number
  /** The two asks OVERLAP — a bullet can be missing both — so never derive one
   *  of these from the other and the total. */
  missing_number: number
  missing_story: number
}
/** The default /cv view's poll while Myro brings a returning user forward.
 *  Myro does not backfill: a CV uploaded before a capability existed is banked
 *  the first time its owner opens their CV, and this is what lets that say so. */
export interface ReservoirStatus {
  /** Inflows still being read. > 0 means a spinner is honest. */
  pending: number
  /** A CV finished landing in the last 24h — its questions are worth showing
   *  even though nothing is in flight any more. This is what survives a reload. */
  banked_recently: boolean
}
export interface ReviewStory {
  id: string
  title: string
  role_label: string
  pointer: string
  variant_count: number
}
/** A pair the judge could not settle alone — the user rules (ADR-0023). */
export interface StoryPair {
  story_a: string
  story_b: string
  a: ReviewStory
  b: ReviewStory
}
export interface FoldReceipt {
  story_a: string
  story_b: string
  kept: string
  merged: string
  when: string
}
export interface ReviewView {
  story_pairs: StoryPair[]
  role_pairs: MergeSuggestion[]
  merged_for_you: FoldReceipt[]
  you_decided: number
  tidied_roles: number
}
export interface MergeSuggestion {
  role_a: string
  role_b: string
  a_label: string
  b_label: string
}
export interface CareerIngestResponse {
  entries: { id: string; filename: string | null; kind: string; chars: number }[]
  skipped: { filename: string; reason: string }[]
  /** LinkedIn connections found in the dump, saved for warm intros (undoable). */
  connections_saved: number
}
export interface CareerProjectResponse {
  version_id: number
  included: number
  parked: number
}

/** Lane C — the JD-interview coverage panel. */
export type CoverageStatus = "covered" | "weak" | "gap"
export interface CoverageRow {
  requirement: string
  status: CoverageStatus
  story_id: string | null
  story_title: string
  story_pointer: string
  source?: "story" | "cv"
}
export interface JDCoverageResponse {
  requirements: CoverageRow[]
  covered: number
  weak: number
  gap: number
  /** Served from the per-(user, job) cache — requirements stay stable per job. */
  cached: boolean
  computed_at: string
  /** The company posted only a title: what it most likely asks, written by
   *  Myro from the role's postings that carry a description. Null otherwise. */
  inferred_description?: string | null
  /** Postings it was read from (0 = the title alone), and how many are the company's own. */
  inferred_from?: number
  inferred_same_company?: number
}

// ── Tailor with Mentor weave (Lane C v2, grill locks 2026-07-16) ──────────────

/** A mined candidate answer for one interview ask — the user's OWN story or an
 *  on-CV line, never invented (grounded by construction). */
export interface WeaveOption {
  kind: "story" | "cv"
  label: string
  detail: string
  story_id: string | null
  /** What this story's bullet is still missing — the same ask the Stories
   *  completion queue carries (#13 L3). Empty when it already stands alone. */
  asks: string[]
  proven?: boolean
  /** Pre-selected by Mentor as the strongest single option or complementary mix. */
  recommended?: boolean
}
export interface WeaveQuestion {
  requirement: string
  status: "weak" | "gap"
  options: WeaveOption[]
}
/** A claim on the CV only its owner can settle (was the $2M+ signed? whose
 *  €500K+ target?) — asked once, kept in the career profile (`cv_claims`). */
export interface WeaveClaim {
  key: string
  kind: "deal" | "target" | "built" | "move"
  subject: string
  company: string
  line: string
  question: string
  options: { id: string; label: string }[]
}
export interface WeaveInterviewResponse {
  questions: WeaveQuestion[]
  claims?: WeaveClaim[]
  requirements_total: number
  unproven: number
}
export interface WeaveAnswerResponse {
  /** ONE pointed probe back on a thin answer — nothing banked yet. */
  follow_up: string | null
  entry_id: string | null
}
export interface WeaveBullet {
  text: string
  /** The old CV lines this line was reworked from (provenance). */
  from_lines: string[]
  story_titles: string[]
  used_answer: boolean
}
export interface WeaveRole {
  role_index: number
  section?: "experience" | "projects"
  section_index?: number | null
  role: string
  company: string
  changed: boolean
  /** Honesty guard rejected the rework — original lines kept. */
  guarded: boolean
  /** What a Take does: "trim" drops lines without rewording any; "rewrite"
   *  changes wording. "none" never reaches a card. */
  edit_kind?: "none" | "trim" | "rewrite"
  why: string
  bullets: WeaveBullet[]
  dropped_lines: string[]
}
export interface WeaveProposal {
  fingerprint: string
  scope_key?: string
  summary: string | null
  skills_line: string | null
  /** The one reason this job's hiring manager would pass, and the honest answer. */
  doubt?: string
  pitch?: string
  roles: WeaveRole[]
  changed_roles: number
  requirements_total: number
  asks_unproven: number
  computed_at: string
}
export interface WeaveRunResponse {
  proposal: WeaveProposal
  cached: boolean
  /** The master changed since this draft — apply would 409; offer a re-run. */
  stale: boolean
  /** Coins this run charged: the job's pass price when it opened one, else 0. */
  cost: number
  new_coin_balance: number | null
}
export interface WeaveGetResponse {
  purchased: boolean
  proposal: WeaveProposal | null
  stale: boolean
  /** At least one Keep/Take has written the working draft. */
  applied?: boolean
  accepted_roles?: number[]
  decided_roles?: number[]
  /** The summary / skills-line card has had its Keep or Take. */
  extras_decided?: boolean
  extras_accepted?: boolean
  /** A run for this job is working now (`lib/run-wait.ts`). */
  weaving?: boolean
}

/** One remembered fact in the user_memory store (authored or distilled). */
export type MemoryKind =
  | "aspiration" | "constraint" | "habit" | "preference"
  | "salary" | "work_mode" | "target_company" | "note"
export interface MemoryFact {
  id: string
  kind: MemoryKind
  text: string
  source: "authored" | "distilled"
  status: "active" | "dismissed"
  created_at: string
}

/** Token-scoped CRUD over what Myro remembers (the Memory panel on /cv). */
export const memory = {
  list: (token: string) =>
    request<{ facts: MemoryFact[] }>("/memory", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  add: (token: string, kind: MemoryKind, text: string) =>
    request<MemoryFact>("/memory", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ kind, text }),
    }),
  update: (token: string, id: string, patch: { text?: string; status?: "active" | "dismissed" }) =>
    request<MemoryFact>(`/memory/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(patch),
    }),
  remove: (token: string, id: string) =>
    request<void>(`/memory/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** The persona canvas — "What Myro knows about you" (Lane B). */
  persona: (token: string) =>
    request<PersonaResponse>("/memory/persona", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Edit a canvas paragraph. Edits are law: the paragraph becomes the user's
   *  words, pinned, and survives every regeneration. */
  personaEdit: (token: string, paragraphId: string, patch: { text?: string; pinned?: boolean }) =>
    request<PersonaParagraph>(`/memory/persona/paragraphs/${encodeURIComponent(paragraphId)}`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(patch),
    }),
  personaRefresh: (token: string) =>
    request<{ scheduled: boolean }>("/memory/persona/refresh", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
}

/** Career Profile — the recruiter/logistics fact-layer (comp / notice / quota /
 *  targets / reporting line / availability / experience splits). Captured once,
 *  reused: extension ATS auto-fill + persona/Prep/₹99 surfacing. All optional —
 *  capture is progressive. Numeric keys are typed so the extension fills clean
 *  values, not parsed prose. */
export interface CareerProfileData {
  total_experience_years?: number | null
  bd_experience_years?: number | null
  it_services_years?: number | null
  gcc_bd_years?: number | null
  current_ctc_fixed_lpa?: number | null
  current_ctc_variable_lpa?: number | null
  expected_ctc_lpa?: number | null
  notice_period_days?: number | null
  current_location?: string | null
  open_to_relocate?: boolean | null
  interview_availability?: string | null
  sales_target?: string | null
  target_achievement?: string | null
  new_logos_last_year?: number | null
  reporting_manager?: string | null
  reason_for_change?: string | null
  notes?: string | null
}
export interface CareerProfileResponse {
  profile: CareerProfileData
  updated_at: string | null
  /** Reservoir-derived pre-fill the user hasn't confirmed yet (S2). */
  suggested?: CareerProfileData | null
}

/** Token-scoped read/write of the caller's Career Profile. */
export const careerProfile = {
  get: (token: string) =>
    request<CareerProfileResponse>("/career-profile", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** PATCH semantics: supplied keys merge, absent keys untouched, explicit null
   *  clears a key. */
  update: (token: string, profile: Partial<CareerProfileData>) =>
    request<CareerProfileResponse>("/career-profile", {
      method: "PATCH",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ profile }),
    }),
}

/** Persona canvas (Lane B) — one living document in three movements. */
export type PersonaMovement = "past" | "present" | "future"
export interface PersonaParagraph {
  id: string
  movement: PersonaMovement
  text: string
  author: "myro" | "user"
  pinned: boolean
  /** Resolved signal lines this paragraph draws on — the visible trace. */
  grounds: string[]
}
export interface PersonaTimelineRole {
  company: string
  title: string
  date_label: string
  started_on: string | null
}
export interface PersonaResponse {
  status: "ready" | "pending"
  paragraphs: PersonaParagraph[]
  generated_at: string | null
  timeline: PersonaTimelineRole[]
  cosmos: "none" | "on_file"
}

export const cv = {
  structured: (token: string) =>
    request<CVStructured>("/cv/structured", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  // PR-3 living-master autosave. Cheap mutate (no LLM, no XP). Server snapshots
  // prior content to history, then async re-tags → recompute_finished_at (SE17).
  saveMaster: (token: string, structured: CVStructured) =>
    request<MasterSaveResponse>("/cv/master", {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(structured),
    }),
  // Propose a current, primary-first SKILLS section from the living skill graph.
  // FREE + read-only; pass jobId to lead with that job's required skills.
  skillsRefresh: (token: string, jobId?: string | null, skillKey?: string | null) =>
    request<SkillsRefreshResponse>("/cv/skills-refresh", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ job_id: jobId ?? null, skill_key: skillKey ?? null }),
    }),
  masterRevisions: (token: string) =>
    request<{ revisions: MasterRevision[] }>("/cv/master/revisions", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  restoreMasterRevision: (token: string, revisionId: number) =>
    request<MasterSaveResponse>(`/cv/master/revisions/${revisionId}/restore`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  requestUploadFallback: (
    token: string,
    body: CVUploadFallbackSubmissionRequest,
  ) =>
    request<CVUploadFallbackSubmissionResponse>("/cv/upload/fallback", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  versions: {
    list: (token: string, jobId?: string | null) => {
      const q = jobId ? `?job_id=${encodeURIComponent(jobId)}` : ""
      return request<{ versions: CVVersion[] }>(`/cv/versions${q}`, {
        headers: { Authorization: `Bearer ${token}` },
      })
    },
    create: (token: string, jobId: string, hiddenItems: string[], title?: string, sectionOrder?: string[]) =>
      request<CVVersion>("/cv/versions", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          job_id: jobId, hidden_items: hiddenItems, title,
          section_order: sectionOrder ?? null,
        }),
      }),
    edit: (
      token: string,
      versionId: number,
      editedItems: Record<string, string>,
      title?: string,
    ) =>
      request<CVVersion>(`/cv/versions/${versionId}/edit`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ edited_items: editedItems, title }),
    }),
    structuredEdit: (
      token: string,
      versionId: number,
      structured: CVStructured,
      title?: string,
    ) =>
      request<CVVersion>(`/cv/versions/${versionId}/structured`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ cv: structured, title }),
      }),
    // Toggle the Myro footer mark on a CV Version (certified ⇄ un-certified).
    setFooterMark: (token: string, versionId: number, hidden: boolean) =>
      request<CVVersion>(`/cv/versions/${versionId}/footer-mark`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ hidden }),
      }),
    // Option C auto-save: persist the job projection (shown bullets) in place on
    // the deterministic working draft — no new snapshot row, no Save button.
    updateHiddenItems: (
      token: string,
      versionId: number,
      hiddenItems: string[],
      sectionOrder?: string[] | null,
    ) =>
      request<CVVersion>(`/cv/versions/${versionId}/hidden-items`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          hidden_items: hiddenItems,
          section_order: sectionOrder ?? null,
        }),
      }),
    // `phrasing` names the ONE line this patch reworded. The master's wording does
    // not move (JD phrasing is job-scoped), so the reservoir keeps the new text as
    // an alternate — a reword is often where the user remembers real work.
    patchJobDraft: (
      token: string,
      versionId: number,
      structured: CVStructured,
      phrasing?: { old_text: string; new_text: string },
    ) =>
      request<CVVersion>(`/cv/versions/${versionId}/job-draft`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ cv_structured: structured, phrasing: phrasing ?? null }),
      }),
    // Delta-4 promote: the applied CV's shape becomes the living master, so it
    // persists + seeds every future tailoring (project_living_cv_delta4).
    promoteMaster: (token: string, hiddenItems: string[]) =>
      request<CVVersion>(`/cv/versions/promote-master`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ hidden_items: hiddenItems }),
      }),
    // Delta-4 restore: make a past applied CV the living master again.
    restoreMaster: (token: string, body: { cv: CVStructured; hidden_items: string[] }) =>
      request<CVVersion>(`/cv/versions/restore-master`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify(body),
      }),
  },
  skillEdit: async (
    token: string,
    body: SkillEditRequest,
  ): Promise<SkillEditResponse | SkillEditConflict> => {
    const res = await fetch(`${BASE}/cv/skill-edit`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
    if (res.status === 409) {
      const payload = await res.json().catch(() => ({})) as { detail?: unknown }
      const detail = payload.detail
      if (detail && typeof detail === "object" && "candidates" in detail) {
        return { conflict: true, ...(detail as SkillEditConflictDetail) }
      }
      throw new Error(typeof detail === "string" ? detail : "CV no longer matches that skill — refresh.")
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }))
      throw new Error(extractError(err, res.status))
    }
    return res.json() as Promise<SkillEditResponse>
  },
  recomputeStatus: (token: string, baselineId: number) =>
    request<{ baseline_id: number; recompute_finished_at: string | null }>(
      `/cv/skill-edit/recompute-status/${baselineId}`,
      { headers: { Authorization: `Bearer ${token}` } },
    ),
  // Per-bullet Mentor rewrite (suggest = stateless proposal / no-fab question).
  rewriteBullet: (
    token: string,
    body: { bullet: string; role?: string | null; missing_keywords: string[]; metric?: string | null; allow_no_metric?: boolean },
  ) =>
    request<RewriteBulletResponse>("/cv/rewrite-bullet", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  /** SSE path for the streamed bullet rewrite (ADR-0009). POST body = the same
   * shape as rewriteBullet; fed to useStreamingText.start(path, token, onDone, body).
   * Tokens are the rewritten text; the terminal `done` frame carries
   * {mode, question?, rationale?, citations?}. */
  rewriteBulletStreamPath: "/cv/rewrite-bullet/stream",
  // Recommended + alternates rewrite (strongest-first), or the no-fab question /
  // reservoir-number offer. intent="weave" (Surface-skill fixes) = one minimal
  // keyword-insertion edit instead of the reframe. Strong writer floor server-side —
  // output is finished CV lines, never streamed reasoning.
  rewriteBulletVariants: (
    token: string,
    body: {
      bullet: string
      role?: string | null
      missing_keywords: string[]
      metric?: string | null
      allow_no_metric?: boolean
      /** The fix kind that opened this rewrite. Without it the server runs an
       *  open-ended "make it stronger" and a `Cut "leverage"` can come back
       *  still saying leverage. */
      intent?: "weave" | "cut" | "verb" | "dedupe"
      /** The exact phrases the row promised to remove, verbatim from the line. */
      target_phrases?: string[]
      /** The job whose CV this line is on (DECISIONS ENG8). */
      job_id?: string
    },
  ) =>
    request<RewriteVariantsResponse>("/cv/rewrite-bullet/variants", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  // Plan the gap-driven session for a job: classify each gap → cards. Stateless,
  // free, writes nothing; accepts go through rewriteBullet/rewriteApply above.
  gapPlan: (token: string, jobId: string) =>
    request<GapPlanResponse>(`/cv/${jobId}/gap-plan`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  // Freeze the submitted CV against a job on Apply (CVJT1 immutable attempt).
  applySnapshot: (
    token: string,
    body: { job_id: string; cv_snapshot: Record<string, unknown>; cv_version_id?: number | null; applied_url?: string | null },
  ) =>
    request<{ id: string; submitted_at: string | null }>("/cv/apply-snapshot", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  /** Delta-4 version history: every CV the user applied with, newest first. */
  appliedVersions: (token: string) =>
    request<{ versions: AppliedVersion[] }>("/cv/apply-snapshots", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Career Story Reservoir — dump in, comprehensive profile out, project per job. */
  career: {
    profile: (token: string) =>
      request<CareerProfile>("/cv/reservoir/profile", {
        headers: { Authorization: `Bearer ${token}` },
      }),
    /** Three columns, polled from the default /cv view while an ingest runs.
     *  Deliberately NOT `profile` — that read loads every role, story and
     *  pointer, and polling it from the busiest authed page every four seconds
     *  would undo the read-path budget it was written to respect. */
    reservoirStatus: (token: string) =>
      request<ReservoirStatus>("/cv/reservoir/status", {
        headers: { Authorization: `Bearer ${token}` },
      }),
    /** Multipart by design (files) — bypasses request()'s forced JSON header. */
    ingest: async (token: string, files: File[], text?: string): Promise<CareerIngestResponse> => {
      const form = new FormData()
      for (const f of files) form.append("files", f)
      if (text && text.trim()) form.append("text", text)
      const res = await fetch(`${BASE}/cv/reservoir/ingest`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}`, Accept: "application/json" },
        body: form,
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({ detail: res.statusText }))
        throw new ApiError(extractError(body, res.status), { status: res.status, kind: "http" })
      }
      return res.json() as Promise<CareerIngestResponse>
    },
    /** The Stories review space: what Myro cannot settle alone, plus what it
     *  already merged for you (each undoable). */
    review: (token: string) =>
      request<ReviewView>("/cv/reservoir/review", {
        headers: { Authorization: `Bearer ${token}` },
      }),
    storyVerdict: (token: string, storyA: string, storyB: string, verdict: "merged" | "keep_separate") =>
      request<{ verdict: string }>("/cv/reservoir/review/stories", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ story_a: storyA, story_b: storyB, verdict }),
      }),
    /** Answer one bullet's completion question. `final` skips the single probe.
     *  A `follow_up` back means nothing was banked yet. */
    answerStory: (token: string, storyId: string, answer: string, final = false) =>
      request<{ follow_up: string | null; entry_id: string | null }>(
        `/cv/reservoir/stories/${encodeURIComponent(storyId)}/answer`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: JSON.stringify({ answer, final }),
        },
      ),
    /** "No number to give" — some work genuinely has none, and Myro may not
     *  invent it (ADR-0016), so the queue has to be finishable. */
    setAsideStory: (token: string, storyId: string, aside = true) =>
      request<{ aside: boolean }>(
        `/cv/reservoir/stories/${encodeURIComponent(storyId)}/set-aside`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: JSON.stringify({ aside }),
        },
      ),
    reopenQuestions: (token: string) =>
      request<{ reopened: number }>("/cv/reservoir/questions/reopen", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      }),
    promotePhrasing: (token: string, pointId: string) =>
      request<{ ok: boolean }>(`/cv/reservoir/phrasings/${encodeURIComponent(pointId)}/promote`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      }),
    dropPhrasing: (token: string, pointId: string) =>
      request<{ ok: boolean }>(`/cv/reservoir/phrasings/${encodeURIComponent(pointId)}/drop`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      }),
    storyUndo: (token: string, storyA: string, storyB: string) =>
      request<{ verdict: string }>("/cv/reservoir/review/stories/undo", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ story_a: storyA, story_b: storyB }),
      }),
    patchStory: (token: string, storyId: string, patch: Partial<Pick<CareerStory, "status" | "title" | "skills">> & { narrative?: Record<string, string> }) =>
      request<CareerStory>(`/cv/reservoir/stories/${encodeURIComponent(storyId)}`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify(patch),
      }),
    project: (token: string, jobId: string) =>
      request<CareerProjectResponse>("/cv/reservoir/project", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ job_id: jobId }),
      }),
    /** Lane C: "What this job wants" — JD requirements classified against the
     *  user's stories (covered / weak / gap). */
    jdCoverage: (token: string, jobId: string, opts?: { refresh?: boolean }) =>
      request<JDCoverageResponse>("/cv/jd-coverage", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ job_id: jobId, refresh: opts?.refresh ?? false }),
        timeoutMs: LLM_REQUEST_TIMEOUT_MS,
      }),
    /** A gap answer → a NEW career story via the dump pipeline. */
    jdCoverageAnswer: (token: string, requirement: string, answer: string, jobId?: string) =>
      request<{ entry_id: string }>("/cv/jd-coverage/answer", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ requirement, answer, job_id: jobId ?? null }),
      }),
    /** Rule on a judge-proposed same-role pair (#38) — a human ruling is law. */
    mergeVerdict: (token: string, roleA: string, roleB: string, verdict: "merged" | "keep_separate") =>
      request<{ verdict: string }>("/cv/reservoir/roles/merge-verdict", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ role_a: roleA, role_b: roleB, verdict }),
      }),
  },
  /** "Tailor with Mentor" — the draft-first whole-CV weave for one job.
   *  Interview + answer-banking + apply are free; the weave RUN is priced,
   *  charged on delivery only (a cached proposal replays free). */
  weave: {
    interview: (token: string, jobId: string) =>
      request<WeaveInterviewResponse>("/cv/weave/interview", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ job_id: jobId }),
        timeoutMs: LLM_REQUEST_TIMEOUT_MS,
      }),
    /** Keep one claim's answer; never asked again. */
    claim: (token: string, body: { key: string; answer: string }) =>
      request<{ key: string; answer: string }>("/cv/weave/claim", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify(body),
      }),
    answer: (token: string, body: { requirement: string; answer: string; jobId?: string; final?: boolean }) =>
      request<WeaveAnswerResponse>("/cv/weave/answer", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          requirement: body.requirement, answer: body.answer,
          job_id: body.jobId ?? null, final: body.final ?? false,
        }),
      }),
    /** The socket gives up at 60s; the run can take longer and charges on
     *  delivery. A timeout is read off `get` (`lib/cv/weave-wait.ts`), never
     *  retried — the server refuses a second run while one works. */
    run: (
      token: string,
      jobId: string,
      answers: { requirement: string; text: string }[],
      opts?: {
        refresh?: boolean
        force?: boolean
        selectedRoles?: number[]
        selectedProjects?: number[]
        includeSummary?: boolean
        includeSkillsLine?: boolean
      },
    ) =>
      request<WeaveRunResponse>("/cv/weave", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          job_id: jobId,
          answers,
          refresh: opts?.refresh ?? false,
          force: opts?.force ?? false,
          ...(opts?.selectedRoles !== undefined ? { selected_roles: opts.selectedRoles } : {}),
          ...(opts?.selectedProjects !== undefined ? { selected_projects: opts.selectedProjects } : {}),
          ...(opts?.includeSummary !== undefined ? { include_summary: opts.includeSummary } : {}),
          ...(opts?.includeSkillsLine !== undefined ? { include_skills_line: opts.includeSkillsLine } : {}),
        }),
        timeoutMs: LLM_REQUEST_TIMEOUT_MS,
      }),
    get: (token: string, jobId: string) =>
      request<WeaveGetResponse>(`/cv/weave/${encodeURIComponent(jobId)}`, {
        headers: { Authorization: `Bearer ${token}` },
      }),
    apply: (
      token: string,
      jobId: string,
      acceptedRoles: number[],
      opts?: {
        acceptSummary?: boolean
        acceptSkillsLine?: boolean
        editedSummary?: string | null
        editedSkillsLine?: string | null
        decidedRoles?: number[]
        roleIndex?: number | null
        action?: "take" | "keep" | "undo" | "extras"
        originalPointers?: number[]
        editedBullets?: Record<number, string>
        keptDropped?: number[]
        roleOverrides?: Record<number, {
          original_indexes?: number[]
          edited_bullets?: Record<number, string>
          kept_dropped?: number[]
        }>
        hiddenItems?: string[]
      },
    ) =>
      request<{ version_id: number }>("/cv/weave/apply", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          job_id: jobId, accepted_roles: acceptedRoles,
          decided_roles: opts?.decidedRoles ?? acceptedRoles,
          // Default FALSE: the CV-wide lines land only on their own card's yes.
          accept_summary: opts?.acceptSummary ?? false,
          accept_skills_line: opts?.acceptSkillsLine ?? false,
          edited_summary: opts?.editedSummary ?? null,
          edited_skills_line: opts?.editedSkillsLine ?? null,
          role_index: opts?.roleIndex ?? null,
          action: opts?.action ?? null,
          original_pointers: opts?.originalPointers ?? [],
          edited_bullets: opts?.editedBullets ?? {},
          kept_dropped: opts?.keptDropped ?? [],
          ...(opts?.roleOverrides ? { role_overrides: opts.roleOverrides } : {}),
          ...(opts?.hiddenItems !== undefined ? { hidden_items: opts.hiddenItems } : {}),
        }),
      }),
  },
  // The experience reservoir inventory (v2): roles → points → phrasing variants.
  // Apply an accepted rewrite — writes a new baseline (mirrors skill-edit).
  rewriteApply: (
    token: string,
    body: { old_text: string; new_text: string; section_hint?: string | null; item_index?: number | null; bullet_index?: number | null },
  ) =>
    request<SkillEditResponse>("/cv/rewrite-bullet/apply", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  // WYSIWYG PDF export — the ONLY CV→PDF path (ADR-0020). The body carries the
  // literal rendered .cvb-pdf-page outerHTML — the SAME DOM the user previewed —
  // and headless Chromium renders it server-side with the shared sheet
  // stylesheet, so the PDF is byte-faithful to the preview. On 503 the caller
  // falls back to the browser's native Save-as-PDF (printCvPage).
  exportPdf: async (
    token: string,
    body: { html: string; filename: string },
  ): Promise<Blob> => {
    const res = await fetch(`${BASE}/cv/export-pdf`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
    if (!res.ok) {
      const msg = await res.text().catch(() => "PDF generation failed")
      throw new Error(msg)
    }
    return res.blob()
  },
  // Structured DOCX export. The body carries the ALREADY-VISIBLE sections
  // (selectVisibleCV applied client-side) so the .docx matches the on-screen
  // sheet exactly — same single source of truth as the WYSIWYG PDF.
  exportDocx: async (
    token: string,
    body: {
      visible: import("@/lib/cv/visible-cv").VisibleCV
      contact: { name: string; title: string; location: string; email: string; phone: string; linkedin: string }
      template: string
      company?: string
      filename: string
    },
  ): Promise<Blob> => {
    const res = await fetch(`${BASE}/cv/export-docx`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })
    if (!res.ok) {
      const msg = await res.text().catch(() => "DOCX generation failed")
      throw new Error(msg)
    }
    return res.blob()
  },
}

/**
 * uploadCV runs the full ADR-0004 two-phase flow end-to-end:
 *   1. POST /cv/upload — fast (~1s): validates, charges XP, queues LLM work
 *   2. If processing: polls GET /cv/upload/status/{job_id} until terminal state
 *
 * Throws CVUploadFailure on terminal "failed" so the caller can surface the
 * refund context. Throws Error for transport / 4xx errors.
 */
const CV_UPLOAD_TELEMETRY_PATH = "/v1/telemetry/cv-upload-phase"

/** Returns the in-flight job_id stored from a prior session, if any. */
export function getPersistedCVUploadJobId(): string | null {
  return readCVUploadJob()
}

export function clearPersistedCVUploadState(opts: { clearIdem?: boolean } = {}): void {
  clearCVUploadPersistence(opts.clearIdem ?? true)
}

/** The upload's own phases. `CVUploadFailure` carries one of these, so the type
 *  stays narrow: a failure on the confirm screen is not an upload failure. */
type CVUploadTelemetryPhase = "pick" | "signed-url" | "put" | "poll" | "parse"

/** The two steps AFTER the upload. They carried no telemetry until 2026-09-07,
 *  which is why a dead end on the confirmation screen sat unreported and had to
 *  be found by hand. Same table and same alerting as the upload phases. */
type JourneyTelemetryPhase = "confirm" | "direction"
type CVUploadTelemetryOutcome = "started" | "succeeded" | "failed" | "retrying" | "skipped"

function _routePath(): string | null {
  if (typeof window === "undefined") return null
  return window.location.pathname
}

function _networkType(): string | null {
  if (typeof navigator === "undefined") return null
  const nav = navigator as Navigator & {
    connection?: { effectiveType?: string }
    mozConnection?: { effectiveType?: string }
    webkitConnection?: { effectiveType?: string }
  }
  return nav.connection?.effectiveType ?? nav.mozConnection?.effectiveType ?? nav.webkitConnection?.effectiveType ?? null
}

/**
 * Emit a post-upload journey phase: `confirm` (skill review) or `direction`.
 *
 * The upload emits its own phases from inside `uploadCV`. These two steps live
 * in components, so they need a door. Fire-and-forget, like every other phase
 * event — telemetry must never be able to fail a step it is only watching.
 */
export function emitJourneyPhase(
  token: string,
  phase: JourneyTelemetryPhase,
  outcome: CVUploadTelemetryOutcome,
  meta: { reasonCode?: string | null; errorDetail?: string | null } = {},
): void {
  if (!token) return
  _emitCVUploadTelemetry(token, {
    phase,
    outcome,
    reasonCode: meta.reasonCode ?? null,
    errorDetail: meta.errorDetail ?? null,
  })
}

/** The core-loop steps no other table records (`core_loop_events`). Saving,
 *  tailoring, a Mentor run and an apply click each have their own record; these
 *  are the gaps between them. Tied to `CORE_LOOP_STEPS` and the SQL CHECK by
 *  `test_telemetry_vocabulary` — keep this union on one line. */
/** The door an order is bought through (ARCHITECTURE_ONE_PREP.md P3). Tied to
 *  `SaleSurface` in routers/payments.py and the `billing_payments_surface_check`
 *  constraint — keep this union on one line. */
export type SaleSurface = "cv" | "room" | "stakes" | "linkedin" | "fuel" | "pack" | "filing" | "myrology"

export type CoreLoopStep = "card_tailor" | "panel_opened" | "panel_tailor" | "editor_opened" | "mentor_opened" | "downloaded" | "apply_asked" | "door_shown" | "door_paste" | "door_extension" | "door_fit" | "job_imported" | "upload_shown" | "upload_picker" | "upload_describe" | "upload_role" | "upload_job_open" | "upload_job_cv" | "room_opened"

const CORE_LOOP_TELEMETRY_PATH = "/v1/telemetry/loop-step"

/**
 * Record one core-loop step for one job. Fire-and-forget and `keepalive`:
 * most callers navigate the moment they fire it (a Tailor click opens the CV
 * editor), and telemetry must never be able to fail the step it watches.
 */
export function emitLoopStep(
  token: string | null | undefined,
  step: CoreLoopStep,
  jobId: string | null | undefined,
  surface?: string,
): void {
  if (!BASE || !token || !jobId) return
  fetch(`${BASE}${CORE_LOOP_TELEMETRY_PATH}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ step, job_id: jobId, surface: surface ?? null, shell: appShell() }),
    keepalive: true,
  }).catch(() => {})
}

/** Client-visible CV stall or load failure telemetry — tied to
 *  `CVInterfaceIssuePayload` in routers/telemetry.py by
 *  `test_telemetry_vocabulary` — keep these unions on one line. */
export type CVInterfaceSurface = "cv_library" | "cv_tailor" | "cv_master_edit" | "cv_export" | "onboarding_cv"
export type CVInterfaceIssueReason = "layout_timeout" | "versions_error" | "empty_structured"

const CV_INTERFACE_ISSUE_PATH = "/v1/telemetry/cv-interface-issue"

/**
 * Report a client-visible CV stall or failure so it logs a structured metric
 * and opens an operator Notice for real users. Fire-and-forget and `keepalive`.
 */
export function emitCvInterfaceIssue(
  token: string | null | undefined,
  payload: {
    surface: CVInterfaceSurface
    reason: CVInterfaceIssueReason
    baselineVersionId?: number | null
    jobId?: string | null
    waitedMs?: number | null
    detail?: string | null
  },
): void {
  if (!BASE || !token) return
  fetch(`${BASE}${CV_INTERFACE_ISSUE_PATH}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({
      surface: payload.surface,
      reason: payload.reason,
      baseline_version_id: payload.baselineVersionId ?? null,
      job_id: payload.jobId ?? null,
      waited_ms: payload.waitedMs != null ? Math.max(0, Math.round(payload.waitedMs)) : null,
      detail: payload.detail ?? null,
    }),
    keepalive: true,
  }).catch(() => {})
}

function _emitCVUploadTelemetry(
  token: string,
  payload: {
    phase: CVUploadTelemetryPhase | JourneyTelemetryPhase
    outcome: CVUploadTelemetryOutcome
    attempt?: number
    jobId?: string | null
    idempotencyKey?: string | null
    reasonCode?: string | null
    errorDetail?: string | null
    httpStatus?: number | null
    fileName?: string | null
    fileMime?: string | null
    fileBytes?: number | null
    route?: string | null
  },
): void {
  if (!BASE) return
  const body = JSON.stringify({
    phase: payload.phase,
    outcome: payload.outcome,
    attempt: payload.attempt ?? null,
    job_id: payload.jobId ?? null,
    idempotency_key: payload.idempotencyKey ?? null,
    reason_code: payload.reasonCode ?? null,
    error_detail: payload.errorDetail ?? null,
    http_status: payload.httpStatus ?? null,
    file_name: payload.fileName ?? null,
    file_mime: payload.fileMime ?? null,
    file_size_bytes: payload.fileBytes ?? null,
    route: payload.route ?? _routePath(),
    network_type: _networkType(),
  })
  fetch(`${BASE}${CV_UPLOAD_TELEMETRY_PATH}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body,
    keepalive: true,
  }).catch(() => {})
}

function _asUploadFailure(err: unknown, phase: CVUploadTelemetryPhase): CVUploadFailureBase {
  if (err instanceof CVUploadFailureBase) return err
  if (err instanceof Error) {
    return new CVUploadFailureBase(err.message, "upload_unknown_error", false, null, false, phase)
  }
  return new CVUploadFailureBase("Upload failed unexpectedly. Tap to try again.", "upload_unknown_error", false, null, true, phase)
}

/** Record a CV the app refused before any transfer began. The dropzones preflight for
 *  instant feedback and return without ever calling beginCVUpload, so a refused pick is
 *  the one upload outcome nothing writes down: no rate, no reason, no way to tell a gate
 *  doing its job from a gate rejecting real CVs. Fire-and-forget, same as every other
 *  phase event. Anonymous surfaces have no token and are out of scope. */
export function recordCVUploadPickRejected(
  token: string,
  file: { name: string; type: string; size: number },
  code: string,
  message: string,
): void {
  _emitCVUploadTelemetry(token, {
    phase: "pick",
    outcome: "failed",
    reasonCode: code,
    errorDetail: message,
    fileName: file.name,
    fileMime: file.type,
    fileBytes: file.size,
  })
}

export type CVUploadSource = "pdf_upload" | "text_describe" | "linkedin_pdf" | "generated_baseline"

export async function beginCVUpload(
  token: string,
  file: File,
  source: CVUploadSource = "pdf_upload",
  // Real bytes-sent percentage from the resumable transfer. The upload screen
  // shows it because the transfer is the multi-second part the user actually
  // waits through, and a static "Reading your CV…" over it reads as a hang.
  // Absent on the multipart fallback, which has no progress to report.
  onTransferProgress?: (pct: number) => void,
): Promise<{ initial: CVUploadResponse; file: File }> {
  const idempotencyKey = readCVUploadIdempotencyKey() ?? createCVUploadIdempotencyKey()
  persistCVUploadIdempotencyKey(idempotencyKey)
  // Same pick contract uploadCV has. Both onboarding and /cv enter here, and without
  // these the preflight is the one gate that rejects a user with nothing written down —
  // no denominator for how often a pick is refused, and no name for what it refused.
  const pickMeta = { idempotencyKey, fileName: file.name, fileMime: file.type, fileBytes: file.size }
  _emitCVUploadTelemetry(token, { phase: "pick", outcome: "started", ...pickMeta })
  let safeFile: File
  try {
    safeFile = await _normalizeUploadFile(file)
  } catch (err) {
    const failure = _asUploadFailure(err, "pick")
    _emitCVUploadTelemetry(token, {
      phase: "pick",
      outcome: "failed",
      reasonCode: failure.code,
      errorDetail: failure.message,
      ...pickMeta,
    })
    throw failure
  }
  _emitCVUploadTelemetry(token, {
    phase: "pick",
    outcome: "succeeded",
    idempotencyKey,
    fileName: safeFile.name,
    fileMime: safeFile.type,
    fileBytes: safeFile.size,
  })
  // Durable "we've got it" hold (weak-radio resilience). A retryable interrupt
  // leaves the stash so the /cv resume effects can replay it on next visit with
  // the same Idempotency-Key (CVUP1 dedup). Cleared once the bytes land.
  // Owner-bound: resume only ever replays it for the account that picked it.
  await stashPendingCVUpload({ file: safeFile, source, idempotencyKey, ownerSub: jwtSub(token) })
  let initial: CVUploadResponse
  try {
    initial = await _transferCV(token, safeFile, idempotencyKey, source, onTransferProgress)
  } catch (err) {
    const retryable = err instanceof CVUploadFailureBase ? err.retryable : false
    if (!retryable) await clearPendingCVUpload()
    throw err
  }
  if (initial.status === "processing" && initial.job_id) persistCVUploadJob(initial.job_id)
  // A terminal rejection can also arrive as a 2xx body, not a throw. Callers turn it
  // into their own error, so this is the last point that still knows it was an upload.
  // Record it here — one writer for "the transfer concluded" — or the trail again ends
  // at "put succeeded" for a user who was told no.
  if (initial.status === "failed") {
    _emitCVUploadTelemetry(token, {
      phase: "parse",
      outcome: "failed",
      reasonCode: initial.error_code ?? "upload_rejected",
      errorDetail: initial.error_detail ?? null,
      idempotencyKey,
      fileName: safeFile.name,
      fileMime: safeFile.type,
      fileBytes: safeFile.size,
    })
  }
  await clearPendingCVUpload()
  return { initial, file: safeFile }
}

export async function uploadCV(
  token: string,
  file: File,
  source: CVUploadSource = "pdf_upload",
  onProgress?: (status: CVUploadStatusResponse) => void,
): Promise<CVUploadResult> {
  const idempotencyKey = readCVUploadIdempotencyKey() ?? createCVUploadIdempotencyKey()
  persistCVUploadIdempotencyKey(idempotencyKey)
  _emitCVUploadTelemetry(token, {
    phase: "pick",
    outcome: "started",
    idempotencyKey,
    fileName: file.name,
    fileMime: file.type,
    fileBytes: file.size,
  })
  let safeFile: File
  try {
    safeFile = await _normalizeUploadFile(file)
    _emitCVUploadTelemetry(token, {
      phase: "pick",
      outcome: "succeeded",
      idempotencyKey,
      fileName: safeFile.name,
      fileMime: safeFile.type,
      fileBytes: safeFile.size,
    })
  } catch (err) {
    const failure = _asUploadFailure(err, "pick")
    _emitCVUploadTelemetry(token, {
      phase: "pick",
      outcome: "failed",
      idempotencyKey,
      reasonCode: failure.code,
      errorDetail: failure.message,
      fileName: file.name,
      fileMime: file.type,
      fileBytes: file.size,
    })
    clearCVUploadPersistence(true)
    throw failure
  }

  // "We've got it": hold the picked file durably BEFORE the vulnerable phase-1
  // POST. If the mobile radio drops the multipart mid-flight (upload_post_
  // interrupted) the throw below leaves this stash intact so the upload can
  // resume on reconnect / next app load with the SAME Idempotency-Key (CVUP1
  // dedups → no double charge). Cleared the instant the bytes land, after which
  // the server job_id (CVUP2) owns the lifecycle. Owner-bound (see PendingCVUpload).
  await stashPendingCVUpload({ file: safeFile, source, idempotencyKey, ownerSub: jwtSub(token) })
  try {
    const initial = await _transferCV(token, safeFile, idempotencyKey, source)
    if (initial.status === "processing") persistCVUploadJob(initial.job_id)
    await clearPendingCVUpload()
    const result = await _resolveUploadResult(
      token,
      initial,
      { idempotencyKey, fileName: safeFile.name, fileMime: safeFile.type, fileBytes: safeFile.size },
      onProgress,
    )
    clearCVUploadPersistence(true)
    return result
  } catch (err) {
    const failure = _asUploadFailure(err, "put")
    // Non-retryable (bad file, insufficient coins, hard 4xx) → nothing to
    // resume, drop the stash. A retryable network interrupt keeps it.
    if (!failure.retryable) {
      clearCVUploadPersistence(true)
      await clearPendingCVUpload()
    }
    throw failure
  }
}

/**
 * Resume a CV upload whose phase-1 POST never landed (flaky-radio interrupt).
 * Reads the durable file stash and replays the upload with the SAME persisted
 * Idempotency-Key (CVUP1 dedup). Returns null when nothing is pending. The
 * underlying uploadCV re-stashes and clears on success, so this is idempotent.
 */
export async function resumePendingCVUpload(
  token: string,
  onProgress?: (status: CVUploadStatusResponse) => void,
): Promise<CVUploadResult | null> {
  // A landed-but-still-parsing upload is owned by the job_id resume path, not
  // this one — don't re-POST bytes the server already has.
  if (getPersistedCVUploadJobId()) return null
  // Owner check: a stash picked under a different account is dropped, never
  // replayed into this one (2026-07-11 foreign-baseline incident).
  const pending = await readPendingCVUpload(jwtSub(token))
  if (!pending) return null
  // Pin the original key so the replay dedups against the first attempt.
  persistCVUploadIdempotencyKey(pending.idempotencyKey)
  return uploadCV(token, pending.file, pending.source, onProgress)
}

export async function uploadCVText(token: string, text: string, source: CVUploadSource = "text_describe"): Promise<CVUploadResult> {
  const idempotencyKey = readCVUploadIdempotencyKey() ?? createCVUploadIdempotencyKey()
  persistCVUploadIdempotencyKey(idempotencyKey)
  try {
    const initial = await request<CVUploadResponse>("/cv/text", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ text, idempotency_key: idempotencyKey, source }),
    })
    if (initial.status === "processing") persistCVUploadJob(initial.job_id)
    const result = await _resolveUploadResult(token, initial, { idempotencyKey })
    clearCVUploadPersistence(true)
    return result
  } catch (err) {
    const failure = _asUploadFailure(err, "poll")
    if (!failure.retryable) clearCVUploadPersistence(true)
    throw failure
  }
}

async function _normalizeUploadFile(file: File): Promise<File> {
  const preflight = await preflightCVUploadFile(file)
  if (!preflight.ok) {
    throw new CVUploadFailureBase(
      preflight.message,
      preflight.code,
      false,
      null,
      false,
      "pick",
    )
  }
  if (file.type === preflight.mime && file.name === preflight.safeName) return file
  return new File([file], preflight.safeName, { type: preflight.mime })
}

// 90s budget covers Railway cold-start (~20-30s worst case) + a slow 3G PUT of
// a multi-MB CV. Aligns with the beta-2 SLO: 99% of valid CVs reach a parsed
// terminal status within 90s on a 3G connection. A first AbortError triggers
// one automatic retry with the same Idempotency-Key (server dedups, never
// double-charges) so a single slow leg never becomes a user-visible failure.
const _CV_UPLOAD_POST_TIMEOUT_MS = 90_000
const _CV_UPLOAD_POST_MAX_ATTEMPTS = 3
const _CV_UPLOAD_RETRY_BACKOFF_MS = [700, 1800, 3000]

function _sleep(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms))
}

function _extractUploadError(body: unknown, status: number): {
  code: string
  message: string
  retryable: boolean
} {
  const fallbackMessage = extractError(body, status)
  let code = `upload_http_${status}`
  let message = fallbackMessage
  if (typeof body === "object" && body !== null) {
    const detail = (body as Record<string, unknown>).detail
    if (typeof detail === "object" && detail !== null) {
      const maybeCode = (detail as Record<string, unknown>).code
      const maybeMessage = (detail as Record<string, unknown>).message
      if (typeof maybeCode === "string" && maybeCode.trim()) code = maybeCode
      if (typeof maybeMessage === "string" && maybeMessage.trim()) message = maybeMessage
    }
  }
  const retryable = status >= 500 || status === 429 || code === "provider_unavailable"
  return { code, message, retryable }
}

/** A rejection from /cv/upload/finalize arrives as an ApiError carrying the pipeline's
 *  own verdict — `upload_expired`, `unsupported_format`, `forbidden_path`. _asUploadFailure
 *  flattens anything that isn't already a CVUploadFailure to `upload_unknown_error`, which
 *  erases the one field that says why, both in what the user reads and in what we record.
 *  Keep the server's code, message and retryability. */
function _finalizeFailure(err: unknown): CVUploadFailureBase {
  if (err instanceof CVUploadFailureBase) return err
  if (err instanceof ApiError) {
    const status = err.status ?? 0
    return new CVUploadFailureBase(
      err.message,
      err.code ?? `upload_http_${status}`,
      false,
      null,
      status >= 500 || status === 429,
      "parse",
    )
  }
  return _asUploadFailure(err, "parse")
}

function _wrapNetworkError(err: unknown): CVUploadFailureBase {
  const name = (err as Error)?.name
  if (name === "AbortError") {
    return new CVUploadFailureBase(
      "Upload took too long. Tap to try again.",
      "upload_post_timeout",
      false,
      null,
      true,
      "put",
    )
  }
  return new CVUploadFailureBase(
    "Upload was interrupted. Tap to try again.",
    "upload_post_interrupted",
    false,
    null,
    true,
    "put",
  )
}

/**
 * Get the CV's bytes to the backend, then return the phase-1 job response.
 *
 * Primary path = resumable, direct-to-storage (BUG-2 fix): upload straight to the
 * private Supabase bucket via TUS (a different host than our API + auto-retry +
 * cross-reload resume), then POST /cv/upload/finalize to ingest. Falls back to the
 * legacy multipart POST whenever resumable is unavailable OR the storage TRANSFER
 * fails. A finalize/pipeline rejection (bad file, insufficient coins, rate-limit) is
 * surfaced as-is — multipart would only repeat the same verdict, so we don't retry it.
 */
async function _transferCV(
  token: string,
  file: File,
  idempotencyKey: string,
  source: CVUploadSource = "pdf_upload",
  onTransferProgress?: (pct: number) => void,
): Promise<CVUploadResponse> {
  const sub = jwtSub(token)
  if (resumableUploadSupported() && sub) {
    const ext = file.type === "application/pdf" ? "pdf" : "docx"
    const objectPath = `${sub}/${idempotencyKey}.${ext}`
    const meta = { idempotencyKey, fileName: file.name, fileMime: file.type, fileBytes: file.size }
    _emitCVUploadTelemetry(token, { phase: "signed-url", outcome: "started", ...meta })
    _emitCVUploadTelemetry(token, { phase: "put", outcome: "started", attempt: 1, ...meta })
    let stored = false
    try {
      await uploadCVToStorage({ token, file, objectPath, onProgress: onTransferProgress })
      stored = true
      _emitCVUploadTelemetry(token, { phase: "put", outcome: "succeeded", attempt: 1, ...meta })
    } catch (err) {
      const wrapped = _wrapNetworkError(err)
      _emitCVUploadTelemetry(token, { phase: "put", outcome: "failed", attempt: 1, reasonCode: wrapped.code, errorDetail: wrapped.message, ...meta })
      _emitCVUploadTelemetry(token, { phase: "signed-url", outcome: "failed", reasonCode: "resumable_fallback_to_multipart", ...meta })
    }
    if (stored) {
      try {
        return await request<CVUploadResponse>("/cv/upload/finalize", {
          method: "POST",
          headers: { Authorization: `Bearer ${token}` },
          body: JSON.stringify({ storage_path: objectPath, idempotency_key: idempotencyKey, source }),
        })
      } catch (err) {
        // Bytes are in storage; the pipeline rejected. Falling back to multipart would
        // only re-run the identical pipeline → surface the verdict instead.
        //
        // Record it before throwing. A rejected finalize writes NO job row, so this
        // event is the only trace the attempt ever existed: an unrecorded throw here
        // ends the trail at "put succeeded" and the upload reads as still in flight
        // forever. It hid four users whose CV reached storage and who got nothing —
        // one on 2026-08-14 with a real 637KB CV.docx we still cannot explain.
        const failure = _finalizeFailure(err)
        _emitCVUploadTelemetry(token, {
          phase: "parse",
          outcome: "failed",
          reasonCode: failure.code,
          errorDetail: failure.message,
          httpStatus: err instanceof ApiError ? err.status : null,
          ...meta,
        })
        throw failure
      }
    }
  }
  return _postCVUpload(token, file, idempotencyKey, source)
}

async function _postCVUpload(token: string, file: File, idempotencyKey: string, source: CVUploadSource = "pdf_upload"): Promise<CVUploadResponse> {
  if (!BASE) {
    throw new CVUploadFailureBase(
      "Upload misconfigured: missing API URL. Reload the app.",
      "upload_misconfigured",
      false,
      null,
      false,
      "signed-url",
    )
  }
  const url = `${BASE}/cv/upload`
  _emitCVUploadTelemetry(token, {
    phase: "signed-url",
    outcome: "started",
    idempotencyKey,
    fileName: file.name,
    fileMime: file.type,
    fileBytes: file.size,
  })
  _emitCVUploadTelemetry(token, {
    phase: "signed-url",
    outcome: "skipped",
    idempotencyKey,
    reasonCode: "direct_multipart_post",
    fileName: file.name,
    fileMime: file.type,
    fileBytes: file.size,
  })
  const buildForm = (): FormData => {
    const f = new FormData()
    f.append("file", file)
    return f
  }
  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
    Accept: "application/json",
    "Idempotency-Key": idempotencyKey,
    "X-Myro-CV-Source": source,
  }
  const attempt = async (authToken: string): Promise<Response> => {
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), _CV_UPLOAD_POST_TIMEOUT_MS)
    try {
      return await fetch(url, {
        method: "POST",
        headers: { ...headers, Authorization: `Bearer ${authToken}` },
        body: buildForm(),
        signal: controller.signal,
        mode: "cors",
        credentials: "omit",
        cache: "no-store",
      })
    } finally {
      clearTimeout(timeout)
    }
  }
  let authToken = token
  for (let i = 0; i < _CV_UPLOAD_POST_MAX_ATTEMPTS; i += 1) {
    const attemptNo = i + 1
    _emitCVUploadTelemetry(token, {
      phase: "put",
      outcome: "started",
      attempt: attemptNo,
      idempotencyKey,
      fileName: file.name,
      fileMime: file.type,
      fileBytes: file.size,
    })
    let res: Response
    try {
      res = await attempt(authToken)
    } catch (err) {
      const wrapped = _wrapNetworkError(err)
      _emitCVUploadTelemetry(token, {
        phase: "put",
        outcome: "failed",
        attempt: attemptNo,
        idempotencyKey,
        reasonCode: wrapped.code,
        errorDetail: wrapped.message,
        fileName: file.name,
        fileMime: file.type,
        fileBytes: file.size,
      })
      if (attemptNo < _CV_UPLOAD_POST_MAX_ATTEMPTS) {
        _emitCVUploadTelemetry(token, {
          phase: "put",
          outcome: "retrying",
          attempt: attemptNo,
          idempotencyKey,
          reasonCode: wrapped.code,
        })
        await _sleep(_CV_UPLOAD_RETRY_BACKOFF_MS[Math.min(i, _CV_UPLOAD_RETRY_BACKOFF_MS.length - 1)])
        continue
      }
      throw wrapped
    }

    if (res.status === 401 && typeof window !== "undefined") {
      const newToken = await tryRefreshToken()
      if (newToken) {
        authToken = newToken
        _emitCVUploadTelemetry(token, {
          phase: "put",
          outcome: "retrying",
          attempt: attemptNo,
          idempotencyKey,
          reasonCode: "auth_refreshed_retry",
        })
        await _sleep(200)
        continue
      }
      forceLogout()
    }

    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }))
      const parsed = _extractUploadError(body, res.status)
      _emitCVUploadTelemetry(token, {
        phase: "put",
        outcome: "failed",
        attempt: attemptNo,
        idempotencyKey,
        reasonCode: parsed.code,
        errorDetail: parsed.message,
        httpStatus: res.status,
        fileName: file.name,
        fileMime: file.type,
        fileBytes: file.size,
      })
      if (parsed.retryable && attemptNo < _CV_UPLOAD_POST_MAX_ATTEMPTS) {
        _emitCVUploadTelemetry(token, {
          phase: "put",
          outcome: "retrying",
          attempt: attemptNo,
          idempotencyKey,
          reasonCode: parsed.code,
          httpStatus: res.status,
        })
        await _sleep(_CV_UPLOAD_RETRY_BACKOFF_MS[Math.min(i, _CV_UPLOAD_RETRY_BACKOFF_MS.length - 1)])
        continue
      }
      throw new CVUploadFailureBase(
        parsed.message,
        parsed.code,
        false,
        null,
        parsed.retryable,
        "put",
      )
    }

    _emitCVUploadTelemetry(token, {
      phase: "put",
      outcome: "succeeded",
      attempt: attemptNo,
      idempotencyKey,
      fileName: file.name,
      fileMime: file.type,
      fileBytes: file.size,
    })
    return res.json() as Promise<CVUploadResponse>
  }
  throw new CVUploadFailureBase(
    "Upload was interrupted. Tap to try again.",
    "upload_post_interrupted",
    false,
    null,
    true,
    "put",
  )
}

async function _resolveUploadResult(
  token: string,
  initial: CVUploadResponse,
  telemetry: {
    idempotencyKey?: string
    fileName?: string
    fileMime?: string
    fileBytes?: number
  } = {},
  onProgress?: (status: CVUploadStatusResponse) => void,
): Promise<CVUploadResult> {
  if (initial.status === "done") {
    _emitCVUploadTelemetry(token, {
      phase: "parse",
      outcome: "succeeded",
      idempotencyKey: telemetry.idempotencyKey ?? null,
      reasonCode: "hash_cache_hit",
      fileName: telemetry.fileName ?? null,
      fileMime: telemetry.fileMime ?? null,
      fileBytes: telemetry.fileBytes ?? null,
    })
  } else if (initial.status === "processing") {
    _emitCVUploadTelemetry(token, {
      phase: "poll",
      outcome: "started",
      jobId: initial.job_id,
      idempotencyKey: telemetry.idempotencyKey ?? null,
      fileName: telemetry.fileName ?? null,
      fileMime: telemetry.fileMime ?? null,
      fileBytes: telemetry.fileBytes ?? null,
    })
  }
  try {
    const result = await resolveCVUploadResult(initial, async (jobId) => {
      try {
        return await request<CVUploadStatusResponse>(
          `/cv/upload/status/${encodeURIComponent(jobId)}`,
          { headers: { Authorization: `Bearer ${token}` } },
        )
      } catch (err) {
        const wrapped = _asUploadFailure(err, "poll")
        _emitCVUploadTelemetry(token, {
          phase: "poll",
          outcome: "retrying",
          jobId,
          idempotencyKey: telemetry.idempotencyKey ?? null,
          reasonCode: wrapped.code,
          errorDetail: wrapped.message,
          fileName: telemetry.fileName ?? null,
          fileMime: telemetry.fileMime ?? null,
          fileBytes: telemetry.fileBytes ?? null,
        })
        throw wrapped
      }
    }, { onProgress })
    if (initial.status === "processing") {
      _emitCVUploadTelemetry(token, {
        phase: "poll",
        outcome: "succeeded",
        jobId: initial.job_id,
        idempotencyKey: telemetry.idempotencyKey ?? null,
        fileName: telemetry.fileName ?? null,
        fileMime: telemetry.fileMime ?? null,
        fileBytes: telemetry.fileBytes ?? null,
      })
    }
    _emitCVUploadTelemetry(token, {
      phase: "parse",
      outcome: "succeeded",
      jobId: initial.status === "processing" ? initial.job_id : null,
      idempotencyKey: telemetry.idempotencyKey ?? null,
      fileName: telemetry.fileName ?? null,
      fileMime: telemetry.fileMime ?? null,
      fileBytes: telemetry.fileBytes ?? null,
    })
    return result
  } catch (err) {
    const failure = _asUploadFailure(err, "poll")
    const phase = failure.phase ?? "poll"
    _emitCVUploadTelemetry(token, {
      phase,
      outcome: "failed",
      jobId: initial.status === "processing" ? initial.job_id : null,
      idempotencyKey: telemetry.idempotencyKey ?? null,
      reasonCode: failure.code,
      errorDetail: failure.message,
      fileName: telemetry.fileName ?? null,
      fileMime: telemetry.fileMime ?? null,
      fileBytes: telemetry.fileBytes ?? null,
    })
    throw failure
  }
}

/** Imperative status poll for callers that already have a job_id. */
export async function pollCVUploadStatus(
  token: string,
  jobId: string,
  opts: { intervalMs?: number; timeoutMs?: number; onProgress?: (status: CVUploadStatusResponse) => void } = {},
): Promise<CVUploadResult> {
  _emitCVUploadTelemetry(token, {
    phase: "poll",
    outcome: "started",
    jobId,
    idempotencyKey: readCVUploadIdempotencyKey(),
  })
  try {
    const result = await resolveCVUploadResult(
      { status: "processing", job_id: jobId },
      async (jid) => {
        try {
          return await request<CVUploadStatusResponse>(
            `/cv/upload/status/${encodeURIComponent(jid)}`,
            { headers: { Authorization: `Bearer ${token}` } },
          )
        } catch (err) {
          const failure = _asUploadFailure(err, "poll")
          _emitCVUploadTelemetry(token, {
            phase: "poll",
            outcome: "retrying",
            jobId: jid,
            idempotencyKey: readCVUploadIdempotencyKey(),
            reasonCode: failure.code,
            errorDetail: failure.message,
          })
          throw failure
        }
      },
      opts,
    )
    _emitCVUploadTelemetry(token, {
      phase: "poll",
      outcome: "succeeded",
      jobId,
      idempotencyKey: readCVUploadIdempotencyKey(),
    })
    _emitCVUploadTelemetry(token, {
      phase: "parse",
      outcome: "succeeded",
      jobId,
      idempotencyKey: readCVUploadIdempotencyKey(),
    })
    return result
  } catch (err) {
    const failure = _asUploadFailure(err, "poll")
    _emitCVUploadTelemetry(token, {
      phase: failure.phase ?? "poll",
      outcome: "failed",
      jobId,
      idempotencyKey: readCVUploadIdempotencyKey(),
      reasonCode: failure.code,
      errorDetail: failure.message,
    })
    throw failure
  }
}

// ── Scores ────────────────────────────────────────────────────────────────────

export interface GapSkill {
  skill: string
  current_level: number
  target_level: number
  gap_score: number
  job_count_30d: number
  why_it_matters: string
  /** Honest projected Myro Score gain from practising +1 level (T2-3). 0 pre-recompute. */
  score_delta?: number
  /** Scoring domain code (SD/DE/…) this gap rolls up to — groups levers under their domain row. */
  domain?: string
}

export interface ScoreResponse {
  total_score: number
  domain_scores: Record<string, number>
  gap_skills: GapSkill[]
  skills_assessed: number
  computed_at: string
  /** Seniority band the score is measured against (entry/mid/senior/…). */
  band?: string
  /** Percentile RANK within the band (0–100, higher = better). Null until ranked. */
  band_percentile?: number | null
  /** Presentation of the rank: "top {top_percent}% for {band}". Null until ranked. */
  top_percent?: number | null
  /** 1 = equal-domain mean (gone). 2 = skill-count-weighted. */
  version?: number
}

interface ComputeScoreApiResponse {
  score: ScoreResponse
  skills_updated: number
}

export const scores = {
  compute: (token: string) =>
    request<ComputeScoreApiResponse>("/scores/compute", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }).then((res) => res.score),
  me: (token: string) =>
    request<ScoreResponse>("/scores/me", {
      headers: { Authorization: `Bearer ${token}` },
    }),
}

// ── Jobs ──────────────────────────────────────────────────────────────────────

export interface JobMatch {
  id: number
  job_id: string
  title: string
  company: string | null
  location: string | null
  location_city?: string | null
  location_country?: string | null
  location_mode?: "onsite" | "hybrid" | "remote" | "unknown" | null
  location_quality?: "ok" | "unknown" | null
  locations?: string[]
  industry?: string | null
  remote: boolean
  overlap_score: number
  /** Which of the user's searches found this. null = track 1 = the profile,
   *  which is every match for the 83% who have one search. */
  track_id?: number | null
  // Match Verdict — the single "how good / what to do" decision, computed server-side
  // (see backend CONTEXT.md "Match Verdict"). Surfaces read THESE, never re-derive.
  match_score: number // 0–100 — THE fit number (brain-spined, overlap-gated)
  verdict: "strong" | "worth_it" | "stretch" | "checking"
  is_strong: boolean // was the frontend isCredibleRecommendation
  llm_rank: number | null
  llm_explanation: string | null
  batch_week: string
  source_url: string | null
  matched_skills: string[]
  missing_skills?: string[] // required skills the user lacks — powers ✗ gap chips (T3-1)
  job_summary?: string | null // LLM-enriched ≤100-word clean prose — card body, preferred over job_description
  /** Bounded snippet (600 chars), NOT the full JD — it averaged 3,734 chars and
   *  was ~60% of the /jobs/matches payload. Card snippets (200) and mobile (260)
   *  truncate below this anyway. When `job_description_truncated` is true, fetch
   *  the rest with `jobs.jobDescription(token, jobId)`. */
  job_description?: string | null
  job_description_truncated?: boolean
  /** The company published only a title, so the verdict was read off it. */
  title_only?: boolean
  // Scraper structured chip columns (backlog #22) — null when a provider omits them
  date_posted?: string | null
  seniority_level?: string | null
  work_mode?: string | null
  min_years_experience?: number | null
  max_years_experience?: number | null
  // Matching Brain (Career Ops 5-axis eval) — null until the LLM stage runs
  overall_score?: number | null // 0.0–5.0
  grade?: string | null // A+|A|A-|B+|B|B-|C+|C|C-|D|F
  recommendation?: "Apply" | "Negotiate" | "Skip" | string | null
  application_angle?: string | null
  summary?: string | null
  role_fit?: number | null // 0.0–5.0
  comp_fit?: number | null
  growth_fit?: number | null
  culture_fit?: number | null
  risk_score?: number | null // HIGHER = riskier
  strengths?: string[]
  concerns?: string[]
  archetype?: string | null                                        // Block A — role archetype
  legitimacy_tier?: "high_confidence" | "caution" | "suspicious" | string | null // Block G
  legitimacy_reason?: string | null
  /** Pay band in INR lakhs per annum; `ctc_basis` says whether the posting printed it or Myro estimated it. */
  ctc_low_lpa?: number | null
  ctc_high_lpa?: number | null
  ctc_basis?: "stated" | "estimated" | null
  // Listing time (`ListingTime.card()`) — carried on /jobs/matches.
  // `last_seen_at` = day a verifier last found it open, or null; powers "Last verified".
  // `first_seen` = discovery age / sort only. Never the publication clock.
  first_seen?: string | null
  last_seen_at?: string | null
  is_stale?: boolean
  is_active?: boolean
  is_recommended?: boolean
  baseline_version_id?: number | null
  target_context_hash?: string | null
  seniority_compatibility?: string | null // "compatible" | "incompatible" | "unknown"
  listing_venue?: "career_page" | "myro" | null
  employment_kind?: "full_time" | "internship" | null
  stipend_low_inr?: number | null
  stipend_high_inr?: number | null
  duration_months?: number | null
  ppo?: boolean | null
}

export interface JobMatchesResponse {
  jobs: JobMatch[]
  batch_week: string
  total: number
  feed_updated_at: string | null
  matches_computed_at: string | null
  new_jobs_count: number
  dismissed_job_ids: string[]
  /** Career-Ops vetting health: vetted | overlap_only | computing | failed | empty |
   *  stale_direction. overlap_only/failed drive the honest "not AI-vetted — retry
   *  (free)" banner; stale_direction says no run has landed for the direction the
   *  user chose, which rows alone cannot show (the /market warmer writes rows too). */
  match_health: MatchHealth
  match_vetted_count: number
}

export type MatchHealth =
  | "vetted"
  | "overlap_only"
  | "computing"
  | "failed"
  | "empty"
  | "stale_direction"

export interface MatchRetryResponse {
  accepted: boolean
  match_health: MatchHealth
}

/* ─── Job Intelligence (Feed State · Feedback · Pulse) ───────────────────── */

export interface FeedState {
  feed_version: string | null
  published_at: string | null
  imported_job_count: number
}

/** Result of a conditional Feed State read — unchanged (304) vs fresh (200). */
export type FeedStateResult =
  | { status: "unchanged"; etag: string | null }
  | { status: "fresh"; etag: string | null; data: FeedState }

export type PersonalReasonCode =
  | "not_my_role"
  | "location"
  | "seniority"
  | "compensation"
  | "company"
  | "skills_gap"
  | "already_applied"

export type QualityReasonCode =
  | "looks_old"
  | "apply_link_closed"
  | "apply_link_live"
  | "apply_redirected"
  | "apply_wrong_role"
  | "apply_technical_error"
  | "duplicate"
  | "details_wrong"
  | "posting_inactive"

export type FeedbackSurface = "dashboard" | "market" | "job_detail" | "other"

/** The door a Yes came through — recorded server-side as the `applied`
 *  core-loop step on the first move to applied. Every status writer names one. */
export type AppliedSurface = ApplyIntentSurface | "prep" | "cv_pursuit" | "extension"

export type ApplyIntentSurface =
  | "dashboard"
  | "market"
  | "collections"
  | "cv_playground"
  | "cv_export"
  | "mobile_jobs"
  | "mobile_collections"
  | "agent_pick"
  | "internships"
  | "other"

export interface ApplyIntentInput {
  client_event_id: string
  surface: ApplyIntentSurface
  destination_type: "direct_role" | "career_search" | "hosted_role"
}

/** A filing Yes, or the reasons one cannot be stored yet. Not an application. */
export interface JobFiling {
  job_id: string
  ready: boolean
  blocks: string[]
  authorized: boolean
  judge_score: number | null
  cv_version_id: number | null
  hold_reason: string | null
  received: boolean
}

export interface JobFilingNote {
  full_name: string
  position: string
}

/** The two referral notes after a confirmed application (ADR-0026 step 8). Both
 *  come from the person's own connections export; the person sends them. */
export interface JobFilingNotes {
  applied: boolean
  has_export: boolean
  company: string
  written_to: JobFilingNote[]
  motion_match: JobFilingNote | null
  motion: string
}

/** Whether a listing still exists. `unknown` is a real answer — an ATS that
 *  blocks or times out our check is no evidence the role is gone, so the
 *  surface says "couldn't check" rather than implying either verdict. */
export interface JobLiveness {
  job_id: string
  state: "live" | "closed" | "unverified" | "unknown"
  checked_at: string | null
  verified_live_at: string | null
  from_cache: boolean
}

export interface JobFeedbackInput {
  client_event_id: string
  job_id: string
  feedback_kind: "personal" | "quality"
  reason_code: PersonalReasonCode | QualityReasonCode
  surface: FeedbackSurface
}

export interface JobFeedbackReceipt {
  event_id: number
  client_event_id: string
  job_id: string
  feedback_kind: "personal" | "quality"
  reason_code: string
  surface: string
  created_at: string
  /** false = idempotent replay of an event with the same client_event_id. */
  created: boolean
}

export type ListingConfidence = "active" | "uncertain" | "likely_closed" | "closed"
export type ResponseSignal = "low" | "mixed" | "high"

export interface JobPulse {
  job_id: string
  first_seen_at: string | null
  last_verified_at: string | null
  is_stale: boolean
  listing_confidence: ListingConfidence
  /** null community counts = privacy cohort < 5 contributors. NEVER render as 0. */
  tracking_count: number | null
  outcomes_shared: number | null
  ghosted_count: number | null
  response_signal: ResponseSignal | null
  quality_report_count: number | null
}

export type RefreshLifecycle = "queued" | "computing" | "done" | "failed"
export type RefreshOutcomeKind = "written" | "cache_hit" | "exhausted" | "needs_onboarding"

export interface RefreshTicketResponse {
  id: string
  state: "queued" | "computing" | "done"
  progress_label: string
  batch_week: string
  xp_charged: number
  /** null when the run was free — no charge, so no new balance. Keep yours. */
  new_coin_balance: number | null
  matches_written: number | null
}

export interface RefreshStateResponse {
  ticket_id: string
  state: RefreshLifecycle
  progress_label: string
  batch_week: string
  matches_written: number | null
  refund: number | null
  new_coin_balance: number | null
  outcome_kind: RefreshOutcomeKind | null
  error: string | null
  debug: Record<string, unknown> | null
}

export type ApplicationStatus =
  | "saved"
  | "applied"
  | "interviewing"
  | "ghosted"
  | "rejected"
  | "offer"

export const APPLICATION_STAGES: ApplicationStatus[] = ["saved", "applied", "interviewing"]
export const APPLICATION_OUTCOMES: ApplicationStatus[] = ["ghosted", "rejected", "offer"]

export interface ApplicationReview {
  id: string
  job_application_id: number
  company_name: string
  star_rating: number
  last_stage: string
  outcome: string
  written_note: string | null
  created_at: string
}

export interface CompanyReviewItem {
  star_rating: number
  last_stage: string
  outcome: string
  written_note: string | null
  created_at: string
  author_ninja_name: string | null
}

export interface CompanyPage {
  company_name: string
  avg_star_rating: number | null
  review_count: number
  ghost_rate: number | null
  stage_breakdown: Record<string, number>
  reviews: CompanyReviewItem[]
}

export interface CompanyJobCard {
  job_id: string
  title: string
  location: string | null
  location_city: string | null
  location_country: string | null
  location_mode: string | null
  primary_skills: string[]
}

export interface CompanyJobsResponse {
  company_name: string
  total: number
  jobs: CompanyJobCard[]
  page: number
  page_size: number
  has_next: boolean
}

export interface CompanySkillProfile {
  skill_id: number
  display_name: string
  taxonomy_key: string
  domain: string
  current_job_count: number
  peak_job_count: number
  observation_run_count: number
  avg_required_level: number | null
  trend_signal: "emerging" | "steady" | "declining" | "dormant"
  first_seen_at: string
  last_seen_at: string
}

export interface CompanySkillIntelligence {
  company_id: number
  company_name: string
  slug: string
  as_of: string | null
  source_run_id: string | null
  skills: CompanySkillProfile[]
  newsletter_summary: {
    top_skills: string[]
    emerging_skills: string[]
    declining_skills: string[]
    dormant_skills: string[]
  }
}

export interface CVBadge {
  version_id: number
  version_number: number
  kind: CVVersionKind
  polished: boolean
}

/* ── Collection Record ────────────────────────────────────────────────────────
 * CONTEXT.md → Collection Record. ONE entry per (user, job), carrying exactly
 * one stage, resolved server-side. The client renders this partition; it does
 * not derive it. Two skins used to compute it separately off three caches,
 * which is how one job came to sit in two chips at once.
 * ─────────────────────────────────────────────────────────────────────────── */

/** Where an entry is. The highest rung it has reached. */
export type CollectionStage = "found" | "saved" | "tailored" | "applied" | "closed"
/** Who put it here. A LABEL — never a filter. */
export type CollectionOrigin = "myro" | "you" | "extension"
/** Is the ad still up. An ATTRIBUTE — it closes `found`/`saved` and nothing else. */
export type CollectionLiveness = "live" | "uncertain" | "down"

export interface CollectionEntry {
  job_id: string
  stage: CollectionStage
  origin: CollectionOrigin
  liveness: CollectionLiveness
  /** The card body. A real verdict where one exists, else `verdict: "checking"`. */
  job: JobMatch
  /** Raw application status — what the Prep room and the status control read.
   *  `stage` is what the surface renders. */
  status: ApplicationStatus | null
  notes: string | null
  cv_badge: CVBadge | null
  /** An apply click this user never answered — the surface must ask again. */
  pending_apply: boolean
  saved_at: string | null
  applied_at: string | null
  /** The company's answer on an internship hosted on Myro. Beside his own
   *  record — never his stage, never his Yes. */
  employer_status?: EmployerStatus | null
  /** Does this entry still ask something — the landing rule's input. */
  needs_user: boolean
}

export interface CollectionResponse {
  entries: CollectionEntry[]
  /** Chip counts by stage. THE number — nav badge and both skins read this one. */
  stages: Record<CollectionStage, number>
  /** The stage to open on: the first one still asking something of the user. */
  landing: CollectionStage
  /** Ranked below the bar — they live on /market, not here. */
  below_bar_count: number
  /** Rejected for cause (scam tier / an honest Skip). */
  rejected_count: number
  /** Career-Ops vetting health — the "not AI-vetted — retry" banner's input. */
  match_health: MatchHealth
}

export interface ApplicationResponse {
  id: number
  job_id: string
  title: string
  company: string | null
  job_description?: string | null
  status: ApplicationStatus
  source: string
  applied_at: string | null
  response_at: string | null
  checkin_sent_at: string | null
  followed_up_at?: string | null
  closed_at?: string | null
  offer_received_at?: string | null
  notes: string | null
  created_at: string
  last_stage_changed_at?: string | null
  /** Deliberate apply/preparation intent. Priority jobs lead Collections. */
  /** Persisted Career Ops fit for this saved role, when it has been ranked. */
  match_score?: number | null
  /** They clicked Apply here and have not said whether they submitted. */
  pending_apply?: boolean
  is_first_offer?: boolean
  cv_badge?: CVBadge | null
  coins_earned?: number | null
  coin_balance?: number | null
  // First-class card data (list endpoint) — a tracked job renders the full
  // FeedCard via synthMatch, not an empty body.
  skills?: string[]
  matched_skills?: string[]
  missing_skills?: string[]
  location?: string | null
  location_city?: string | null
  location_country?: string | null
  location_mode?: "onsite" | "hybrid" | "remote" | "unknown" | null
  locations?: string[]
  job_summary?: string | null
  source_url?: string | null
  date_posted?: string | null
  seniority_level?: string | null
  work_mode?: string | null
  /** Corpus role bucket — the "more roles like this one" scope. */
  role_domain?: string | null
  min_years_experience?: number | null
  max_years_experience?: number | null
  listing_venue?: "career_page" | "myro" | null
  employment_kind?: "full_time" | "internship" | null
  stipend_low_inr?: number | null
  stipend_high_inr?: number | null
  duration_months?: number | null
  ppo?: boolean | null
}

export interface JobFileExtract {
  company: string
  role: string
  location: string
  job_description: string
  /** A link only: the live listing Myro holds at that page. */
  listing_job_id?: string | null
}

export interface JobPathTarget {
  skill: string
  is_primary: boolean
  selected_at?: string | null
  proof_count: number
}

export interface JobPathMilestone {
  id: string
  milestone_date: string
  skill: string
  is_primary: boolean
  template_id?: string | null
  title: string
  action: string
  proof_prompt?: string | null
  impact_prompt?: string | null
  proof?: string | null
  impact?: string | null
  confidence?: number | null
  completed_at?: string | null
}

export interface JobPathCVSummary {
  id?: number | null
  confidence: Record<string, string | number | boolean>
  snapshot_hash?: string | null
  ai_polished: boolean
  created_at?: string | null
}

export interface JobPathResponse {
  job_id: string
  job_title: string
  company: string | null
  source_url?: string | null
  listing_venue?: "career_page" | "myro" | string | null
  listing_confidence?: "active" | "uncertain" | "likely_closed" | "closed" | null
  job_description?: string | null
  location?: string | null
  location_city?: string | null
  location_mode?: string | null
  readiness_pct: number
  readiness_tier: Record<string, unknown>
  target_skills: JobPathTarget[]
  milestones: JobPathMilestone[]
  today_milestone: JobPathMilestone | null
  cv: JobPathCVSummary | null
  follow_up: Record<string, unknown> | null
  status: ApplicationStatus
  applied_at: string | null
}


export interface NameCountItem {
  name: string
  count: number
  last_seen_at?: string | null
  velocity_bins?: number[] | null
  country?: string | null
  industry?: string | null
}

export interface SkillCountItem {
  skill: string
  count: number
}

export interface JobSearchItem {
  job_id: string
  job_title: string
  company_name: string | null
  job_description: string | null
  location?: string | null
  location_city?: string | null
  location_country?: string | null
  location_mode?: "onsite" | "hybrid" | "remote" | "unknown" | null
  location_quality?: "ok" | "unknown" | null
}

export interface JobSearchResponse {
  jobs: JobSearchItem[]
  available_total: number
  returned_total: number
  page: number
  page_size: number
  has_next_page: boolean
}

// "fit" = the composite Best-fit rank (market filter rework). "fresh" = Newest.
// personal/company/role are legacy modes the UI no longer sends (cleanup-debt,
// CLAUDE.md OPEN BACKLOG #23) — kept so the API stays back-compatible.

export type CareerBand = "engineering_data" | "business_product_operations" | "research_people_public_impact" | "design_creative"

export interface JobFeedItem {
  job_id: string
  job_title: string
  company_name: string | null
  job_description: string | null
  location?: string | null
  location_city?: string | null
  location_country?: string | null
  location_mode?: "onsite" | "hybrid" | "remote" | "unknown" | null
  location_quality?: "ok" | "unknown" | null
  locations?: string[]
  role_domain?: string | null
  career_band?: CareerBand | null
  seniority_level?: string | null
  min_years_experience?: number | null
  max_years_experience?: number | null
  industry?: string | null
  source_url?: string | null
  first_seen?: string | null
  last_seen_at?: string | null  // day a verifier last found it open; null when unconfirmed
  is_stale?: boolean            // not confirmed open — warn before the Apply link 404s
  is_active: boolean
  skills: string[]
  matched_skills?: string[]  // which of `skills` the user's CV covers — ✓/✗ chip marking (T3-1)
  matched_skill_count: number
  target_role_match: number  // how many of the user's target roles this job covers
  // Matching-Brain badges from the cached eval (Consolidation D). Present only when
  // the brain already ran on this job for this user; absent = deterministic overlap.
  overall_score?: number | null
  grade?: string | null
  recommendation?: "Apply" | "Negotiate" | "Skip" | string | null
  legitimacy_tier?: "high_confidence" | "caution" | "suspicious" | string | null
  legitimacy_reason?: string | null
  archetype?: string | null
  // Match Verdict (server-derived, never in the client). Present only on cards the
  // brain has ranked; absent = an un-warmed browse row. Agent picks are ranked
  // and MUST carry a verdict — they used to omit it and fall back to overlap.
  match_score?: number | null
  verdict?: "strong" | "worth_it" | "stretch" | "checking" | null
  /** Which of the user's searches found this card. null = track 1 = the
   *  profile (every card for the 83% with one search), and also every card in
   *  the browse tail, which no search found at all. */
  track_id?: number | null
  /** The line written to the reader. A missing line is no lede. */
  pick_reason?: string | null
  is_strong?: boolean
  /** A real verdict from before the brain's rules or this person's facts last
   *  moved, listed after every current card and re-read in place. Shown as a
   *  motion state on the ring, never a word. */
  rereading?: boolean
  /** The company published only a title, so the verdict was read off it. */
  title_only?: boolean
  /** The person follows this company: its jobs are read first, even on a full
   *  list (#72 M0). The card says "You follow". */
  followed_company?: boolean
  /** The family retrieval matched against the user's target roles — the same
   *  vocabulary the role chips are written in, so they can narrow the list. */
  role_family?: string | null
  /** Why this job is on the list — the three facts retrieval chose it on. A list
   *  of forty that cannot say why is indistinguishable from forty that were not
   *  chosen. */
  on_direction?: boolean
  level_stated?: boolean
  checked_recently?: boolean
  /** Pay band in INR lakhs per annum, and whether even its top is under the
   *  person's pay floor. A floor never hides a card — it is said here. */
  ctc_low_lpa?: number | null
  ctc_high_lpa?: number | null
  ctc_basis?: "stated" | "estimated" | null
  pay_below_floor?: boolean | null
  listing_venue?: "career_page" | "myro" | null
  employment_kind?: "full_time" | "internship" | null
  stipend_low_inr?: number | null
  stipend_high_inr?: number | null
  duration_months?: number | null
  ppo?: boolean | null
  /** A post hosted on Myro: held until a person at Myro clears it. */
  hosted_review?: "pending" | "cleared" | "refused" | null
}

export type EmployerStatus = "seen" | "shortlisted" | "passed"

export interface HostedPost extends JobFeedItem {
  applicant_count: number
}

export interface HostedReviewItem extends JobFeedItem {
  poster_id: string | null
  /** Whoever posted it — the reviewer's clue that the company is real. */
  poster_email: string | null
}

export interface HostedApplicant {
  application_id: number
  name: string
  applied_at: string
  employer_status: EmployerStatus | null
}

export interface HostedApplicantView extends HostedApplicant {
  /** The CV he had on Myro when he applied, frozen then. */
  cv: AppliedVersion["cv_snapshot"] | null
  score: number | null
  skills: string[]
}

/** One card in the "Myro Agent Picks" band — a feed card plus the Career-Ops
 *  brain's rank + why-it-fits note (the curated editorial layer above the
 *  algorithm feed). GET /jobs/agent-picks. */
export interface AgentPickItem extends JobFeedItem {
  agent_rank: number
  agent_tier?: "bullseye" | "strong" | "reach" | string | null
  agent_comment: string
  /** How this pick graded against the direction the user chose, when the set was
   *  cut (backend `matching/direction_fit`). `null` on sets cut before the grade
   *  existed, which reads the same as `unknown`: no tag, because nobody graded
   *  it and a guess would be worse than silence. */
  agent_direction?: "on_direction" | "off_direction" | "unknown" | null
}

export interface AgentPicksResponse {
  picks: AgentPickItem[]
  total: number
  /** Directions the user rejected twice, which the pick gate has stopped
   *  choosing. Named on the band so the rule is visible and reversible. */
  passed_on?: string[]
}

/** On-demand single-job brain eval (Consolidation D) → POST /jobs/{id}/brain. */
export interface MatchBrainResult {
  job_id: string
  cached: boolean
  available: boolean
  overall_score?: number | null
  grade?: string | null
  recommendation?: "Apply" | "Negotiate" | "Skip" | string | null
  summary?: string | null
  /** The line written TO the reader, second person, checked by reader_voice on
   *  the way in. Absent until the row is rated under the v2 prompt. No summary
   *  stands in for it. */
  pick_reason?: string | null
  application_angle?: string | null
  role_fit?: number | null
  comp_fit?: number | null
  growth_fit?: number | null
  culture_fit?: number | null
  risk_score?: number | null
  strengths?: string[]
  concerns?: string[]
  archetype?: string | null
  legitimacy_tier?: "high_confidence" | "caution" | "suspicious" | string | null
  legitimacy_reason?: string | null
}

/** Where the career-ops read of this person's aspirations stands. */
export interface MarketJudgment {
  reading: boolean
  /** The list holds its target (15 good jobs) and the pile still has unread
   *  jobs — scrolling past the judged cards POSTs /jobs/feed/read-more (#75 T4). */
  can_read_more?: boolean
  /** True when judging is paused at 0 Myro Coins — infinite scroll pauses cleanly. */
  out_of_coins?: boolean
  /** True once every matching role in the cached Pile has been checked. */
  pile_exhausted?: boolean
  read: number
  pending: number
  cleared: number
  notice: string | null
  cause: "skills" | "aspirations" | null
  skills: string[]
  /** The cards on screen were judged against the CV this person replaced. */
  cv_replaced?: boolean
}

/** GET /jobs/feed — jobs the judge scored as worth this person's time.
 *  An unscored job is not in `jobs`. `shortlist_size` is 0 when the list
 *  is not truncated. */
export interface JobFeedResponse {
  jobs: JobFeedItem[]
  /** 0 when the judged list is not truncated. A positive cap is what the
   *  client uses to append "the closest we found". */
  shortlist_size: number
  /** Equal to `jobs.length` on this list: every card has been judged. */
  ranked_count: number
  judgment?: MarketJudgment | null
}

/** POST /jobs/feed/warm — queues the ranking. The request does not rank.
 *  `pending` means a warm is in flight; re-read GET /jobs/feed for `ranked_count`. */
export interface FeedWarmResponse {
  ready: boolean
  warmed: number
  pending?: boolean
}

export interface HiddenJobItem {
  job_id: string
  job_title: string
  company_name: string | null
  location: string | null
  dismissed_at: string | null
}

export interface MarketAnalytics {
  total_jobs: number
  total_companies: number
  total_industries: number
  latest_batch?: string | null
  total_jobs_today?: number
  jobs_added_1h?: number
  companies_added_7d?: number
  by_company: NameCountItem[]
  by_industry: NameCountItem[]
  by_role: NameCountItem[]
  by_location_city: NameCountItem[]
  by_location_country: NameCountItem[]
  by_location_mode: NameCountItem[]
  /** Live role families per industry, compiled into the Tier-0 analytics snapshot. */
  industry_roles: Record<string, NameCountItem[]>
  /** Market-wide top skills by active-job count — universal, same for every
   *  user. Powers the /market rail's "Skill-demand movers". */
  top_skills: SkillCountItem[]
}

export interface EntitySkillsData {
  entity: string
  type: string
  skills: SkillCountItem[]
}

export interface SkillHeatmapData {
  matrix: Record<string, Record<string, number>>
}

export type SkillDemandWindow = "30d" | "all"

/** One skill a city is hiring for. `companies` is not decoration: a role count
 *  alone cannot tell a broad market from one employer's bulk posting. */
export interface SkillDemandItem {
  skill: string
  roles: number
  companies: number
}

export interface SkillDemand {
  city: string
  window: SkillDemandWindow
  skills: SkillDemandItem[]
  /** When the snapshot was computed — shown, so a stale corpus reads as stale. */
  computed_at?: string | null
}

export interface SkillDemandCityItem {
  city: string
  live_roles: number
}

export interface SkillDemandCities {
  cities: SkillDemandCityItem[]
  computed_at?: string | null
}

// ── Market reads for the open MCP door (`/partner/v1/market/*`, market.read) ──
// Read server-side by app/mcp/open with a partner key; never by the browser.

export interface MarketJob {
  job_id: string
  title: string
  company: string | null
  location_city: string | null
  location_country: string | null
  work_mode: string | null
  /** The day the crawler discovered it, YYYY-MM-DD. */
  first_seen: string | null
}

export interface MarketJobsResponse {
  jobs: MarketJob[]
  total: number
  /** Filters dropped to reach real roles, e.g. ["location"]. */
  relaxed: string[]
}

export interface RoleFamilySkills {
  family: string
  open_roles: number
  core_skills: string[]
}

export interface RoleSkillsResponse {
  role: string
  families: RoleFamilySkills[]
  refreshed_at: string | null
}

/** Company demand pulse (Signal Thread S2). pulse === null = live but no signal. */
export interface CompanyPulseItem {
  company_name: string
  open_roles: number
  weekly_delta: number
  pulse: number | null
  series: number[]
}

export interface CompanyPulseResponse {
  companies: CompanyPulseItem[]
}

/** Company with an indexable detail page (>=1 live listing) — sitemap allowlist. */
export interface IndexableCompanyItem {
  name: string
  active_count: number
}
export interface IndexableCompaniesResponse {
  companies: IndexableCompanyItem[]
  /** An upstream cold-cache failure is not a real empty result. Omitted by
   * the pre-contract backend, where every response was completed data. */
  status?: "ready" | "unavailable"
}

/** New-this-week (company × skill) role count — the gap-alert signal (S3). */
export interface CompanyGapSignalItem {
  company_name: string
  skill: string
  new_roles: number
}

export interface CompanyGapSignalsResponse {
  signals: CompanyGapSignalItem[]
}

export interface JobLocationFilters {
  locationCity?: string | null
  locationCountry?: string | null
  locationMode?: "onsite" | "hybrid" | "remote" | "unknown" | null
}

export interface SkillGapItem {
  skill: string
  is_primary: boolean
  user_level: number
  required_level: number
  missing: boolean
}

export interface SkillGapResponse {
  job_id: string
  job_title: string
  company: string | null
  skills: SkillGapItem[]
  gap_pct: number
  total_required: number
  missing_count: number
}

/** One reach search — opened in the user's own browser (ADR-0018). */
export interface ReachSearchItem {
  label: string
  url: string
  kind: "linkedin" | "google"
}

export interface ReachSearchResponse {
  reporting_target: string | null
  function: string
  target_titles: string[]
  primary: ReachSearchItem | null
  alternates: ReachSearchItem[]
}

export interface ReachPack {
  outreach_message: string
  referral_ask: string
  timing: string
  warm_intro: string
}

export interface ReachPackResponse {
  purchased: boolean
  pack: ReachPack | null
  new_coin_balance: number | null
  /** A run for this pack is working now (`lib/run-wait.ts`). */
  building?: boolean
}

/** ADR-0018 Path 3 — a person the user nominated, not a scrape. */
export type ReachTargetStatus = "queued" | "sent" | "followed_up" | "replied" | "stopped"

export interface ReachTarget {
  id: string
  job_id: string | null
  profile_url: string
  display_name: string
  company: string | null
  role_title: string | null
  status: ReachTargetStatus
  connect_note: string
  followup_note: string
  referral_ask: string
  sent_at: string | null
  followup_due_at: string | null
  replied_at: string | null
  due: boolean
  created_at: string | null
}

export interface ReachTargetList {
  targets: ReachTarget[]
  due_count: number
}

// Preparations room day-of brief (charge-on-success, replay free).
export interface PrepBriefLead {
  story: string
  why: string
}

export interface PrepBrief {
  snapshot: string
  leads: PrepBriefLead[]
  likely_questions: string[]
  watch_out: string
  plan: string[]
}

export interface PrepBriefResponse {
  purchased: boolean
  brief: PrepBrief | null
  new_coin_balance: number | null
  /** A run for this brief is working now (`lib/run-wait.ts`). */
  building?: boolean
}

export interface UserSkillDemandItem {
  skill: string
  display_name: string
  current_level: number
  proficiency_title: string
  target_level: number | null
  needs_upgrade: boolean
  job_count_30d: number
  weighted_demand: number
  demand_band?: DemandBand
}

export type DemandBand = "very_high" | "high" | "moderate" | "low" | "none"

export interface UserSkillDemandResponse {
  skills: UserSkillDemandItem[]
  total: number
}

export interface CompanyOpenRoleItem {
  job_id: string
  job_title: string
  location_city?: string | null
  location_country?: string | null
  location_mode?: string | null
  created_at?: string | null
}
export interface CompanyOpenRolesResponse {
  company: string
  jobs: CompanyOpenRoleItem[]
}

export interface CompanyHiringItem {
  company_name: string
  open_count: number
  location_country?: string | null
  last_seen_at?: string | null
}
export interface TopCompaniesAtResponse {
  kind: "industry" | "city"
  value: string
  companies: CompanyHiringItem[]
}
export type TopCompaniesSort = "roles" | "discovered"

export interface GlobalJobHit {
  job_id: string
  job_title: string
  company_name?: string | null
  location_city?: string | null
  location_country?: string | null
  location_mode?: string | null
  created_at?: string | null
}
export interface GlobalJobSearchResponse {
  query: string
  hits: GlobalJobHit[]
}

export interface InternshipsResponse {
  jobs: JobFeedItem[]
}

export interface HostedInternshipInput {
  company_name: string
  job_title: string
  employment_kind?: "full_time" | "internship"
  stipend_low_inr?: number | null
  stipend_high_inr?: number | null
  duration_months?: number | null
  ppo?: boolean
  /** A job's years from (0 = fresher) and optional to. Not sent for an internship. */
  min_years_experience?: number | null
  max_years_experience?: number | null
  location?: string | null
  location_mode?: "onsite" | "hybrid" | "remote"
  job_description: string
  skills?: string[]
}

// Deterministic fit % for a batch of jobs against the caller's CV skills —
// powers the logged-in /intel drill. Same `_compute_overlap` the analyse path
// uses, so the number matches the dashboard. No charge, no LLM, no persist.
export interface JobFitItem {
  job_id: string
  overlap_score: number
  matched_skills: string[]
  matched_count: number
  total_skills: number
}
export interface JobFitBatchResponse {
  fits: JobFitItem[]
}

export interface IntentChatMessage {
  role: "user" | "assistant"
  content: string
}

export interface IntentFilterDiff {
  add_roles: string[]
  remove_roles: string[]
  locations: string[]
  seniority: string | null
  work_mode: string | null
  salary: string | null
  /** The three Career-Ops inputs the Myro Search pre-flight exposes. The
   *  concierge proposes them so a conversation can fill every row the run
   *  actually uses — the pre-flight applies them to its DRAFT and persists only
   *  on Run/Save. */
  deal_breakers: string[]
  career_goal: string | null
  superpower: string | null
}

export interface RoleDoorJob {
  job_id: string
  title: string
  company: string | null
  location_city: string | null
  location_country: string | null
  location_mode: string | null
  /** ISO day the listing was first seen. */
  first_seen: string | null
}

export interface RoleDoorResponse {
  roles: { slug: string; label: string }[]
  /** The role these jobs are for; null for a typed search. */
  role: string | null
  from_programme: boolean
  total: number
  /** The count hit the read's ceiling: show "500+". */
  capped: boolean
  jobs: RoleDoorJob[]
}

export const jobs = {
  companySkillIntelligence: (company: string, limit = 20) =>
    request<CompanySkillIntelligence>(
      `/companies/${encodeURIComponent(company)}/skill-intelligence?limit=${limit}`,
    ),

  searchCompanies: (q: string, limit = 10) =>
    request<string[]>(`/jobs/companies/search?q=${encodeURIComponent(q)}&limit=${limit}`),

  listAtCompany: (company: string, limit = 6, locationCountry?: string | null) => {
    const params = new URLSearchParams({ limit: String(limit) })
    if (locationCountry && locationCountry.trim()) {
      params.set("location_country", locationCountry.trim())
    }
    return request<CompanyOpenRolesResponse>(
      `/jobs/at/${encodeURIComponent(company)}?${params.toString()}`,
    )
  },

  topCompaniesAt: (group: { kind: "industry" | "city"; name: string }, limit = 8, sortBy: TopCompaniesSort = "roles") => {
    const params = new URLSearchParams({ limit: String(limit) })
    params.set(group.kind, group.name)
    params.set("sort_by", sortBy)
    return request<TopCompaniesAtResponse>(`/jobs/companies-at?${params.toString()}`)
  },

  fitBatch: (token: string, jobIds: string[]) =>
    request<JobFitBatchResponse>("/jobs/fit-batch", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ job_ids: jobIds }),
    }),

  globalSearch: (q: string, limit = 12) =>
    request<GlobalJobSearchResponse>(
      `/jobs/search/global?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),
  internships: (opts?: { venue?: "myro"; token?: string }) => {
    const params = new URLSearchParams()
    if (opts?.venue) params.set("venue", opts.venue)
    const q = params.toString()
    return request<InternshipsResponse>(`/jobs/internships${q ? `?${q}` : ""}`, {
      headers: opts?.token ? { Authorization: `Bearer ${opts.token}` } : undefined,
    })
  },
  internship: (jobId: string) =>
    request<JobFeedItem>(`/jobs/internships/${encodeURIComponent(jobId)}`),
  /** How many people on Myro a post reaches. Public: she has no account yet. */
  internshipReach: (input: {
    city: string
    remote: boolean
    skills: string[]
    kind: "internship" | "full_time"
    minYears: number | null
  }) => {
    const params = new URLSearchParams({
      remote: String(input.remote),
      skills: input.skills.join(","),
      kind: input.kind,
    })
    if (input.city.trim()) params.set("city", input.city.trim())
    if (input.kind === "full_time" && input.minYears != null) params.set("min_years", String(input.minYears))
    return request<{ matched: number; active_30d: number }>(`/jobs/internships/reach?${params.toString()}`)
  },
  /** Paid internships hosted on Myro that fit him, plus how many are live in all. */
  internshipsForYou: (token: string) =>
    request<{ total: number; jobs: JobFeedItem[] }>("/jobs/internships/for-you", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** The recruiter's own internships, any review state, with applicant counts. */
  myInternships: (token: string) =>
    request<{ jobs: HostedPost[] }>("/jobs/internships/mine", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  internshipApplicants: (token: string, jobId: string) =>
    request<{ applicants: HostedApplicant[] }>(`/jobs/internships/${encodeURIComponent(jobId)}/applicants`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Opening an applicant marks him seen. */
  internshipApplicant: (token: string, jobId: string, applicationId: number) =>
    request<HostedApplicantView>(
      `/jobs/internships/${encodeURIComponent(jobId)}/applicants/${applicationId}`,
      { headers: { Authorization: `Bearer ${token}` } },
    ),
  decideApplicant: (token: string, jobId: string, applicationId: number, status: "shortlisted" | "passed") =>
    request<HostedApplicantView>(
      `/jobs/internships/${encodeURIComponent(jobId)}/applicants/${applicationId}`,
      { method: "PUT", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify({ status }) },
    ),
  /** Held posts waiting for Myro's check. Owner operators only. */
  reviewQueue: (token: string) =>
    request<{ jobs: HostedReviewItem[] }>("/jobs/internships/review", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  reviewInternship: (token: string, jobId: string, decision: "clear" | "refuse") =>
    request<HostedReviewItem>(`/jobs/internships/${encodeURIComponent(jobId)}/review`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ decision }),
    }),
  postInternship: (token: string, body: HostedInternshipInput) =>
    request<JobFeedItem>("/jobs/internships", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  applyInternship: (token: string, jobId: string, body?: { notes?: string | null }) =>
    request<ApplicationResponse>(`/jobs/internships/${encodeURIComponent(jobId)}/apply`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body ?? {}),
    }),

  analytics: (
    roleDomain?: string | null,
    locationFilters?: JobLocationFilters,
  ) => {
    const params = new URLSearchParams()
    if (roleDomain && roleDomain.trim()) {
      params.set("role_domain", roleDomain.trim())
    }
    if (locationFilters?.locationCity && locationFilters.locationCity.trim()) {
      params.set("location_city", locationFilters.locationCity.trim())
    }
    if (locationFilters?.locationCountry && locationFilters.locationCountry.trim()) {
      params.set("location_country", locationFilters.locationCountry.trim())
    }
    if (locationFilters?.locationMode && locationFilters.locationMode.trim()) {
      params.set("location_mode", locationFilters.locationMode.trim())
    }
    const query = params.toString()
    return request<MarketAnalytics>(`/jobs/analytics${query ? `?${query}` : ""}`)
  },
  analyticsForMe: (
    token: string,
    cluster?: string | null,
    locationFilters?: JobLocationFilters,
  ) => {
    const params = new URLSearchParams()
    if (cluster && cluster.trim()) params.set("cluster", cluster.trim())
    if (locationFilters?.locationCity && locationFilters.locationCity.trim()) {
      params.set("location_city", locationFilters.locationCity.trim())
    }
    if (locationFilters?.locationCountry && locationFilters.locationCountry.trim()) {
      params.set("location_country", locationFilters.locationCountry.trim())
    }
    if (locationFilters?.locationMode && locationFilters.locationMode.trim()) {
      params.set("location_mode", locationFilters.locationMode.trim())
    }
    const query = params.toString()
    return request<MarketAnalytics>(`/jobs/analytics/me${query ? `?${query}` : ""}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
  },
  skillDemandCities: () => request<SkillDemandCities>("/jobs/skill-demand/cities"),
  skillDemand: (city: string, window: SkillDemandWindow = "30d", limit = 8) => {
    const params = new URLSearchParams({ city, window, limit: String(limit) })
    return request<SkillDemand>(`/jobs/skill-demand?${params.toString()}`)
  },
  skillHeatmap: (companies: string[], skills: string[]) => {
    const params = new URLSearchParams({
      companies: companies.join(","),
      skills: skills.join(","),
    })
    return request<SkillHeatmapData>(`/jobs/analytics/skill-heatmap?${params.toString()}`)
  },
  companyPulse: (companies: string[]) => {
    const params = new URLSearchParams({ companies: companies.join(",") })
    return request<CompanyPulseResponse>(`/jobs/companies/pulse?${params.toString()}`)
  },
  // SEO-indexing allowlist: companies whose detail page has real content
  // (>=1 live listing). The sitemap emits only these (Fix 1, GSC report
  // 2026-07-23) so Google isn't sent thin/empty company pages.
  indexableCompanies: () =>
    request<IndexableCompaniesResponse>(`/jobs/companies/indexable`),
  companyGapSignals: (companies: string[], skills: string[]) => {
    const params = new URLSearchParams({ companies: companies.join(","), skills: skills.join(",") })
    return request<CompanyGapSignalsResponse>(`/jobs/companies/gap-signals?${params.toString()}`)
  },
  analyticsEntitySkills: (
    entity: string,
    type: "company" | "industry",
    locationFilters?: JobLocationFilters,
  ) => {
    const params = new URLSearchParams({ entity, type })
    if (locationFilters?.locationCity?.trim()) params.set("location_city", locationFilters.locationCity.trim())
    if (locationFilters?.locationCountry?.trim()) params.set("location_country", locationFilters.locationCountry.trim())
    if (locationFilters?.locationMode?.trim()) params.set("location_mode", locationFilters.locationMode.trim())
    return request<EntitySkillsData>(`/jobs/analytics/skills?${params.toString()}`)
  },
  search: (
    company: string,
    options?: {
      roleDomain?: string | null
      skill?: string | null
      locationCity?: string | null
      locationCountry?: string | null
      locationMode?: "onsite" | "hybrid" | "remote" | "unknown" | null
      page?: number | null
      pageSize?: number | null
    },
  ) => {
    const normalizedCompany = company.trim()
    if (!normalizedCompany) {
      throw new Error("company is required")
    }
    const params = new URLSearchParams()
    params.set("company", normalizedCompany)
    if (options?.roleDomain && options.roleDomain.trim()) {
      params.set("role_domain", options.roleDomain.trim())
    }
    if (options?.skill && options.skill.trim()) {
      params.set("skill", options.skill.trim())
    }
    if (options?.locationCity && options.locationCity.trim()) {
      params.set("location_city", options.locationCity.trim())
    }
    if (options?.locationCountry && options.locationCountry.trim()) {
      params.set("location_country", options.locationCountry.trim())
    }
    if (options?.locationMode && options.locationMode.trim()) {
      params.set("location_mode", options.locationMode.trim())
    }
    if (options?.page && options.page > 0) {
      params.set("page", String(options.page))
    }
    if (options?.pageSize && options.pageSize > 0) {
      params.set("page_size", String(options.pageSize))
    }
    return request<JobSearchResponse>(`/jobs/search?${params.toString()}`)
  },
  /** The finite list. It takes no parameters — retrieval decides level,
   *  direction, location and the draining queue in SQL, and every narrowing the
   *  filters sheet used to offer is a view filter over cards already in hand. */
  feed: (token: string) =>
    request<JobFeedResponse>("/jobs/feed", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Queue a ranking of the list. The request returns when the job is queued,
   *  not when the brain has read the rows — that used to be one POST awaited
   *  for 7s against ~100s of judgment, and the abandonment was reported as
   *  `{warmed: 0}`. Re-read GET /jobs/feed; `ranked_count` is how many rows
   *  are read. */
  warmFeed: (token: string, signal?: AbortSignal) =>
    request<FeedWarmResponse>("/jobs/feed/warm", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      signal,
    }),
  /** POST /jobs/feed/read-more — read past a full list: one more list's worth
   *  of jobs. The request does not rank; re-read GET /jobs/feed as for a warm. */
  readMore: (token: string) =>
    request<FeedWarmResponse>("/jobs/feed/read-more", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** The curated "Myro Agent Picks" band — the brain's hand-vetted shortlist that
   *  sits above the algorithm feed. Empty list for users with no picks. */
  agentPicks: (token: string) =>
    request<AgentPicksResponse>(`/jobs/agent-picks`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** "Show these again" — moves the window skips are counted from. Keeps every
   *  reason the user gave; only stops the old ones deciding anything. */
  clearPassedOn: (token: string) =>
    request<void>(`/jobs/agent-picks/passed-on`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  skipJob: (token: string, jobId: string) =>
    request<void>(`/jobs/feed/${encodeURIComponent(jobId)}/skip`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  unskipJob: (token: string, jobId: string) =>
    request<void>(`/jobs/feed/${encodeURIComponent(jobId)}/skip`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  hiddenJobs: (token: string) =>
    request<HiddenJobItem[]>("/jobs/feed/hidden", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  mySkillDemand: (token: string) =>
    request<UserSkillDemandResponse>("/jobs/my-skills/demand", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  matches: (token: string) =>
    request<JobMatchesResponse>("/jobs/matches", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  dismissMatchCard: (token: string, jobId: string) =>
    request<void>(`/jobs/matches/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** FREE re-vet after a failed / un-vetted match run (NOT the paid refresh).
   *  Server gates it on match_health being failed/overlap_only. */
  retryMatches: (token: string) =>
    request<MatchRetryResponse>("/jobs/matches/retry", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** On-demand Matching-Brain for one job. Durable Answer: stored verdict or
   *  available=false, and a named write is enqueued if missing. Fire on drawer
   *  open. Never waits on a model. */
  ensureBrain: (token: string, jobId: string) =>
    request<MatchBrainResult>(`/jobs/${encodeURIComponent(jobId)}/brain`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Conditional Feed State read. Pass the last ETag; a match returns "unchanged". */
  feedState: async (token: string, etag: string | null): Promise<FeedStateResult> => {
    const r = await requestConditional("/jobs/feed-state", token, etag)
    if (r.status === 304) return { status: "unchanged", etag: r.etag }
    return { status: "fresh", etag: r.etag, data: r.json as FeedState }
  },
  /** Structured feedback. Idempotent on client_event_id; can throw 429 on the quality cap. */
  submitFeedback: (token: string, input: JobFeedbackInput) =>
    request<JobFeedbackReceipt>("/jobs/feedback", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(input),
    }),
  /** Batched Job Pulse. Caller must pass 1-100 unique, nonblank IDs; order is preserved. */
  pulses: (token: string, jobIds: string[]) =>
    request<{ pulses: JobPulse[] }>("/jobs/pulses", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ job_ids: jobIds }),
    }),
  refresh: (token: string) =>
    request<RefreshTicketResponse>("/jobs/refresh", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  refreshStatus: (token: string, ticketId: string) =>
    request<RefreshStateResponse>(`/jobs/refresh/${encodeURIComponent(ticketId)}`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  applications: (token: string) =>
    request<ApplicationResponse[]>("/jobs/applications", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  contributions: (token: string) =>
    request<JobProvenance>("/jobs/contributions", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  getFiling: (token: string, jobId: string) =>
    request<JobFiling>(`/jobs/${encodeURIComponent(jobId)}/filing`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Store the Yes to file this CV. The server refuses unless the gate is open,
   *  and a stored Yes does not mark the job applied. */
  approveFiling: (token: string, jobId: string) =>
    request<JobFiling>(`/jobs/${encodeURIComponent(jobId)}/filing`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ yes: true }),
    }),
  /** Store the sheet PDF that was just downloaded, so the extension can attach it. */
  saveFilingResume: (token: string, jobId: string, body: { filename: string; pdf_base64: string }) =>
    request<void>(`/jobs/${encodeURIComponent(jobId)}/filing/resume`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  /** The two referral notes after a confirmed application (empty until then). */
  getFilingNotes: (token: string, jobId: string) =>
    request<JobFilingNotes>(`/jobs/${encodeURIComponent(jobId)}/filing/notes`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  recordApplyIntent: (token: string, jobId: string, input: ApplyIntentInput) =>
    request<void>(`/jobs/${encodeURIComponent(jobId)}/apply-intents`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(input),
    }),
  /** "Not yet" / "Couldn't apply": the "did you submit?" question is answered
   *  and stops. "Yes" answers it through `updateApplication`. */
  answerApplyIntent: (token: string, jobId: string) =>
    request<void>(`/jobs/${encodeURIComponent(jobId)}/apply-intents/answer`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Is this listing still live? Verified on demand when the last verdict is
   *  stale, so a ghost is caught before the user spends effort on it. */
  liveness: (token: string, jobId: string) =>
    request<JobLiveness>(`/jobs/${encodeURIComponent(jobId)}/liveness`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Up to three open roles like this one, for when it is gone. */
  similarOpen: (token: string, jobId: string) =>
    request<SimilarOpen>(`/jobs/${encodeURIComponent(jobId)}/similar-open`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  submitReview: (
    token: string,
    jobId: string,
    data: { star_rating: number; last_stage: string; written_note?: string | null },
  ) =>
    request<ApplicationReview>(`/jobs/applications/${encodeURIComponent(jobId)}/review`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(data),
    }),
  /** The Collection Record — one read, one entry per job (CONTEXT.md).
   *  Replaces the three the surface used to make (applications + matches +
   *  pulses) and the partition each skin derived from them. */
  collection: (token: string) =>
    request<CollectionResponse>("/jobs/collections", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  saveJob: (token: string, jobId: string) =>
    request<ApplicationResponse>(`/jobs/save/${encodeURIComponent(jobId)}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** A company's live openings (public read) — powers the drawer's one-tap
   *  "collect more roles here" list. */
  companyJobs: (company: string) =>
    request<CompanyJobsResponse>(
      `/companies/${encodeURIComponent(company)}/jobs?page=1&page_size=50`,
    ),
  reportInactive: (token: string, jobId: string) =>
    request<{ report_count: number; already_reported: boolean; coins_earned: number }>(
      `/jobs/${encodeURIComponent(jobId)}/report`,
      { method: "POST", headers: { Authorization: `Bearer ${token}` } },
    ),
  updateApplication: (
    token: string,
    jobId: string,
    data: { status: ApplicationStatus; surface: AppliedSurface; notes?: string | null; company_response?: string | null; followed_up?: boolean | null },
  ) =>
    request<ApplicationResponse>(`/jobs/applications/${jobId}`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(data),
    }),
  removeTrackerJob: (token: string, jobId: string) =>
    request<void>(`/jobs/tracker/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  restoreTrackerJob: (token: string, jobId: string) =>
    request<void>(`/jobs/tracker/${encodeURIComponent(jobId)}/restore`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  importPreview: (
    token: string,
    body: { role_name: string; company_name?: string | null; location?: string | null; job_description: string; source_url?: string | null },
  ) =>
    request<{
      role_name: string
      company_name: string | null
      location: string | null
      job_description: string
      primary_skills: Array<{ label: string; taxonomy_key: string | null; confidence: number }>
      secondary_skills: Array<{ label: string; taxonomy_key: string | null; confidence: number }>
      emerging_skills: Array<{ label: string; skill_type: string; source: string }>
      warnings: string[]
    }>("/jobs/import/preview", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  importJob: (
    token: string,
    body: {
      role_name: string
      company_name?: string | null
      location?: string | null
      job_description: string
      source_url?: string | null
      source_platform?: string | null
      primary_skills: string[]
      secondary_skills: string[]
      emerging_skills?: Array<{ label: string; skill_type: string; source: string }>
      status?: ApplicationStatus
      /** The pasted link was a live listing Myro holds: save that listing. */
      listing_job_id?: string | null
    },
  ) =>
    request<ApplicationResponse>("/jobs/import", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ emerging_skills: [], ...body }),
    }),
  // Parse an uploaded job posting (PDF / DOCX / image) into tracker fields.
  // Multipart, so it bypasses `request`'s JSON body handling. Free — no XP.
  extractFile: async (token: string, file: File): Promise<JobFileExtract> => {
    const form = new FormData()
    form.append("file", file)
    const res = await fetch(`${BASE}/jobs/import/extract-file`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    })
    const body = await res.json().catch(() => null)
    if (!res.ok) throw new Error(extractError(body, res.status))
    return body as JobFileExtract
  },
  // Fetch a public posting URL server-side and parse it into tracker fields.
  // SSRF-guarded on the backend. Free — no XP. A model rewrites the whole
  // posting, so it is an LLM call: ~30s, past the 15s default.
  extractUrl: (token: string, url: string): Promise<JobFileExtract> =>
    request<JobFileExtract>("/jobs/import/extract-url", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url }),
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  // Read a pasted job description into tracker fields. Free, and an LLM call.
  extractText: (token: string, text: string): Promise<JobFileExtract> =>
    request<JobFileExtract>("/jobs/import/extract-text", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ text }),
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  skillGap: (token: string, jobId: string) =>
    request<SkillGapResponse>(`/jobs/${jobId}/skill-gap`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** The first screen's roles and the live jobs for one (`routers/jobs/door`).
   *  No role and no query: the role the person's partner programme points at. */
  door: (token: string, pick: { role?: string; q?: string } = {}) => {
    const params = new URLSearchParams()
    if (pick.role) params.set("role", pick.role)
    if (pick.q) params.set("q", pick.q)
    const query = params.toString()
    return request<RoleDoorResponse>(`/jobs/door${query ? `?${query}` : ""}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
  },
  /** Full JD, on demand. List payloads carry only a 600-char snippet; call this
   *  when `job_description_truncated` is set and the user opened the JD panel. */
  jobDescription: (token: string, jobId: string) =>
    request<{ job_id: string; job_description: string }>(`/jobs/${jobId}/description`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Free reach search (ADR-0018 Path 2): roles to search for + URLs the user
   *  opens in their own browser. Myro reads the job by id from its own record
   *  and never fetches the results. */
  reachSearch: (token: string, jobId: string) =>
    request<ReachSearchResponse>(`/jobs/${encodeURIComponent(jobId)}/reach/search`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Purchased-state for a job's outreach pack — no charge (UI gate). */
  getReachPack: (token: string, jobId: string) =>
    request<ReachPackResponse>(`/jobs/${encodeURIComponent(jobId)}/reach/pack`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Generate the 50-coin outreach pack (charge-on-success; replay free).
   *  An LLM call, so it waits as long as the model does: on the 15s default the
   *  card said it failed while the server delivered, charged and cached. */
  createReachPack: (token: string, jobId: string) =>
    request<ReachPackResponse>(`/jobs/${encodeURIComponent(jobId)}/reach/pack`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  listReachTargets: (token: string, opts?: { jobId?: string | null; due?: boolean }) => {
    const q = new URLSearchParams()
    if (opts?.jobId) q.set("job_id", opts.jobId)
    if (opts?.due) q.set("due", "true")
    const suffix = q.toString() ? `?${q.toString()}` : ""
    return request<ReachTargetList>(`/jobs/reach/targets${suffix}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
  },
  createReachTarget: (
    token: string,
    body: {
      profile_url: string
      display_name: string
      company?: string | null
      role_title?: string | null
      job_id?: string | null
    },
  ) =>
    request<ReachTarget>(`/jobs/reach/targets`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  advanceReachTarget: (token: string, targetId: string, action: "sent" | "followed_up" | "replied" | "stopped") =>
    request<ReachTarget>(`/jobs/reach/targets/${encodeURIComponent(targetId)}/advance`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ action }),
    }),
  /** Purchased-state for a job's day-of brief — no charge (UI gate). */
  getPrepBrief: (token: string, jobId: string) =>
    request<PrepBriefResponse>(`/jobs/${encodeURIComponent(jobId)}/prep/brief`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Generate the 30-coin day-of brief (charge-on-success; replay free).
   *  Up to two LLM calls — the room's coverage panel on a cache miss, then the
   *  brief — so it gets the LLM ceiling, like /cv/jd-coverage alone does. */
  createPrepBrief: (token: string, jobId: string) =>
    request<PrepBriefResponse>(`/jobs/${encodeURIComponent(jobId)}/prep/brief`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      timeoutMs: LLM_REQUEST_TIMEOUT_MS,
    }),
  /** How many own-connections the user has uploaded (warm-intro source). */
  connectionsStatus: (token: string) =>
    request<{ count: number }>(`/cv/connections`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Forget every uploaded connection (undo for the dump auto-save). */
  clearConnections: (token: string) =>
    request<{ count: number }>(`/cv/connections`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Upload the user's own LinkedIn Connections.csv export (ADR-0018 Path 1). */
  uploadConnections: async (token: string, file: File): Promise<{ count: number }> => {
    const form = new FormData()
    form.append("file", file)
    const res = await fetch(`${BASE}/cv/connections/upload`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    })
    if (!res.ok) {
      const msg = await res.text().catch(() => "Upload failed")
      throw new Error(msg)
    }
    return res.json()
  },
  path: (token: string, jobId: string) =>
    request<JobPathResponse>(`/jobs/applications/${encodeURIComponent(jobId)}/path`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  updateTargets: (token: string, jobId: string, targets: Array<{ skill: string; is_primary?: boolean | null }>) =>
    request<JobPathResponse>(`/jobs/applications/${encodeURIComponent(jobId)}/targets`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ targets }),
    }),
  updateMilestone: (
    token: string,
    jobId: string,
    milestoneId: string,
    data: { proof?: string | null; impact?: string | null; confidence?: number | null; completed?: boolean },
  ) =>
    request<JobPathMilestone>(`/jobs/applications/${encodeURIComponent(jobId)}/milestones/${encodeURIComponent(milestoneId)}`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(data),
    }),
  /** Correct a mis-parsed role/company on an imported (ext_) job. */
  updateImportedDetails: (token: string, jobId: string, data: { title?: string; company?: string }) =>
    request<{ job_id: string; job_title: string; company: string | null }>(
      `/jobs/applications/${encodeURIComponent(jobId)}/imported-details`,
      { method: "PATCH", headers: { Authorization: `Bearer ${token}` }, body: JSON.stringify(data) },
    ),
}

// ── Skills ────────────────────────────────────────────────────────────────────

export interface Skill {
  id: number
  taxonomy_key: string
  display_name: string
  lightcast_id?: string
  l1_domain: string
  l2_cluster: string
}

export const skills = {
  all: () => request<{ skills: Skill[]; total: number }>("/skills").then((response) => response.skills),
  domains: () => request<string[]>("/skills/domains"),
}

// ── Billing ──────────────────────────────────────────────────────────────────

export type BillingProduct = "apply_pack" | "myrology" | "filing_intake"

export const BILLING_PRODUCT_AMOUNT_PAISE: Record<BillingProduct, number> = {
  apply_pack: 19900,
  myrology: 29900,
  filing_intake: 59900,
}

export interface RazorpayOrderResponse {
  order_id: string
  amount: number
  currency: string
  product: string
}

export interface RazorpayVerifyPayload {
  razorpay_payment_id: string
  razorpay_order_id: string
  razorpay_signature: string
}

export interface RazorpayVerifyResponse {
  success: boolean
  coins_earned: number
  new_coin_balance: number
  product: string
  myrology_unlocked: boolean
}

/** 202: money is in, the grant has not finished; the next arrival finishes it. */
export interface RazorpayGrantPending {
  outcome: "grant_pending"
}

export type RazorpayVerifyResult = RazorpayVerifyResponse | RazorpayGrantPending

export interface CatalogueProduct {
  alias: BillingProduct
  price_paise: number
  coins: number
  human_checks: number
  available: boolean
  unavailable_reason: string | null
}

export interface Catalogue {
  products: CatalogueProduct[]
  human_check: {
    checks_full: boolean
    /** When a Human Check bought now comes back. */
    ready_by: string
    linkedin_coins: number
  }
}

const BILLING_RECEIPT_PREFIX: Record<BillingProduct, string> = {
  apply_pack: "ap",
  myrology: "myro",
  filing_intake: "fi",
}

export const billing = {
  createOrder: (token: string, product: BillingProduct, jobId?: string, surface?: SaleSurface) =>
    request<RazorpayOrderResponse>("/api/create-order", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        amount: BILLING_PRODUCT_AMOUNT_PAISE[product],
        currency: "INR",
        product,
        receipt: `${BILLING_RECEIPT_PREFIX[product]}_${Date.now()}`,
        ...(jobId ? { job_id: jobId } : {}),
        ...(surface ? { surface } : {}),
      }),
    }),

  /** Public. Every buy button renders from this. */
  catalogue: () => request<Catalogue>("/api/catalogue"),

  verifyPayment: (token: string, payload: RazorpayVerifyPayload) =>
    request<RazorpayVerifyResult>("/api/verify-payment", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
}

export interface FilingIntake {
  saved: boolean
  target_role: string
  cities: string
  portals: string
  consented: boolean
  paid: boolean
}

export const filingIntake = {
  get: (token: string) =>
    request<FilingIntake>("/filing-intake", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  save: (
    token: string,
    body: { target_role: string; cities: string; portals: string; consent: boolean },
  ) =>
    request<FilingIntake>("/filing-intake", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
}

// ── Myrology ───────────────────────────────────────────────────────────────

export interface MyrologyIntake {
  dob: string
  birth_time: string | null
  birth_time_unknown: boolean
  birth_place: string
  guidance_note: string | null
  updated_at: string
}

export interface MyrologyIntakePayload {
  dob: string
  birth_time: string | null
  birth_time_unknown: boolean
  birth_place: string
  guidance_note: string | null
}

export interface MyrologyBooking {
  id: string
  preferred_windows: string
  topic: string | null
  status: "requested" | "confirmed" | "done" | "cancelled"
  created_at: string
  confirmed_at: string | null
  done_at: string | null
  cancelled_at: string | null
}

export interface MyrologyOrder {
  /** Verified payment moment — the anchor for the delivery promise. */
  paid_at: string
  /** Working-day deadline for the written map, computed server-side. */
  promised_by: string
  working_days: number
}

export const myrology = {
  getOrder: (token: string) =>
    request<MyrologyOrder | null>("/myrology/order", {
      headers: { Authorization: `Bearer ${token}` },
    }),

  getIntake: (token: string) =>
    request<MyrologyIntake | null>("/myrology/intake", {
      headers: { Authorization: `Bearer ${token}` },
    }),

  saveIntake: (token: string, payload: MyrologyIntakePayload) =>
    request<MyrologyIntake>("/myrology/intake", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getBookings: (token: string) =>
    request<{ bookings: MyrologyBooking[] }>("/myrology/bookings", {
      headers: { Authorization: `Bearer ${token}` },
    }),

  createBooking: (token: string, payload: { preferred_windows: string; topic: string | null }) =>
    request<MyrologyBooking>("/myrology/booking", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
}

// ── XP ───────────────────────────────────────────────────────────────────────

export interface XPBalanceResponse {
  balance: number
}

export interface CoinHistoryItem {
  id: number
  delta: number
  balance_after: number
  action: string
  label: string
  created_at: string
  job_id: string | null
}

export interface CoinHistoryResponse {
  balance: number
  items: CoinHistoryItem[]
  has_more: boolean
  next_before_id: number | null
}

/** Read-only. Coins are charged by the surface that did the paid work, after it
 *  landed — there is no client-driven spend. See CONTEXT.md "Coin balance". */
export const xp = {
  balance: (token: string) =>
    request<XPBalanceResponse>("/users/me/xp", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  history: (token: string, opts?: { limit?: number; beforeId?: number }) => {
    const params = new URLSearchParams()
    if (opts?.limit) params.set("limit", String(opts.limit))
    if (opts?.beforeId) params.set("before_id", String(opts.beforeId))
    const qs = params.toString()
    return request<CoinHistoryResponse>(`/users/me/xp/history${qs ? `?${qs}` : ""}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
  },
}

// ── Feedback ─────────────────────────────────────────────────────────────────

export type FeedbackType =
  | "bug"
  | "idea"
  | "question"
  | "praise"
  | "feedback"
  | "company"

export type FeedbackStatus =
  | "received"
  | "triaged"
  | "in_progress"
  | "shipped"
  | "closed"

export type FeedbackSeverity = "low" | "medium" | "blocker"

export interface FeedbackReport {
  id: number
  type: FeedbackType
  status: FeedbackStatus
  payload: Record<string, unknown>
  created_at: string
}

export const feedback = {
  submit: (
    type: FeedbackType,
    payload: Record<string, unknown>,
    token?: string,
  ) =>
    request<{ ok: boolean; id: number }>("/feedback", {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: JSON.stringify({ type, payload }),
    }),

  listMine: (token: string, limit = 50) =>
    request<FeedbackReport[]>(`/feedback/my?limit=${limit}`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
}

// ── Institutions (placement-cell beta applications) ─────────────────────────────

export interface InstitutionApplicationBody {
  institute_name: string
  contact_name: string
  contact_title: string
  email: string
  institute_type: string
  students_per_year: string
  primary_need?: string | null
  sso_provider?: "google-edu" | "microsoft-edu" | null
}

export const institutions = {
  apply: (body: InstitutionApplicationBody) =>
    request<{ ok: boolean; id: number }>("/institutions/apply", {
      method: "POST",
      body: JSON.stringify(body),
    }),
}

// ── Newsletter ──────────────────────────────────────────────────────────────

export type NewsletterSource = "web" | "landing" | "newsletter_page" | "app"

export const newsletter = {
  subscribe: (email: string, source: NewsletterSource = "web", token?: string) =>
    request<{ ok: boolean; already_subscribed?: boolean }>("/newsletter/subscribe", {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: JSON.stringify({ email, source }),
    }),
}

// ── Growth Command (private operator surface) ───────────────────────────────

export interface GrowthOperator {
  user_id: string
  role: "owner" | "editor" | "analyst"
  active: boolean
  display_name: string | null
}

export interface GrowthContentAsset {
  id: string
  legacy_key: string | null
  kind: string
  title: string
  slug: string | null
  summary: string | null
  canonical_url: string | null
  audience: string | null
  primary_action: string | null
  status: string
  sensitivity: string
  evidence_fresh_until: string | null
  metadata: Record<string, unknown>
  owner_id: string | null
  created_at: string | null
  updated_at: string | null
}

export interface GrowthCampaign {
  id: string
  legacy_key: string | null
  asset_id: string | null
  slug: string | null
  name: string
  objective: string | null
  audience: string | null
  status: string
  planned_at: string | null
  approved_by: string | null
  approved_by_label: string | null
  approved_at: string | null
  metadata: Record<string, unknown>
  created_at: string | null
  updated_at: string | null
}

export interface GrowthMessage {
  id: string
  legacy_key: string | null
  campaign_id: string | null
  asset_id: string | null
  channel: string
  format: string | null
  variant: string
  audience: string | null
  intent: string | null
  subject: string | null
  draft_copy: string
  final_copy: string | null
  call_to_action_url: string | null
  utm_url: string | null
  composer_url: string | null
  status: string
  automation_level: string
  sensitivity: string
  reviewer_id: string | null
  approved_at: string | null
  planned_at: string | null
  failure_reason: string | null
  metadata: Record<string, unknown>
  created_at: string | null
  updated_at: string | null
}

export interface GrowthPublication {
  id: string
  legacy_key: string | null
  message_id: string
  status: string
  live_url: string | null
  external_id: string | null
  final_copy_snapshot: string
  published_at: string | null
  outcome: Record<string, unknown>
  failure_details: string | null
  created_by: string | null
  created_at: string | null
}

export interface GrowthSeedingSweep {
  id: string
  legacy_key: string | null
  sweep_date: string
  title: string
  summary: string | null
  body: string
  metadata: Record<string, unknown>
  created_at: string | null
  updated_at: string | null
}

export interface GrowthBootstrapResponse {
  operator: GrowthOperator
  assets: GrowthContentAsset[]
  campaigns: GrowthCampaign[]
  messages: GrowthMessage[]
  publications: GrowthPublication[]
  sweeps: GrowthSeedingSweep[]
  summary: {
    assets: number
    campaigns: number
    needs_review: number
    published: number
  }
}

export interface GrowthMessageUpdate {
  subject?: string | null
  draft_copy?: string | null
  final_copy?: string | null
  call_to_action_url?: string | null
  utm_url?: string | null
  composer_url?: string | null
  planned_at?: string | null
  status?: "draft" | "ready_for_review" | "paused"
}

export interface GrowthPublicationCreate {
  status?: "published" | "failed" | "deleted"
  live_url?: string | null
  external_id?: string | null
  final_copy_snapshot: string
  published_at?: string | null
  outcome?: Record<string, unknown>
  failure_details?: string | null
}

export interface GrowthMetricUpdate {
  impressions?: number | null
  clicks?: number | null
}

export interface LegacyGrowthPayload {
  assets: Array<Record<string, unknown>>
  campaigns: Array<Record<string, unknown>>
  messages: Array<Record<string, unknown>>
  publications: Array<Record<string, unknown>>
  sweeps: Array<Record<string, unknown>>
}

export const growth = {
  bootstrap: (token: string) =>
    request<GrowthBootstrapResponse>("/growth/bootstrap", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  requestAccess: (token: string, note?: string) =>
    request<{ ok: boolean; status: "pending" | "granted" }>(
      "/growth/access-request",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify({ note: note ?? null }),
      },
    ),
  updateMessage: (token: string, messageId: string, body: GrowthMessageUpdate) =>
    request<GrowthMessage>(`/growth/messages/${encodeURIComponent(messageId)}`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
  approveMessage: (token: string, messageId: string) =>
    request<GrowthMessage>(
      `/growth/messages/${encodeURIComponent(messageId)}/approve`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      },
    ),
  publishMessage: (
    token: string,
    messageId: string,
    body: GrowthPublicationCreate,
  ) =>
    request<GrowthPublication>(
      `/growth/messages/${encodeURIComponent(messageId)}/publish`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify(body),
      },
    ),
  updatePublicationMetrics: (
    token: string,
    publicationId: string,
    body: GrowthMetricUpdate,
  ) =>
    request<GrowthPublication>(
      `/growth/publications/${encodeURIComponent(publicationId)}/metrics`,
      {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}` },
        body: JSON.stringify(body),
      },
    ),
  importLegacy: (token: string, body: LegacyGrowthPayload) =>
    request<{
      ok: boolean
      assets: number
      campaigns: number
      messages: number
      publications: number
      sweeps: number
    }>("/growth/import/legacy", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    }),
}

// ── Public stats (landing-page Engine counters) ─────────────────────────────
// No-auth, 1h server cache. Display floors so the numbers never appear to go
// down between visits (design handoff §PRIORITY DIRECTIVE).

/** Where the pool came from + how much of it we have recently seen alive.
 *  `mine` is 0 on the public counters — only the authed read fills it. */
export interface JobProvenance {
  total: number
  agent: number
  community: number
  verified_live: number
  verified_window_days: number
  mine: number
}

export interface PublicIndustryGroup {
  name: string
  jobs: number
}

export interface PublicStatsResponse {
  jobs_tracked: number
  companies_monitored: number
  skills_mapped: number
  seekers: number
  /** Top groups by open count, already sorted descending. Ungrouped rows excluded. */
  industry_groups: PublicIndustryGroup[]
  total_industries: number
  role_families: number
  /** Product-facing role domains ("Data & Analytics"), descending, floored. */
  role_domains: PublicIndustryGroup[]
  provenance: JobProvenance
  as_of: string
}

export const publicStats = {
  get: () => request<PublicStatsResponse>("/public/stats"),
}

// ── Landing role chips (spec #66 L1) ─────────────────────────────────────────
// The eight busiest role families, from the market snapshot. Each band is one of
// the six in backend `job_eligibility.PERSON_YEAR_SPAN_BY_BAND`; `thin` means too
// few openings or employers to read a market from, and such a band has no skills.
export type LandingBand = "intern" | "entry" | "mid" | "senior" | "lead" | "executive"

export interface LandingRoleSkill {
  skill: string
  /** Fraction of the slice's openings asking for it, 0–1. */
  share: number
}

export interface LandingRoleBand {
  band: LandingBand
  jobs: number
  companies: number
  thin: boolean
  skills: LandingRoleSkill[]
}

export interface LandingRole {
  family: string
  jobs: number
  companies: number
  top_companies: { name: string; jobs: number }[]
  skills: LandingRoleSkill[]
  bands: LandingRoleBand[]
}

/** A family the hero's search finds, past the eight chips (spec #66 L2b). */
export interface LandingRoleName {
  family: string
  jobs: number
}

export const landingRoles = {
  get: () => request<{ roles: LandingRole[]; more: LandingRoleName[] }>("/public/landing-roles"),
  /** One family in full, chip or searched; 404 for a family the landing does not offer. */
  one: (family: string) =>
    request<LandingRole>(`/public/landing-role?${new URLSearchParams({ family }).toString()}`),
}

/** Spec #66 L5: the reviewer's live Human Check slots, for the landing. */
export interface HumanCheckSlots {
  capacity: number
  slots_open: number
  check_hours: number
  ready_by: string
  price_paise: number
}

export const humanCheckSlots = {
  get: () => request<HumanCheckSlots>("/public/human-check"),
}

// ── Public CV-score preview (no auth) ───────────────────────────────────────
// The pre-login "drop your CV → real Myro Score" demo. Multipart, no token —
// bypasses `request`'s JSON handling. Backend runs the real engine compute-only
// and persists nothing (PV1). Everything actionable stays gated behind signup.

export interface AnonDomainScore {
  name: string
  score: number
}

export interface AnonContact {
  name: string
  title: string
  email: string
  phone: string
  location: string
  linkedin: string
}

export interface AnonScoreResponse {
  score: number
  verdict: string
  domains: AnonDomainScore[]
  gaps: AnonDomainScore[]
  strengths: AnonDomainScore[]
  skills_detected: number
  // The parsed CV reformatted to the Myro standard (PdfPage shape). Null when
  // extraction was degraded — the readout then shows the score only.
  cv: CVStructured | null
  contact: AnonContact | null
  // The role and level picked on the landing, read against this CV (spec #66
  // L7). Absent on a result stashed before L7 or scored without a pick.
  target?: AnonTarget | null
}

/** The landing pick an upload carries (`/cv-preview?role=&level=`). */
export interface AnonPick {
  role: string
  level: string | null
}

export interface AnonTarget {
  family: string
  /** Null: every level of the role. */
  band: LandingBand | null
  /** Live listings at that level. */
  jobs: number
  /** Of those, the ones naming 2+ skills this CV holds. */
  within_reach: number
  /** The role's skills, as the landing showed them, that this CV holds. */
  matched: string[]
  missing: string[]
}

export interface PublicJobFitPreviewResponse {
  job_id: string
  title: string
  company: string | null
  fit_pct: number
  matched_count: number
  total_skills: number
  matched_skills: string[]
  missing_skills: string[]
  cv_preview: AnonScoreResponse
}

export interface AnonRewriteResponse {
  mode: "rewrite" | "question" | "error"
  rewritten_text: string | null
  question: string | null
  rationale: string | null
}

export interface AnonRewriteVariant {
  angle: string
  label: string
  text: string
  why?: string
}

export interface AnonRewriteVariantsResponse {
  mode: "variants" | "question" | "error"
  variants: AnonRewriteVariant[]
  question: string | null
  rationale: string | null
}

export interface AnonRestructureResponse {
  mode: "proposal" | "error"
  proposed_text: string | null
  changes: string[]
  rationale: string | null
  playbook: string | null
  uncertainty: string | null
}

async function postPublicJson<T>(path: string, payload: Record<string, unknown>): Promise<T> {
  if (!BASE) throw new Error("API base URL is not configured.")
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...visitorHeaders() },
    body: JSON.stringify(payload),
  })
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    openVisitorLimit(body?.detail)
    throw new Error(extractError(body, res.status))
  }
  return body as T
}

// Anon binary POST (e.g. WYSIWYG PDF export). Mirrors postPublicJson but
// returns the raw Blob; the error body is text (may be JSON detail).
async function postPublicBlob(path: string, payload: Record<string, unknown>): Promise<Blob> {
  if (!BASE) throw new Error("API base URL is not configured.")
  const res = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const msg = await res.text().catch(() => "PDF generation failed")
    throw new Error(msg)
  }
  return res.blob()
}

// Public job-gen search (#33) — NL prompt → REAL openings only. No fabrication;
// apply/save stay gated to signup. `relaxed` lists any filter dropped to surface
// the closest real roles (e.g. ["location"]) so the UI can say "showing closest".
export interface PublicJobSearchCard {
  job_id: string
  title: string
  company: string | null
  location: string | null
  location_city: string | null
  location_country: string | null
  location_mode: string | null
  first_seen: string | null
}
export interface PublicJobSearchInterpreted {
  role: string
  location_city: string | null
  location_country: string | null
  location_mode: string | null
  skills: string[]
}
export interface PublicJobSearchResponse {
  cards: PublicJobSearchCard[]
  total: number
  interpreted: PublicJobSearchInterpreted
  relaxed: string[]
}

export const publicCv = {
  searchJobs: async (payload: {
    query: string
    turnstileToken?: string | null
  }): Promise<PublicJobSearchResponse> =>
    postPublicJson<PublicJobSearchResponse>("/public/job-search", {
      query: payload.query,
      cf_turnstile_token: payload.turnstileToken ?? (await getTurnstileToken()),
      session_id: getAnonSessionId(),
    }),

  // Metadata-only telemetry for a pre-login CV download (#34 S6). Fire-and-forget:
  // the download already happened, so a failure must never block or surface.
  recordDownloadEvent: (payload: {
    anonSessionId: string
    score?: number | null
    fixCount?: number | null
    careerLevel?: string | null
    fileFormat?: string | null
    savedIntent?: boolean
  }): void => {
    if (!BASE) return
    void fetch(`${BASE}/public/cv-download-event`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        anon_session_id: payload.anonSessionId,
        score: payload.score ?? null,
        fix_count: payload.fixCount ?? null,
        career_level: payload.careerLevel ?? null,
        file_format: payload.fileFormat ?? null,
        saved_intent: payload.savedIntent ?? false,
      }),
    }).catch(() => {})
  },

  // WYSIWYG PDF export for the logged-out playground (ADR-0020). Posts the
  // SAME `.cvb-pdf-page` outerHTML the user previews to the SAME Chromium
  // renderer the authed download uses — no browser-print divergence. Throws
  // on 503 so the caller can fall back to native print (a visible sheet exists).
  exportPdf: async (
    html: string,
    filename: string,
    turnstileToken?: string | null,
  ): Promise<Blob> =>
    postPublicBlob("/public/cv/export-pdf", {
      html,
      filename,
      cf_turnstile_token: turnstileToken ?? (await getTurnstileToken()),
    }),

  scorePreview: async (
    input: File | { text: string },
    pick?: AnonPick | null,
    turnstileToken?: string | null,
  ): Promise<AnonScoreResponse> => {
    if (!BASE) throw new Error("API base URL is not configured.")
    const token = turnstileToken ?? (await getTurnstileToken())
    const form = new FormData()
    // Paste path (#4): a small text POST that dodges the multipart-upload
    // failures some networks/regions hit; the file path is unchanged.
    if (input instanceof File) form.append("file", input)
    else form.append("text", input.text)
    if (pick) {
      form.append("role", pick.role)
      if (pick.level) form.append("level", pick.level)
    }
    if (token) form.append("cf_turnstile_token", token)
    const res = await fetch(`${BASE}/public/score-cv`, {
      method: "POST",
      headers: visitorHeaders(),
      body: form,
    })
    const body = await res.json().catch(() => null)
    if (!res.ok) {
      openVisitorLimit(body?.detail)
      throw new Error(extractError(body, res.status))
    }
    return body as AnonScoreResponse
  },

  jobFitPreview: async (
    jobId: string,
    file: File,
    turnstileToken?: string | null,
  ): Promise<PublicJobFitPreviewResponse> => {
    if (!BASE) throw new Error("API base URL is not configured.")
    const token = turnstileToken ?? (await getTurnstileToken())
    const form = new FormData()
    form.append("file", file)
    if (token) form.append("cf_turnstile_token", token)
    const res = await fetch(`${BASE}/public/jobs/${encodeURIComponent(jobId)}/fit-preview`, {
      method: "POST",
      headers: visitorHeaders(),
      body: form,
    })
    const body = await res.json().catch(() => null)
    if (!res.ok) {
      openVisitorLimit(body?.detail)
      throw new Error(extractError(body, res.status))
    }
    return body as PublicJobFitPreviewResponse
  },

  // Pre-login playground AI — compute-only, persists nothing (PV1). Same pure
  // services as the authed surface; anon is free (loss-leader, neutralised by
  // the welcome grant). No job → role/keywords optional → generic best-practice.
  rewriteBullet: async (payload: {
    bullet: string
    role?: string | null
    missing_keywords?: string[]
    metric?: string | null
    allow_no_metric?: boolean
    turnstileToken?: string | null
  }): Promise<AnonRewriteResponse> =>
    postPublicJson<AnonRewriteResponse>("/public/rewrite-bullet", {
      bullet: payload.bullet,
      role: payload.role ?? null,
      missing_keywords: payload.missing_keywords ?? [],
      metric: payload.metric ?? null,
      allow_no_metric: payload.allow_no_metric ?? false,
      cf_turnstile_token: payload.turnstileToken ?? (await getTurnstileToken()),
    }),

  rewriteBulletVariants: async (payload: {
    bullet: string
    role?: string | null
    missing_keywords?: string[]
    metric?: string | null
    allow_no_metric?: boolean
    /** The fix kind that opened this rewrite — see the authed twin. */
    intent?: "weave" | "cut" | "verb" | "dedupe"
    /** The exact phrases the row promised to remove, verbatim from the line. */
    target_phrases?: string[]
    turnstileToken?: string | null
  }): Promise<AnonRewriteVariantsResponse> =>
    postPublicJson<AnonRewriteVariantsResponse>("/public/rewrite-bullet/variants", {
      bullet: payload.bullet,
      role: payload.role ?? null,
      missing_keywords: payload.missing_keywords ?? [],
      metric: payload.metric ?? null,
      allow_no_metric: payload.allow_no_metric ?? false,
      intent: payload.intent ?? null,
      target_phrases: payload.target_phrases ?? [],
      cf_turnstile_token: payload.turnstileToken ?? (await getTurnstileToken()),
    }),

  restructure: async (payload: {
    cv_text: string
    role?: string | null
    company?: string | null
    missing_keywords?: string[]
    turnstileToken?: string | null
  }): Promise<AnonRestructureResponse> =>
    postPublicJson<AnonRestructureResponse>("/public/restructure", {
      cv_text: payload.cv_text,
      role: payload.role ?? null,
      company: payload.company ?? null,
      missing_keywords: payload.missing_keywords ?? [],
      cf_turnstile_token: payload.turnstileToken ?? (await getTurnstileToken()),
    }),
}

// ── Home bootstrap (BFF) ────────────────────────────────────────────────────
// One round-trip that returns the whole above-the-fold dashboard bundle, so the
// client makes a single call instead of ~9 to paint home. Each field mirrors the
// payload of its standalone endpoint; the client seeds its TanStack cache from
// this bundle (see useHomeBootstrap). Matches are NOT in it — they are read on
// their own clock by useJobMatches, because the bundle waited on them.
export interface HomeBootstrapResponse {
  profile: UserProfile
  score: ScoreResponse | null
  applications: ApplicationResponse[]
  cv_versions: { versions: CVVersion[] }
  practice_activity: { dates: string[] }
}

export const home = {
  bootstrap: (token: string) =>
    request<HomeBootstrapResponse>("/home/bootstrap", {
      headers: { Authorization: `Bearer ${token}` },
    }),
}

// ── Upskilling (Practice → Upskilling overhaul, PRD §7) ──────────────────────

export interface UpskillingSkill {
  skill_id: number
  skill_key: string
  display_name: string
  cleared_level: number
  next_level: number
  assessed_level: number
  on_cv: boolean
  demand: string
  job_count: number
  max_bank_level: number
  locked: boolean
}

/** A served question — the answer key is withheld until grading. */
export interface ServedQuestion {
  id: number
  question_text: string
  options: string[]
}

export interface DrillBuilding {
  building: true
  skill_id: number
  level: number
}

/** `idle` after a press means the build stopped short and can be tried again. */
export type DrillState = "ready" | "building" | "idle"

export interface StartSetResponse {
  set_id: string
  skill_id: number
  skill_key: string
  level: number
  questions: ServedQuestion[]
}

export interface QuestionResult {
  question_id: number
  correct_index: number
  is_correct: boolean
  explanation: string
  rationales?: {
    correct?: string
    distractors?: Record<string, string>
  }
}

export interface SkillCertificateIssued {
  id?: string
  skill_display_name: string
  achieved_level: number
  passed_at: string
  verification_id: string
  assessment_edition?: string
  attempt_id?: string
  verify_path?: string
  cv_line: string
  certificate_status?: "issued" | "on_cv"
}

/** What a cleared level bought, counted in live roles. Null when no live role
    asks for the skill — silence, never a "0", which would read as a verdict on
    the user rather than on the market. NOT a match claim: it says the user now
    clears the bar THAT ROLE SET FOR THIS SKILL, nothing wider. */
export interface PracticePayoff {
  /** Roles that crossed into reach at this level — the delta, not the total. */
  newly_met: number
  met_total: number
  total_asking: number
}

export interface SubmitSetResponse {
  score: number
  max: number
  passed: boolean
  first_clear: boolean
  tokens_awarded: number
  next_level_unlocked: number | null
  results: QuestionResult[]
  certificate?: SkillCertificateIssued | null
  payoff?: PracticePayoff | null
}

export const upskilling = {
  skills: (token: string) =>
    request<UpskillingSkill[]>("/upskilling/skills", {
      headers: { Authorization: `Bearer ${token}` },
    }),

  /** A skill by id or by taxonomy key (a Preparation room's level row).
   *  `jobId` is the room the set starts from. The first press on a skill
   *  answers `building`: its questions are being written, and `drillState`
   *  says when to start again. */
  startSet: (token: string, skill: number | string, level: number, jobId?: string | null) =>
    request<StartSetResponse | DrillBuilding>("/upskilling/sets", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        ...(typeof skill === "number" ? { skill_id: skill } : { taxonomy_key: skill }),
        level,
        ...(jobId ? { job_id: jobId } : {}),
      }),
    }),

  drillState: (token: string, skillId: number, level: number) =>
    request<{ state: DrillState }>(`/upskilling/drills?skill_id=${skillId}&level=${level}`, {
      headers: { Authorization: `Bearer ${token}` },
    }),

  submitSet: (
    token: string,
    setId: string,
    answers: Array<{ question_id: number; selected_index: number }>,
    idempotencyKey: string,
  ) =>
    request<SubmitSetResponse>(`/upskilling/sets/${encodeURIComponent(setId)}/submit`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ answers, idempotency_key: idempotencyKey }),
    }),

  /** Recent upskilling-set submission dates — powers the home practice streak. */
  activityDates: (token: string) =>
    request<{ dates: string[] }>("/upskilling/activity", {
      headers: { Authorization: `Bearer ${token}` },
    }),
}

// ── Health ────────────────────────────────────────────────────────────────────

export const health = () => request<{ status: string }>("/health")

// ── Ghost Job Index ───────────────────────────────────────────────────────────
//
// Public aggregate over public listings: when an employer's own ATS has stopped
// serving a role, is the employer's own feed still advertising it? Every rate
// arrives beside the count it was taken over — the API withholds a rate below
// 20 jointly-observed listings rather than shipping a percentage a handful of
// rows cannot support, so `still_advertised_rate` is null on small cells.

/** One scope row. `scope_key` is the employer or sector name; 'all' on the corpus row. */
export interface GhostIndexRow {
  scope_key: string
  period: string
  listings_closed: number
  feed_overlap: number
  still_advertised: number
  still_advertised_rate: number | null
  avg_days_still_advertised: number | null
  ad_pulled_after_close: number
  median_days_to_pull: number | null
  median_observed_days: number | null
}

/** The corpus row also carries the state of everything we could not judge.
 *  It names no scope: the live payload has no `scope_key` on it (read
 *  2026-11-22), so the type must not promise one. */
export interface GhostIndexOverall extends Omit<GhostIndexRow, "scope_key"> {
  listings_conclusive: number | null
  listings_live: number | null
  listings_inconclusive: number | null
}

/** What the index does NOT cover. Withheld rows are absent, so this is the
 *  only way a reader tells a withheld employer from a clean one. */
export interface GhostIndexCoverage {
  min_cell: number
  companies_published: number
  companies_with_closures: number
  companies_in_corpus: number | null
}

export interface GhostIndexResponse {
  method: string
  computed_at: string
  overall: GhostIndexOverall
  months: GhostIndexRow[]
  companies: GhostIndexRow[]
  sectors: GhostIndexRow[]
  coverage: GhostIndexCoverage
}

// ── Golden-list digest: one-click unsubscribe (#59) ──────────────────────────

export const emailPrefs = {
  /** The token in the email is the proof; no login. A second press changes nothing. */
  unsubscribe: (token: string) =>
    request<void>(`/email/unsubscribe?t=${encodeURIComponent(token)}`, { method: "POST" }),
}

export const ghostIndex = {
  /** 503 while the snapshot has never been computed — absent, never zeroes. */
  get: () => request<GhostIndexResponse>("/public/ghost-index"),
}


// ── Sector hiring panel (Wave 2) ─────────────────────────────────────────────
//
// What is actually hiring by sector. Public aggregate over public listings.
// `still_advertised_rate` is cross-referenced from the Ghost Job Index and is
// null when that index withheld the sector for its own minimum cell — null
// means withheld, never "clean".

export interface SectorCount { name: string; roles: number }
export interface SectorBand { band: string; roles: number }

export interface HiringSector {
  sector: string
  live_roles: number
  employers: number
  new_roles_30d: number
  new_share: number | null
  role_families: number
  top_roles: SectorCount[]
  top_skills: SectorCount[]
  seniority_mix: SectorBand[]
  still_advertised_rate: number | null
}

export interface HiringCoverage {
  min_live_roles: number
  min_employers: number
  sectors_published: number
  sectors_tracked: number
  live_roles_published: number
  live_roles_tracked: number
}

export interface HiringPanelResponse {
  method: string
  computed_at: string
  sectors: HiringSector[]
  coverage: HiringCoverage
}

export const hiringPanel = {
  /** 503 while the snapshot has never been computed — absent, never zeroes. */
  get: () => request<HiringPanelResponse>("/public/hiring-panel"),
}

/* ── Preparations: the four-step ladder (Unified Prep v2, artboard 2b) ── */

/** One live room's position. `steps` is [evidence, level, rehearsal, brief],
 *  each 0 not started · 1 started · 2 clear. No role/company: the rail already
 *  holds the applications list and joins on `job_id`. */
export interface LadderRoom {
  job_id: string
  steps: number[]
  pct: number
  current_step: number
  levels: LevelRow[]
  /** Step 1's count, weak matches excluded — the head states "9/9 · clear". */
  evidence?: StepProgress
  /** Step 3's count: stories worked, of stories this room's questions need. */
  rehearsal?: StepProgress
}

/** A step's own count, as its card head states it. */
export interface StepProgress {
  answered: number
  total: number
}

/** One level a job tests. `has_drill` false = /practice cannot serve it, so
 *  the room offers a path request rather than a CTA it cannot honour. */
export interface LevelRow {
  name: string
  /** The skill's taxonomy key — what step 2 starts a practice set by. */
  key: string
  held: number
  required: number
  has_drill: boolean
}

export interface LadderTotals {
  step_pct: number[]
  bottleneck_step: number
  rooms: number
}

/** `program_id` indexes FINLATICS_PROGRAMS; `why` is the only claim the card
 *  makes about this user's board, and is null when it has none. */
export interface TrainingMatch {
  program_id: string
  why: string | null
  matched: boolean
}

/** A skill jobs the person saved asked for, kept after those listings were
 *  unloaded (Carried Ask): the deepest level any of them asked. */
export interface CarriedRow extends LevelRow {
  /** How many of those jobs asked for it. */
  jobs: number
}

export interface PrepLadderResponse {
  rooms: LadderRoom[]
  totals: LadderTotals
  training: TrainingMatch[]
  /** The rail's "From saved jobs", practised in the target-role room.
   *  Absent from a backend deployed before Carried Asks. */
  carried?: CarriedRow[]
}

/** Step 3's record for one room. `rehearsed` holds STORY ids, not requirement
 *  text: a story rehearsed for any room counts in every room that leans on it.
 *  `answered`/`total` are recomputed server-side against this room's current
 *  questions, so a re-parsed JD moves them honestly. */
export interface RehearsalState {
  rehearsed: string[]
  answered: number
  total: number
}

export const preparations = {
  ladder: (token: string) =>
    request<PrepLadderResponse>("/preparations/ladder", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  rehearsal: (token: string, jobId: string) =>
    request<RehearsalState>(`/preparations/${encodeURIComponent(jobId)}/rehearsal`, {
      headers: { Authorization: `Bearer ${token}` },
    }),
  /** Mark ONE story rehearsed, for the person. Not a set: the record is
   *  user-level, so replacing a set from one room would clear stories worked
   *  for rooms this client cannot see. */
  setRehearsal: (token: string, jobId: string, storyId: string, rehearsed: boolean) =>
    request<RehearsalState>(`/preparations/${encodeURIComponent(jobId)}/rehearsal`, {
      method: "PUT",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ story_id: storyId, rehearsed }),
    }),
}

// ── Human Check (#56, ENG3) ─────────────────────────────────────────────────

export interface LinkedInBlocks {
  headline: string
  about: string
  experience: { company: string; title: string; dates: string; text: string }[]
  education: string[]
  skills: string[]
  featured: string
  delete: string[]
}

export interface HumanCheck {
  id: string
  /** `cv_rewrite` is a Master CV rewrite + 3-month continuous CV support; `search` is the ₹599 pack's search call (ENG5, §10.3). */
  kind: "cv_job" | "cv_rewrite" | "linkedin" | "search" | null
  job_id: string | null
  status: "unassigned" | "queued" | "in_review" | "delivered"
  slot_starts_at: string | null
  due_at: string | null
  reviewer_name: string | null
  note: string | null
  reviewed_cv_version_id: number | null
  linkedin_url: string | null
  blocks: LinkedInBlocks | null
  pasted_at: string | null
  /** The call every check ends in (ENG5) has happened. */
  call_closed_at: string | null
  delivered_at: string | null
  created_at: string | null
  target_role: string | null
  brief: string | null
  delivered_file_name: string | null
  support_until: string | null
  landed_at: string | null
  revision_count: number
  /** A WhatsApp number is on file for the call. The number itself never comes back. */
  has_contact: boolean
  /** Reviewer uploaded a finished PDF/DOCX file written outside Myro. */
  has_delivered_file: boolean
}

export interface LinkedInIntake {
  linkedin_url: string
  whatsapp: string
}

export interface CVRewriteIntake {
  target_role: string
  brief?: string
  whatsapp: string
}

export interface CVFollowupIntake {
  brief: string
  target_role?: string
  whatsapp?: string
}

async function fetchBinaryFile(
  path: string,
  headers: Record<string, string>,
  fallbackName: string,
): Promise<{ blob: Blob; filename: string }> {
  const res = await fetch(`${BASE}${path}`, { headers })
  if (!res.ok) {
    const errBody: unknown = await res.json().catch(() => null)
    throw new ApiError(extractError(errBody, res.status), { status: res.status, kind: "http" })
  }
  const cd = res.headers.get("content-disposition") ?? ""
  const match = cd.match(/filename="?([^";]+)"?/i)
  const filename = match?.[1] || fallbackName
  return { blob: await res.blob(), filename }
}

export const humanChecks = {
  mine: (token: string) =>
    request<{ checks: HumanCheck[] }>("/human-checks", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  useOnJob: (token: string, checkId: string, jobId: string) =>
    request<HumanCheck>(`/human-checks/${encodeURIComponent(checkId)}/job`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ job_id: jobId }),
    }),
  useOnCVRewrite: (token: string, checkId: string, intake: CVRewriteIntake) =>
    request<HumanCheck>(`/human-checks/${encodeURIComponent(checkId)}/cv-rewrite`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(intake),
    }),
  requestFollowup: (token: string, checkId: string, intake: CVFollowupIntake) =>
    request<HumanCheck>(`/human-checks/${encodeURIComponent(checkId)}/followup`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(intake),
    }),
  markLanded: (token: string, checkId: string) =>
    request<HumanCheck>(`/human-checks/${encodeURIComponent(checkId)}/landed`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }),
  downloadFile: (token: string, checkId: string, fallbackName = "rewritten-cv.pdf") =>
    fetchBinaryFile(
      `/human-checks/${encodeURIComponent(checkId)}/file`,
      { Authorization: `Bearer ${token}` },
      fallbackName,
    ),
  useOnLinkedIn: (token: string, checkId: string, intake: LinkedInIntake) =>
    request<HumanCheck>(`/human-checks/${encodeURIComponent(checkId)}/linkedin`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(intake),
    }),
  /** The WhatsApp number the reviewer books the 30-minute call on. */
  setContact: (token: string, checkId: string, whatsapp: string) =>
    request<HumanCheck>(`/human-checks/${encodeURIComponent(checkId)}/contact`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify({ whatsapp }),
    }),
  /** 5,000 coins. Out of coins answers 400 with the shortfall. */
  buyLinkedInWithCoins: (token: string, intake: LinkedInIntake) =>
    request<HumanCheck>("/human-checks/linkedin", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(intake),
    }),
}

// ── Reviewer desk (#56 S4) — behind the one admin token ─────────────────────

export interface ReviewerCheck extends HumanCheck {
  user_id: string
  buyer_email: string | null
  contact_whatsapp: string | null
  draft: (LinkedInBlocks & { flags?: string[] }) | null
  /** Only on a search call: the buyer's filing intake. */
  filing?: { target_role: string; cities: string; portals: string; consented_at: string | null } | null
}

export interface ReviewerDocument {
  version_id: number | null
  body_text: string | null
  cv_structured: CVStructured | null
  source: "job" | "baseline" | null
  delivered_file_name: string | null
  has_delivered_file: boolean
}

export interface StuckPayment {
  id: string
  user_id: string
  product: string
  amount_paise: number
  verified_at: string
}

export interface ReviewerQueue {
  checks: ReviewerCheck[]
  calls: ReviewerCheck[]
  stuck_payments: StuckPayment[]
}

function adminHeaders(adminToken: string): Record<string, string> {
  return { "X-Myro-Admin-Token": adminToken }
}

export const reviewer = {
  queue: (adminToken: string) =>
    request<ReviewerQueue>("/admin/human-checks", { headers: adminHeaders(adminToken) }),
  claim: (adminToken: string, checkId: string) =>
    request<ReviewerCheck>(`/admin/human-checks/${encodeURIComponent(checkId)}/claim`, {
      method: "POST",
      headers: adminHeaders(adminToken),
    }),
  document: (adminToken: string, checkId: string) =>
    request<ReviewerDocument>(
      `/admin/human-checks/${encodeURIComponent(checkId)}/document`,
      { headers: adminHeaders(adminToken) },
    ),
  saveCV: (adminToken: string, checkId: string, cvStructured: CVStructured) =>
    request<{ version_id: number; body_text: string | null; cv_structured: CVStructured }>(
      `/admin/human-checks/${encodeURIComponent(checkId)}/cv`,
      {
        method: "PUT",
        headers: adminHeaders(adminToken),
        body: JSON.stringify({ cv_structured: cvStructured }),
      },
    ),
  uploadFile: async (
    adminToken: string,
    checkId: string,
    file: File,
  ): Promise<{ delivered_file_name: string; has_delivered_file: boolean }> => {
    const form = new FormData()
    form.append("file", file)
    const res = await fetch(`${BASE}/admin/human-checks/${encodeURIComponent(checkId)}/file`, {
      method: "POST",
      headers: adminHeaders(adminToken),
      body: form,
    })
    if (!res.ok) {
      const errBody: unknown = await res.json().catch(() => null)
      throw new ApiError(extractError(errBody, res.status), { status: res.status, kind: "http" })
    }
    return (await res.json()) as { delivered_file_name: string; has_delivered_file: boolean }
  },
  downloadFile: (adminToken: string, checkId: string, fallbackName = "rewritten-cv.pdf") =>
    fetchBinaryFile(
      `/admin/human-checks/${encodeURIComponent(checkId)}/file`,
      adminHeaders(adminToken),
      fallbackName,
    ),
  deliver: (
    adminToken: string,
    checkId: string,
    body: { note: string; reviewed_cv_version_id?: number; blocks?: LinkedInBlocks },
  ) =>
    request<ReviewerCheck>(`/admin/human-checks/${encodeURIComponent(checkId)}/deliver`, {
      method: "POST",
      headers: adminHeaders(adminToken),
      body: JSON.stringify(body),
    }),
  closeCall: (adminToken: string, checkId: string, pasted: boolean) =>
    request<ReviewerCheck>(`/admin/human-checks/${encodeURIComponent(checkId)}/close-call`, {
      method: "POST",
      headers: adminHeaders(adminToken),
      body: JSON.stringify({ pasted }),
    }),
  retrySettle: (adminToken: string, paymentRowId: string) =>
    request<{ outcome: string }>(`/admin/payments/${encodeURIComponent(paymentRowId)}/settle`, {
      method: "POST",
      headers: adminHeaders(adminToken),
    }),
}
