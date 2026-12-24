# Myro — Domain Context

Durable vocabulary. Use these terms in code, commits, ADRs, and architecture reviews. Update this file when a new domain concept crystallises, or when an existing term sharpens. Source of truth for the language we use to talk about the product.

---

## CV Version

A CV Version is one row in `cv_versions`. Upload, polish, and an explicit new save create a new row. The per-job working draft (`deterministic` on the Company CV Thread) is patched in place for hide, section order, and each Tailor Take — Google Docs, not a snapshot per keystroke. The living master (`baseline_upload`) is not rewritten by those patches.

**Attributes**

- `kind` — one of:
  - `baseline_upload` — a CV the user uploaded. The truth-of-record for "the user's CV" at the time of upload. `job_id IS NULL`.
  - `deterministic` — a per-job tailored CV saved from the playground. Hidden bullets removed, edited bullets applied, deterministic render of `cv_structured`. `job_id IS NOT NULL`.
  - `polished` — an LLM rewrite of a `deterministic` (or another `polished` / `edited`) row. `job_id IS NOT NULL`.
  - `edited` — a user-edited variant of a `polished` row. `job_id IS NOT NULL`.
- `user_version_number` — monotonic per user, **global across kinds**. v1, v2, v3, … never resets per-job. Baseline rows occupy low numbers (in upload order); derivatives extend the same sequence (in creation order). The number that appears in the UI dropdown is this one.
- `job_id` — `NULL` on baselines; the target job on every derivative.
- `parent_version_id` — points at the row this one was created from. `NULL` for `baseline_upload`. Not null otherwise.
- `baseline_version_id` — materialised at write time. On derivatives, copies the parent's `baseline_version_id` (if parent is itself a derivative) or the parent's `id` (if parent is a baseline). On `baseline_upload` rows, `NULL`. This is what powers the "from v1" badge in the UI — no parent-chain walk needed at read time.
- `cv_structured` — JSONB snapshot of the structured CV (summary, experience, projects, education, skills, certs). **Snapshotted on every row.** Derivatives copy their parent's `cv_structured` at write time; reworking the baseline does not mutate prior derivatives.
- `body_text` — for baselines, the raw upload text. For derivatives, the deterministic render. Never null.
- `polished_text` — populated only on `polished` / `edited` rows.
- `hidden_items`, `edited_items` — JSONB. The user's playground state at the time of save. Derivatives only. **Hide removes the line from the paper** (editor, sheet, download, Match). Projection, not delete — the master keeps the line. Restore is undo or a chrome `N hidden` count, never a struck ghost on the page.
- `section_order` — playground projection on the Company CV Thread, same grain as `hidden_items`. Identity (name/contact) is pinned. Every other section is a block the user can drop anywhere; role cards reorder inside Experience. Sheet and download follow this order. The living master's outline does not change.
- Paper mutations (hide, show, line edit, reorder, each Tailor Take / Keep) are Cmd+Z / Cmd+Shift+Z with toolbar arrows. A Take patches this job’s working draft in place — Google Docs. It is saved until that line is reworded. The weave RUN still caches a proposal; it does not wait for a final Save.
- **Where a paper change lands is decided by what it IS, not where it happened.** A **reword** of an existing line patches THIS job's working draft and nothing else — JD phrasing written onto the master rides into every other tailored copy (the Oracle defect, CV Weave lock L3). **New material** — a remembered point, a content fill (education / certs / a blank summary), a latent gap surfacing — lands on the draft AND the living master: it is true anywhere, and it has to be visible on the paper the user is actually looking at, which on a job is the draft. A reword still reaches the reservoir as an ALTERNATE phrasing (`cv_points`, `source="tailor"`, non-canonical), because a reword is often where someone remembers real work; the master's canonical wording does not move. Roles resolve by IDENTITY (company + title), never by index — a paper reorder moves roles on the draft only, so the draft's index is not the master's.

**Reads**

- "Current baseline" = `cv_versions WHERE user_id = ? AND kind = 'baseline_upload' ORDER BY created_at DESC LIMIT 1`.
- "All versions for the CV page" = the user's baselines + the **Company CV Thread** for the current job's company. See below.

---

## Job Document

**THE** CV for one `(user, job)`. Exactly one exists, and it is **defined, not stored**: the
newest `cv_versions` row carrying that `job_id`, of any kind (ADR-0025). A `baseline_upload` has
`job_id IS NULL`, so a master can never be one.

Read it with `CVVersionsRepository.job_document`. Patch it in place with `update_job_draft`,
which is scoped by `job_id IS NOT NULL` — never by `kind`.

**The rules every reader and writer is held to**

- Identity is read, never ranked. Nothing picks between candidate rows by kind or by guessing.
- Every writer seeds from the job document. The master seeds it only when there is none yet.
- Patch in place by default. A new row only for an act the user asked to be separate — a polish
  or a structured edit, which keep provenance via `parent_version_id` — and that row then
  BECOMES the job document.
- `kind` is a lineage label, not identity.

**Why it is named this and not "draft"**

`latest_job_draft` was named for one writer's private draft and filtered to that writer's kind.
Both were the bug: three writers minted `deterministic` rows for one job, and the reader picked
between them by version number while ignoring every `polished` or `edited` row. A playground
Save seeded from the untouched master overwrote a user's accepted Tailor lines in production
(2026-08-30). The full account is in ADR-0025.

---

## Company CV Thread

The ordered set of CV Versions a user has authored against any job at a given company. The unit of CV identity the user actually cares about — "my Capgemini CV" — independent of which specific Capgemini role row in `job_applications` is being viewed.

**Why this exists**

Users tailor per-company, not per-role. The same polished CV serves Capgemini Senior PM and Capgemini Lead PM applications. Modelling identity at the job-row level would force duplicate authoring; modelling it at the company level matches reality.

**Membership**

A row is in the thread for company `C` iff: `cv_versions.user_id = U AND cv_versions.kind <> 'baseline_upload' AND cv_versions.job_id IN (SELECT job_id FROM jobs WHERE company_name = C)`.

**Reads**

- "Thread for the current page" = baselines (`job_id IS NULL`) **+** thread rows for the company of the current `job_id`. Returned together by `CVVersionsRepository.list_thread(user_id, company_name)`.
- "Canonical CV at company" = thread row with the largest `user_version_number`, kind-agnostic. Returned by `CVVersionsRepository.latest_for_thread(user_id, company_name)`. Display fallback: `polished_text ?? body_text`.

**Invariants**

- Threads are derived, not stored. No `cv_threads` table. Joins resolve at read time via `jobs.company_name`.
- A single CV Version belongs to **exactly one** thread (the company of its `job_id`).
- Reworking the baseline does not invalidate the thread — see CV Lineage rework semantics.

**Surfaces**

- `/cv?jobId=X` → playground for the thread covering `X`'s company.
- `/tracker` → every application row carries a `cv_badge` summarising its company's latest thread row (or `null` if none).

---

## CV Lineage

The directed graph formed by `parent_version_id` across a user's CV Versions.

**Rules**

- Any parent owned by the same user is allowed. No `job_id` alignment requirement between parent and child. A derivative under `job_id = B` may parent a derivative under `job_id = A` (enables future cross-job forking workflows).
- Baselines have no parent.
- `baseline_version_id` is the authoritative anchor — it tells you which baseline a derivative was snapshotted from, regardless of how many polish/edit hops sit between.

**Rework semantics**

- Uploading a new CV creates a new `baseline_upload` row. Prior derivatives keep their `cv_structured` snapshot and their `baseline_version_id` pointing at the old baseline. The UI surfaces this as a "from v{n} · stale" badge when `derivative.baseline_version_id !== currentBaseline.id`.
- Users opt in to rebasing by saving a new version against the new baseline from the playground.

---

## Interactive-rest

The resting color of a **clickable control that is not an accent CTA or accent link** — ghost buttons, menu/dropdown rows, inactive nav items and tabs, filter chips, icon buttons. The rule: **a clickable control is never dull at rest.** Such controls rest on `--tm-interactive-rest` (`app/design-tokens.css`), never on `--tm-text-muted` / `--tm-text-faint`.

**Boundary**

- `--tm-interactive-rest` references `--tm-text`, so it auto-flips per surface: dark `#f2f2ee` (as white as possible), light `#202629` (near-black) — i.e. *maximally-contrasting resting color*. (This line quoted the retired INK surface's values until 2026-08-23.)
- Untouched layer: accent solid CTAs, accent outline buttons, and accent inline links keep their accent color — white is the floor for the previously-dull controls, not a replacement for the interactive identity.
- Stays dull (`--tm-text-muted` / `--tm-text-faint`): **static, non-clickable** labels, captions, meta, helper/description text, placeholders, **disabled** controls, and **decorative** (non-clickable) icons. Bright ⇔ clickable, dull ⇔ not.
- Hover/active on a now-bright control is carried by **background/border**, not a text-color shift (text is already maxed).
- `--tm-text-muted` and `--tm-icon-muted` are **dual-use** (static labels *and*, historically, clickable controls) — so this is a per-control sweep, not a token redefinition. No automated lint can detect clickability statically; the greppable token name is the durable marker.
- Rollout is phased: PR1 = token + shared primitives (`Button` ghost variant, segment toggles, the avatar dropdown rows, mobile bottom-nav + drawer). Later PRs sweep ad-hoc inline controls one surface at a time.

## Theme Control

The single surface (light/dark) switcher. `<ThemeControl>` (`components/ui/theme-control.tsx`) is the **canonical** control — there is exactly one place that knows how a user changes theme, rendered in all three homes: the account dropdown (`shell/authed-top-strip.tsx`), the mobile drawer (`mobile/shell.tsx`), and Settings → Appearance (`settings-modal.tsx`). Adding a new surface theme switch means rendering this primitive, never hand-rolling a segmented control.

**Boundary**

- Owns the `useSurface()` wiring and `radiogroup`/`radio` a11y semantics; the three states are `system` | `light` | `dark` (`system` follows `prefers-color-scheme`).
- Visually rides `.tm-segment-toggle` (`app/design-tokens.css`), so idle segments inherit the [Interactive-rest](#interactive-rest) brightness contract for free. Do not restyle idle segments to a dull token.
- `fluid` stretches the pill to fill its row (dropdown / drawer). Bare = auto width (the Settings row, where label + description sit beside it). `label` renders the static caption (`--tm-text-muted`, dull — it is not clickable).

## Page field

The plane behind every generic page. Dark is cosmos; light is dawn. Dark paints on `body::before`. Light paints the sun on `body::before` and the unlit water on `body::after` (normal compositing — never `mix-blend-mode`, which multiplies the ink into the field). Cards sit in that air. Chrome frosts over it.

**Boundary**

- Tokens live in `app/design-tokens.css`. Dark: `--tm-depth-star-*`, aurora, ember, vignette. Light: `--tm-depth-core`, sun, haze, water, cast, rim, shade, plus `--tm-sun-x/y` and `--tm-cast-x/y`. Unlit water is `body::after` without mix-blend. White cards take a gold catching-edge (`--tm-depth-rim`), not a white highlight.
- `LightFieldDriver` (`components/theme/light-field-driver.tsx`) is the **single writer** of the sun vars. Math is `lib/theme/antipodal-sun.ts` (8×8, ~6.5 king-moves toward the farthest corner). Do not add a second pointer-driven wash.
- Reduced motion and coarse pointers keep the parked rest (left-rail cursor → sun in the far top-right). Desktop fine pointers: the sun and the cast drift with an 8s time constant (~80× a cursor flick). They do not track the pointer 1:1.
- Myrology owns its sky. `:has(.myrology-root)` turns both dawn layers off. Other purpose-built islands keep an opaque page canvas and do not share this field.
- The sun is not an accent. Azure still owns CTAs. A static `circle at top|bottom` orb is still the closed §22 tell.

## Viewport Mode

The frontend's responsive posture. One of `mobile` | `desktop`. Source of truth for any code that needs to behave differently across screen sizes — sidebar vs bottom-nav, hero font size, grid collapse, particle background gating.

**Boundary**

- Single breakpoint: `--tm-bp-mobile` (CSS, `app/design-tokens.css`) and `BREAKPOINT_MOBILE_MAX` (TS, `lib/viewport.ts`). These two must stay in sync — they are the **same constant** mirrored across language boundaries.
- `mobile` = viewport `max-width ≤ var(--tm-bp-mobile)` (currently 768px).
- `desktop` = viewport `min-width: calc(var(--tm-bp-mobile) + 1px)` **and** `pointer: fine`. The pointer check keeps touch laptops on the mobile path.

**Source of truth**

- CSS branching: `@media (max-width: 768px) { … }`, ideally referencing `MEDIA_QUERY_MOBILE` indirectly via class hooks (`.tm-mobile-*`, page-scoped `.tm-<page>-*`).
- JS branching: `useIsDesktop()` from `lib/hooks/use-is-desktop.ts`. Returns `false` on SSR + first paint to avoid mobile-broken hydration. Today only used to gate expensive desktop-only mounts (e.g. `ParticleBg`).

**Rules**

- Both nav variants — desktop sidebar and mobile top-bar + bottom-nav — always live in the DOM. CSS controls visibility, not JS. This avoids hydration mismatch and lets the layout respond to viewport changes without re-mounting.
- JS-gated unmount (`useIsDesktop`) is reserved for components whose mobile render cost is unjustified (heavy animation, large data). Default to CSS branching.
- Page-scoped class hooks (`.tm-mission-header-grid`, `.tm-login-sidebar`, etc.) are the current pattern. Future work may deepen this into a `<ResponsiveStack>` primitive — see Backlog #9 deepening notes in CLAUDE.md.

---

## Forge Session (retired)

Timed practice bursts on one skill, May 2026. The `/forge` page went 2026-05-29, the writer 2026-06-10 (`d6713cf9`), and the `forge_sessions` table was dropped 2026-12-10 (`20261210170000`; its 65 rows from 7 people are archived offline). Practice now lives in the Prep rooms. Its two counters on `user_skills` and the `practice_saves` queue that fed it went the same day (`20261210180000`; rows archived offline). `/forge` stays only as a 308 redirect into Prep.

---

## Principal

The authenticated identity behind a request. One row in `auth.users`, surfaced into FastAPI as `Principal(id, email)` and produced by `app.deps.get_principal`. Every protected route depends on this — not on a raw dict, not on a JWT, not on a Supabase user object.

**Attributes**

- `id` — the `auth.users.id` UUID, as a string. **Same field name as the Supabase SDK's `response.user.id`**, so there is one canonical name for this value end-to-end (no `user_id` vs `id` translation to invite typos).
- `email` — the JWT email claim. Optional — never assume present for non-email auth flows.

**Seam**

`app/deps.py` is the only place that talks to Supabase Auth. Three dependencies, all memoized within a single request by FastAPI's dep cache (one JWT validation per request, regardless of how many of these are injected):

- `get_principal() -> Principal` — identity-only. Default choice for protected routes.
- `get_user_db() -> Client` — RLS-scoped Supabase client bound to the caller's JWT. Routes that need the DB, and every `get_token_*_repository` factory, depend on this.
- `get_current_user() -> CurrentUser` — `Principal + token`. **Internal**. Only `get_user_db` reads it. Routers must not depend on `CurrentUser` directly — depend on `Principal` and let the seam own the token.

**Invariants**

- The bearer token never leaves `deps.py`. Routers, services, repositories never see it. This is what makes `Principal` safe to log, serialize, or hand to background tasks.
- `Principal.id` is non-null on any successful injection — `get_current_user` raises `401` before returning.
- `Principal` is frozen (Pydantic `frozen=True`). Mutating identity mid-request is not a thing.
- Tests construct `Principal(id=..., email=...)` directly and inject via `app.dependency_overrides[get_principal]`. There is no dict-shape contract to drift.

**Surfaces**

- ~50 router endpoints across `users`, `payments`, `telemetry`, `scores`, `xp`, `profile`, `cv/*`, `jobs/*`.
- 5 repository factories (`get_token_users_repository`, `get_token_cv_repository`, `get_token_jobs_repository`, `get_token_scores_repository`) — all consume `get_user_db`, none touch `Principal`.

---

## Job Refresh

A user-initiated request to recompute the user's Job Matches. Modelled as a discrete **action** — every click of the dashboard's "Refresh matches" button creates one Job Refresh, identified by a `ticket_id`. Users may fire as many refreshes as their XP balance allows. (Matching is **event-driven, not weekly** — Backlog #36: an eval is a permanent per-`(user, job)` fact, migration 20260710; a Job Refresh re-ranks that stack, it is not a per-week snapshot. Scrapes land continuously and trigger free auto-recompute for affected users; a manual Refresh is the user-pulled path.)

**Economy**

- Costs the `match_run` price in `xp_policy.AI_PRICES` per ticket (#68 P4 replaces it with 1 coin per job judged).
- XP is debited **at start**, before compute runs. If compute fails for any reason (provider error, exhausted pool, infra), XP is refunded inside the same ticket — refund amount is surfaced on the final `RefreshState`.
- No cooldown. As long as the jobs feed is being continuously swept by the external crawler (ADR-0001), users can refresh at will.
- Insufficient XP raises `HTTP 400` from the start endpoint before any ticket exists. Frontend reads the typed error state, no substring matching.

**Lifecycle states**

```
queued    → ticket created, work not yet picked up
computing → worker running (skill query → ranking → persist)
done      → matches written, ticket terminal
failed    → compute errored, XP refunded, ticket terminal
```

Each transition writes a `progress_label` the UI renders as-is: `"Waiting to start"` / `"Ranking with Myro"` / `"Done"` / `"Failed"`. The gate does not invent extra phases. Per-job reveal (`progress_done` / `progress_total` / `revealed`) is the only finer progress, and only once ranking has started.

**Invariants**

- **Redis + no Job Runner → refuse, never inline.** Inlining the Match Run on the API event loop blocks the progress stream and every other request on that worker. `JobRefresh.start` 503s *before* the debit. A ticket that is still `queued` after 8s with no runner is abandoned, refunded, and its RQ job cancelled.
- **A live runner is a wait, not a failure.** Busy is honest (`Waiting to start`); dead is an error.
- **Local / tests (no Redis) still run inline.** That path is the no-Redis adapter, not a production fallback.
- **A live Match Run owns the LLM lane.** `_write_state` maintains `job_refresh:live:{user_id}` (inline: `_inline_live`). `POST /jobs/feed/warm` sheds against `user_has_live_refresh` before any judgment call. The wait modal holds the same lane on the client until the user looks at the matches.

**Job Refresh seam**

`app/services/job_refresh/` is the single entry point. Two facades:

```py
class JobRefresh:
    @staticmethod
    async def start(user_id) -> RefreshTicket            # refuses at 0 coins, returns ticket
    @staticmethod
    async def status(user_id, ticket_id) -> RefreshState # poll-shaped read
```

Internals (private):

- `_dispatch.py` — Redis + live Job Runner → RQ; Redis + no runner → 503; no Redis → inline. Router and frontend never branch on this.
- `_pipeline.py` — calls `jobs_workflow.compute_job_matches`, maps the typed `MatchComputeOutcome` onto `RefreshState`.

**Status surface**

- `POST /jobs/refresh` → returns `RefreshTicket{id, state: "queued"}`. A search has no price of its own: each job judged is metered at 1 coin (`judgment_meter`, #68 P4).
- `GET  /jobs/refresh/{ticket_id}/stream` → **SSE, the live path** (ADR-0009 PR2). A snapshot-watch relay: it tails the same state key the poll read and emits typed `progress` / `phase` / `done` / `error` frames, so per-job reveal lands as each role is ranked instead of at the end. A terminal frame closes the stream; a hard timeout guarantees the connection never hangs. `useJobRefresh` consumes this.
- `GET  /jobs/refresh/{ticket_id}` → returns `RefreshState`. Legacy poll, superseded by the stream — kept for deploy-window compatibility and as a manual fallback. (The old note here said "polls every 1s, max 30s, no SSE"; that stopped being true at ADR-0009 PR2.)

**LLM fast-lane**

The paid refresh path uses `get_click_provider()` — the strong paid-first click lane, no small model. Free auto-compute (CV upload fire-and-forget in `cv_workflow._trigger_initial_match_compute`) keeps the full fallback ladder. Reasoning: a paid user clicked the button; the user-perceived latency target is ≤5s. The free chain costs nothing but takes 10–15s under cascade.

**Frontend seam**

`useJobRefresh()` (`lib/hooks/use-job-refresh.ts`) is the one view-model every refresh surface consumes. Renderers never read `/jobs/refresh/*` directly. Returns:

```ts
{
  state: 'idle' | 'charging' | 'queued' | 'computing' | 'done' | 'error_insufficient_xp' | 'error_failed'
  progressLabel: string | null
  progressDone: number | null
  progressTotal: number | null
  revealed: { title, company }[]
  refresh(): void
  attach(ticket): void  // pre-flight already dispatched; do not charge again
  reset(): void
}
```

`queued` is a first-class wait. `attach` takes the ticket's own lifecycle — it does not mint a phase the Job Refresh never entered. Surfaces: the pre-flight gate, `/market`, Collections. Adding another is one adapter.

---

## Feed Publication

A completed, queryable release of crawler data into Myro's shared jobs database.
The latest successful `job_feed_run_audits` row is the publication clock: its
`run_id` is the Feed Version and its `created_at` is `published_at`.

**Invariants**

- `jobs.last_seen` answers when the scraper observed a listing. It does not
  answer when Myro finished loading that observation.
- Only a successful audit (`status = 'ok'`) advances the Feed Version.
- Feed State reads are cheap, cacheable, and conditional through an ETag.
- Detecting a newer Feed Publication is free. Recomputing personalized Job
  Matches remains a separate Job Refresh and keeps its XP contract.

## Job Feedback

An append-only user signal about either personal fit or shared listing quality.
Stored in `job_feedback_events` with a client-generated idempotency key.

**Kinds**

- `personal` — why this user does not want the role. Tunes personalization and
  never changes the listing's shared freshness state.
- `quality` — evidence about the listing itself, such as a closed apply link,
  an apparently old posting, a duplicate, or incorrect details.

The card dismissal remains in `user_dismissed_job_cards`; Job Feedback explains
the dismissal but does not replace it. Raw feedback earns no immediate XP.

## Job Pulse

The privacy-safe read model describing what Myro currently knows about one job:
scraper verification, listing confidence, tracking volume, and application
outcomes. Served from `job_intelligence_snapshots` plus the canonical `jobs`
row.

**Invariants**

- Listing Confidence is one of `active | uncertain | likely_closed | closed`.
- One dead-link report closes a listing for everyone (Shivam, 2026-12-23: the user is correct).
- Personal Job Feedback never contributes to Listing Confidence.
- Exact community counts are suppressed below the cohort threshold.
- `ghosted` is an explicit application outcome, never inferred from a skip.
- The snapshot is eventually consistent and optimized for reads by web and
  future native clients. Canonical applications and feedback events remain the
  source of truth.

## Listing Liveness

**Whether a listing is still up, in three states — `live · uncertain · down` — read from two columns, `jobs.is_active` (lifecycle) and `jobs.listing_confidence` (Listing Confidence).** One definition per layer, and every reader asks it rather than spelling the columns:

- **live** — `is_active IS TRUE AND listing_confidence = 'active'`. The only listings a person is shown or counted: feeds, company pages, public counts, Tier-0 snapshots, and the `jobs` RLS read policy.
- **down** — `is_active IS FALSE` or `listing_confidence IN ('closed', 'likely_closed')`. Not an entry (Collection Record), not admitted to a ranking.
- **uncertain** — everything else. New listings land here (`listing_confidence` defaults to `uncertain`) until the verifier confirms them.

**Avoid:** spelling `listing_confidence = 'active'` or `is_active` at a call site; reading a missing column as a state. A row that did not select both columns is a caller bug, never `live` (fail-open) or `down`.

**Not liveness:** "did new rows land?" (`count_new_jobs_since`, the scrape sweep) is an ingestion question and reads `is_active` alone, on purpose.

**Where it lives (built 2026-10-27).** Python: `app/services/listing_liveness.py` — `liveness`, `is_live`, `is_down`, and `live_only(query)` for PostgREST reads. SQL: `public.listing_is_live(jobs)`, called by every function that reads the rule and by the `jobs public read` RLS policy. Partial indexes cannot call a whole-row function, so they spell `SQL_PREDICATE` — always `is_active IS TRUE`: Postgres cannot prove that from a bare `is_active` or the reverse, and one mismatched index sent the candidate-pool read to a seq scan. `tests/test_listing_liveness.py` fails the build if Python outside the module, or a migration after `20261027120000`, spells the rule again.

**Measured 2026-10-27, before the build:** the live rule was spelled in 15 SQL functions, the RLS policy, 12 partial indexes and 6 Python sites; down in 3 Python sites that split on `likely_closed`; `refresh_sector_panel` dropped `is_active`; `listing_trust` failed open on a missing column. Zero rows disagreed — the copies had not yet drifted on data. Built in full anyway (Shivam, 2026-10-27): the next change to "live" must land in one place. After the swap every hot read returned the same rows at the same speed (the function inlines; the RLS filter shows the spelled-out expression, not a call).

## Listing Evidence

**What somebody saw about a listing, and when. `public.record_listing_evidence` is the one place that turns it into a live state** (spec [#81](specs/ARCHITECTURE_LISTING_EVIDENCE.md), 2026-12-23). Listing Liveness is the reading half; this is the deciding half.

- **A caller says what it saw, never what it means:** `listed` · `missing` (scraper) · `checked_open` · `checked_closed` · `check_doubtful` · `check_unanswered` (checks) · `reported_open` · `reported_closed` · `reported_doubtful` (people) · `unconfirmed` (time).
- **The user is correct.** One dead-link report closes the job for everyone. No check reopens it; only the company's own list, read after the report, does.
- **Unseen is not closed.** A job nobody confirmed for 30 days is hidden (`uncertain`) and removed after 60, with "we can no longer confirm", never "closed".
- **Newer evidence wins**, dated when it was seen, not when it was written.
- **Enforced:** the trigger `only_evidence_decides` rejects any other UPDATE of a career-page job's lifecycle columns.

**Avoid:** writing `is_active`, `listing_confidence` or a lifecycle clock; "delist", "deactivate"; reading a run that finished as proof its companies did.

## Skill Floor Queue

**Where a job stands in skill tagging (Stage A floors it), kept apart from the job itself.** The queue owns the bookkeeping: enqueued, leased (`claimed_at`, `claimed_by`), attempted (Stage A's verdict), floored (it has `job_skills` rows). Stage B, a judgment pass that was to re-level the floor, was retired on 2026-12-11 (last run 2026-08-07). The job owns the facts tagging produces: `role_family`, `main_skills`, `role_function`, read by the feed, the matcher and the chips.

**Avoid:** reading a bookkeeping column to answer a product question ("does this job have skills?" is `job_skills`, not a lease); adding a product read to the queue.

**Where it lives (built 2026-12-09, S1)** ([ARCHITECTURE_SKILL_FLOOR_QUEUE.md](specs/ARCHITECTURE_SKILL_FLOOR_QUEUE.md)). `public.skill_floor_queue` holds one row per job, enqueued by a statement trigger on every `jobs` insert (the scraper included) and again whenever a job's text changes, because that deletes its skills (2026-12-24: 13,224 live jobs had lost theirs), and removed by `ON DELETE CASCADE`. The seam is 5 SQL functions with unchanged RPC names (`claim_skill_floor_lease`, `settle_skill_floor_claims`, the counts) plus the `job_skills` trigger, which sets `floored`. `app/services/skill_floor.py` did not change shape. The old `jobs` columns are no longer read and wait for S2 (BACKLOG R14). `tests/test_skill_floor_queue.py` fails the build if a queue function reads `jobs` bookkeeping again.

## Role Card

**One role, one card, in any city (#82 R2).** A role is a company plus `public.job_role`'s label (`role_key`). Every opening stays a job with its own id, link and history; a list shows the role once and says how many are open. `matching/role_card.py` holds the rule for every reader: `role_of`, `one_per_role` (rank first, the first wins), and `RoleSet`, which covers a role's openings in every city.

- **Which opening stands for the role:** one in the person's cities, then one already judged for them, then one with a description, then the last confirmed.
- **Openings** are counted when `job_search_index` is rebuilt, after each publish and at least daily. Always the word "openings", never "hiring 456 people".
- **A pass covers the role** (`pass_on_role`), stamped when it is made. A dead link and a job cleared from Saved are about one opening (`dismiss_dashboard_job_card`, `dismiss_saved_job`) and leave the other cities alone.
- **Saving, tailoring and applying** are always on the exact opening the person picked on the job page.

**Avoid:** comparing titles or cities in Python to find a repeat; hiding a role because one listing is dead.

## Role Answer

**What the tagging model wrote about a role (`job_summary`, `role_domain`), read from one opening and taken by the rest (#82 R3).** Two openings share it when they are one company and one `public.job_role`, and either the job states its skill and years or the two texts are identical. `private.take_role_answer` decides, where a job is claimed. A shared answer has no `enrichment_started_at`.

**Avoid:** sharing on a bare title (one "Technical Lead L1" is Azure, the next is testing); sharing skills, which Stage A reads from each text for free.

## Company Identity

Which company a job, a follow or a scraper run belongs to. `public.company_key(name)`
— lowercased FIRST, then everything outside `a-z0-9` dropped — is the company;
`companies.id` is minted from it by `resolve_company_entity`, which the scraper
calls on every run. Spellings that differ only by case, spacing or punctuation are
one company (Shivam, 2026-10-29). Anything else ("Deloitte India (BrassRing)" and
"Deloitte India") joins only through an explicit `company_aliases` row, never a
looser key: a wrong merge closes real listings, a missed one only splits a page.

- `company_alias_key(name)` (case + spacing) keys an alias row; `company_key(name)`
  keys the company. Both are spelled once, in SQL. Python asks `company_for_name`,
  which reads and never mints. `tests/test_company_identity.py` fails the build if
  either fold is spelled again.
- **Company Industry (built 2026-12-13, Option A):** `companies.industry` is the
  single canonical source of truth for an employer's sector, locked to 14
  India-market sectors (`industry_grouping.CANONICAL_INDUSTRIES` +
  `canonical_industry(*candidates)` / SQL `public.canonical_industry(text)`).
  There is no separate 10-group rollup: the `BEFORE INSERT OR UPDATE` trigger
  (`private.inherit_company_industry` on `jobs`, migrations `20261213180000` /
  `20261213190000`) inherits `companies.industry` whenever a scraped job lands
  without one and stamps that same canonical sector onto both `jobs.industry`
  and `jobs.industry_group` before `prepare_job_embedding` runs. `skill_gate`
  unions allowed Lightcast L1 domains by `canonical_industry()`.
- The scraper fetches a company's jobs by `company_id` and closes what a complete
  run did not see. A wrong id is a wrong close, not a wrong label.
- Read surfaces (directory, pulse, Company CV Thread, the Following-only filter)
  still compare names. They agree with the key on every company today (278 names,
  0 punctuation variants); moving them onto the key is in BACKLOG.

**Measured and fixed 2026-10-29.** The resolver stripped before it lowercased
("OpenAI" → `pen`, Meta and Zeta → `eta`), so 4 ids held 10 employers. KPMG
India's run closed EY India's 71 and BDO India's 32 listings, Zeta's closed
Meta's 36, and DBS Bank and ANZ Bank closed each other daily (301 of DBS Bank's
558 reopened in 30 days). `20261029120000_company_key.sql` re-keyed every company
and split the six misfiled aliases; 1,098 jobs and 49 runs followed their name.
Follows stayed on the name they show. The scraper's next run reopens what it sees.

## Company Skill Demand

"What skills is X hiring for?" on a company page. `company_skill_profiles` is a
Tier-0 snapshot: `refresh_company_skill_demand` counts live jobs and the skills
our worker extracted, per company and skill, daily on the snapshot lease, so the
snapshot dead-man watches it. Trend is this observation against the last (±25%
and ±2); a skill no live job asks for goes dormant at 0. The page's "Through" date
is the company's latest complete scrape. A company with no live roles shows no
panel, not zeros.

The scraper does not write this. Production imports run `--source-only`, so a run
has no skills yet — which is why the rows sat at 2026-07-11 until 2026-10-29.

## Company Demand Pulse

The public, per-company hiring index: live role count, weekly inflow, freshness,
sparkline, and the 0-100 pulse. A corpus aggregate (Tier 0). Identity is the
company name folded for case and whitespace. The request path looks up
`company_pulse_snapshot`; it never scans `jobs`.

**Avoid:** Job Pulse (that is per-listing intelligence), "pulse cache", treating
the compare strip as a live jobs query.

**Invariants**

- `open_roles` is the live count — `is_active` and `listing_confidence =
  'active'`, the predicate `company_directory.active_count` counts. A company's
  open roles is one number on every surface; never a crawl window over
  `last_seen` (retired).
- `pulse` is volume and momentum, 5:3 scaled to 100 (DECISIONS PULSE1). No
  time input: not the crawler's date (the same day for every company), not the
  verifier's last check (a company Myro cannot check would score lower for
  Myro's blind spot). Whether a listing was checked belongs on the job card
  (`listing_trust`), never in the company's score.
- `pulse` is `None` when a company has no live roles — never a fabricated 0.
- Refresh runs inside the database on the snapshot lease (pg_cron →
  `run_snapshot_sql_refresh`, ~12s), after a scraper finalize or 20h without a
  success. Stale is stamped by `refreshed_at`, not by a per-request scan.
- Formula (`compute_pulse`, sparkline) lives in one Python module. SQL only
  aggregates the raw inputs: live count, weekly inflow, the inflow series.

## Snapshot Refresh

A precomputed read model rebuilt in the database (`snapshot_refresh_state`, one row per task). `request_snapshot_refresh` asks (after a scraper finalize, or 20h without a success); `claim_snapshot_refresh` is the one place that decides whether a refresh runs now, under a lease; `run_snapshot_sql_refresh` runs it and `finish_snapshot_refresh` records the verdict.
- **Budget:** pg_cron runs a refresh under a 2-minute statement timeout, on the one database every user read waits on. Read each large table **once** per refresh (a temp table), never once per step: role_families re-read the 53k live jobs five times and outgrew the budget on 2026-11-17 (77s once fixed); ghost_index read `jobs` and the observations three times each (27s once fixed).
- **A timeout is a failure.** It raises `query_canceled`, which PL/pgSQL `when others` does not match; the handler names both. Before 2026-11-23 a timeout rolled back its own record, the task stayed `pending`, and the hourly cron re-ran the same two minutes every hour (281 minutes in a week).
- **A failing task backs off.** `consecutive_failures` (reset on success) makes the claim wait 1h, 2h, 4h … up to a day after the last failed start. Reset it to 0 to force a run.

## Taxonomy Read-Model

The public `/taxonomy` page's view of the 35,108-skill Lightcast tree, served as **three tiers** instead of one 4MB blocking fetch. The tiers exist because the page's access pattern is the inverse of its payload: the first paint needs only structure (domains → clusters → counts), the in-demand lead needs ~3,000 skills, and the 35k leaf names matter only on search or deep drill-down.

**Why this exists**

The page shipped as a single `fetch("/data/skill_taxonomy.json")` (4MB / ~825KB gz) gated behind one `Loading 35,108 skills…` spinner — the global-gate-strangling-independent-regions anti-pattern ADR-0011 exists to retire, plus a count-narration its truth-over-comfort rule forbids. 95% of the payload (leaf names) was loaded eagerly for a view that shows none of it until you drill in.

**The three tiers**

- **structure** — `taxonomy_skeleton.json`: domains → clusters → `n` (full leaf count, so the "35,108" hero stays honest). No leaf names. Tiny; blocking but instant.
- **priority** — `taxonomy_priority.json`: the in-demand set (`{name, domain, cluster, band}`, ~3,000 skills, sorted by demand). Leads the page, powers instant search over what real jobs ask for, and is the **sole demand carrier** — `demandOf(name)` returns a [DemandBand](#scoped-skill-demand) for priority skills, null otherwise (a long-tail chip renders plain; "not in the in-demand set" is the honest signal).
- **index** — the existing `skill_taxonomy.json`, loaded once in the background on idle after `priority` resolves. Powers full search + long-tail drill-down chips.

**The seam**

A headless engine (`createTaxonomy({ fetch })`, the `field-motion.ts` precedent) owns tier orchestration — load order, the idle-scheduled `index` fetch (fired once), the flat search index, and the demand join — and emits `readiness: { structure, priority, index }` (each `pending | ready | error`) via `subscribe`. A thin `useTaxonomy()` hook is a `useSyncExternalStore` adapter; the page component becomes a pure renderer. The engine is the test surface: tier transitions and "index fetched exactly once" are Node unit tests with a fake fetch, no DOM. Section-readiness (ADR-0011 `SectionGate` + `<TealField mask>`) reads `readiness` directly — each tier paints when its own source resolves, no global gate.

**Boundary**

- The demand `band` reuses market-wide demand (`weighted_demand` from `build_user_skill_demand`) — the same unscoped signal the Skills page reads — never a fresh per-page `jobCount`. The build-time generator is a thin adapter that exports that already-computed signal into `priority.json`.
- Artifacts are forward-only: regenerated on a scraper batch refresh, committed, **not** wired into `prebuild` (no build-time DB coupling).

## Corpus Read

**Every row a filter matches, read through PostgREST one page at a time on the table's unique key.** `fetch_all_rows` (`job_skills_read_model.py`) is the one reader. Each page asks for the rows after the last key seen (`jobs` walks `job_id`, every other table `id`), so a page is a short index range and no row is read twice or missed.

- OFFSET paging is retired. It re-read every earlier row on every page: one market-analytics pass read `jobs` about 41 times and drained the Micro disk IO budget (2026-11-03). With no order it could also skip or repeat rows.
- The walk owns the order. A caller's `.order()` only breaks ties on a unique key, so callers do not order.
- A table with no single-column key (`skill_demand_snapshot`) is a bounded read, `fetch_bounded_rows`: one page, and it raises when the page is full instead of returning the first 1,000 as if they were all of them.
- A Corpus Read is for background work and bounded scopes. A whole-corpus aggregate belongs in the database (a Tier-0 snapshot), not in Python pages.

## Skill Closeness

**Two skills are close when real jobs ask for them together** — never when a taxonomy files them under the same heading. `skill_closeness` (skill → its 20 closest, with lift, jobs and company count) is a Tier-0 snapshot on the shared lease, task `skill_closeness`, refreshed inside the database (22.7s — never over PostgREST, whose 8s limit it cannot meet). 8,953 bonds on 2026-10-04.

Counted **across companies**: a bond needs three or more employers and no single one supplying over half its jobs, because 67.4% of the raw bonds were one company's copy-pasted template. PostgreSQL's strongest bonds are MongoDB, NoSQL, Spring Boot, Kubernetes and Microservices — four different L2 clusters.

It is a **pairwise relation, never a clustering.** Grouping skills into "kinds of work" was tried and fails the way grouping jobs does: Python, SQL, Java and Git hold the graph together because they belong to backend, data and ML at once, so the largest group swallowed 46% of every skill.

Measured 2026-09-12: pairs jobs ask for together are **17.3× likelier than chance**, and **90.6% of them cross Lightcast L2 clusters**. Python's closest skills are Keras, Django, Flask, NumPy and Pandas — five different L2 clusters. Users' skills sit the same way: 10.9% of a person's own skill pairs are strong bonds, against 0.69% of all possible pairs.

⚠️ **"Neighbour" is already taken.** Career Path uses `DemandKind = core | neighbor` for a skill's share of a band. Say **close**, or **bond**.

## Family Profile

A direction is a **named skill profile**, not a container of jobs: what it demands per seniority, its band membership, its characteristic skills, its open count.

Two Tier-0 tables hold it — `role_family_scope` (family × seniority → job_count, the denominator every share is computed against) and `role_family_profile` (family × seniority × skill → `jobs_with_skill`, `jobs_must_have`, `weighted_demand`). **Counts, never ratios**, so a union of up to five families and any seniority band add up from the same rows: one grain answers "family", "families", and "family at this level". 1,465 scope rows, 124,229 profile rows, built inside `refresh_role_family_labels()`.

`role_family_demand(families, seniority)` is the ONE reader. It replaced `role_family_market_skills` (4,311ms → **69ms** warm) and `role_family_band_market_skills` (2,833ms, three per Career Path load → **9ms**); `role_family_aspiration_skills` had no callers at all.

**`is_primary` is not on this path** (SKILL_ENGINE Lock 4). On Stage A rows it is `required_level = 4` restated; on the 296,886 legacy enrichment rows it is a 94.7% constant. `jobs_must_have` counts the must-have zone instead. Dropping the constant moved 460 of Software Development's 2,096 skills from a level-3 target to level 2 — targets that existed only because the flag said so.

**The target-level rule lives in `scoring.demand_rule` and nowhere else** — must-have in more than half the scope's jobs → 4, in at least one → 3, named at all → 2. It was implemented twice, and one copy disagreed with its own docstring.

**Fit is always graded** (ADR-0022). A job belongs to every direction it fits, and nothing stores the single bucket a job or skill is in:

| fit | scored by |
|---|---|
| person ↔ direction | their skills against the profile |
| job ↔ direction | how many of the direction's characteristic skills the job asks for |
| person ↔ next skill | closeness to skills they already hold × what the direction demands |

## Direction Fit

**A job fits a direction when it asks for at least two of that direction's twelve most-demanded skills.** The vocabulary is `role_family_labels.core_skills` (filled by `refresh_direction_core_skills` from the profile rows the label refresh already builds); the grade lives in ONE module, `matching/direction_fit.py`, and every surface that shows it reads that grade rather than deriving its own. Measured 76% precision / 40% reach against the bucket's 71% / 29% (BACKLOG #46 S4).

**It is pure, and costs no read.** Both sides are already in memory: a job row carries `main_skills`, a direction's vocabulary is one `text[]` on the labels snapshot. Measured 2026-09-16 over the 3,000 most recently seen live jobs, grading `main_skills` against those twelve names finds **736 of the 780** jobs a full `job_skills` join finds for Business Operations and **256 of 260** for Sales Management. `top_skills` was tried first and found 102 and 24 — it ranks by tf-idf DISTINCTIVENESS and is capped at eight, so it names the skills that are rarest in the jobs it should be matching. Two arrays, two questions: `top_skills` says what is distinctive about a direction, `core_skills` says what it asks for.

**Recall is not a verdict.** `jobs.role_family` survives as one of the two ways into the aspiration pile (`get_candidate_job_ids_for_roles`), beside the person's words read against the title (List Reading); neither answers whether a job fits. The published fit on `/market` is the career-ops evaluation: overall_score ≥ 3.5 and Apply or Negotiate. `direction_fit` (2 of 12) is not that list.

**Unknown is a third state.** An empty vocabulary (no direction chosen, or a family the snapshot does not hold) and a listing naming no skills both read `unknown`, never `off_direction`. Absence is not a verdict, and an ungradable job must be neither hidden nor promoted on the strength of missing data.

## Passed On

**A direction the user rejected twice stops being picked.** `matching/passed_on` counts `personal / not_my_role` skips from `job_feedback_events` over 90 days, grades each skipped job against every direction (the same 2-of-12 rule as **Direction Fit**), and passes on the directions that reach two. Capped at twelve — past that the signal is "my direction is wrong", which is the Direction step's question, not this one's.

**What it never does.** It never passes on a direction the user CHOSE: saying "not my role" inside your own target means the target may be wrong, and only the user changes that. It never passes on a SKILL either — stakeholder management belongs to IT Strategy and Sales Management both, so rejecting two tech roles that ask for it leaves every sales role that asks for it exactly where it was. Whole profiles are passed on, never the skills inside them. Grading is per direction, never against a union of them.

**Visible and reversible.** The band names what it stopped picking, and "Show these again" (`DELETE /jobs/agent-picks/passed-on`) moves `user_profiles.passed_on_cleared_at` — the instant skips are counted from — while deleting none of the evidence. `passed_on_directions` is a snapshot the pick regen stamps so the band can name them without re-deriving; the rule stays in the module, the evidence stays in `job_feedback_events`. Three reads, all on the regen (a background path), fail-soft to "nothing is passed on" — which shows MORE jobs, the harmless side.

## Skill Level and Role Standing

**A skill's Level is the higher of what the CV evidences (`user_skills`) and what
practice proved (`skill_assessed_level`).** Ties go to the CV — work you did
outranks a quiz you passed at the same level, and it is the stronger claim in
front of an employer. The rule lives in exactly one function,
`skill_state.level_of`, which also returns the **Evidence** backing it:
`on_cv` | `proven` | `none`. No surface may recombine the two stores itself.

Every surface shows ONE level per skill plus its Evidence badge, never two
numbers. "Cold Calling · L3 proven" is the shape; "L3 proven · L1 on your CV" is
banned.

**A skill read off the CV is on the CV, quoted line or not (Shivam,
2026-10-27).** 6,711 of 6,730 CV skills carry an `evidence_text` line; the other
19 are a parser gap, not missing evidence. The line is shown when there is one.
Career Path once ran its own rule — on the CV only with a quoted line, and then
the CV level even when practice proved higher — and disagreed with Role Standing
for 16 people; it reads `level_of` like every other surface. The level's name
(Scout … Legend) is derived from the level when it is read, never stored:
the stored title had drifted on 16 rows and never once held "Legend", so its
column was dropped 2026-12-11 (`20261211100000`), with the unused per-skill
score map and the three singular direction columns.

**Role Standing** is where a user stands against the core skills of their target
roles: `cleared / total`, a COUNT and never a percentage. `total` is the twelve
most-demanded skills across the user's families (`CORE_SKILL_COUNT` — a product
choice, fixed so two people chasing the same role read comparable numbers).
A skill *clears* when its Level is at or above what those families ask for; an
unknown required level never clears, because a missing bar is not a met one.
Standing of `total` 0 (no target, or no market read) renders NOTHING — "0 / 12"
against a market we never asked about is a verdict on the user.

Two shapes, two facades (ADR-0002's pattern, not one function with a mode):
`skill_state.for_role` is the light read; the job-scoped case stays in
`gap_planner`, which needs the user's CV bullets and a classification call.

## Skill Practice Mode and Main-CV Level-Up

Taxonomy answers where a Skill lives: Domain (Tax-L1) → Cluster (Tax-L2) →
Skill (Tax-L3). `skills.practice_mode` separately answers what Myro may do with
that L3 Skill:

- `levelled` — objective L1-L5 assessment; eligible for the current demand rail,
  Learning Ladder, numeric job gaps and matching.
- `scenario` — behavioral evidence tracked in
  `skill_scenario_demand_snapshot` for future case-study practice; excluded from
  the numeric ladder and fit score.
- `observed` — real hiring evidence with no current practice contract.

`skill_kind` remains a career-family/backward-compatibility projection; it is
not the practice authority. This matters in mixed Communication clusters and
for objectively assessable professional Skills outside the old technical-domain
allowlist.

**Level-up boundary:** a passing quiz writes `skill_assessed_level`, not
CV-derived `user_skills`. The result offers an explicit **Update Main CV** action.
If the Main CV already has an evidence pointer, Mentor can propose an
evidence-backed rewrite. Otherwise the existing Skills Refresh proposal adds
only the selected assessed Skill to `skills_line`; it cannot create a bullet.
Keeping that change uses the normal Main-CV autosave, re-tag and re-score path.

## Job Intelligence

The deep backend module that owns Feed State, Job Feedback, and Job Pulse.
Its interface has three entry points:

```py
feed_state(if_none_match: str | None) -> FeedStateRead
record_feedback(user_id: str, command: FeedbackCommand) -> FeedbackReceipt
pulses(job_ids: list[str]) -> list[JobPulse]
```

The module hides publication clocks, idempotency, confidence policy, privacy
thresholds, snapshot storage, and Supabase query details. HTTP routers and
platform clients do not reproduce those rules.

## Apply Transport

The single frontend seam every apply-out flows through — the producer of the
click-verified liveness signal that feeds Job Feedback → Listing Confidence for
career-page jobs. Hosted Myro listings never leave the site.

Two halves:

- **Resolution** (`lib/jobs/apply-transport.ts`, pure) — `resolveApplyTarget(job)`
  returns where applying sends the user. `listing_venue=myro` is **Apply here**
  (`hosted` / `hosted_role`) on `/internships/{id}/apply`. Career-page jobs still
  use the scraped portal URL, else a `"{company} careers"` search
  (`careersSearchUrl`), else nothing. No surface re-derives it, and none falls
  back to `/companies`.
- **Capture** (`components/jobs/use-apply-capture.tsx`, headless) — career-page
  clicks arm "Did you submit?" on return. Hosted clicks do not: the intern apply
  page is the submit. Yes writes `applied`; Couldn't apply asks what blocked
  them, and a "gone" answer fires a `quality: apply_link_closed` feedback event.
  Every answer sets `job_apply_intents.answered_at`. It emits `state`; each
  design system renders its own band (`ApplyCapturePrompt` web `--tm-*`,
  `ApplyCapturePromptMobile` `.mm-*`).

**Invariants**

- Every apply-out (web drawers, CV playground, CV export, mobile Jobs/Collections)
  routes through the capture. A new apply affordance is not done until it does.
- The aggregate `JobPulse.quality_report_count` is the crowd's ghost verdict, read
  back onto the card (`PulseRow`) and drawers as "N reported gone". It obeys the
  Job Pulse privacy invariant — null below the cohort threshold, never rendered
  as zero — and one report can never close a listing (that stays Job Pulse's
  confidence policy).

## Feed Lanes

The three browse lanes on One Home (`/market`): `Jobs`, `Internships`, and
`Myro Supported` (`FEED_LANES`, governed by `belongsInLane` and
`hostedJobsForJobsLane` in `frontend/components/market/feed-types.ts` and
`backend/app/services/internships.py`).

- **Jobs (`lane="jobs"`):** full-time roles only. Internships — including Myro
  Supported internships — never appear here. Live full-time Myro Supported
  roles surface below `Myro Agent Picks` through the single `<JobCard>`
  (`CardDetailRail` + Cast & Stamped `<StageActions>`), never a bespoke button
  strip or uppercase kicker, and load in J1 via `Market Read-Order`
  (`hostedEnabled`) so J0 feed/picks LCP and CLS stay undisturbed.
- **Internships (`lane="internships"`):** all live internships, with Myro
  Supported internships leading ahead of career-page internships (ordered by
  skill overlap, target role, then newest) and rendered through `<JobCard>`.
  Full-time Myro Supported roles never enter this lane.
- **Myro Supported (`lane="hosted"`):** every live, cleared `listing_venue='myro'`
  opening (full-time and internships), gated by live count (`visibleLanes`).

## Application Procedure

The order for sending one job, locked in ADR-0026. The CV is a reflection of that job's description, written only from the person's profile (ADR-0016), and it is that job's document (ADR-0025). Which lines entail which motions is JD Reflection.

**Invariants**

- Proof before the page. The figure the person owns is the figure on the page; the book it sat in is named as the book.
- A full-time seat is exclusive on the page. Side work does not run across a full-time job or a full-time degree. Work beside the job is a pursuit, not a second employer.
- JD phrasing stays on that job's document. A fact about the person also lands on the master.
- Apply carries that job's CV onto the company form. The company's first screen can still be their sign-in. Once that session is in the browser, the extension on desktop Chrome walks every screen it can fill, clicks Next, and stops before Submit. The click left is Submit. On a phone there is no extension, so Apply opens the company page and "Did you submit?" stays until the person confirms. That question is the receipt. The company's application-status URL is saved on the application. The extension does not read that page.
- Then two notes from their own connections export: someone they have written to, then the person whose seat is the motion. They send.

---

## Application Yes

**The person's own statement that they sent this job's application.** It is `job_applications.applied_at` and nothing else. The north star counts it (DECISIONS APPLY1, amended 2026-10-27). **Stage** (`status`) is a separate question — where the application is now — and never answers whether it was sent.

**Avoid:** reading `status = 'applied'` as "has applied", a stage set (`applied/interviewing/…`) as "has applied", a `core_loop_events` row or a `cv_application_attempts` row as the Yes. Those are the stage, the door log and the frozen CV — each true, none the Yes.

**Rules (Shivam, 2026-10-27)**

- **Sent stays sent.** A Yes survives the stage moving on to `interviewing`, `ghosted`, `rejected` or `offer`.
- **A sent stage implies the Yes.** Moving a job from `saved` straight to any sent stage writes the Yes at that moment.
- **Back to `saved` withdraws it.** The person is saying they did not send it: `applied_at` is cleared. The door log and the frozen CV stay as history; a later Yes freezes a fresh CV.
- **Applied elsewhere counts.** A job added as already applied is a Yes with door `logged`. The judge's 3.5 bar still decides whether it is qualified.
- **Every Yes names its door** — `logged`, `hosted`, `filing_receipt`, or the tracker surface the answer came from.

**One writer: `app/services/application_yes.py`.** It records a Yes and does everything a first Yes entails: stamp `applied_at`, answer open apply intents, freeze the CV of record, open the judge, write the door. `move` is the person setting a stage (`PUT /jobs/applications/{id}` — the tracker and "Did you submit?"); `say_yes` is a door that knows only that it was sent (filing receipt, hosted Apply here, a job logged as applied) and never moves the stage back. The same module withdraws. `SENT_STAGES` lives there and nowhere else.

**Readers ask one of two questions.** "Has this person sent it?" (north star in `loop_reach.py`, golden digest) reads the Yes. "Where is it now?" (prep ladder, CV workspace, public profile, Collections' stage partition) reads the stage. Since 2026-10-27 the one writer keeps a stage past `saved` and a Yes equal on every write; rows written before can differ (13, all Myro's own accounts).

**A Yes the judge never rated is not a verdict.** `forward_pass.judge_unrated_yeses` queues it for the judge when its owner next opens any authed page, once a day, skipping a settled Model Outcome and a deleted listing. Never a sweep. On 2026-10-27: 7 real Yeses, 2 qualified, 4 unrated (1 of them on a deleted listing, which can never be rated).

---

## Reach Target

A person the **user nominated** for outreach (ADR-0018 Path 3). Not a scrape.
The user pasted a LinkedIn `/in/{vanity}` URL they opened in their own session
and typed the name they read there. Myro stores that nomination, fills Path 2
copy when a Reach Pack exists, and records user-confirmed states:
`queued → sent → followed_up → replied | stopped`. Follow-up is due three days
after `sent`. `job_id` is optional so the desk can hold cold-reach prospects
with no collected job.

**Invariants**

- Myro never fetches the profile, never sends, never holds LinkedIn credentials.
- A search URL, Sales Nav URL, or company page is not a Reach Target.
- The user marks sent / replied. There is no scheduled or unattended send.
- Table `reach_targets`, own-only RLS. Cap 80 per user.

Surfaces: job Reach section (`ReachLog`), Collections desk strip, `/reach`.

**Not this:** LinkedIn Services inbound (strangers asking HiMyro to write a
resume) is the opposite direction. Those requests become a Human Check bought
with the Apply Pack, not a Reach Target. Contract: [OFFERING.md](OFFERING.md).

---

## Sale

A charge Myro collects: the Apply Pack, the filing fee, the workflow audit, Myrology. A salary on a job is not a Sale. Every order is settled by **Settlement** and every buy button renders from `/api/catalogue`.

`openSale` is the only module that starts one. Inside the Android app it does not load a checkout and does not create an order. On the web the page is there at once. Inside the app a pitch goes to Jobs and paints no price; something the person already paid for stays, without the price.

---

## Apply Pack

The closer (ENG2): ₹199 once, **500 Myro Coins + one Human Check**. Sold from the
out-of-coins modal (fuel), the job's On record line in the prep room (stakes),
`/apply-pack`, and the LinkedIn card on the CV page. Retired into it: the ₹99
coin pack (refused at create; old orders still settle) and the ₹199/month
Engagement Scene (deleted 2026-11-23, #56 S5).

## Human Check

What the pack's check buys: a named reviewer returns it within 24 hours. Two
kinds (ENG3), fixed when it is spent:

- **`cv_job`** — the job's one document read against that job, delivered with a
  note and the reviewed version id.
- **`linkedin`** — the profile rewritten from the CV for the person to paste on
  a short call. Myro takes the `/in/` URL and a WhatsApp number, never fetches
  the profile, never logs in as them. The draft is written on the reviewer's
  claim (ADR-0016: roles, dates and schools copied from the CV, unknown numbers
  flagged); the WhatsApp number is cleared when the call closes. Also bought
  alone for 5,000 coins.

Lifecycle `unassigned → queued → in_review → delivered`. Five open slots shared
by both kinds; a full queue shows "ready by" and keeps selling. A late check is
delivered late, not refunded. Table `human_checks`; desk `/admin/checks`.

## Settlement

A payment arrived; grant exactly once. The checkout verify and the webhook both
hand an Arrival to `settlement.settle`. The claim flips `verified` and sets
`grant_pending` in one update; only a finished grant clears it, so any later
arrival finishes a grant that failed. A pending grant answers 202 on checkout
and 500 on the webhook so Razorpay delivers again.

---

## CV Version Writer Seam

`CVVersionsRepository.create(spec: CVVersionWriteSpec)` is the single seam through which CV Versions enter the database. Every endpoint that produces a version — upload, save playground, polish, edit — reduces to building a spec and calling this method. The repository owns:

- Computing the next `user_version_number`.
- Propagating `baseline_version_id` from the parent.
- Enforcing invariants: `kind` ↔ `job_id` consistency, parent ownership, baseline-required-on-derivative.
- Snapshot hash, default title, timestamps.

Endpoints never write to `cv_versions` directly. If a new flow needs to create a version, it goes through the spec.

---

## CV Structured Contract

`cv_versions.cv_structured` has eight keys — `contact`, `summary`, `education`, `experience`, `projects`, `skills_line`, `achievements`, `certs` — defined once in `app/services/cv_structured_shape.py` (`CONTRACT_KEYS`) and shared by the response model, the parser, the repository, and the frontend (`frontend/lib/cv/durable-answer.ts`). A payload is **absent or complete. Never half, and never an all-empty content shell on non-baseline or edit writes.**

Four rules, in the order a payload meets them:

- **Read — normalize.** `CVVersionsRepository` normalizes `cv_structured` on the way out (`latest_baseline`, `find`, `find_by_content_hash`, `find_master_revision`), so no reader can fail on the shape of what an earlier writer left behind. Structural only: fill missing sections (including newly added optional sections like `achievements`), coerce types, **never alter content** — trimming and the 300-char bullet cap are ingest hygiene (`coerce_sections(ingest=True)`), and applying them on read would silently shorten a bullet the user typed.
- **"Do we have a CV?" — `has_content`, not truthiness.** Everything is truthy after normalization, and a payload holding only `contact` (or 8 empty keys) is not a CV. `has_content` (Python) and `hasCvContent` (TypeScript) are the single gates every 409 check, editor, sheet, and download must ask.
- **Read-time Forward Pass — heal missing structure, bound client waits.** When a returning user's baseline has `body_text` (`>= 50` chars) but `not has_content(cv_structured)`, `GET /cv/versions` (and `GET /cv/structured`) runs `forward_pass.enrich_missing_structured` (0 extra DB/Redis ops on healthy rows; claim-gated `LANE_FAST` enqueue + `upload_guarantee:cv_layout_missing` Notice on empty rows). Frontend polling is bounded to 45s (`CV_LAYOUT_WAIT_TIMEOUT_MS`); stalling renders explicit recovery UI (**Upload fresh CV** + **Try loading again**) and fires `POST /v1/telemetry/cv-interface-issue` (`upload_guarantee:cv_interface_stalled`).
- **Write — reject partials & empty shells; evolve safely.** `{}` / `NULL` is legal only on initial `baseline_upload` before `cv_structured_enrich` finishes. Non-baseline writes, master/job-draft edits, and `cv_structured_enrich` must carry real content (`has_content`) and normalize additive optional keys rather than 500-ing older clients during schema upgrades. Full deepening & Lighthouse/polling-ceiling spec: [ARCHITECTURE_CV_RESILIENCE_AND_PERF.md](specs/ARCHITECTURE_CV_RESILIENCE_AND_PERF.md) (#78, slices `R-CV1`–`R-CV5`).

Why normalization lives on read and not only on write: the incident that produced this contract came from an **offline repair script writing to the table directly**. A guarantee that binds only callers who went through the repository is not a guarantee. Migrations, admin updates and scripts are all upstream of the write seam and downstream of the read one.

`body_text` is the Durable Answer when layout JSON has no content. Display reads it with an explicit status/recovery banner. The editor does not open on an empty paper — autosave would overwrite `body_text` with a rendering of that emptiness.

Pinned by `tests/test_cv_structured_read_never_fails.py`, `tests/test_cv_structured_contract.py`, `tests/test_cv_structured_heal.py`, and `frontend/tests/cv-layout-recovery.test.tsx`.

---

## Durable Answer

What a user-facing read is allowed to return: rows already written. `body_text` / `cv_structured` when `has_content`, a Match Eval / Match Verdict, persona paragraphs and timeline, `mirror_scores`.

A GET may enqueue a named write (such as `forward_pass.enrich_missing_structured` on `GET /cv/versions`). It must never run or wait on a model. If the Durable Answer is missing, the surface stays truthful, bounds any poll window, alerts via Notice if stalled, and lets the user act (upload a fresh CV, add points, drop stories) — never an infinite skeleton or a sentence covering a silent LLM.

_Avoid_: live LLM on GET, backfill-on-read, unbounded 2.5s polling, silent skeleton traps over missing `cv_structured`, "still loading" copy in front of stored text.

---

## Career Story Reservoir

The consolidation spine of the CV knowledge/inflow layer (migration `20260711h`): the user gives a DUMP — old CVs, pointer docs, a LinkedIn export zip, pasted notes — and Myro builds a comprehensive career profile from it. **Direction (Shivam, 2026-09-12, ADR-0023): the reservoir is becoming the user's Master CV** — the one place every document and pointer they ever produce lands and stays current. Three entities:

- **Career Role** (`career_roles`) — a stable role container (company, title, dates, kind). Kills the positional `role_anchor` fragility: stories reference `role_id`, never a list index.
- **Career Story** (`career_stories`) — the first-class parent narrative: one real project/achievement with a STAR narrative (situation/task/action/result), verbatim metrics, skills proven, an embedding, and `inflow_ids` provenance back to the dump entries that produced it. Interview prep reads stories directly.
- **Pointer** — a `cv_points` row with `story_id` set (`role_anchor = "story:{id}"`): one CV-ready phrasing OF a story. A tailored CV is a **projection**: `career_projection` ranks stories against a job's skills, selects with per-role guarantees, composes a `cv_structured`, and writes it through the CV Version Writer Seam as a normal `deterministic` version.

**Inflow ledger** — `cv_dump_entries` is the ONE place every capture surface writes (`kind`: note | file | linkedin; `payload` shape metadata; `processed_at` + `derived_story_ids` forward provenance). `story_ingest` (durable Work Lane, idempotent on entry id) runs `story_extractor` (playbook-grounded, no-fab ADR-0016, verbatim metrics, deterministic role-link verification) then hands the new stories to **Story Identity**.

**Story Identity** (`story_identity`, ADR-0023) — the ONE place "one achievement = one story" is enforced, for every inflow source. **Same achievement = the same work with the same outcome, said differently; a part of a larger piece of work is its own story.** Similarity only *nominates* (floor 0.60; employer family, nearest neighbour, role-less, or a shared title). Near-verbatim pairs fold unjudged; one batched strong judge rules `same` → fold, `part_of`/`unsure` → the user rules in the Stories review space, `different` → kept. A failed judge call records nothing. Every ruling lands in `story_merge_verdicts`; **a user ruling is law**, enforced inside `story_identity_fold` (SQL). A fold is archive-only, atomic, and undoable exactly (`moved.dup_added`). Runs after every ingest and lazily on a Stories visit. Pure rules: `story_identity_rules`.

**Role Identity** (`role_dedup`, #38) — the same two-stage shape one level up, for the role CONTAINERS. Candidates are deterministic (same employer family, or same-kind roles whose date windows overlap); one batched strong judge rules per pair; rulings land in `role_merge_verdicts`. **Only the user's own ruling folds a role.** A confident judge records `proposed`, same as a hesitant one, because `apply_fold` writes no receipt — it moves every story under the dup and archives the row with nothing recording what moved, so a wrong role fold cannot be taken back the way a story fold can. Give roles the receipt + undo `story_identity_fold` has and a confident judge can fold again. Labels stay the user's own words; the one deterministic touch is widening `date_label` to the union of merged periods.

**A judge that does not answer must decide nothing.** Both lanes read a missing or malformed verdict as `None` and record nothing, so the pair is asked again next run. `role_dedup` shipped with a fixed 1200-token budget for up to 24 pairs and a `parse_judge` that defaulted to `different`: the judgment lane leads with a reasoning model, every call ran out mid-thought, and 47 pairs were stamped `keep_separate` without ever being ruled on — invisibly, because a decided pair is never re-judged. Both budgets now scale with the batch (1000 tokens/pair, batches of 12). Cleared and re-judged 2026-09-12; the starved rows are kept in `role_merge_verdicts_starved_20260912`.

**Policy (2026-07-11, Shivam):** dump extraction **auto-accepts** into the reservoir — the user curates after (archive-not-delete). This supersedes the 2026-06-24 "every inflow user-confirmed" rule for the dump flow.

Surfaces: `/cv?view=stories` (Stories mode pill on the CV workspace) — profile + dump panel + the **review space** (both duplicate queues, one question at a time, and every fold Myro made with an Undo) + the **phrasing drawer** on a story card ("said N ways": which line leads, and dropping a weak one) + per-job "Tailor for job". Endpoints: `POST /cv/reservoir/ingest`, `GET /cv/reservoir/profile`, `PATCH /cv/reservoir/stories/{id}`, `POST /cv/reservoir/project`, `GET /cv/reservoir/review`, `POST /cv/reservoir/review/stories[/undo]`, `POST /cv/reservoir/phrasings/{id}/promote|drop`.

---

## CV Artifact

Anything a user downloads or prints that represents their CV — PDF, DOCX, native browser print. Governed by ADR-0020: **every CV Artifact is rendered from what the user previews.** The `PdfPage` sheet (`.cvb-pdf-page`, `components/cv/builder/pdf-page.tsx`) is the canonical document render; `frontend/lib/cv/sheet-pdf.ts` (`exportSheetPdf`) is the single seam through which a sheet becomes a PDF (`POST /cv/export-pdf`, headless Chromium with the test-synced sheet stylesheet). DOCX is the structured projection of the same visible sections (`selectVisibleCV` → `POST /cv/export-docx`).

**Invariants**
- `body_text` is provenance (raw upload extraction for baselines), never render input.
- No plain-text re-parsing renderer may exist. The reportlab `/cv/download-pdf` path was deleted 2026-07-03 after it shipped a user a mangled artifact no surface ever previewed (skills exploded per-line, `₹` → `■`).
- Surfaces without a visible sheet (one-tap `DownloadCVButton`) mount `PdfPage` hidden and export the same DOM — never a different renderer.
- **Section headings are the person's own** (2026-09-29). `user_profiles.cv_section_titles` maps a section key to a renamed heading; an absent key is the default. One reader: `SectionTitlesProvider` (mounted once in the authed layout) feeds `useSectionTitle()`, which the editor paper, `PdfPage`, the apply preview and the mobile editor all call, and the DOCX payload carries the same map (`visible.titles`). Renaming is opt-in: click the heading on an editable CV; empty or the default resets. On the profile, not the CV Version: the heading is how they name their work on every CV, and `cv_structured` keeps its seven keys. Outside the provider (public preview) every heading is the default. Defaults and rules live in `cv_section_order.py` and are mirrored by `lib/cv/section-titles.ts`.
- The failure shape is pinned by `backend/tests/test_cv_artifact_golden.py` (₹ survives, skills line stays one line, legacy route stays deleted); preview fidelity by `test_cv_pdf_html.py` (stylesheet + font byte-sync).

---

## Match Read Seam

A persisted match row (`user_job_matches` joined with `jobs`) is the matcher's durable output: deterministic skill overlap, the credibility gate (`match_credibility`), and the LLM 5-axis eval (`llm_ranker`). **Match Eval** (`MatchEval` in `schemas/jobs.py`) is the typed read model for the `user_job_matches` eval columns; `to_job_match` parses each raw row into it before building the `JobMatchResponse`, so the read boundary receives a validated shape instead of re-guessing each field with `.get()`.

**Invariants**
- A field's type is declared **once**. Shared type aliases (e.g. `SeniorityCompat = Literal["compatible","incompatible","unknown"]`) bind the matcher's output (`Credibility`), the `MatchEval` read model, and the `JobMatchResponse` field together — the write side and read side cannot disagree about a field's type. (The bool/str drift on `seniority_compatibility` 500'd `/jobs/matches` + `/home/bootstrap` per-user before this seam existed.)
- `MatchEval` is **tolerant**: every field optional, unknown columns ignored. A newly-added persisted column never narrows the read or 500s the dashboard.
- A *type* mismatch on a known eval field fails at this seam — one clear, tested boundary — not at the per-user response gate in production. The seam is the test surface (`test_job_match_response.py`).
- `to_job_match` is the single reader of a match row. New consumers of match eval go through `MatchEval`, not raw dict `.get()`.
- **One reader-facing narrative (`MatchEval.reader_narrative`, locked 2026-12-21, ADR-0024).** `summary` is the Career Ops evaluator writing ABOUT the candidate (internal); `pick_reason` is written TO the reader in second person and gated by `reader_voice.violations()`. Every user-facing projection (`to_job_match`, `to_feed_card`, `to_agent_pick_card`, `on_demand._brain_result`) reads `MatchEval.reader_narrative`, which prefers clean `pick_reason`, falls back to `summary` ONLY when `reader_voice.is_clean(summary)` holds, and otherwise returns `None` — never leaking 3rd-person evaluator prose ("the candidate", "they") onto any card or drawer.
- **v6 `fit_score` and `criteria` ride on the same seam (2026-12-21).** `get_user_match_stack` and `_MATCH_EVAL_BADGE_COLS` select `fit_score, criteria`; `MatchEval.fit_value`, `match_score`, and `verdict` read `fit_score` first via `fit_bar` and fall back to stored `overall_score` on v5 rows. `job_projection.to_feed_card` and `to_agent_pick_card` are the single card projection — routers never stitch or mutate verdict dicts in place (`_attach_verdicts` deleted).
- **The prompt is part of what the brain was told.** `llm_ranker.PROMPT_VERSION` rides in `eval_context_hash`, so a rule change that can move an answer re-rates the verdicts reasoned without it on their user's next Search. Bump it for rules and output shape, not for wording that cannot change an answer.

---

## Match Verdict

The single answer to "how good is this match for this user, and what should they do about it" — computed **once, server-side**, read identically by every surface (card number, next-step "best job", `/market` rail) and by ordering. Deepens the Match Read Seam: where `MatchEval` types the raw eval columns and `JobRanking` produces the ranked pool, **Match Verdict** fuses the eval into the user-facing decision. Replaces the pre-2026-07 smear where the headline number was raw `overlap_score`, the "is this strong" rule lived in a frontend filter (`credibleRecommendation`) applied on one surface only, and the number a card showed could contradict the LLM eval that ranked it.

**Shape** (derived on `MatchEval` → surfaced on `JobMatchResponse`)
- `match_score` (0–100) — the ONE fit number. The LLM `overall_score` (0.0–5.0 → 0–100) is the spine; `overlap_score` **gates** it (a job the user has few required skills for cannot read Strong even if the LLM is generous).
- `verdict` — `strong | worth_it | stretch | checking`, from thresholds on `match_score` plus the credibility signals (`seniority_compatibility`, `recommendation`, and a real `overlap_score` floor). **Explicitly NOT `is_recommended`** — that flag only marks the top-3 promotion, and tying the word to it would stop the market feed (whose warmed picks persist `is_recommended=False`) from ever showing a genuine strong match. `MatchEval.verdict`'s docstring is the contract. `checking` is the honest provisional state before the async brain runs (`overall_score` null) — the number shows overlap-only and upgrades in place, never a fake-precise final.
- `is_strong` — `verdict == strong`; the boolean that used to be `isCredibleRecommendation` in the frontend.

**Invariants**
- Derived in `to_job_match` (the one match-row reader), never re-computed in the frontend. `frontend/lib/jobs/credible-recommendation.ts` is deleted — a surface asking "is this strong?" reads `is_strong`; "how good?" reads `match_score`; "what verdict?" reads `verdict`.
- **One overlap, every surface** (2026-10-10). `overlap_score` has one formula: `job_matcher.overlap(job_skill_rows, user)` — level-weighted over the job's levelled skills. It is the provisional `match_score`, the /intel fit (`/jobs/fit-batch`), the overlap the analyse and deepen prompts are given, and the extension's pre-save ring (`/jobs/import/preview` → `match_score`), which scores the rows the save will write (`job_importer.preview_rows` → `skill_floor.floor_rows`). Deleted: `analyse._compute_overlap` and the preview's copy of it — a primary×2/secondary×1 split the matcher had dropped (`is_primary` was TRUE on 94% of rows), which let one job read three different percentages.
- **One ordering, every surface** (2026-08-13, Shivam). `match_score` is the ONE fit order. Deleted rather than reconciled: `_fit_scores`’ client twin, `feed-model.scoreItem`/`winnabilityOf`/`triageFeed` (the `prize × winnability` "Best next" rank), and `classifyMatch`’s grade cut. That cut is why this matters — it bucketed a brain-rated row by GRADE and only fell back to `verdict` when a row had no grade, so a row could arrive `verdict: "strong", is_strong: true` and still be counted below the bar on a C+ grade. That is `credible-recommendation.ts`, deleted when Match Verdict shipped, grown back one file over. `SORTS` is now `fit | recent | company`: "Best fit" is the verdict, and the other two answer different questions (when, who) rather than making a second claim about the same one. **Followed company and target role are targeting facts** — they belong in the Targeting Brief, read by the brain into the verdict, never as a client multiplier applied after ranking. Deleting the ranker also orphaned `useFollowCompany` on Collections: one network read removed. `tests/dashboard-feed-model.test.ts` fails if any of it regrows.
- **Frontend seam `frontend/lib/jobs/match-verdict.ts` owns every read of the verdict** (Backlog #36 Slice 3): `verdictLabel` (word), `matchFitScore` (the 0–100 number — `match_score ?? overlap_score`, **never** `overall_score`, a 0–5 scale), `verdictMove` (verdict→"what to do"), `strongMatches`/`pickBestMatch` (selection). Both the desktop card adapter (`card-view.ts`) and the mobile row adapter (`mobile/redesign/job-model.ts`) READ these — neither re-derives fit/verdict/move from score bands. The pre-#36 mobile `job-model.ts` was the divergence: it invented verdicts from the fit band (collapsing `strong` into "Worth it", inventing "Long shot") and mixed `overall_score` into the percent.
- **On-open warming is one hook, every surface** (`frontend/lib/hooks/use-match-brain.ts` → `POST /jobs/{id}/brain` → `on_demand.open_job_eval`). The POST is a Durable Answer: stored verdict or `available=False`, and it enqueues `job_brain_eval` (named write, FAST lane, `ensure_job_eval`). First paint is overlap / `checking`. `MyroTake` is absent until a scored eval exists — never a loading sentence, never waiting on a model.
- **No strong match ≠ empty hand.** When a user has no `strong` verdict, the surface shows the closest real jobs labelled `stretch` plus the 1–2 highest-leverage moves (Practice / CV) that would lift them to `strong` — never fabricated jobs (ADR-0001), never a dead empty state. The honest answer to the fresher-shown-senior-roles relevance pain.
- The primary post-match action is **Tailor & apply** (why-you-fit → tailor the CV to this exact job via the Mentor retriever loop → apply); direct `Apply` stays one tap (never-block, per the CV journey north star).
- The seam is the test surface (`test_job_match_response.py`): thresholds, the overlap gate, and the `checking` provisional path are tested once against `MatchEval` fixtures, not re-tested through each router or re-implemented per frontend surface.
- **Unified Career-Ops Recommendation Seam (`matching/recommendations.py`, locked 2026-12-21, Shivam).** Both `/market` (`published_list`) and live Agent Picks (`GET /jobs/agent-picks`) read through ONE selection & aspirational ranking seam over `user_job_matches`: live + **Admission** + **Verdict Currency** (`current` before `stale`, `foreign` dropped) + **Fit Bar** (`QUALIFIED` 70+ and Apply/Negotiate) + **Passed On** + `(company, title, city)` deduplication, ordered by aspirational direction (v6 `role` criterion `>=75`/`<=25` first, else `direction_fit`) → Fit Bar score (`fit_score` first, else `overall_score`) → v6 `growth` criterion → `overlap_score`. Agent Picks is the top live slice of that same truth: `LEAD` (80+) first, max 1 job per company, up to 8 (topped up to 3 only with on-direction 70–79 `reach`), never contradicting its own ring (`verdict` is never `stretch`/`checking`, seniority never `incompatible`), and strictly requiring `reader_voice`-clean prose. `agent_comment` is blanked (`""`) so Picks carry ONE story (`pick_reason` / `Why you fit`), never two competing narratives. Reads and writes to the retired `user_agent_job_picks` snapshot table (and `agent_picks.py`) are deleted, and the table was dropped on 2026-12-22 (`20261222084500_drop_user_agent_job_picks.sql`; locked in `test_retired_remnants.py`).
- **Only this number is called "Match" (MATCH1, Shivam, 2026-11-30).** The job card and the CV page's Apply window both show `match_score`. The CV page's own meter is **Asks proved** ("7/11 asks proved", `frontend/components/cv/builder/match-score.ts`): the job's Lane C requirements this CV covers, rising as the person fixes, with no content penalty. Before this, the CV page showed coverage minus a penalty, also labelled Match: 82 on the card, 0 at Apply.

---

## Provisional Match

A persisted match row that carries real deterministic overlap but no brain verdict yet — the shortlist made VISIBLE before the expensive per-job reasoning finishes. Reads as `verdict == "checking"` at the Match Verdict seam, whose number falls back to `overlap_score` and upgrades in place when the eval lands.

Exists because `compute_job_matches` persisted once, at the end, and the run is long: `target_updated_at → last_match_run_at` measured **166s** for a real signup and 190-220s for most recent ones on 2026-08-04. So the onboarding shortlist screen was a spinner for ~3 minutes while a perfectly choosable list already existed in memory.

**Shape** — `ranking.rank(..., on_shortlist=…)` hands the triaged shortlist to its caller; `jobs_workflow.compute_job_matches` persists it through the ordinary `llm_ranker.persist_matches` with `evaluations={}` (that path already wrote verdict-less rows), then upserts the same rows again with the evals.

**Invariants**
- **Handed over AFTER triage, never from the raw overlap pool.** The overlap head contains jobs the brain rejects outright (a banker role scoring overlap on "Communication" for a backend engineer); surfacing those would spend the top slot on something already known to be wrong. Triage is one cheap batched call — the per-job reasoning is the three minutes.
- **`ranking.rank` still writes nothing.** It is "pure compute, no DB writes"; the callback belongs to whoever owns the write. Same shape as the `on_progress` callback it already took.
- **The order the user first saw is PINNED** (`persist_matches(pinned_ranks=…)`). The brain's ranking is better, but a list that reorders under someone mid-read is worse than one that sharpens in place. Accepted cost: a triage-approved job the deep eval later rates poorly keeps its slot and shows a weak verdict honestly. Callers with no shown order to protect (sweep, paid Refresh) pass no pin and rank freely.
- **A provisional row can never be an Agent Pick** — the picks band gates on `STRONG_SCORE` over `overall_score`, so a verdict-less row is structurally ineligible. Asserted, not assumed.
- **The read seam must say it is provisional.** Match Verdict `checking` is that state. Once the run has finished, whatever a row still lacks is not coming, so it reads final.
- **It reads final by saying NOTHING, not by saying "Checking fit…".** `verdictLabel` returns `null` for `checking`, so no surface can print a word for a verdict that does not exist. The old string was a loading state, and Job Tracks made the state permanent: a run keeps `TRACK_QUOTA` (20) rows per search and deep-evaluates `TRACK_DEEP` (8), so twelve rows in twenty are unread until someone opens one. The market card had side-stepped this by falling back to the overlap view; the mobile row rendered the word, so one surface claimed a check was in progress while the feed's own divider above it said "Not read yet". Returning null makes the rule the compiler's, not a convention each caller has to remember.
- **A read row outranks an unread one, whatever the overlap says.** `match_score` is the brain's `overall_score / 5 * 100` after the brain runs and RAW `overlap_score` before it — one field, two scales. `_rank_feed_rows` therefore sorts on `(which search, has an eval, match_score)`; without the middle term an unevaluated row with 82% overlap floated over one the brain read and scored 3.5/5, which is the "82% shouts but it's a bad match" defect the brain spine exists to fix, reappearing in the ordering. The term tests PRESENCE of an eval, never its value — grade and `overall_score` may not enter a sort key.
- **The feed groups by search before it ranks.** Cross-search ranking answers a question nobody asked: a consulting job and a marketing job were never competing for one slot, so interleaving them by score is what would make "Best fit" a lie for someone running two searches. For the 83% with one search every `track_id` is NULL, the first term is constant, and the sort is what it was before tracks existed.
- **The gate reads the baseline CV itself** (#79 A5, 2026-12-23). `can_open_another`
  takes `has_baseline_cv`, answered by `CVVersionsRepository.has_baseline` from
  `cv_versions`: any `kind == "baseline_upload"`. It asked for a tailored CV
  before, which locked out the person running two searches who had not tailored
  for the first. Read the row, never a stamp: the old gate read
  `tailored_cv_created_at`, and a stamp beside the fact failed twice. For Job Tracks' first life nothing
  wrote it, so every `POST /tracks` 409'd and three shipped slices were silently
  unreachable. Stamped at the write, it still began later than the fact: 8 of the
  24 people holding a tailored CV stayed refused (2026-11-01).

## Verdict Currency

Whether a person may see a stored verdict, and how: `current` (this CV, this direction, today's rules and facts), `stale` (same CV and direction, but the prompt or the person's facts moved since, or the row predates `eval_context_hash`), `foreign` (another CV or direction). One module, `matching/verdict_currency.py`; callers ask `for_profile(profile).of(row)` and never compare the two hash columns themselves. /market lists stale cards after every current one, `rereading: true`, a motion state on the ring and never a word (Shivam, 2026-09-30). Exists because `eval_context_hash` — a STALENESS key — was also deciding MEMBERSHIP, so a `PROMPT_VERSION` bump hid every list and each memory distill hid one (39 of 54 active people opened /market to nothing, 2026-10-13). Every surface asks it: Agent Picks at regeneration and again at read (a set outlives the direction change that made it foreign); Collections for an untouched match (a saved job is the person's own act, and stays); the Next chip through the /market list it names jobs from. **The replaced-CV list is /market's alone** — honest there because the list says so, and no other surface carries that sentence. A read path loads `list_profile` (`targeting.for_currency`: what the list's two questions read — the columns the keys hash, the direction, and Admission's places and years — no CV markdown) beside the read it gates; Agent Picks and Collections ask Admission with it too, so neither shows a job the list would not. **The Return door** (`forward_pass.reread_list` → `matching/list_reread`) brings a present person's list forward: a CV no run has read gets one run; stale cards get the drain, which always re-reads the cards on the list before the pool. **The drain spends only while its person is on Myro** (Shivam, 2026-10-14): `/users/me` marks them present for 15 minutes (`services/presence.py`), every drain continuation asks first, and an absent person's drain pauses where it stopped — the next visit's pile; unknown presence reads as absent. **A Main CV edit is a new CV** to every key — certificate, skill edit, rewrite and merge each write a `baseline_upload` — and asks for no match; the door is what reads it. `ARCHITECTURE_RETURN_LOOP.md`.

## Journey Position

Where a user is in onboarding — **derived, never stored**. `experience` (nothing started) · `result` (work in flight or done) · `direction` (finished on a job they chose, no direction yet) · `completed` (finished; they belong in the product, not the funnel). One read: `onboarding_service.journey_position`, surfaced by `GET /onboarding/state`.

There used to be two answers. `user_onboarding_state.status` and `.current_stage` were a stored copy written in **thirteen** places and read for a decision in **two**, while `_current_result` derived the same position from the journey's own facts — baseline → `skills_confirmed_at` → target → score → shortlist — and it was the derivation that decided what actually rendered.

**Invariants**
- **One rule for finished: `journey_finished`.** `completed_at` plus a whole direction or a job they chose at the door. The redirect and the result page both call it. `completed_at` alone is an event, not the fact: 27 people carry it from a leaky window with no whole direction.
- **`/onboarding` is the door for "Pick a role".** Someone who finished on a job is `direction`, and the door opens `/onboarding/result?step=2`; plain `/onboarding/result` is their tailor receipt. A whole direction beats the receipt, so a picker save lands on Market and stays there.
- **`patch_state` writes only its allowlist.** The stored copy and the seven columns nothing read were dropped 2026-12-11 (`20261211100000`).
- The facts that are NOT derivable stay columns and earn their place: `upload_job_id` (a job with no baseline yet), generator working state, `entry_mode` (ADR-0006 L7 cohort), `completed_at`, `credible_job_saved_at`, `checklist_dismissed_at`.
- **Client-only "which screen am I on" is client state**, not server state — the guided generator opens from a URL param. Persisting screen intent is how the second model grew.
- A user with **no row at all** falls out of the same derivation; there is no separate default shape to keep in sync.
- ⚠️ The stored copy already lied before it was removed: `start_over` reset the stage to `experience` without clearing baseline/skills/target, and the stored answer won for exactly one screen — which is why nobody noticed.

## Upload Progress Stream

One poller, many screens. The app-shell `CVUploadLifecycleObserver` owns the single poll of a CV upload job — it has to, because it survives route changes and resumes a persisted job after a reload — and broadcasts `CV_UPLOAD_PROGRESS_EVENT` / `CV_UPLOAD_TERMINAL_EVENT`. Surfaces subscribe; they do not re-poll.

**Invariants**
- A screen watching a CV upload **subscribes**. `/onboarding/result` used to re-poll the same job, so two requests asked one question for the whole 48-109s analysis — and its own poll was a multi-read assembly. Consumers today: `/cv` (phase + failure code + receipt) and `/onboarding/result` (phase + finish signal).
- Deliberately **not** wrapped in a shared hook: the two consumers want different things, and one interface over both would be as complex as the two call sites it replaced. Extract if a third arrives.
- A subscriber keeps a **slow fallback poll** (15s). The stream is the fast path, not the only path — a stalled observer must not be able to freeze a screen.

---

## Next Best Step

The one state-derived action that moves a candidate through the active job-search loop without describing a completed Main CV as incomplete.

**Ladder**

1. No Main CV → upload a CV.
2. An interview → prepare; time-sensitive commitments outrank new work.
3. An unanswered Apply click → "Did you apply to {company}?", pointing at its Collections row. Asked before memory of submitting fades; any answer (Yes, Not yet, Couldn't apply) sets `job_apply_intents.answered_at` and stops it, and a click older than 30 days is no longer asked.
4. A due application follow-up → check in.
5. A saved role with a tailored CV but no confirmed submission → review and apply.
6. A saved role without a tailored CV → tailor the highest-`match_score` saved role.
7. No saved role → find a role to tailor in Jobs.

**Invariants**
- A **Saved Role** is an intended application whether its source is `system_match`, a user save, or an imported job. Source never changes eligibility for tailoring.
- **An Apply click is at least a save.** It files the job as `saved` when it has no row, so the "did you submit?" question always has a home. Saved never claims a submission; only the person's Yes moves a job to `applied`.
- `ApplicationResponse.match_score` is projected from the durable `user_job_matches` evaluation on the Applications read, so Next Best Step does not depend on a warmed feed cache to choose the highest-fit role.
- A confirmed application returns to the remaining saved-role queue when there is no more urgent interview or follow-up. It stays visible in Applications for tracking; it is not silently treated as complete.

---

## The Loop

The start-to-end path of one person. One job runs it through. The next job starts again at find. The north star counts a Yes the judge rated at least 3.5.

The core, Shivam 2026-11-02: they submit a CV and are recommended the best jobs Myro has read from MNC career pages that they can apply to. That list is the first Match Run. If it does not finish, the loop never starts.

1. **Upload.** No Main CV. Journey Position is `experience`.
2. **Direction.** Skills are confirmed, then a whole direction or a job saved at the door. `journey_finished`. They leave the funnel.
3. **Find.** A listing they paste, one saved with the extension, or one from the judged list.
4. **Tailor.** One document for that job, written only from their profile. They download it.
5. **Send.** Apply carries that CV onto the company page. On desktop Chrome the extension fills every screen it can and stops before Submit. On a phone, Apply opens the page. A hosted listing is submitted here.
6. **Yes.** They come back and record that they sent it. That record is `applied_at`. Until then the job is saved, not sent.
7. **Prep.** A room whose stage is `applied` or `interviewing`. Four steps, in order: evidence, level, rehearsal, brief. Practice for the call. This is the first payment.
8. **Coaching.** After prep, a person can opt in. ₹599, once. This is `filing_intake`: one resume for the role they name, the company form filled with them, they submit. (Shivam, 2026-11-02.)
9. **Again.** The next job starts at find. The one they sent stays in Applications.

**The Apply Pack stays the other purchase.** ₹199, once: 500 coins and one Human Check, sold when the coins run out and as "Human check before you apply" on the tailored CV. ADR-0005's "not a coaching service" still holds for a standing coach. The ₹599 is this filing, offered after prep, not that.

---

## JobRanking

The single facade for "given a candidate pool + a targeting profile, produce ranked jobs". `app/services/matching/ranking.py` combines the matcher's two tuned stages so callers never wire them by hand:

1. **Deterministic overlap** — `job_matcher.get_top_matches` (skill overlap + role boost + company cap).
2. **Brain** — `llm_ranker.evaluate_all` (Career-Ops 5-axis + grade + Apply/Negotiate/Skip verdict + legitimacy tier + archetype).

```py
async def rank(profile, cv_markdown, jobs: RankCandidates, *, provider, use_brain=True, budget=None, ...) -> RankResult
async def rank_one(profile, cv_markdown, job, provider) -> ModelOutcome
```

**Invariants**
- `ranking` **delegates, never reimplements** — it calls the same `get_top_matches` + `evaluate_all` in the same order as the old inline duo. Persistence stays in `llm_ranker.persist_matches`; `rank`/`rank_one` write nothing.
- `RankResult.evaluations` is empty when the brain is skipped (`use_brain=False` / `provider is None`) or every eval failed — the deterministic overlap scores still stand alone, so a brain outage degrades to overlap-only matching rather than an empty feed.
- `budget` caps how many of the shortlist reach the brain (cost control). `None` = brain the whole shortlist = the batch-compute behaviour. `rank_one` is the single-job on-demand path (a job opened/saved anywhere) whose result is **cached** into `user_job_matches` — never a per-request LLM call in bulk.
- `RankCandidates.eval_cache_fetcher` (Backlog #36) lets `rank` skip any shortlist job already evaluated for this user — a job is brain-rated **once per `(user, job)`, ever** (permanent identity, migration 20260710), never re-paid on a later compute. A row whose **Model Outcome** is permanent (`malformed` / `invalid_input`) is also skipped, until `eval_context_hash` moves. Omit the fetcher for the old always-eval behaviour.
- `compute_job_matches` (the batch compute — CV upload, paid Refresh, or scrape-triggered sweep) routes through `rank`; the exhausted/refund gates and candidate-id fetching stay in `jobs_workflow` (DB-coupled), unchanged. Its skip gate is **event-driven** (has-ever-matched + nothing-new-since), not calendar-driven.
- **The model floor (F1) is owned inside `compute_job_matches`, not passed by callers.** Every judgment call (triage + eval) runs on `get_judgment_provider()` — the strong-only lane (see **Judgment provider** below). The `llm_provider` arg is a test-only override; no caller can put a small model on a ranking path.
- **`RankCandidates.pool_augmenter`** (standardized matcher) unions the CandidatePool family selector onto the overlap pool *before* triage, keeping `rank` DB-agnostic (the caller supplies the callback). None → overlap-only pool.

## Coin balance

Two rules govern the wallet. Both are spec, not preference.

**1 — When to charge.** *Coins are charged only if the LLM was charged.*

> The user pays for model work we actually spent. No model call, no charge. The
> charge is owned by the surface that did the work and happens **after** the
> deliverable exists, never before.

So: a cached replay is free (`/jobs/analyse/*/stream`, `/jobs/prep`, `/jobs/reach`,
CV weave). A provider failure charges nothing — `prep_brief` 503s before the
charge line; the streamed surfaces charge inside `finalize`, which only runs on a
complete stream. There is deliberately **no generic "spend N coins" endpoint**: a
client-driven debit has no LLM call behind it to justify itself, so it cannot
satisfy this rule by construction.

Job Refresh used to debit first and refund on failure. It no longer charges for
the run at all (#68 P4, 2026-12-12): the worker meters each verdict as it is
written, so there is nothing to give back. That old debit wrote `coin_balance`
from Python and left no `coin_ledger` row. A coin moves only through the SQL
functions, which write both in one transaction.

**2 — What to report.** `new_coin_balance`, on every endpoint that can touch the
wallet:

> **Present when this operation moved the balance. `null` when it didn't — the
> client keeps the number it already has. An operation that can *never* move the
> balance carries no field at all.**

So every declaration is `int | None` except the ones that always charge or always
credit (`/payments/verify`). Two corollaries, both learned the hard way:

- **Never default to 0.** Zero paints a wallet the user does not have. Null is
  "unchanged", which is what a free run actually means.
- **Never read the balance back to fill a field nobody reads.**
  `POST /upskilling/sets/{id}/submit` ran a `get_xp_balance` on every submit and
  every replay to populate a field with zero consumers on either side — a round
  trip bought for nothing. A read-back that a client *does* consume is a
  different thing and is fine: the free-replay paths (analyse stream,
  prep, reach, weave) deliberately resync the wallet chip after a cache hit.

`POST /jobs/refresh` is the canonical case: a Myro-initiated run (new inventory
this user has never been matched against) prices at 0, so no charge happens and
the balance is null. Declaring it `int` 500'd every free run in prod
(2026-08-08) — and because the ticket is created and compute dispatched *before*
the response serializes, the run proceeded while the client never learned the
ticket id. Guarded by `test_refresh_free_run_reports_a_null_balance`, which
asserts through the response model, not the dispatch layer underneath it.

## Job Pass

What a person pays for one job (DECISIONS ENG8): every AI press on that job, for
**100 coins**, up to **30 presses** (10 Mentor messages count as one); the 31st
opens the next pass. A pass is opened by the first press on the job that
**delivers**, never by a save and never by a page opening, so the Coin balance
rule (charge only after the result exists) still holds. Runs that start on their
own (evidence step, gap plan) are inside the pass but never open one.

- **Press**: one deliberate AI act by the person (Tailor, Rewrite, reach-out,
  filing answers, prep brief, a counted Mentor turn). On a job it is counted on
  the job's pass; off a job (Main CV edits, Mentor on Skills) it costs its own
  price from `xp_policy.AI_PRICES`.
- **One module charges every press**: `services/press.py`. A route asks it to
  admit a press before the AI runs and to settle it after the result exists; the
  route never builds a charge key or an out-of-coins message itself.
- A job paid for before passes existed (any job-scoped charge in `coin_ledger`)
  holds its first pass without paying again.
- **Myro Supported is on Myro** (ENG9): an opening posted on Myro and cleared
  opens its first pass at 0 coins, and its verdict is not metered. The second
  pass costs the same as any other.

## Judgment provider

`llm_provider.get_judgment_provider()` is THE model floor for every LLM call that RANKS / JUDGES / VETS / RECOMMENDS (triage, 5/6-axis eval, verdicts, agent picks). It leads with the strong FREE tiers (gpt-oss-120b, llama-3.3-70b) → strong PAID (gpt-4o-mini, llama-70b) → Groq direct, and **never** falls to a small model: `JUDGMENT_OR_TIERS` is derived by *exclusion* (any OR tier containing gemma/granite/nano/glm-flash drops whole, so a reorder can't leak a 4B model) and Gemini flash-lite is omitted — a total strong-model outage fails the run (→ refund) rather than emitting a confidently-wrong shortlist. Rationale: a weak model's judgment failure is silent (it answers "successfully"); only the model floor catches it. See `feedback_no_cheap_models_judgment` + ADR-0017. Cheap tiers stay valid for *extraction* (CV parse, screenshot OCR) — only judgment is floored.

## Click floor

`llm_provider.get_click_provider()` is THE model floor for every AI call a person starts with a click — one lane for the whole platform (Shivam, 2026-12-23): CV upload extraction and layout, a CV pass, Mentor chat, adding a job by paste or link, JD coverage, gap plan, direction read, and every call that WRITES prose the user will put on their CV — per-bullet rewrite + variants + stream, intake draft, `place_metric`, whole-CV restructure, job-path tailor polish. Writing a CV bullet is a judgment-grade generation: a small model *truncates* a rich bullet into a fragment instead of synthesizing it (gemma-3-4b turned "Enhanced sales conversion by co-designing AI bots with campaign measurement…" into "Enhanced sales conversion consistency" — the core-loop trust break). So writing is floored the same way judgment is. `WRITER_OR_TIERS = JUDGMENT_OR_TIERS reordered PAID-strong-first` (same small-model exclusion, inherited structurally by derivation — no second list to keep in sync), because the user is watching a blocking spinner and a free-tier queue can't be allowed to stall it. **The floor is owned INSIDE each writing module, not passed by callers** (mirrors "F1 owned inside `compute_job_matches`"): `cv_rewrite` / `cv_intake` / `cv_restructure` take a `provider=None` that resolves `get_click_provider()` — the arg is a test-only override; no caller can lower the floor. Background judgment (matching, verdicts nobody is waiting on) stays on `get_judgment_provider`, free-strong first.

## Mentor grounding

`mentor_grounding.assemble(query, user_id, shelf)` is the ONE seam every Mentor writing surface composes to write from: the authored CV playbook (STAR/XYZ/ATS via `mentor_retriever` — the *method*, injected into the prompt, **never surfaced to the user**), the user's OWN verified career stories (`memory_recall` — the truthful raw material), and candidate NUMBERS already present in those stories with provenance (`CandidateMetric`). Reservoir-first: a metric-less bullet is quantified from the user's real history ("your 'Sales bots' story mentions 40%", confirmed before it lands) before it is ever asked for or — never — invented (ADR-0016). Everything is fail-soft: grounding is leverage, never an outage; a surface with no grounding still writes on the static rule. Before this, only `cv_rewrite` assembled grounding, ad-hoc — the two-"Mentor" depth gap users felt. Product rule: **grounding is HOW Myro makes the line great, not WHAT the user sees.** Recruiters care about STAR; the user only cares whether the line is the best it can be, so the card leads with the stronger line + a plain-language reason it wins (their language), and never shows a "grounded in the playbook" badge.

## CV Weave

"Tailor with Mentor" — the draft-first whole-CV tailor for one job (`app/services/cv_weave.py` + `cv_weave_interview.py`, router `/cv/weave/*`; grill locks 2026-07-16, memory `project_tailor_weave_mentor`). Flow: the header tap — or, on a job whose CV was never tailored, the overlay opens itself once per job per browser (`tailor-order` `autoOpens`, FD2 2026-10-20; opening is free) → **no brief act**. Loom is the wait ("Reading the job's language"). **The weave RUN never starts until the interview has resolved** (a confirmed question list, or a confirmed empty list — a timeout or coverage miss is not empty; it retries on the loom). Unproven asks → option-driven interview (candidates mined deterministically from the user's own stories + CV lines — no LLM; free-text fallback; ONE skippable thin-answer probe). Answering is optional: every question before the last offers **Weave now · 50** with the answers so far, and the last question's Skip weaves. The loom shows while the RUN works. Interview POST fires once, when the overlay opens, and prefers the playground's cached coverage. Then ONE writer-floor weave pass proposes each CV role's 2–4 strongest pointers rewritten against the JD. Per-ROLE accept with a **per-pointer override**: default is Mentor's line; a quiet line action (`original`) puts the original back without discarding the role — not a settings segment on every bullet. Take this advances the role. A fresh review leads with **Take all** — every card, the summary card included, in one write, under the same guards — with **Review each** for the stepper. **Each Take lands on this job’s CV immediately** and stays until that line is reworded (edit, `original`, or undo) — Google Docs, not a wizard that saves at the end. Keep mine is a decision too: that role stays yours, and Accept will not ask it again. Overlay Back steps the last land off the paper. The last remaining Keep/Take (or Take all) closes the overlay onto the paper once its write lands — "Saving…" while it is in flight, the error in place if it fails. No Ready-to-save act, no "every line is decided" act; `Saved` in playground chrome is the receipt. The server records `weave_ran` (a paid RUN) and `review_done` (the landing that decided the last card) in `core_loop_events`. The second-search offer is **not** on this landing — it lives where a search starts (Market / the refresh gate). Supersedes the per-ask MentorWalk on the playground (append-only, never converged — the walk stays only as the prep room's coverage panel).

**Invariants**
- **Honesty is structural, per role**: a proposed role block must pass `loses_metrics` + `gains_foreign_numbers` (allowed = the user's stories + interview answers) + `loses_substance` over the old lines it claims (`from`/`dropped` accounting — nothing vanishes silently). A failing role falls back to its ORIGINAL bullets, flagged `guarded`; a proposal with zero surviving changes is not delivered (or charged).
- **Money**: the `cv_weave` price per weave RUN (`xp_policy.price("cv_weave")`, 100 since #68 P1), preflight-funded, charged only after a deliverable proposal exists, unique ledger ref per run; the cached proposal (`job_deepenings:cv_weave`) replays free; interview/answer/apply are free.
- **Extras are their own card**: a proposed opening summary and skills line are the first review card, decided on their own (ADR-0016) — never a passenger on a role's Keep/Take. Take all decides it with the roles. A summary that already names the employer is left alone; otherwise the seat leads as one sentence, "Role at Company." (`cv_weave.seat_lead`).
- **Fingerprint gate**: the proposal records a hash of the experience section it was written against — the Job Document when one exists, otherwise the master (ADR-0025). Apply 409s on mismatch.
- **A job posted with only a title is tailored against what the company most likely asks** (#74, 2026-12-11; `inferred_description.working_description`, the one text every tailoring and prep step reads: the weave interview and run, the coverage panel, reservoir projection, the prep brief). Read once per job from the role's described postings (`public.described_postings_like`: the role part of the title, `public.role_head`; the company's own postings first, then the same role in the same country), written by the judgment lane, stored in `job_inferred_descriptions` and shared. On 300 title-only jobs 259 found such postings, Kotak 94 of 101; one with none is read off its title and says so. Years of experience are never the model's: only the job's own listing, or two postings at the job's level that agree, set the one figure under Must have (`years_to_state`); postings at another level say what the role does, not how senior it is. The tailor page's description drawer shows it with where it came from. When the company's own text lands, the `jobs` trigger deletes it and the coverage and brief caches built on it.
- **Coverage reads stories ∪ the CV's own lines** (`jd_coverage.assess(cv_lines=evidence_lines(…))` — bullets, skills line, summary; `source: "story"|"cv"`): a line already on the CV can no longer read "Missing" (the Oracle/mit20 trust breach). Whether that line proves the requirement is **JD Reflection**, not a cosine band. Embedding-less stories self-heal via `career_reservoir.backfill_missing_embeddings` before mining.
- **ONE DOOR.** The named verb is **Tailor with Mentor**, once, on the playground header (with Match / Apply / Download). Cost `50` only when that tap will charge a weave RUN. The one time it opens without a tap is the first visit to a job whose CV was never tailored. The rail footer, the Skills ghost, and the words "Close gaps" are not doors. Skills is the map. The journey those taps enter is the Tailor Order.

## JD Reflection

The one answer to "does this line of the person's own evidence prove this requirement?" Spec: [ARCHITECTURE_JD_REFLECTION.md](specs/ARCHITECTURE_JD_REFLECTION.md) §0 (2026-10-19). It is decided once per (person, job) and cached in the coverage panel (`job_deepenings` `jd_coverage`, stamped `rule: judge-1`); the weave interview, the weave's sole-proof and `why` guard, reservoir projection, and Match Eval read the panel. None of them decides proof again.

Two rules. **Named tools are a string fact**: a requirement offering tools as alternatives ("such as", "at least one of", or a list joined by "or") is proven by any line naming one of them (`jd_reflection.names_a_tool`). **Everything else is one judgment-lane call per panel** over each requirement's three best lines by cosine — stories, bullets, skills line, summary — and each proof must quote words that are in the line. A shared noun is not proof: a sales pipeline does not prove a data pipeline. A told story or a CV line covers; an untold story is `weak`. A banked answer flips its row only when the judge says it proves it. A failed judge writes nothing. Panels without the stamp re-judge on their person's next open. The phrase rule this replaced proved 63 of 68 lines on a single word.

The Job Document is the reflection on the page (ADR-0026): current seat first, then the motions the description is hiring for, skills led by the tools that proved a motion. A Take may not drop the only line that proves a motion. Summary and skills may use only facts the person already has (ADR-0016). Apply stays Match Eval's word (ADR-0024); the evaluation is shown the reflection as facts, not as a grade.

## Tailor Order

**One job, one verb, enter at any seam.** Derived the same way the Company CV Thread is — coverage, the weave draft, whether Accept has written, remaining gaps — not a second stored record. Same shape as the Pre-flight Order: steps exist to fill what is still needed; they are never a toll on a settled job. The weave RUN is one step's implementation, not the whole product.

**The vocabulary:** a **Tailor Order** is everything true for this `job_id` right now; a **step** is Proof · Weave · Accept · Gaps · Paper; **landing** opens on the first step that still needs the user.

**Google Docs save.** A landed line is saved. Closing the overlay (or the tab dying) keeps every Take already on the paper. The next Tailor tap opens Accept on the first role they have not decided. Keep/Take/`original` are not thrown away.

**Steps**

- **Proof** — interview the unproven JD asks. The question list must resolve before the RUN (timeout ≠ empty); answering is optional — **Weave now · 50** on any question.
- **Weave** — the 50-coin writer-floor pass. Skip when a current proposal exists.
- **Accept** — **Take all** (one write) or per-role Take this, per-pointer `original` override. Each Take writes that role onto the Company CV Thread working draft in place. The last decision closes the overlay onto the paper once its write lands.
- **Gaps** — remaining missing/partial JD rows, inserted on a host bullet (the old free GapSession loop). Absent skills are practiced, never fabricated.
- **Paper** — not a screen. The playground. Hide / undo / section order live here, under the two-destination rule in CV Version: a reword stays on this job, remembered material also reaches the master.

**Landing rule** (mirrors `landingStep`): header Tailor opens the first step that still needs the user. A settled order (every changed role decided, no remaining closable gaps) does not open an overlay — the verb is absent, not a dead control. A guess (one missing row) renders beside the line it would change, never in a second named product. Cost `50` only when landing is Proof or Weave.

**Enter at any seam:** header button → landing. A Skills-map row closes **that** gap on the paper, free, even before a weave RUN exists (a Line, not a toll). `?mentor=1` → landing. A job whose CV was never tailored → landing, once (`autoOpens`). Stale master/JD → Weave.

Job Tracks' `can_open` still flips when Accept writes; the second-search offer is not on Paper.

## CandidatePool

The seam that decides WHICH jobs reach the brain (`app/services/matching/candidate_pool.py`). Unions the deterministic selectors so a role-right job reaches triage regardless of how it was found:

1. **skill-overlap** — `get_candidate_job_ids_for_skills` + `get_top_matches` scoring (the caller's overlap pool).
2. **family selector** (formerly *title_filter*) — `get_candidate_job_ids_for_roles`: jobs whose `role_family` is one of the user's resolved families (`target_roles`) — one indexed equality on `idx_jobs_role_family`, gated by the same freshness + location rules. It matched TITLES until `4cb20cfe`; once the family became the stored name, "Artificial Intelligence and Machine Learning (AI/ML)" matched 0 titles against the 2,152 jobs in it. A taxonomy label is not a query — select on the key.

**Invariants**
- Overlap is a **ranking signal inside the pool, no longer the gate**. A family-selected job with zero skill overlap still enters (`merge_triage_pool` reserves up to half the pool for selector-only candidates, as zero-overlap rows) and the **strong-model triage — not overlap — does the real selection**. This is the "brain is boss, overlap only cost-bounds" shape.
- `assemble` **fails open** — a selector error leaves the overlap pool intact + emits `metric candidate_pool.title_selector_failed`.
- Same seam the semantic retrieval slice (`project_semantic_job_retrieval` Slice 2) unions into later — swap `title_ids` for semantic ids, same merge.

## Match Run

The ONE module every match surface routes through (`app/services/matching/match_run.py`): **compute → `passed_on_directions` refresh → fresh-match notification**. Agent Picks derive live from `user_job_matches` at read time (`matching/recommendations.live_agent_picks`). `run_match(repo, user_id, batch_week, *, force, excluded_job_ids, on_progress, notify, refresh_passed_on)` returns the `MatchComputeOutcome` so ticket/dispatch callers read the same shape.

**Invariants**
- Picks + notify are **best-effort side-effects** (guarded, logged) — a failure in either never loses the compute or its outcome.
- `notify=False` where the user watches the reveal live (paid Refresh, onboarding initial); background runs (sweep, future login-confirm async) notify — debounced 12h, so it's spam-safe.
- The **coin charge** (`match_run` in `xp_policy.AI_PRICES`) is a property of a run but lives at the entry seam that owns the wallet + reveal ticket (`job_refresh` charges at dispatch, `_dispatch` refunds on failure). This module owns the WORK, not the charge.
- Callers: `job_refresh/_pipeline` (paid Refresh worker), `cv_workflow` (onboarding initial), `scrape_sweep` (background sweep). Every one now gets identical outputs.
- **The initial run starts the reading of the rest of the pool** (`cv_workflow._trigger_initial_match_compute` → `feed_warm.enqueue_feed_warm(announce=True)`, 2026-09-28). A run judges a handful; the /market pool is read 8 at a time, and used to start only when the person next opened /market — so a direction change came back as two cards. The initial run follows a direction save or a CV upload, work the person started, so this is a forward pass. An announcing drain tells the bell each round through `match_run.announce_fresh`, the same writer the run uses: one unread "N fresh matches" item that grows, counting only rows Admission will show. A drain started from /market does not announce — they are watching the rows land. The background sweep never starts one.
- **A run that searched nothing stamps nothing.** `cache_hit` and `needs_onboarding` return before a profile is read, so they carry no `context_key` — and since 2026-09-25 that means neither half of the marker is written, not just a null key. The timestamp is not bookkeeping: **Match Freshness** reads it, so a bare stamp from a no-op run permanently answers "were these matches computed for the direction this user holds" with a lie. A missed stamp on a real run is logged (`metric match_run.stamp_missed`) and left to the forward pass — re-raising would re-run a full LLM compute to repair one column.

---

## List Reading

How the judge reads a person's /market pile, and when it stops (decided 2026-10-20, Shivam; ADR-0027). Built on its no-triage fallback (`3e4ccc57`, `05341540`). It replaced the drain's rule of judging every aspiration-matched job — up to `ASPIRATION_READ` (1,000), one evaluation each — when 84% of evaluations were never shown.

- **The drain (`feed_warm`) reads the pile in its order only while the list is short of its target.** The target is 15 good jobs (`published_list.LIST_FULL`; 40 until 2026-12-11, when Shivam set 10–15 jobs a person saves and applies to as the win). Every job read gets the full career-ops evaluation.
- **The pile reads titles, the person's words first** (#74, 2026-12-10; #75 T0, 2026-12-13). `targeting.keywords` are the person's direction role titles (their families when they named none) — never saved-job titles (removed 2026-12-13 because employer requisition codes and city names won the rarity weight) and never the CV's. `public.live_pile` reads them against every live title from the scan index (`job_search_index`, rebuilt after each publish and at least daily): a title carrying a rare word (≤5% of live titles) enters from any family, every word orders the page by rarity, family jobs follow, freshest first. A word more listings carry in their place than their title (Mumbai, Jabalpur) is not one of the person's words. A listing whose description is under 300 characters (the scraper's "No JD provided" placeholder; Kotak publishes none) is in the pile like any other and is judged on its title (`llm_ranker.TITLE_ONLY_JD`, 2026-12-11); at equal weight a job with a description goes first, and its card says "Title only". **Each role once:** one company, one set of title words, one place is read once (48% of live jobs were copies; one Accenture role was posted 1,611 times), and the list shows one card per company, title and city. A direction with titles and no family is read by all its words. **Verdicts read without text are re-read:** the 1,464 full-rubric verdicts on placeholder jobs carry `~title-only` on their eval key, and a trigger on `jobs` adds `~text-landed` to every verdict on a job when its description arrives, so Verdict Currency reads them as stale (`verdict_currency.READ_WITHOUT_TEXT_MARK`): the Return door wakes the drain on the person's next visit and the drain re-reads them after the cards on the list, on the list or not, full or not, and only while the person is on Myro. Replayed over 24 people: a rare-word title cleared 3.5 at 40.5%, the rest 16.6%; as a filter the words kept 61% of the good jobs, so they order and widen and never shut out.
- **One count for both sides:** `published_list.cleared_current` — cards the list shows from verdicts current for the person's brief (`kept`: worth showing, then Admission). The list and the drain count the same thing; stale cards do not count, they are re-read.
- **Stale cards are re-read first, full or not** (Verdict Currency), so a change to the CV or facts re-reads what is on screen, then reads on only until the list is full again.
- **Read more** (`POST /jobs/feed/read-more` → `feed_warm.read_more`) raises the target by one list and starts the drain. Offered only when the list's judgment says `can_read_more`: full, unread jobs left, nothing being re-read. The target lives in `list_reading.read_target` (Redis like presence, local fallback), keyed to the eval context: a new CV, fact, direction or prompt reads to one list again, and a store that cannot be read reads as one list.
- **`reading`** is true only while the pile is read toward the target or stale cards are re-read; the client polls the feed while it is.
- **No triage.** Four replays could not make a career-ops triage keep 90% of the jobs the full evaluation cleared (recall 43%, 66%, 75%, then skipped for everyone tested). The round and its replay script were deleted on 2026-12-11; every job read gets the full evaluation.
- **Match Run reads the same pile** (the person's words, then families; 2026-12-11) and unions it onto its overlap pool, then keeps its own triage (150 → 15); opening one job (`on_demand`) stays outside by design. The Return door starts the drain, so it reads by these rules.
- **Why** (measured 2026-10-20, 24 real people, 13,580 evaluations): scores fall on five values (2.8 / 3.2 / 3.8 / 4.2 / 4.8), with 36–642 jobs tied at the 40th place, so "the best 40 of 1,000" is mostly a tie-break. Stopping at 40, freshest first, would have cut evaluations by 47%.

## Title Filter

A per-direction career-ops `title_filter` (`positive`, `negative`, `seniority_boost` phrases) that gates every live job title in the person's country and years before the judge reads it (spec #75, signed off 2026-12-13).

- **How it is written:** one judgment-lane call writes it when a direction is set or changed (and a forward pass writes it for returning directions that have none — never backfilled). Saved-job titles may inform that AI call as examples (ignoring requisition codes, cities, and outliers), but never enter search words directly. Current employer is **not** excluded by default (Shivam, 2026-12-13); the person may add it manually as an exclude chip.
- **Visible and editable:** shown on the direction as Include / Exclude / Seniority chips the person can add or remove anytime.
- **Phrase scoring:** at least one `positive` phrase must appear in the title and zero `negative` phrases may appear (case-insensitive). Multi-word phrases outweigh single words (`"partner manager"` > `"manager"`). `seniority_boost` phrases order survivors and admit nothing on their own.

## Pile

The single ordered set of live jobs that reach the judge for one `(person, direction)` (`app/services/matching/pile.py`, spec #75, interface agreed 2026-12-13). The drain (`feed_warm`), the list (`published_list`), the Return door (`list_reread`), and Match Run all read through this one seam — no second pool definition and no pass-through layers.

**Operations**

- **`build`** *(worker-only, never on an HTTP read path)* — runs the Title Filter scan over every live title in the person's country and years (no pre-filter count cap), collapses repeat postings (one company + **role** + place; `public.job_role`: the title without its city or job code, plus the skill and years the job states, #82) and keeps the copy the person was already judged on, puts followed companies first (#72 M0, capped per company), fuses Title rank and Meaning rank via reciprocal-rank fusion (`k = 60`, jobs without a vector taking title rank alone; ties broken by real description, then freshness), and caches the ordered pile for `(person, eval_context)`.
- **`page(cursor, size)`** *(cached read)* — returns a `PilePage(ids, followed_ids, next_cursor, at_end)` in exact pile order.
- **`summary`** *(cached read for `/market`)* — returns total pile size, judged count, unread followed-company count, and whether the pile is building or `at_end`.
- **`invalidate`** — clears the cached pile whenever the direction, Title Filter chips, CV, or followed companies change.

**Cursor & Invariants**

- A **`PileCursor(pile_id, offset)`** binds a bookmark to one snapshot of the pile (`pile_id` keyed to direction + filter + eval context) and position `offset`, so infinite scroll and a paused drain never skip or repeat a job and cleanly reset to 0 when the direction or filter changes.
- **Meaning sits behind a swappable adapter:** laptop `nomic-embed-text-v1.5` embeddings today, stronger hosted embeddings or fuller documents later without touching the Pile; missing vectors degrade gracefully to title rank alone.
- **Order changes are replay-gated:** fusion is a pure function of two ranks, and any change to weights, `k`, or the meaning adapter must beat `live_pile`, title-only, and meaning-only on the T3 offline replay over 10+ real directions.

---

## Match Freshness

**Were the matches this user is looking at computed for the direction they hold NOW?** One pure module (`app/services/matching/match_freshness.py`) over the pair `user_profiles.target_updated_at` (stamped by `targeting_write.commit` on a real direction change) and `user_profiles.last_match_run_at` (stamped by `match_run.run_match` alone). Five states: `no_direction · unknown · covered · running · outstanding`.

Migration `20260804_target_updated_at.sql` wrote the contract down and `04ef9f3b` deleted the reader and its self-heal, so for six weeks `target_updated_at` was written on every direction change and compared against nothing. In its place the surface asked `compute_match_health`, which answers "does any match row exist" — and `user_job_matches` rows are also written by the `/market` warmer and brain-on-open, so **ten warmer rows made a Match Run that never ran read as `vetted`** (Deveshwar Kashyap, 2026-09-19: two `Job OK` logs, no run, `last_match_run_at` still 78 days old). Measured 2026-09-25: 331 profiles hold a direction newer than their last run, 4 of the 14 saved that week.

**Invariants**
- **`unknown` is the state a legacy row gets**, and it is load-bearing. A direction with no change stamp predates the column; reading that as `outstanding` would enqueue a run for every dormant account at once — a backfill wearing a forward pass's clothes. Absence is not a verdict.
- **`running` is not `outstanding`.** `target_updated_at → last_match_run_at` measured 166s for a real signup and 190–220s for most (**Provisional Match**), so `RUN_GRACE_SECONDS` (15 min) is the window in which a missing run is in flight, not missing. Nothing re-enqueues inside it and no surface may cry failure.
- **It decides nothing about jobs and costs no read.** Both columns ride the profile `/users/me` already fetched; the comparison is pure. The repair is `forward_pass.finish_outstanding_match`, which claims per direction change (a new direction that also failed is owed its own run), enqueues `initial_match` with `force_context_refresh=True` — without force the compute's own cache gate answers `cache_hit`, stamps nothing, and brings the same user back forever — and never runs on the read path.
- The module is the test surface (`test_match_freshness.py`): the states are tested once, not re-derived per consumer.
- ⚠️ **Not yet read by `compute_match_health`.** The health signal still answers from row existence, so a user whose direction has no run can still read `vetted` off warmer rows until that seam consumes this module.

---

## Targeting Brief

The single read for "what Myro knows about what this user wants" — one module (`app/services/matching/targeting.py`) assembles the confirmed `user_profiles` targeting columns AND the `user_memory` fact store (authored + distilled) so no consumer re-assembles its own subset.

**The profile holds the current direction; the snapshot is its history** (decided 2026-10-27, replacing "the snapshot is the unit of truth… until every consumer reads the snapshot" — no consumer had moved, and every match ran on the profile). `targeting_write.commit` is the only writer for role, family, seniority, locations, freshness, and the `career_target_snapshots` row (current = `superseded_at IS NULL`). The snapshot row is written by one database function, `record_career_target` (service role only, one transaction: supersede + insert, no-op when the current row already names the direction), called from `career_target.record_from_profile(user_id, profile)`, which holds its own service-role client — owners may read snapshots, no user token may write them. Readers ask `services/direction.py` (roles) and one location reader, never the columns; the singular `target_location`, `target_location_country` and `target_role_title` are neither read nor written and are approved to be dropped (Shivam, 2026-10-27; BACKLOG). Legacy `any` seniority is compatibility data only — never coerced to `entry`. Job-card seniority is Firecrawl `jobs.seniority_level` only.

**A direction is a role and a level (Shivam, 2026-10-27).** A role with no level (31 with none, 10 with `any` on 2026-10-27, all set before September) still runs matches, and has no snapshot. When that person next opens Career Path they see their role and are asked only the level — never sent back to pick a role they already chose. The answer goes through `commit`, which mints the snapshot. "Has a career target" in `loop_reach.py` therefore counts snapshots: role and level.

**Two constructors, two halves**

- `for_ranking(jobs_repo, user_id)` → `ranking_profile()`: the dict the matcher + Career Ops prompt consume — columns passed through untouched, memory riding as `known_facts` (the key intent-chat established). `llm_ranker.build_system_prompt` renders it as the "What Myro remembers about this candidate" block. **Every path that computes a brain verdict goes through it**: `jobs_workflow.compute_job_matches` (the Myro Ops Search), `on_demand.ensure_job_eval` (the `job_brain_eval` named write), `feed_warm.warm_feed_shortlist` (the `/market` top-10). Opening a job reads `open_job_eval` and does not compute on the request.
- `for_preflight(db, user_id)` → the Pre-flight Order's read: the profile and the facts, which `preflight/memory_import` turns into lines.

**Invariants**

- **`target_context_hash` is a SCOPING key, never a gate.** It answers "which direction was this verdict computed for" — the key `get_current_credible_match` scopes by. It is written whenever a baseline exists, even for a blank direction, because the reader (`onboarding_service.get_result`) has always hashed unconditionally and one key cannot have two production rules. It also does **not** appear in `evaluate_credibility`'s `credible` conjunction: absence of a bookkeeping field is not a verdict about a job (the same rule F3 applies to unreadable seniority and F4 to absent location meta). Until 2026-08-13 it did both jobs wrongly — NULL on 71% of rows, which made `get_matches_for_context` match nothing for **162 of 196 users holding 1,289 real match rows** (`_shortlist` reported "the market genuinely has no overlap") and made promotion impossible, so **153 users had brain-rated matches and exactly ONE had an `is_recommended` row** — withholding the "Tailor for {role} at {company}" primary action, the 10-minute-CV core loop, from 152 of them.
- **Fill-empty-only.** A user-entered column value is never overwritten by memory — even a junk one; the modal is where the user fixes it.
- **Prefill is draft-only.** Silent prefill lands in the modal's staging buffer; persistence happens only through the user's Run/Save action, so the distiller's propose-only lock on profile columns holds.
- **The selected family is the write vocabulary, and its name is the title.** The picker supplies a corpus family; since `e2676160` it is stored as both `target_roles` and the visible `target_role_titles`, because the family's modal job title named twenty families "Custom Software Engineer". Titles a user typed on other paths are kept (the `20260909120000` backfill touched only corpus-label artifacts and empty slots). `targeting_write.derive` is the only derivation of the `target_roles` cluster union (shared by `save_target`, intent-chat, pre-flight, and `PUT /users/me/profile`). Title ILIKE is not a demand, aspiration, or selection path. The feed's role signal, the matcher's boost and the family selector read `jobs.role_family` as a RECALL index only (`4cb20cfe`); whether a job fits the direction is graded from skills — see **Direction Fit** — so the bucket never reaches a user as a verdict.
- **A family no live job carries leaves the scope on the person's next visit** (`forward_pass.retire_dead_families`, 2026-12-10). The save path refuses one only when the patch names it, so a family saved before that check, or one that empties later (families are recomputed from skill tags), stayed — and every pile read nothing for it. Measured 2026-12-09: a program manager whose only family was "Program Management", a skill cluster no job was ever filed under, saw `/market` 0/0 after a Search. The corpus is `role_family_labels`, the set `_scope_direction` checks, memoised per process, never trusted when it reads under 100 families or at the row cap. Titles stay; a title that is only the dead family's name goes with it unless it is the last. No family left supersedes the snapshot, so the gate asks for the role. The match stamp is carried: a dead family added nothing to any pile, so no run is owed.
- **A typed title finds the families that hire it; the person still picks a family** (`list_role_families` search over `role_family_titles`, #74 F2, 2026-12-10). Families are named for skills, so a search of names and the one sample `label` offered "program manager" only Industrial Engineering (5 jobs) while 35 live program manager roles sat under Project Management. The label refresh keeps every cleaned live title per family with its count; the search matches a word start in those titles (typed text escaped), ranks a family whose name matches first, then by how many live jobs carry the title. This is the one place a typed title reads titles, and only to offer families: what is saved is the family picked.
- **A won't-take is only ever the person's own words on the role picker.** `_direction_answer` opens "Not for you" with `deal_breakers` alone, because Continue saves that box and a job that breaks a won't-take is on no surface. A fact's kind does not say which way its sentence points ("Open to roles located in Gurugram" was a `constraint`), so a `constraint` or `work_mode` guess is offered in "Drawn to" only when `normalise.read_as` reads it as a liking. The Pre-flight Order still asks guesses as questions, and refiles them at read time.
- **Goals come from memory.** `career_goal` and `superpower` left the Order and nothing writes them, so the judge reads a goal only from an `aspiration` fact (`llm_ranker.career_goal_of`), and those columns wait to drop (BACKLOG).
- **Memory is fail-soft.** `list_active` degrades to `[]` (safe_read); a repo without a client (test fakes) carries no facts. Matching never breaks on the memory layer.
- **`direction_vocabulary(repo, families)` is the one loader for what a direction demands** — the `core_skills` snapshot read that **Direction Fit** grades against. It lives here because it answers this module's question from the families the Brief already carries, and because both callers needed it: the pick gate and the `/market` warm. A router may not read it itself (the repository-client seam is a service's to cross, `test_workflow_seams`). Unreadable → empty → every job grades `unknown` and each caller keeps the order it had before.
- **`jobs_repo.get_user_profile_targeting` is this module's private input.** A ranking path that calls it directly is memory-blind, and since a verdict is cached permanently per `(user, job)` (migration 20260710) that blindness is permanent — nothing re-rates it. `on_demand` and `feed_warm` did exactly that until 2026-08-13: **1,175 of 1,686 brain verdicts in prod (70%) were written without seeing a single fact the user had told Myro**. 308 (3 users, ~52 active notes each) were materially wrong; the rest belonged to users with no ranking-relevant facts, where blind and informed agree.
- **Two keys, two questions.** `context_key` → `user_job_matches.target_context_hash` is a SCOPING key: which direction a verdict belongs to. `eval_context_key` → `user_job_matches.eval_context_hash` is a STALENESS key: what the brain was *told* — direction plus the `known_facts` block the prompt renders. Deliberately separate. Folding memory into the scoping key would invalidate an onboarding shortlist mid-read every time the distiller writes a fact; leaving it out of the staleness key would keep "brain-rated once per (user, job), ever" (migration 20260710) meaning a verdict reasoned before Myro read anything the user said can never be revisited. **All three skip gates** — `jobs_workflow` (the Search), `on_demand` (brain-on-open), `feed_warm` (the /market top-10) — ask `eval_matches_context`, one rule in one place; what each gate additionally requires of a row stays at its own call site (on-open also demands a real score, so a Provisional Match recomputes). A NULL key is *"we cannot tell"*, never *"still valid"* — which is what makes the next Search correct with no backfill. Cost lands only where inputs moved: a repeat Search with nothing changed is still a full cache hit. `UserMemoryRepository.list_active` orders by `(created_at desc, id)` so the fact order — and the 8-fact cap over it — is total; without the tiebreaker, tied timestamps (7 of 83 active facts in prod) would reshuffle the key and re-rate for nothing.
- **The run records the direction it covered.** `user_profiles.last_match_context_hash`, stamped by `match_run.run_match` alone (same single-writer rule as `last_match_run_at`) from the key the compute actually ran under (`MatchComputeOutcome.context_key` — reported, never re-derived by the caller). Before it, `_shortlist` answered "was this direction searched?" with "did any run finish since the direction last changed?" — two different questions — so every unmatched context reported `empty`, *"the market genuinely has no overlap"*. The states are now split: `empty` (searched this direction, found nothing) vs `stale_direction` (a run finished, but for another direction — the user has matches, none for this target). `stale_direction` is **never auto-enqueued**; the surface asks for a Myro Ops Search, because the user pulls the run.
- **The guarantee is forward, not retroactive.** The 308 are not backfilled — history stands. The contract is that the next Myro Ops Search returns a standardised, memory-aware verdict. That makes the Search the invalidation event; memory edits between runs are passive and never reshuffle a list under the user.
- The module is the test surface (`test_targeting_brief.py`): the prompt block and title derivation are tested once, not through each router.

---

## Pre-flight Order

**One targeting record, two surfaces, per-line provenance.** `preflight_orders`
(one row per user) + `app/services/preflight/*` + `frontend/lib/preflight/*`.

The bug it exists to fix: the pre-flight rendered profile columns and
`user_memory` strings into a single prose sentence, fusing two different kinds of
truth — things the user said, and things Myro inferred from 66 notes. A memory
string landed mid-clause with no attribution (*"You lean toward Prefers roles in
corporate functions … You're heading for No."*), so the user could not tell which
clause came from where, could not judge one, and could not fix one without
rewriting all of it.

**The vocabulary** (use these exact words in code and copy): an **Order** is the
whole record; a **Line** is one atomic statement in it (a role, the location, a
won't-take, a lean); a **Guess** is a line Myro proposed that the user has not
answered; a line's **Source** is `you said this` / `Myro inferred` / `from your
CV` / `your words, just now`; **Dropped** means said no to *or left unanswered*.

**Invariants**

- **The ops payload is `lines.filter(status == "kept")` and nothing else.**
  `POST /preflight/run` calls `lines.drop_unanswered` server-side BEFORE
  `payload.project`, so a client that forgets cannot widen the run. Asserted in
  `test_preflight_order.py`.
- **Never mark a line kept on the user's behalf.** Re-importing a memory note
  produces an `unanswered` line; `merge_imports` keeps the user's answer over any
  re-import, and stops asking about a note whose source fact was deleted.
- **An imported line's id is derived from its source**, not a fresh uuid — a uuid
  minted per read changes between the GET that renders a guess and the PATCH that
  answers it, so every yes 404s.
- **`unusable` lines are offered `reword` / `no` only.** A `career_goal` of `"No"`
  is in prod; a yes on it would be a promise the matcher silently ignores.
  Rewording clears the flag and stamps the line `user_reworded` forever.
- **This is NOT the matcher's source.** Kept lines are projected onto
  `user_profiles` + authored `preference` facts through `targeting_write.apply` —
  the one writer, shared with `PUT /users/me/profile` — so `for_ranking` keeps
  reading exactly what it reads today. The order holds the *conversation about*
  the targeting; the profile holds the targeting.
- **ONE DOOR.** `/market` carried two buttons — "Not it? Tell Myro →" (a bottom
  sheet) and "Myro Search" (the modal). Both called `/preflight/proposals`, both
  wrote this row, both ran on the same engine, and nothing said so; the sheet
  also priced its own apply from a client constant. There is one modal now with
  two landings: `openRefreshGate("review")` lands on the first step that still
  needs the user, `openRefreshGate("say")` lands on Sign off, where the say band
  lives. The sheet's topic chips survived into `say-band.tsx`; the sheet did not.
- **FIVE STEPS, AND THE LANDING RULE IS WHAT MAKES THEM SAFE.** The modal is a
  journey (`lib/preflight/journey.ts`): the work · where · preferences · about
  you · sign off, over the same six slots. It replaced one canvas holding
  everything, which measured ~1,100px in a 640px box, so the control that
  charges the user was the last thing in two screens of scrolling. The risk a
  stepped flow introduces is the opposite one — a settled order must not cost
  four Continues to run — and `landingStep` is the whole answer: it opens on the
  first step that still needs something, which for a settled order is Sign off,
  one tap from Run. Steps are for filling; they are never a toll on running.
  A guess renders beside the slot it would change (`stepForKind`), never in a
  pile at the bottom. The ribbon, head and actions are shared with onboarding's
  Direction step (`components/journey/journey-chrome.tsx`) — that surface had
  the same defect and two copies of one fix drift.
- **A GUESS COSTS A SLOT, SO THE SLOT IS THE BUDGET.** `guesses_from` proposes
  at most `SLOT_ARITY[slot]` questions per slot, ranked by whether the distiller
  filed the note more than once. It used to propose every `constraint` /
  `work_mode` / `preference` fact, and `brief.facts` is uncapped — the 8-fact cap
  in `targeting` is the ranking PROMPT's — so a user with 66 notes met about
  forty questions in slots that hold six. One prod order held 53 lines and 37
  rejections. Twenty questions into a six-slot budget guarantees fourteen
  rejections whatever the user wants. It is a queue, not a truncation:
  `merge_imports` keeps the user's answer, so a rejected guess stays rejected and
  the next open surfaces the next-strongest. An unasked fact still reaches the
  brain as `known_facts`; what it cannot do is become a hard filter unasked.
- **A SECOND SEARCH IS A PROPOSAL, NEVER A SIDE EFFECT.** When an utterance names
  two distinct kinds of work, the extract schema returns `second_search` and
  `from_utterance` emits ONE proposal with an `open_track` effect — but only when
  the `/tracks` gate is open, read fail-soft at propose time. The yes goes to
  `POST /tracks`, which re-checks the gate at write time; `/order/apply` acts on
  add and drop only, so an `open_track` reaching it is inert by construction.
- **The resolver owns the slot view.** `payload.resolve` emits `slots` — key,
  arity, the line ids it PLACED (identical to what reaches `spec`), and the ones
  a live conflict holds. The client renders that partition; it does not file
  lines into slots itself. It used to, against a hand-mirrored `SLOT_ARITY`, and
  the mirror agreed key-for-key while the two implementations did not: the
  server deduped before filing and the client did not, so one statement rendered
  twice and the header counted both (`Won't take · 15 of 6`). `slots.ts` keeps
  the words only.
- **The order renders without the price.** `GET /preflight/order` is the modal;
  `GET /preflight/price` is the button. Pricing needs `count_new_jobs_for_user`,
  a count over `jobs` that read-timed-out at 8s repeatedly in prod — inside the
  order read it held the plates and every edit at 9.0-10.5s. Run is the one
  control that waits for it, because pressing it unpriced would be consenting to
  a charge nobody has been shown.
- **The prose module is the footer's sentences, and nothing else.** It used to
  assemble the order into English (`briefFrom`, `orderSummaryFrom`) with real
  grammar rules, because the order WAS a paragraph the user signed off. The
  order is chips now; a paragraph restating them is a worse copy of what is on
  screen. What is left is `contractLine` / `blockedLine` / `missingRoleLine` —
  the only text on this surface that is not already a plate.
- **One query key** (`["preflight","order"]`); every mutation writes the
  server's response back into it. The price has its own
  (`["preflight","price"]`) because it moves on a different clock.
- The run is dispatched ONCE. `/preflight/run` charges and starts the ticket;
  the client streams it via `useJobRefresh().attach` using the ticket's own
  lifecycle and label — calling `refresh()` after would charge twice, and
  minting a phase here is how "Reading your signed-off order" appeared for a
  ticket that was still `queued`.

---

## Collection Record

**One entry per job, one stage, resolved server-side.** `job_applications` +
`user_job_matches` + `cv_versions` + `jobs.listing_confidence`, unioned once by
`app/services/collections/resolve.py` behind `GET /jobs/collections`.

Collections is the workbench for the middle of the goal line — *find a role,
then download the CV for it*. **Tailored is therefore a STAGE on this surface,
not a lane parked on `/cv`.** The surface that owns the goal's last step has to
render it.

The bug it exists to fix: the folder fused two spines at RENDER time. "Myro
found" read the match stack, "You added"/"Applied" read applications, and
neither knew about the other — so saving a found role put it in two chips at
once (35 rows in prod), and `source` decided the origin chip while being wrong
in both directions (the column defaults to `system_match`, every save path
writes `user_discovery`, so a role Myro found filed under *You added* and a role
the user applied to from `/market` filed under *Myro*). Closed was a third
answer computed in the client off a separate 100-id pulse batch.

**The vocabulary** (use these exact words in code and copy): a **Collection** is
one user's whole record; an **Entry** is one job in it, one per `(user, job)`,
always; a **Stage** is where that entry is — `found · saved · tailored ·
applied`; an **Origin** is who put it there — `myro` / `you` /
`extension`; **Liveness** is whether the ad is still up — `live` / `uncertain` /
`down`. A `down` listing is **not an entry**. The user gets one
`listing_vanished` notification and the card is gone. The tailored CV stays in
CV history. An unanswered apply intent is deleted with the listing.

**Invariants**

- **ONE ENTRY, ONE STAGE.** The union happens in the resolver, once. The stage
  is the highest rung the entry has reached: `applied` (status ≠ saved) →
  `tailored` (a `cv_versions` row for this job) → `saved` (an application row) →
  `found` (above-bar match, no application). A job cannot appear in two chips,
  and no client re-derives the partition.
- **ORIGIN IS A LABEL, NEVER A FILTER.** It prints a chip and does nothing else.
  It is read from match-stack membership, not from the `source` string —
  `source` cannot answer it (see above). `isMyroSource` / `isExtSource` /
  `filterChip` are deleted; chips filter on `stage`.
- **A DEAD LISTING IS NOT AN ENTRY.** `found`, `saved`, `tailored`, and
  `applied` all drop. The CV remains. One inbox row (`listing_vanished`) tells
  people who were still on it that it vanished; people who already applied are
  not pinged. There is no Closed chip.
- **A FILING YES IS NOT A STAGE.** `job_filing_authorizations` stores the
  person's approval to file this tailored CV, and only when the listing is
  `confirmed_open`, the judge score is at least 3.5, and a `cv_versions` row
  exists for this job (APPLY3). It does not move the stage. `applied` is written
  from `POST /jobs/{id}/filing/receipt` when that Yes still holds and the
  confirmation URL is on the job's company host. A hold (`login`, `captcha`,
  `unanswered`) stores the reason and leaves the stage alone.
- **NEVER ADVANCE A STAGE ON THE USER'S BEHALF** (the pre-flight's *never mark a
  line kept*, one surface over). An apply click writes a `job_apply_intents`
  row, which is an INTENT; only the user's own answer writes `applied`. An
  unanswered intent older than `PENDING_INTENT_AFTER` becomes `pending_apply` on
  the entry, and the surface asks again. It has to ask again: 15 intents had
  produced 0 applied rows, because the only ask was an inline band rendered
  1.2s after the click, in a card the user had already tabbed away from.
- **THE LANDING RULE IS WHAT MAKES THE STAGES SAFE.** `landing` is the first
  stage holding an entry that still needs the user; a settled collection lands
  on `tailored`, the goal step. Stages are for working, never a toll on finding
  your work — the same rule as the Pre-flight Order's `landingStep`, for the
  same reason.
- **THE RESOLVER OWNS THE COUNTS.** `stages{}` ships with the entries. The chip
  counts, the desktop nav badge and the mobile tab badge read that one number.
  Three call sites used to compute three different answers over two caches, and
  the nav's included closed rows the surface then hid.
- **LIVENESS IS SERVER-JOINED.** The resolver reads `jobs.listing_confidence`
  directly. The client's `usePulses` batch stays for the trust LINE only, never
  for the stage: it slices to 100 ids sorted lexically, so a client-side Closed
  is capped by alphabet (worst prod board: 392 tracked, ~25% covered).
- **BELOW-BAR IS NOT AN ENTRY.** A match under the bar has no Collection entry;
  it lives on `/market`, ranked. The split footer counts it. Same threshold
  rule as before (`classifyMatch`), now applied once, server-side, off
  `MatchEval.is_strong` — never a second local bar.
- **ONE VERB PER CONTROL.** Removal is one `×` with one meaning and one 6s undo
  at every stage. It used to be two: undoable on a saved row, permanent and
  unundoable on a found row, both labelled *"Remove from Collections"* — on a
  job that had never been in Collections.
- **`GET /jobs/collections` is one read.** It is the surface's only query key
  (`["collections"]`); every mutation writes the server's response back into it.
  The resolver reads what the surface already read separately — applications,
  the match stack, tailored heads, liveness — so this replaces three round
  trips, not adds a fourth.
- The resolver is the test surface (`test_collection_record.py`): the stage
  ladder, the liveness rule, the landing rule and the origin label are tested
  once there, not through each skin.

### Page Entry

**"Which of my jobs is this page?"** — the Chrome extension's first read on
open (`POST /jobs/collections/page`, `app/services/collections/page.py`). It
matches the page URL against the user's OWN applications and stages the match
through the resolver above, so the popup shows the same stage as Collections and
offers that stage's one next step: saved → tailor, tailored → apply, applied →
prepare.

- **The server holds the answer; the extension holds none.** The popup used to
  keep `{job_id, title}` per URL in `chrome.storage`: it never knew a stage,
  never saw a job saved from Myro's list, and on a return visit held too little
  to act on (reach went out with a blank job).
- **Page identity is one rule, in `page.py`.** Host case-folded, fragment and
  tracking parameters (`utm_*`, `src`, `gh_src`, …) dropped, the stored URL's
  remaining parameters must all be on the page, and the ATS apply step
  (`…/R123/apply`) is the posting at `…/R123`. A careers index never claims the
  jobs under it.
- **Only the user's own applications are searched.** An Apply click is at least
  a save, so every job they went to apply to from Myro is there; the corpus is
  never scanned on a popup open.
- **Every Yes names its door.** `PUT /jobs/applications/{id}` takes `surface`;
  the first Yes (Application Yes) writes the `applied` core-loop step with it,
  server-side only (a client cannot send that step). The return-to-tab prompt
  beacons `apply_asked` once per click when it actually renders. Together with
  `job_apply_intents` (click, `answered_at`) that is the Apply funnel —
  clicked → asked → answered → applied, per door — in `loop_reach.py`.
  DECISIONS APPLY1 / APPLY2.
- **On a tailored page the popup leads with "I applied".** The user is on the
  company's own page with a CV aimed at the job — where the goal line says
  *apply*. It writes the same answer as the web's "Did you apply?" Yes
  (`PUT /jobs/applications/{id}` → `applied`, intents answered, CV of record
  frozen). An unanswered Apply click asks the same even before a tailor. It is
  never inferred from the page.

---

## Seniority Eligibility

The deterministic boundary that protects a candidate from implausible job levels
before a job reaches the feed or the Career Ops ranking pool.

**Terms**

- **Target Seniority** — the candidate's durable level preference in
  `user_profiles.target_seniority`: `intern`, `entry`, `mid`, `senior`,
  `lead`, `executive`, or `any`. It is a targeting preference, not a
  per-visit filter.
- **Job Seniority** — the canonical normalized level of a posting. It is
  source-owned and generated prospectively by the scraper from the provider's
  structured level/experience data, title, and JD; Myro may make a
  deterministic compatibility read for incomplete legacy rows but never
  backfills the source table.
- **Eligibility Boundary** — the server-side hard gate that filters
  incompatible jobs before the browse feed, candidate selection, and
  Career-Ops ranking. A client-side filter alone is never sufficient.
- **Stretch Scope** — used to admit the next higher seniority band on an
  opt-in. It no longer widens past the stated years range. `job_is_eligible`
  still accepts the flag and does not apply it.

**Default policy**

- Level admission is the employer's stated minimum within reach: at most the
  top of the person's span. **There is no floor** (2026-09-28): a role asking
  fewer years than the person has is admitted, and the brain grades
  over-qualification. Known years span `[years - 1, years + 1]`. Unknown years use
  the target band's span (`intern [0,1]`, `entry [0,2]`, `mid [2,5]`,
  `senior [5,8]`, `lead [8,12]`, `executive [12,40]`). No readable band is
  `[0, 40]`. None is not zero.
- The seniority tag is read only when the employer states no range, and then
  only to reject `senior`, `lead`, `principal`, `staff`, `executive`, or
  `director` when the person's centre is under 5. A stated "2-6 years" on a
  senior-tagged posting is admitted.
- Career Ops ranks and explains jobs only after this boundary. `include_stretch`
  does not widen past a stated range.
- Target seniority persists with the candidate profile. Browse state persists
  in the URL so opening a role, navigating back, or reloading does not require
  the candidate to restate their intent.

### Seniority Fit

**Two readings, on purpose.** Admission and the verdict grade are not the
same question any more.

- **Admission** is `stated_range_admits`, shared by `candidates_for_user` and
  `job_is_eligible` (the match-run pool, including title-only extras). The
  employer's stated years decide. The tag is a fallback where nothing is
  stated. Pinned by `backend/tests/test_stated_level.py`. A missing band is
  `[0, 40]`, which is not the entry band and not a closed door.
- **The verdict grade** is still `seniority_fit`: own level and the one below
  (`_AT_LEVEL`), returning `compatible | incompatible | unknown`.
  `match_credibility` grades by it. A senior-tagged posting whose stated range
  fits is admitted and can still be graded `incompatible`. That is the range
  winning admission; it is not the tag winning it back.
- **Unreadable** either side of the grade is `unknown`, never `incompatible`.
  An absence is not a verdict (the rule F3 already applied at promotion).
- `seniority_is_eligible` is the band-adjacency form of that grade, plus an
  opt-in stretch. The pool does not call it. `include_stretch` does not admit
  a stated range that does not overlap.

Why it exists (2026-09-19): the gate used adjacency and returned a bool; the
verdict used `actual == target`. They disagreed on 6 of 36 target×level pairs —
every one the band below — so a job admitted to be shown was graded the weakest
thing on the page, permanently (22 rows, 17 users; an intern graded every entry
job off-level). And 12,885 of 49,310 live jobs (26%) carry no readable level —
per source adapter (RippleHire 40.9% blank, DeloitteUSI 1.0%), not recoverable
downstream (77% have no level word in the title, 20 have
`min_years_experience`) — and the bool read that absence as "show nobody".
The adapter gap itself is the scraper repo's to close. Admission does not make
an unreadable job at-level: `seniority_fit` still says `unknown`, so it cannot
be `strong`, `worth_it` or promoted unless the brain judges it (F3).

---

## Posting Sections

Which parts of a job posting are about the job: **requirements**, **preferred**,
**role**, or **company** (the employer's own text: About us, benefits, an
equal-opportunity line, a self-description). `posting_sections.read_posting` is
the one reader; it knows nothing of skills. Stage A maps the kinds to tag zones
(requirements → must-have, preferred → preferred, role → mentioned), and a skill
named only in company text is not evidence (`boilerplate`). ID phrases
("Requisition Id 1755790") are not text. 79% of live descriptions are one line,
so headings are found where a flattened page leaves them.

## Role Function

What kind of work a job title names, in `role_domain`'s fifteen names plus
Design & Creative and Policy & Social Impact. `role_function.for_title` is the
one reader: the Skill Gate reads it, a Job Career Band is derived from it, and
Stage A stores it on the job (`jobs.role_function`, forward pass) so it can be
compared with the other sources. `role_domain` is a second, model-written
answer to the same question; where they differ is a **Disagreement**.

## Skill Gate

Which skills a posting names become the job's tags, and why the others do not
(#60, `skill_gate.judge`). Verdicts, in order: `boilerplate` (named only in
company text), `ambiguous_word` (a bare word job posts write in lowercase ≥25%
of the time — "Transformation", never "Python"), `generic` (a soft skill or one
every function names equally, kept only from the title or the requirements, or
when it is all the job names), `outside_gate` (a domain neither the job's
industry nor its Role Function hires for — Shivam's table, approved 2026-12-04),
`over_limit` (past 12 per zone, ranked by evidence, never by name length). The
vocabulary is generated from the live corpus; receipts are recomputed, never
stored. Old tags stay until their listing closes (forward only).

## Disagreement

Two sources of one fact about a job that differ: a stored `jobs.career_band`
against the canonical band of `jobs.role_function`, an unstored `career_band`
when `role_function` has a band (`career_band_unstored`), or a job with no
industry (`industry`). Stage A's `settle_skill_floor_claims` canonically stamps
both `jobs.role_function` and `jobs.career_band` (`career_band_for_role_function`,
migration `20261213170000`) with zero LLM cost; legacy LLM `jobs.role_domain`
was retired from disagreement alerting on 2026-12-13. Counted over live jobs
every day (`label_disagreements`, `job_label_crosstab()`); each active fact is a
Notice `disagreement:<fact>` while it disagrees anywhere and closes itself when
it agrees everywhere compared.

## Career Band Eligibility

The role-family boundary that prevents a candidate from being recommended jobs
from an unrelated career path before a job reaches the feed or Career Ops.

**Terms**

- **Career Band** — one of four broad role families: `engineering_data`,
  `business_product_operations`, `research_people_public_impact`, or
  `design_creative`. It is coarser than the existing controlled
  `role_domain`; `role_domain` remains the detailed functional classification.
- **Chosen Career Bands** — the fields the candidate said yes to, asked at the
  FIRST step of the Direction journey and changeable in Settings. Stored whole in
  `explored_career_bands`, **the primary first**, and written by nothing but an
  explicit pick. Myro's own reading of the CV agrees with this answer only 62.4%
  of the time, so it proposes the best-fitting band and never asserts one.
  ⚠️ **Empty means nobody has been asked — never "chose none".** Keeping the
  primary inside the list is what buys that distinction, and the journey's
  landing rule turns on it. The eligible set is a union in every reader, so the
  primary appearing twice costs nothing.
- **Primary Career Band** — the first chosen band. Until someone answers, it is
  derived from their CV and target-role titles, and a second target role still
  opens its own band — derived at READ time (`eligible_bands_for_profile`), never
  written into the answer, so it can be removed and does not resurrect itself on
  the next save. A taxonomy family name is not a title for that derivation:
  `career_bands_for_profile` does not run job-title regexes on `target_roles`,
  or on a title slot that holds the same family name.
- **Job Career Band** — stored in `jobs.career_band` and canonically stamped
  alongside `jobs.role_function` when Stage A settles a job (`settle_skill_floor_claims`
  → `career_band_for_role_function`, matching `job_eligibility.band_for_function`,
  migration `20261213170000`). A title such as Product Designer takes the
  Design & Creative band identically in SQL and Python. Any newly scraped row
  not yet settled by Stage A falls back in Python via `career_band_for_job`.
- **Career Band Boundary** — the server-side hard gate that admits a posting
  only when its Job Career Band is one of the candidate's eligible bands.
  Unknown bands do not become silent cross-band matches.
- **Band scope of a direction** — `role_family_labels.bands`: every band holding
  ≥25% of that direction's banded live jobs. It scopes SUGGESTIONS only. **Search
  is never band-scoped** — seven of the fourteen most recent people to finish
  Direction chose a family nobody had suggested, and they got there through that
  box. A direction picked from outside your fields WIDENS them.
- **`career_band_scope`** — the Tier-0 four-row snapshot behind the band step's
  counts, filled in `refresh_role_family_labels`. Counting live jobs by band is
  7,080ms warm; this read is four rows. `family_count` uses the same ≥25% rule
  the suggestions do, so the card cannot promise more directions than the next
  screen offers.

**Default policy**

- Existing detailed domains map into the four bands: Engineering & Data
  (software, data, IT, manufacturing); Business, Product & Operations
  (finance, consulting, product, sales, operations, supply chain, risk, general
  management); Research, People & Public Impact (research, HR, legal and
  compliance); and Design & Creative (UX/UI, graphic, visual, content/design).
- A job reaches browse or Career Ops only when it passes both the Career Band
  Boundary and the Seniority Eligibility Boundary.
- When the eligible entry-level pool is thin, Myro reports that inventory truth;
  it does not fill the feed by silently crossing into Engineering or MBA roles.
- Career-band expansion is a deliberate persisted preference. It is not an
  implicit consequence of a search string, skill overlap, or LLM verdict.

---

## FilterSpec

The one structured filter vocabulary for "what jobs to search for". Before it, that intent was expressed three incompatible ways — the NL parser dict, the authed feed's long `feed_jobs(**kwargs)`, and the intent-chat diff. `FilterSpec` (`app/services/matching/filter_spec.py`) is a frozen dataclass every producer maps into and every query surface reads out of.

**It no longer covers the authed /market list.** That list is the career-ops judgment for this person: jobs already scored at ≥ 3.5 as Apply or Negotiate, ordered by that score. An unscored job is not on it. `feed_kwargs` and the four feed-shaping fields only it read (`sort`, `min_skill_matches`, `following_only`, `include_stretch`) went with the 500-row sample.

**Producers** (build a spec): `FilterSpec.from_nl_parse(parsed)` (landing NL search), `from_intent_diff(diff)` (Delta-4 intent chat), `from_memory(facts)` (Phase-2 distilled `user_memory`).

**Consumers** (map a spec to the tuned SQL): `public_kwargs()` → `public_job_query`, `company_drill_kwargs()` → `search_jobs_by_filters`.

**Invariants**
- A field is **not a filter until a mapper hands it to a method that understands it**. `seniority` / `salary` are targeting/memory facts no query SQL takes a param for, so every mapper omits them — the spec can carry more than any one surface consumes.
- `location_prefs` distinguishes `None` (unset) from `()` (explicit-empty) because `build_location_scope` treats them the same; the mapper preserves the distinction.
- Producers **canonicalise vocabulary once**: `work_mode` → `location_mode`, mode validated against `{remote,hybrid,onsite}`, blanks dropped. Downstream never re-validates.

## JobQuery

The resolver that runs a `FilterSpec` against a jobs repository (`app/services/matching/job_query.py`). Thin call adapter — `public` / `company_drill` each map a spec onto the exact keyword call the repo already exposes, then return its raw result dict.

**Invariants**
- `JobQuery` **delegates, never rewrites** — `public_job_query` / `search_jobs_by_filters` stay the single home of the query SQL. The routers became adapters (build a spec → resolve); the tuned SQL is byte-for-byte the same call.
- The **spec stays a pure, cacheable description** of the user-expressed search; nothing per-user rides on it.
- There is **no `feed` resolver.** The authed list takes no parameters at all, so there is no spec to resolve — see the note under FilterSpec.

---

## Followed Company

A candidate's explicit, reversible choice to star one canonical Company so Myro can personalise Intel and company-priority reads. Use **Followed Company** for this relationship; do not call it a saved, tracked, or target company. Those words describe different intent: a user saves a job, while the engine may track or suggest a company.

**Invariants**
- **Follow = user; save = job; track = engine.** Only a direct user action may create or remove a Followed Company. Saving a job, a listing closing, matching, collection attention, or any background process may suggest a follow but must never write one or consume a compare slot (IH6).
- Following is free, capped at 10, and ordered most-recently-starred first (IH2, IH5). Reaching the cap is a visible policy state, not a silent no-op.
- Every adapter exposes the same lifecycle: loading, available, following, followed, unfollowing, cap-blocked, and error. The star is the canonical control; page-specific callers do not reimplement mutation or cache state.
- The durable row is `followed_companies(user_id, company_id, company_name, created_at)`. `company_id` is the canonical Company identity; `company_name` remains display/audit data. The database mutation seam resolves aliases, canonicalises the display name, and atomically enforces the cap.
- Collections never auto-follows. It may surface a company suggestion after a role closes, but the shared backend module only writes a Followed Company after the user stars it.

**Relationships**
- A User has 0–10 Followed Companies; a Company may be followed by many Users.
- A Followed Company scopes the Intel heatmap and company-priority reads. A Saved Job does not imply a Followed Company.
- Company suggestions are inputs to the user's decision, never substitutes for it.

---

## Company Recommendation

The single rule for "which other companies to suggest from a company surface" — `pickRelatedCompanies(all, current, limit)` in `frontend/lib/companies/related.ts`. Pure and deterministic: same-industry peers first (ranked by open-role count desc), then a fixed alphabetical-ring backbone.

**Invariants**
- **One rule, two adapters** — the public company page (`RelatedCompanies` server block) and the logged-in `CompanyDrawer` both delegate here, so anon and authenticated surfaces recommend identically. Never inline a second selection.
- **The backbone guarantees the crawl mesh** — every company always emits ≥6 alphabetical-ring links, so every company receives ≥6 inbound links (no crawl-orphan) regardless of industry data. Industry-first ordering must never drop the backbone.
- Reads `industry` straight off `analytics.by_company[]` — no separate industry fetch.

---

## Generative Text Stream

The one seam for typing an LLM answer at a user over SSE (ADR-0009). `services/text_stream.py` owns the token/done/error envelope, the "never swap provider mid-stream" rule, the empty-stream guard, the typewriter cache replay, and the charge-only-on-`done` hook. Every live-text surface — why-you-fit (`analyse`), deepeners (`deepen`), per-bullet Mentor rewrite (`/cv/rewrite-bullet/stream`) — is a thin caller: build messages, pass a `finalize` closure, return `text_stream.response(...)`. Before this, `analyse` and `deepen` each hand-inlined a byte-identical copy of the envelope + loop + charge logic, and rewrite didn't stream at all (a blocking `complete()` behind a dead spinner).

**Two ways in**
- `live(provider, messages, *, max_tokens, finalize)` — stream a fresh answer; `finalize(full_text)` runs once after a complete stream and returns the `done` payload (where a caller charges + persists). It may raise `StreamAbort(message, recoverable)` to end on `error` instead — nothing was charged.
- `replay(text, *, done=…)` — re-type already-paid text (idempotent cache hit); no provider, no charge.

**Invariants**
- `finalize` runs only after a non-empty stream. A provider failure or an empty stream ends on `error{recoverable:true}` and `finalize` never runs — so a caller that charges inside `finalize` never charges a failed stream (charge-on-success, ADR-0004).
- The provider ladder (A→B→C) resolves pre-first-token only; once a `token` is emitted the provider is committed. A mid-stream death is `error{recoverable:true}`, never a silent swap (`LLMProvider.stream_complete`).
- A terminal-with-no-prose result (the no-fabrication `question`, or a pre-stream error) is a single `one(...)` frame — no token stream.
- `response()` sets `X-Accel-Buffering: no` so an intermediary can't buffer the whole stream and deliver it at once (which would look like a blocking load despite streaming).
- The module is the test surface (`test_text_stream.py`) — the envelope is tested once against a fake provider, not re-tested through each router.

---

## Background Job

A durable unit of deferred work that must survive a process restart. Today: CV upload parse+score, initial match-compute, paid Job Refresh, skill-edit re-tag. Enqueued onto a **Work Lane** as an RQ job, consumed by a **Job Runner**, retried on transient failure, and charged/refunded through the existing XP ledger (ADR-0004). Replaces the legacy `asyncio.create_task` fire-and-forget in `cv_workflow.py` and the FastAPI `BackgroundTasks` in skill-edit.

**Invariants**
- A Background Job is enqueued only AFTER the durable intent row exists (`cv_upload_jobs` for upload). The row id is the job's correlation key.
- Idempotent on its correlation key — re-running a job (RQ retry, or duplicate enqueue) must not double-charge (ledger guards this), double-write a baseline CV, or double-refund.
- Per-job timeout configured on the Runner so a SIGKILLed worker's job moves to the failed registry and refunds — making orphans structurally rare.
- A failed terminal Background Job refunds via the idempotent `refund_xp` RPC, per ADR-0004.
- The CVUP3 orphan-sweep is KEPT as an independent backstop (the "night watchman") — a periodic reaper that catches any ticket the rail drops despite the timeout (Redis eviction, stuck registry, misconfig) and refunds it. Defense-in-depth for the Upload Guarantee; does not depend on RQ being perfectly configured.

## CV Reader

`cv_parser.read_cv_file(bytes)` is the one door every CV upload uses (signed-in multipart, resumable finalize, the anonymous score and job-fit preview). **The bytes decide the form, never the name or the browser's MIME** (2026-11-22): Drive strips extensions and people rename files to get past a picker (a one-slide PowerPoint CV arrived as `.docx`, 2026-10-30).
- **Read locally, no model:** PDF text layer, Word, PowerPoint (slides in show order), plain text.
- **Read by the vision model:** a photo, a screenshot, or a PDF with under `MIN_CV_TEXT_CHARS` of text (a scan; first `SCAN_PAGE_LIMIT` pages). The transcript is ordinary CV text from there. The contact header is in the picture, so for these files only it reaches the vision provider unredacted.
- **Refused with what to do:** `.doc`, `.rtf`, anything else (`UnsupportedCVFile`, a 400 / 422). A vision outage is `CVReaderUnavailable`, a retryable 503; finalize keeps the object for the retry.
- The browser's mirror is `lib/cv-file-detect.ts`: `CV_UPLOAD_ACCEPT` and `CV_UPLOAD_FORMATS` are every picker's list and label, and it refuses at the pick only what the reader would refuse. The `cv-uploads` bucket's MIME allowlist says the same.

## Upload Guarantee

The product-level invariant the whole Background Job system serves: **once a user uploads a CV, they get their output.** Priority order: speed, success, no outages — but success is never sacrificed for speed. The durable rail (no loss on restart) + retry-on-transient-failure (self-heal hiccups) + never-reject overload policy (no busy-failures) + orphan-sweep watchman (independent backstop) together make a silently-dropped upload structurally impossible. The only terminal non-success is a PERMANENT failure (no skills / scanned PDF / taxonomy-unmapped), which fails fast, refunds, and tells the user exactly how to fix it.

## Work Lane

A named RQ queue carrying Background Jobs at one urgency. Exactly two:
- **fast** — a user is waiting on or tracking the output: CV upload parse+score, user-pulled Job Refresh (`job_refresh`), **CV layout enrichment** (`cv_structured_enrich`), single-job Fit Check (`job_brain_eval`), Title Filter draft (`draft_title_filter`), and lazy story banking (`story_ingest`).
- **bulk** — nobody is waiting: skill-edit re-tag, corpus Stage A `skill_floor_drain`.

The lane is a claim about **whether someone is waiting**, not about how heavy the work is. A Job Runner listens to lanes in priority order `[fast, bulk]` (the legacy `jobs_compute` queue was retired 2026-12-14 when `JobRefresh` moved onto `fast`, ensuring every user-pulled search executes inside `llm_spender.billed_to(user_id)`).

## Active Work

The shell-wide visibility seam (`app/services/background/active_work.py`, `GET /users/me/active-work` / `users.activeWork`, `frontend/components/shell/background-work-strip.tsx`, and `frontend/lib/hooks/use-job-refresh.ts`) that surfaces every running user-scoped Background Job right beneath `<AuthedTopStrip>` (desktop) and `<MobileTopBar>` (phone).
- **Never hidden, never trapping:** `background.dispatch._invoke` brackets every user-visible job in `active_work.track(user_id, job_type)` (Redis hash + 15-min TTL backstop, 0 Postgres queries) and merges live `JobRefresh` progress (`done`, `total`, latest `revealed` company/title).
- **1-second start beat on Myro Search:** clicking Run in `<PreflightGate>` opens `<ScreenRunning>` for 1s so the seeker sees the run kick off, then unlocks **`Explore Myro while I search →`** (and `×` / `Escape`) to collapse the modal into the Top Background-Work Strip across all routes without aborting the SSE stream (`useJobRefreshStore`).
- **Zero-height and zero-poll when idle:** `<BackgroundWorkStrip>` returns `null` (`--tm-work-strip-h: 0px`) and disables `refetchInterval` when no work is active, preserving `/market` desktop (`≤365px`) and 375px phone (`≤406px`) first-card fold budgets.

## Job Runner

A worker process (separate from the web process) that consumes Work Lanes fast-first. Run **2** for redundancy — one keeps serving while the other restarts/deploys. Each Runner caps its own in-flight jobs low; the true provider ceiling is the **Provider Budget**, not the per-Runner cap. Entry point `app/workers/jobs_compute_worker.py`, generalised from the job-refresh-only worker.

**Retry policy** — 3 retries with growing backoff (~5s/15s/45s) on TRANSIENT failure only (provider-unavailable, 429 rate-limit, timeout, network). PERMANENT failures (no skills, scanned/short PDF, taxonomy-unmapped, a **Model Outcome** of `malformed` or `invalid_input`) fail fast + refund immediately with no retry.

## Model Outcome

The classified result of one LLM completion on a named write. Four kinds, one module (`app/services/model_outcome.py`):

- **`ok`** — parsed payload the caller can persist. The Durable Answer.
- **`unavailable`** — provider/budget/network. The only TRANSIENT kind. Work Lane raises `TransientJobError` and RQ retries (ADR-0008). Never stored: the next open may try again.
- **`malformed`** — the model answered and we cannot use it (no JSON, truncated JSON, no score). Same prompt will not heal. Stored as `user_job_matches.eval_outcome` so opening the job does not re-enqueue.
- **`invalid_input`** — we must not call the model (scanned/short CV text). Stored the same way.

`None` is not a kind. Collapsing every failure to `None` made `job_brain_eval` and `cv_structured_enrich` retry garbage until Work Lane exhaustion, then re-enqueue on the next open. Callers read `kind`; they do not guess from a missing value.

A GET still never waits on a model. A permanent outcome is not a verdict: the surface stays on overlap / `body_text`. The skip gate is `eval_outcome` plus `eval_matches_context` — when the Targeting Brief moves, the write is allowed to run again.

## Provider Budget

A single global ceiling on concurrent LLM calls, shared across all Job Runners and web requests — a Redis leased semaphore (`llm_budget.provider_slot`). Lives behind `LLMProvider` and `embeddings` alongside:
- **60s OpenRouter `402` circuit breaker** (`llm_budget.openrouter_circuit_open` / `trip_openrouter_circuit`, synced across replicas via Redis) so an empty OpenRouter wallet skips straight to Groq/Gemini after 1 call instead of hammering 3–4 OpenRouter tiers per request.
- **Cost-ordered strong ladder (`ADR-0017` floor preserved):** Tier 2c (`llama-3.3-70b` / `gpt-4o-mini`) leads, `$0` direct Groq `gpt-oss-120b` (`reasoning_effort="low"`) backs it up, and 5.7× `kimi-k2.6` sits strictly last as an emergency backstop; `gemini-2.5-flash-lite` serves non-judgment and multimodal fallbacks via bounded `_make_client`.
- **Lazy Career Story Reservoir (`forward_pass.on_story_reservoir_needed`):** baseline CV story extraction (`story_ingest` + OpenRouter embeddings) runs lazily when a seeker enters Tailor, Prep Room, or Stories rather than fanning out on every CV upload or plain `/cv` view.

## Overload Policy

Uploads are never rejected for load (your "never fail an upload" rule). At peak the durable rail absorbs the spike; the loading screen surfaces honest backpressure ("high demand — still working, you're in line"), feeding the >90s honest-copy state of the CV-loading redesign. Charge stays at enqueue; refund only on terminal failure after retries.

## Notice

The operator-facing record that a Railway-visible **failure of a named cause** happened (or would have happened) to a user. Dual of Overload Policy: Overload Policy is what the product refuses to do to an upload; a Notice is what we refuse to let happen twice.

The saturation mailbox is retired (ADR-0021). A Notice is the memory; a daily closer (pg_cron → the production API) harvests and sends one digest; Cursor closes. Slow 200s (`metric route.slow` on a 2xx) are Notices by **cause**, never by route: over-budget reads, a slow query named for the code that asked it, a **database stall**, or a capacity queue victim.

**Catalog**

1. *(retired 2026-10-10)* Process death — the Railway harvest never recorded one: it read only a deployment's CURRENT status, and Railway restarts a crashed process. A dying process shows up as 500s, 503s and dead-men instead.
2. Unhandled 500.
3. 503 / upstream timeout. `read_capacity` is one blocked cause: the limiter refused the read. A read timeout or a statement timeout names the caller (`capacity_503:upstream.read_timeout:<file>:<function>`, and the same for `db.statement_timeout`) and opens — one query that did not finish. Three or more callers inside a minute are one `capacity_503:db_stall`, blocked. A timeout whose traceback has no caller stays the unsited limiter key, blocked.
4. Upload Guarantee break — object in storage, no job / no output.
5. Work Lane exhaustion — retries spent, user still has no result.
6. Dead-man — skill-floor, listing verifier, job ingestion, and the Notice closer. Ingestion opens only when `stalled` (168h). `degraded` (behind the 72h aim) neither opens nor closes. A repeat probe refreshes `last_seen_at` and does not increment the count.
7. Slow 200 — `slow_200:reads_over_budget` (code; the digest mails again when the count changes), `slow_200:slow_read:<file>:<function>` (code; one round trip ≥2,000ms — 500ms until 2026-10-10, which filed the ~300ms per-call floor as 79 causes — named for its caller), `slow_200:capacity_queue` (`blocked`; it read, but no single trip was slow; mails when the count doubles, and on Monday), or `slow_200:no_reads` (`blocked`; it read nothing, so its time went to writes, auth or outside calls; mails like `capacity_queue`).
8. Disagreement — `disagreement:<fact>`: two sources of one job fact differ on live jobs (`career_band`, `role_domain`, `career_band_unstored`, `industry`; see **Disagreement**). Harvested by the daily closer like a belt: opens while any job disagrees, closes when every compared job agrees.

Class 2 closes in Cursor: root-cause fix, five gates, branch from `main`, that Notice’s files only. The closer never writes the patch. A `NOTICE_CAUSE_KEY` test already on `origin/main` is how the next digest marks it `closed` (including named `capacity_503` timeout causes opened as `open`/`failed-close`; unsited `blocked` causes remain un-settleable). Any non-closed Notice silent for more than 7 days (`QUIET_EXPIRY`) is automatically pruned from `notices` during `settle()` and reported under `retired (quiet >7d)` so resolved or deleted call sites cannot accumulate as zombie alerts. A harvest proof may close an `open` belt from one healthy sample. It clears `failed-close` only once the belt has gone a week (`RECOVERY_HELD`) without a dead sighting — a recovery that held; a dead-man's `last_seen_at` is when it was last seen dead. Otherwise a recovery that did not hold stays visible until a proof on `main`, and never the proof that already failed: the test named in `proof_test` cannot close its cause twice, because production re-presents every test it ships on every run. A failed close needs a new `test_notice_close_*.py`. Class 3 opens `blocked`, except a timeout named for one caller, which opens like a slow read. Slow-200 queue victims open `blocked`. 4–6 record live; the closer harvests belt stalls and recovery. The digest partitions open rows into **errors (action required)** (mails on any new hit) and **slowness / backpressure** (`slow_200` and `blocked`, mails only when a count doubles or on the Monday heartbeat).

**Identity**

`cause_key` = class + fingerprint. Unhandled 500 → exception type + file + function. 503 → which limiter, or which timeout plus the caller that asked, not the route. A named timeout waits in the same one-minute window as a slow read, and three callers make it `capacity_503:db_stall`. Upload Guarantee → `object_no_job` vs `job_never_claimed`. Work Lane → job type + terminal error class. Dead-man → one key per belt. Disagreement → one key per fact. Slow 200 → over-budget, or the slowest round trip's app frame (file + function), or capacity queue. A slow read waits one minute in the web writer (`notice/stall.py`): if three or more different call sites crossed 2s within a minute of it, it is `slow_200:db_stall` (blocked) — the database stalled for everyone, and naming whichever query was running turned one stall (2026-10-16 05:08) into five Notices. One site slow many times is still that site. The trip is timed inside the read-capacity claim, so waiting for a slot never names a query. The route is evidence, never the identity. Reopen of the same `cause_key` after a closing commit is a **failed close**.

**Status**

`open` → `closed` | `open-on-prod` | `blocked` | `failed-close`. `blocked` = not closable in code (paid compute gate, honest Overload Policy backpressure that is not a bug). `open-on-prod` = the fix needs unreleased `Develop` code; we do not dump `Develop` onto `main` to close it.

**Close protocol**

Root-cause fix, five gates green, own files only. Branch from **`main`**, merge **`main`**, `sync-main-to-develop` carries it. Inform, do not wait for permission. Never `git add -A`. Never Railway restarts, env, or secrets as a “close.”

**Store**

Postgres is the record. Tests use an in-memory adapter. Redis may page (skill-floor pattern) but does not own identity. Opening a Notice must never fail the user request that triggered it.

**Surfaces**

- Live: 500/503 handlers, Work Lane `on_failure`, upload stall/orphan, skill-floor and listing-verifier dead-men, and slow 2xx timing write a Notice (no email). In the web process the write is queued for one writer thread — never on the request path (2026-10-10).
- Daily: pg_cron (02:30 UTC; a 06:30 retry only when no heartbeat) calls `POST /internal/notice/close` on production, which harvests belts, settles proofs in the tests production shipped with (production runs `main`), and sends one digest to `ops_alert_email`. A pass that raises mails its own failure outside the digest. An open cause whose count rose is movement. A blocked cause is movement when its count doubles. The closer writes `notice_closer_heartbeat` on every run, including a run that sends nothing; `/health` opens `dead_man:notice_closer` when that row is older than 36h. Cursor authors the close when the laptop is open — tonight or the next session. OpenRouter is the user path and is not in this loop.
- The closer runs inside `mirror-backend-prod`, after acknowledging the call; dev refuses it (its tests are not proofs on main). It moved off a GitHub Action that stopped being scheduled after 2026-10-06 without a word. The Job Runner binds Notice inline so class 5 can record.

## Listing Verification

Whether a job we surface still exists: asking about one job. What the answer *means* is **Listing Evidence**, above all else the same for every asker.

- **Check round** (`app/services/listing_rounds.py`, every 10 minutes from pg_cron) — asks about jobs no company list has confirmed for 10 days, and the ones nothing ever confirmed, at most 8 per company. One request at a time per host, 3 s apart; a host that refuses three in a row is left alone and its jobs are not blamed; a host that closes nearly everything at once is not believed. It exists because a list can fail to confirm a job for weeks while the job is open: Workday shows 2,000 of Accenture's 32,597. The 15-minute sweep over the whole corpus stays retired (2026-12-13).
- **Intent gate** (`app/services/job_liveness.py`) — jumps the queue for the single listing a user is about to act on (open / apply), cached ~6h. This is where a ghost actually costs someone effort, so it is checked at that moment rather than on a calendar. Volume is user-actions/day, not corpus size.

**Ask the ATS, do not read its HTML** (`app/services/ats_probe.py`). On a client-rendered ATS the page a human sees is not evidence: a **pulled** Workday requisition answers HTTP 200 with a ~6.5KB shell that echoes its own URL, and the URL slug carries the role title — so the title-match branch called it live. Four Workday pages, three pulled and one open, produced the same `seen_live` verdict. The probe asks the provider's own JSON API instead, for the four with a public read API and no key: Workday, Greenhouse, Lever, Ashby. It is preferred where it concludes and silent everywhere else, so the HTML classifier is unchanged as the fallback.

**Which endpoint is part of the contract.** Workday's per-posting CXS record answers **403 both** for a pulled requisition and for a tenant blocking us — one status, two meanings, so it can never conclude. Its job-*search* endpoint answers 200 for both and returns the posting's own `externalPath` only while the posting is open. Ashby publishes no per-posting endpoint without a key, so its probe reads the board and asks whether the id is still on it — which makes its payload far larger than a listing page (Sarvam's board is 701KB), and a probe body is capped at 4MB, not the 500KB the HTML read uses.

**`unknown` is a first-class verdict.** A 401/403/429/timeout from an ATS is not evidence a role is gone; it resolves to `unknown` and the surface discloses "couldn't check". Only real closure evidence (404/410, an absent record on the ATS's own API, explicit closed-marker copy) may read as `closed`. Closed-marker copy is matched on the clause every phrasing shares — Godrej says "the job you are trying to apply for has been filled", which neither "position has been filled" nor "job has been filled" is a substring of. A marker that lives only inside a dormant closed-state widget (Phenom `job-completion-info`) does not close a document that also carries this requisition's JobPosting and an apply control. Godrej stays closed: that page's marker is the posting, and the posting is not also live.

**Liveness is not freshness.** `last_seen` records when the scraper last *ingested* a row, not when anyone confirmed it exists — while the scraper does not re-crawl, `last_seen` carries no liveness information at all and must not be rendered as if it does.

**A feed sighting is not a check.** The crawler stamps `last_verified_live_at` (and re-activates the row) whenever a job_id is in the employer's feed. A listing is *confirmed* only by the verifier's last conclusive check finding it live — `listing_time.confirmed_at`, the one definition job cards and `listing_trust` share ([ARCHITECTURE_LISTING_TIME.md](specs/ARCHITECTURE_LISTING_TIME.md) step 7).

**Unload.** Any gone-signal writes `listing_confidence=closed` and starts a one-hour clock (`quarantine_until` / `deletion_eligible_at`): one complete scrape miss, verifier close (strong or weak), or a user report that the apply link is dead. `likely_closed` is leftover enum, not a holding pen. The card leaves Collection immediately. After the hour, `python -m scripts.unload_closed_jobs` on this machine writes a `job_archive_v1` bundle under `job_unloads/`, then `retire_closed_jobs` deletes those ids. The laptop agent `com.myro.unload-after-scrape` runs it once per published scrape, an hour after the scrape finishes. A person's history (a row in `user_job_matches`, `job_applications`, or `job_feedback_events`; `job_reports` was dropped 2026-12-10) holds a listing only while the scraper saw it in the last 30 days (`private.unload_holds`, the one definition; Shivam, 2026-11-30); a never-scraped extension save stays held. Before the delete, every person who saved or applied keeps what it asked (**Carried Ask**), a saved bookmark leaves their list with one `saved_jobs_unloaded` notice, and an application stays. Child DELETE triggers that maintain `job_verification_interest` do not run after the job row is gone (that derived row CASCADEs). Nothing is written to Supabase Storage. Railway skips unload unless `JOB_UNLOAD_ARCHIVE_DIR` points at a real disk; that variable stays unset so the cron does not archive onto an ephemeral container. A scrape that sees the posting again writes it back as live. Restore from `backend/`: `python -m scripts.restore_job_archive path/to/archive_dir`. The scraper does not delete rows on publish.

**Unload calls no model.** The verifier's and the scraper's evidence decide a listing is gone, and the drain runs on this machine with its archive offline. Neither goes through OpenRouter, and neither does a scrape (Shivam, 2026-11-30). `test_unload_calls_no_model.py` fails the build if the unload or verifier entry points load the model chain. Each `retire_closed_jobs` call runs under PostgREST's 8s `statement_timeout`, so the script drains 75 per batch (a listing with history also deletes its judge verdicts and search vector, ~50 ms each cold). Each batch is a window: `list_due_closed_jobs` reads the next 75 due closed rows after a cursor and flags the ones a person has history on. Those stay, and the cursor moves past them, so a drain reads each one once. Only the service role may call it or `retire_closed_jobs`.

## Tracked Listing

The JD a user is already working — distinct from a live marketplace row. Feed and match ask "is this still recommendable?" and read `jobs` under live-only RLS. Prep, coverage, weave, and the day-of brief ask "what is this room about?" and read a Tracked Listing: the live row when RLS still shows it, otherwise `job_applications.job_snapshot`. `job_history.listing_document` is the one lookup. A closed posting must not blank Evidence while the user is still preparing for the call.

## Carried Ask

What a job asked of a person outlives the listing. When an unloaded listing goes, `private.carry_asks` (inside `retire_closed_jobs`, while `job_skills` still exists) copies each levelled ask onto everyone who saved or applied: `carried_asks (user_id, job_id, skill_id, required_level, is_primary, job_title, company_name)`. One writer, one reader: `prep_rooms()` hands them to the Prep ladder as `asks`. A room whose listing is gone reads its step 2 from them, so an applied room no longer reads CLEAR the day its job is deleted; an unloaded saved job comes back as a `carried` row, never a room, and the rail lists its skills under "From saved jobs", practised in the target-role room. No client reads the table (RLS on, no policy).

**Avoid:** reading `job_skills` for a job a person tracked without the carried fallback; carrying from a job nobody saved or applied to (a judge's verdict alone is not a choice).

## Target Location

**One axis, plural end to end, and it is plural at every hop or it is broken at
one.** `user_profiles.target_locations[]` is the store; a CV contact line shows one
city, the list's first (`primaryLocation`), and that is the only place one
location is the right answer. `MAX_TARGET_LOCATIONS`
(5) is the cap, enforced once in `targeting_write` and read by everything that
needs it — never written down a second time.

The full path, scrape → card:

| Hop | Where | Holds |
|---|---|---|
| Scrape | sister repo | `location_raw`, `locations[]`, `location_city`, `location_country`, `location_mode` |
| Store | `jobs` | a job may list several cities in `locations[]` |
| User input | onboarding step 2 · Settings chips · `PUT /users/me/profile` · Myro Search utterance | many |
| Order | `preflight/spec.py` `SLOT_ARITY["target_locations"]` | up to `MAX_TARGET_LOCATIONS` |
| Order seed | `preflight/memory_import.confirmed_from` | every stored city, one line each |
| Match pool | `candidate_jobs_for_user` RPC | **country only, by design** |
| Recommend gate | `match_credibility.location_compatible` | ORs across every named city |
| Rank | `llm_ranker.preferred_locations` | every named city, in the prompt |
| Feed | `build_location_scope` | OR-across-chips: `location_city ==` OR city ∈ `locations[]`, plus the no-city rules below |

**The pool is wide and the judgment is narrow, on purpose.** The RPC scopes by
country so a remote or mis-tagged listing is never structurally excluded; the
city decision belongs to `location_compatible`, which gates `is_recommended`.
Moving the city into the SQL would trade a recoverable miss for an invisible one.

**A country or a state is never a city** (CEO decision record 2026-10-04).
The scraper writes `location_city = NULL` when a posting names only a country
or a state, keeps the state(s) in `jobs.location_states[]`, and labels the
display `location` "India — city not specified" / "Maharashtra — city not
specified". `location_compatible` and `build_location_scope` apply the same
three rules, so the feed and admission cannot disagree:

- **No city, no state** → shown to every city-targeting user in that country.
  Remote jobs are unchanged: they match only a "Remote" target.
- **No city, state(s) known** → shown only to users with a city in one of
  those states (Kotak "Maharashtra" reaches Pune and Mumbai, not Delhi).
- **Delhi NCR = the cities Delhi, Gurugram and Noida.** An NCR target matches
  jobs in any of the three; a state-only job reaches it only through the Delhi
  state, never Haryana or Uttar Pradesh.

City → state comes from `public.location_vocab`, seeded from the scraper's
`india_cities.json` (`app/services/location_vocab.py`). A row written before
the release that still says city "India" or "Maharashtra" reads exactly as a
re-scraped one. If the vocabulary is unreachable, state-only jobs fail closed
and country-only jobs still show. The database rule
(`private.enforce_location_city_rule`) cleans every writer, the extension
included; `location_rule_violations()` is the daily check that should read 0.

**The slot key IS the profile column.** `payload.project` returns the resolved
spec as the PATCH body, so a slot named `target_location` writing a list would
be a payload with no column behind it. Renaming the slot is how arity changes
here, not widening it in place.

**A read must not delete.** The Order's kept lines are what `/preflight/run`
writes back. Seeding the Order from the scalar while the profile held three
cities meant opening the modal and pressing Run narrowed the user's own
targeting — the bug had no error, no log, and looked like a display gap.

---

## Deal-Breaker

What a person has said they will not take, read one way
(`app/services/deal_breakers.py`). The store is `user_profiles.deal_breakers`,
the person's own sentences. `read(profile)` splits them into two kinds, enforced
differently on purpose:

- **Pay Floor** — a pay sentence ("less than 30 lakhs", "Pay floor ₹35 LPA"),
  read as LPA; the strictest wins. **A floor never hides a job** (Shivam,
  2026-09-28): Indian listings rarely print pay, so hiding on it would hide on a
  guess. The brain gives every verdict a `[low, high]` band (`ctc_low_lpa`,
  `ctc_high_lpa`, `ctc_basis` = stated | estimated, from company and competitor
  bands) and the card says when even the top of the band is under the floor
  (`pay_below_floor`).
- **Won't-Take** — every other line, numbered in the prompt. The brain returns
  the numbers a posting breaks; `llm_ranker.gate_verdict` turns them into the
  person's words (`user_job_matches.breaks`) and makes the verdict **Skip**,
  whatever the model recommended. No surface shows a Skip, so that write is the
  one place a won't-take is enforced.

`PAY` (the "this sentence is about pay" regex) lives here and
`preflight/normalise` imports it. Prompt v4 carries the change, so each user's
verdicts are re-rated on their next Search; nothing is backfilled.

## Admission

**May this person be shown this judged job, today?** (`matching/admission.py`).
A verdict is written against the targeting held when it was computed; it is
shown against the targeting held now. `admit(profile, job)` checks the three
facts that move in between, and returns the first that bars it:

- `closed` — the listing is explicitly `is_active = false` (absent is not closed);
- `location` — `match_credibility.location_compatible`, the city decision
  §Target Location assigns there;
- `level` — `job_eligibility.stated_range_admits`, the rule the pool admits by:
  the employer's minimum within the person's years + 1, no floor.

Read by the `/market` list (`published_list.assemble`) and live Agent Picks
(`recommendations.live_agent_picks`). Before it, `/market` read score and verdict
alone: on 2026-09-28 one person's list held 24 of 56 cards outside the cities
they had confirmed, and a Brussels requisition the scraper had tagged "India"
(`location_city = 'India'` on 579 live jobs — the scraper repo's to fix).
A won't-take is not checked here: that is a Skip at the write (§Deal-Breaker).

---

## Glossary

> Folded in 2026-11-30 from `UBIQUITOUS_LANGUAGE.md` (last edited 2026-09-27), so the repo has one
> domain-language file. Where a section above defines the same word, the section above wins.

Domain glossary for Mirror, the Intelligence-as-a-Service platform for job seekers. Use these terms in code, tests, commits, docs, UI copy, and conversations. When you find drift in the codebase, prefer the canonical term over the alias, but do not refactor existing names purely to match this file.

### Skill Taxonomy

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Skill** | A Tax-L3 leaf in the Lightcast skill taxonomy, such as "PostgreSQL". | competency, capability |
| **Cluster** | A Tax-L2 grouping of related Skills. | sub-skill, l2_cluster |
| **Domain** | A Tax-L1 grouping of related Clusters. | category, l1_domain |
| **Taxonomy** | The Lightcast hierarchical skill graph: Domain to Cluster to Skill. | ontology, skill tree |
| **Practice Mode** | L3 contract for how Myro may practise a Skill: `levelled`, `scenario`, or `observed`. Independent of Domain and Cluster. | technical flag, soft flag |
| **Levelled Skill** | A Skill with an objective L1-L5 assessment contract; eligible for Learning, numeric gaps, demand ladders and matching. | hard skill, technical-only skill |
| **Scenario Skill** | A behavioral Skill tracked as hiring evidence for future case-study practice, never as a current numeric gap. | soft-skill ladder |
| **Signal** | One piece of CV evidence for a Skill: `mention`, `project`, `impact`, `leadership`, `certification`, or `years_experience`. | tag, hit, match |
| **Proficiency Level** | Integer 0-5 inferred from Signals. Titles: 0 None, 1 Scout, 2 Trailblazer, 3 Excavator, 4 Cartographer, 5 Legend. | grade, rank |
| **Assessed Level** | Integer 0-5 proven by a Learning assessment and stored in `skill_assessed_level`. It does not silently alter CV evidence, matching, or the Mirror Score. | CV level, matched level |
| **Single-Step Rule** | A user can only target one Proficiency Level above their current level for any Skill. | level skip, jump-grade |
| **Days-to-Close** | The fixed time budget to move a single Skill from level N to N+1. | level cost, upgrade time |

### Scoring

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Mirror Score** | The user's headline platform score, 0-100. Mean of Domain Scores. | Truth Score, MYRO Score, total_score |
| **Domain Score** | A 0-100 score for one Domain. | l1 score |
| **Cluster Score** | A 0-1 score for one Cluster. | l2 score |
| **Rank Tier** | Internal-only label for a Mirror Score band. Never expose via API. | tier, level |
| **Gap Skill** | A recommended Skill upgrade fitted into a 7-day budget. | skill to upgrade, growth area |
| **Aspiration Skill** | A target Proficiency Level for a Skill, derived from jobs matching the user's target roles. | target skill |

### Job And Application

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Job** | A public posting, one row in `public.jobs`. | listing, opening |
| **Application** | A user's tracked engagement with a single Job. One row in `public.job_applications` per `(user, job)`. | tracked job |
| **Application Status** | The lifecycle state of an Application: `pending`, `applied`, `interviewing`, `offer`, `rejected`, `no_response`, `abandoned`. | status |
| **Application Path** | The per-Job coaching surface returned by `get_application_path`. | job path |
| **Skill Target** | A user-chosen Skill they commit to closing for a specific Job. Stored in `job_application_skill_targets`. | target skill, focus skill |
| **Primary Skill** | A Skill in `jobs.main_skills`; must-have for the Job. | main skill |
| **Side Skill** | A Skill in `jobs.side_skills`; nice-to-have for the Job. | secondary skill |

### 7-Day Plan

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Milestone** | One day's task on the rolling plan for a single Application. | task, todo |
| **Proof** | Free-text evidence the user enters when completing a Milestone. | completion note |
| **Impact** | Free-text outcome attached to a Proof. Distinct from Signal type `impact`. | result, outcome |
| **Milestone Confidence** | Float 0.0-1.0 on a Milestone row. | confidence |
| **Readiness Pct** | A 0-100 score of alignment with a specific Job. | fit score, alignment |
| **Readiness Tier** | User-facing band on Readiness Pct. | tier |

### CV Pipeline

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Baseline CV** | Immutable uploaded CV evidence used as an audit/reference snapshot. | Main CV, current CV |
| **Main CV** | The user's living, editable CV source. Explicit accepted edits autosave, re-tag and re-score it. | Baseline CV, CV Variant |
| **CV Variant** | A per-Job tailored CV. | tailored CV, job CV |
| **Deterministic CV** | Programmatically built CV text on a CV Variant. | template CV |
| **Polished CV** | LLM-rewritten Deterministic CV after passing the Quality Gate. | AI CV, generated CV |
| **AI Polish** | Optional LLM rewrite step, rate-limited to 3 successful polishes per user per 24h. | LLM rewrite |
| **Quality Gate** | Rule-based filter applied before storing a Polished CV. | validation |
| **CV Confidence Label** | One of `starter`, `proof_backed`, or `strong_evidence`. | confidence |
| **Snapshot Hash** | Content-addressable key for a CV Variant. | hash, key |

### Follow-Up

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Follow-up Playbook** | Scripted next-action recommendation keyed off Application Status and days since applied. | nudge, suggestion |

### UX Surfaces

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Skill Timer** | A per-Skill UI card showing level progress and session progress. | skill card, skill widget |
| **Session Footer** | Persistent bottom-of-screen indicator while a Session is running. | active timer bar |
| **Honesty Principle** | Invariant: AI Polish must not exceed the user's actual Proficiency Level. | truthfulness rule |
| **Jobs Tracking Dashboard** | User-facing surface listing Applications with status, readiness, and last activity. | tracker |
| **Chrome Extension** | Manifest V3 extension at `/Chrome_extension/` that captures a JobPosting page into Mirror. | scraper |

### Pre-flight Order

The vocabulary of the Myro Search pre-flight, shared by the gate and the market
bottom-sheet. Use these exact words in code AND in copy — the surface's whole
premise is that the user can tell one kind of statement from another, and two
words for one thing is how that stops being true.

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Order** | The whole targeting record Myro runs on. One per user, `preflight_orders`, automatically reconciled by `targeting_write.commit` (`OrderRepository.sync_from_profile_patch`) whenever targets change via `POST /mentor/commit`, Settings, or Onboarding so `MYRO SEARCH` and `user_profiles` never drift. Conversational `"Something off?"` adjustments hand off straight to `MentorPanel` (`career-agent`). | brief, manifest, draft, targeting |
| **Line** | One atomic statement in the Order. Everything is a Line: a role, the location, a won't-take, a lean. | row, chip, field, filter |
| **Guess** | A Line Myro proposed (from memory notes or the CV) that the user has not answered yet. **Code only** — in visible copy this is *Myro inferred*, matching the Source chip on every such row. A header reading "Myro guessed these" over rows chipped "Myro inferred" is the screen contradicting itself. | suggestion, prefill, inference; "guessed" in any user-facing string |
| **Source** | Where a Line came from: `you said this` · `Myro inferred` · `from your CV` · `your words, just now`. Always rendered; never inferred by the reader. | provenance chip, origin (that is a separate field) |
| **Answered** | The user said yes, said no, or reworded it. A reword counts as yes. | confirmed, accepted |
| **Dropped** | Said no to, **or left unanswered at run time**. Never sent to ops. | ignored, skipped |
| **Brief** | The assembled prose on the review screen, built from kept Lines only. | summary, sentence, order (the Order is the record) |

Copy rules on these surfaces: sentence case, no exclamation marks, no emoji,
second person; lowercase button labels for inline answers (`yes` / `no` /
`reword`), Title-case for primary CTAs (`Run · Free`).

**Supporting copy holds its line count.** A lead question, a rationale, a
snippet — each occupies a fixed number of lines (`.tm-clamp-1` / `-2` / `-3` in
`design-tokens.css`). One line is the default. The clamp is the guard, not the
fix: if the sentence does not fit, the sentence is too long. The round lead can
be four words because the screen already says the rest — the tally button names
the round, the Source chip says where the Line came from, the note says how sure
Myro is.

### Public Vocab Lock (PR2, 2026-05-26)

User-facing labels for four surfaces. Code identifiers (file names, components, hooks, CSS classes, DB columns, routes, GA4 event keys) are **frozen** at their old names — only visible copy moved. Column `user_profiles.ninja_name`, routes `/intel` (alias for `/market`) / `/home` / `/profile/{ninja_name}` are durable contracts and intentionally retain the old vocabulary. Level thresholds live in `frontend/lib/level-thresholds.ts`.

| Surface | User-facing label | Old aliases to avoid in copy |
|---------|------------------|------------------------------|
| **Practice** | The verb for working on a Skill, in a Prep room's step 2 (old `/practice`, `/forge`, `/diary` URLs 308 there). Loop-bar stage label. | Forge (UI), Forge XP, Forge session, Forge claim, Log to Forge, Skills to forge, Tap to forge, Forging, Forge a skill |
| **Live Job Data** | The market intelligence surface — heatmap + live job demand (`/market` route). View-triad "intel" key. Newsletter taxonomy. CV-builder JD lens. | Intel (UI), Job Intelligence (UI), Hiring Intel, Browse Intel, View intel |
| **Tackle Today** | The /home page concept and the eyebrow / nav-desc / "in {page}" descriptor. Renames the dashboard from a control-room metaphor to an action-oriented daily surface. | Mission Control (UI), Today's mission control |
| **Public Name** | The user's vanity slug shown as their public handle. Onboarding step label, Settings field, share-sheet handle. Slug pattern `^[a-z0-9-]{3,32}$` unchanged. | Ninja Name (UI), ninja name placeholder |

Carve-outs that intentionally keep their old word:
- The dark theme aesthetic is still `data-accent="signal"` in CSS; the parenthetical "(Signal)" / "(Forge)" was stripped from `aria-label` so the sun/moon icon carries the affordance. Theme keys remain internal-only.
- The phrase **"Intelligence"** as a standalone word survives (the "Intelligence-as-a-Service" tagline, "Career Intelligence" eyebrow on `/about` and `/market`, "Market intelligence" nav desc). Only the bare word "Intel" and the compound "Job Intelligence" moved.
- Comments, ADRs, session-history, and beta-testing docs are historical record and use the old vocabulary as it was at write-time.

### Architecture

| Term | Definition | Aliases to avoid |
|------|------------|------------------|
| **Repository** | A module that owns Supabase reads/writes for one table family and exposes typed Python functions. | dao, store |
| **Job Feed** | The ingestion contract between the external `firecrawl_Supabase` crawler and Mirror's `public.jobs` table. | scraper import, jobs dump |
| **Provider Chain** | Ordered list of LLM endpoints tried in fallback order: OpenRouter, Groq, Gemini, OpenRouter free. | LLM stack, model chain |
| **God Node** | A function or symbol with very high in-degree, such as `get_supabase_admin`. | god object |
| **Mentor Action Proposal** | A typed, confirmable state-changing card (`update_targets`, `follow_companies`, `manage_track`, `edit_master_cv`) emitted by `/career-agent` (`desk.py`) and committed exclusively on user tap via `POST /mentor/commit` (`mentor_commit.py`, Spec #79). | agent tool call, auto-edit |
| **Mentor Panel** | The single app-wide Mentor UI (`components/myro/mentor-panel.tsx`, `store/mentorStore.ts`) opened from the desktop top bar or mobile tab; talks to standalone `/career-agent`, persists the active tab thread in `sessionStorage` per user (no server transcript), surfaces 2–3 core-loop options per turn (`apply_job` via `useApplyCapture`, `tailor_cv`, Step 2 `skill_quiz`, Step 3 `practise`, `run_search`, and confirmed writes), and writes durable facts to `user_memory` (Spec #79). | chat widget, floating bot, Mentor Drawer |
| **Living CV Catch-Up** | Confirmed `edit_master_cv` commits through `POST /mentor/commit` (`mentor_commit.py`) write an immutable `baseline_upload` revision (`SE1`) and dual-save raw narrative context into `career_stories` ("Dump your past") plus `user_memory` / `PersonaCanvas` ("What Myro knows about you") (Spec #79). | resume wizard, auto-rewrite |

### Relationships

- A User uploads one or more Baseline CVs; only the latest is referenced for scoring and CV Variants.
- A Baseline CV produces Signals; Signals aggregate by Skill into a Proficiency Level.
- A Learning clear produces an Assessed Level. Only an explicit user action may promote that proof into the Main CV.
- Proficiency Levels compute one Mirror Score with Domain Scores and Cluster Scores.
- A User plus Job creates an Application.
- An Application has Skill Targets and Milestones.
- A Milestone can produce Proof, Impact, and Milestone Confidence.
- An Application has CV Variants. Each Variant always has a Deterministic CV and may have a Polished CV.
- Aspiration Skills are system-derived from jobs matching target roles. Skill Targets are user-chosen on a single Job.

### Flagged Ambiguities

1. **Mirror Score vs Truth Score vs MYRO Score vs `total_score`.** Canonical: Mirror Score. UI branding may show MYRO SCORE.
2. **Job Path vs Application Path.** The module is `job_path`; the domain concept is Application Path.
3. **Tier is overloaded.** Use Rank Tier or Readiness Tier.
4. **Confidence is overloaded.** Use CV Confidence Label or Milestone Confidence.
5. **Impact is overloaded.** Use Signal type `impact` or Milestone Impact.
6. **Skill Target vs Aspiration Skill.** Skill Target is user-chosen per Job; Aspiration Skill is system-derived.
