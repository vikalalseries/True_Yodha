# Architecture #79 — Myro Career Agent Chatbot (Unified In-App Mentor)

> **Built differently, 2026-12-24.** The agent runs as its own isolated Railway service from `/career-agent` inside `True_Yodha` (decisions in `career-agent/docs/adr/`, auto-deploys from `main` with root `/career-agent` and zero DB key), and the panel follows the approved UI preview: a button top right, a floating panel, a tab on phones (`components/myro/mentor-panel.tsx`, `store/mentorStore.ts`, `lib/mentor.ts`). It replaces MA3 and MA4 below. On 2026-12-24, zero-caller `POST /mentor/converse` and `GET /mentor/opener` were retired and hardened token-scoped `POST /mentor/commit` + shared `job_tracks` helpers landed on `main` (extracted from PR `#392`, `OQ2` compliant) for `career-agent` to call on confirmed writes.
>
> **Status:** Merged & live on `main` (2026-12-24) — conversation runs in standalone `career-agent` service (`MentorPanel` + `useMentorStore`), `True_Yodha` owns the hardened token-scoped `POST /mentor/commit` write seam + automatic `preflight_orders` reconciliation, and `MYRO SEARCH` (`PreflightGate`) is flattened into a single chip-and-Run launcher whose `"Something off?"` handoff routes directly into `MentorPanel` (legacy `POST /preflight/proposals`, `services/mentor.py`, `intent_chat_service.py`, `SayBand`, and the 5-step preflight wizard retired 2026-12-24).
> **Cockpit:** [CLAUDE.md](../CLAUDE.md) · **Prior Mentor design:** [MYRO_MENTOR.md](MYRO_MENTOR.md) · **Related ADRs:** [ADR-0015](../docs/adr/0015-myro-bounded-tool-router.md), [ADR-0010](../docs/adr/0010-web-mobile-platform-shell-seam.md), [ADR-0025](../docs/adr/0025-one-document-per-job.md), [ADR-0028](../docs/adr/0028-interface-testing-and-module-depth.md) · **Decisions:** [DECISIONS.md](../DECISIONS.md) (`ENG8`, `SE1`, `CVJT1`).

---

## 1. Purpose & Problem

Today, Myro's Mentor conversation (`POST /mentor/converse` → `services/mentor.py` → `components/myro/myro-chat.tsx`) is a shallow pass-through over `intent_chat_service.py`:

1. **Buried reach:** `<MyroChat />` is mounted in exactly one place (`MemoryPanel` on `/cv`), invisible on `/market` and `/preparations`.
2. **Search-only proposals:** `_PROPOSING_SURFACES = frozenset({"job_intent"})` drops every proposal on `cv`, `skills`, and `prep`, and `MentorFilterDiff` only speaks search filters — it cannot propose company follows, Master CV edits, or opening Track 2.
3. **Fragmented commit paths:** Only `/preflight/order/apply` commits Mentor proposals, forcing users to bounce across four separate screens to update targets, swap followed companies, open a second Job Track, or fix their Master CV.
4. **Over-strict Track-2 gate:** `job_tracks.can_open_another()` blocks multi-track switchers from opening Track 2 until they have already tailored a CV for Track 1.

This spec deepens **Myro Mentor** into one unified, app-wide, bounded-action Career Agent that understands the user's full journey and lets them act on targets, followed companies, Job Tracks, and their Master CV in 1-tap confirmation cards — with **zero new database tables and zero Supabase migrations**.

---

## 2. Locked Product & Architecture Decisions (Shivam, 2026-12-21)

| # | Decision | Contract |
|---|---|---|
| **A1** | **Pricing (`ENG8` unchanged)** | Keep `50 coins per 10 messages` off a job (message #1 and every 11th via `routers/mentor.charges_turn`), and `1 press` on a job's 100-coin pass when `job_id` is present. `POST /mentor/commit` itself costs **0 coins** (any underlying action with its own coin price — such as following beyond 10 companies — bills atomically inside its own domain module). |
| **A2** | **CV scope in chat** | Mentor proposes and commits **structured Master CV edits** (contact fields, summary, skills line, bullet edits/additions) via the canonical Master CV write seam (`prepare_structured_for_write` + new `baseline_upload` revision per `SE1`/`R-CV1`), plus offers a **1-tap `Replace Main CV` dropzone** inside the drawer. Job-specific AI CV tailoring stays in the existing **Tailor with Mentor** modal, reached via a 1-tap deep link card. |
| **A3** | **Memory & persistence (no transcript table)** | Keep `MYRO_MENTOR.md` Slice 4's no-transcript rule. **Live chat bubbles** persist across route changes in browser **`sessionStorage`** (keyed by `user_id`) via the App-Shell Mentor provider. **Durable aspirations, constraints, target companies, preferences, and career stories** continue writing automatically via `mentor_learn.learn_from_turn` into **"What Myro knows about you"** (`user_memory` / `PersonaCanvas`) and **"Dump your past"** (`career_stories`), while confirmed search targets write onto `user_profiles` via `targeting_write.apply`. **Zero DB migrations required.** |
| **A4** | **UI placement (Desktop + 375px Mobile)** | **Desktop:** `[◎ Myro Mentor]` Cast & Stamped `<Button>` (`10px` radius, `<MyroMark />`) in `AuthedTopStrip` (`.tm-topbar-right`, immediately left of `<NotificationBell />` and the account avatar), opening a **400px right slide-over drawer** so `/market`, `/cv`, or `/preparations` stays visible beside it. **375px Mobile:** compact `[◎ Mentor]` pill (≥44px tap target) in `MobileTopBar` right cluster, opening a **full-height responsive sheet** (zero collision with `MobileBottomNav` or `/preparations` Apply dock). **Contextual job trigger:** optional `[◎ Myro Mentor]` pill in Prep Room / Job headers that opens the same drawer pre-bound to `job_id`. |
| **A5** | **Track-2 unlock gate** | Unlock Track 2 (up to `MAX_TRACKS = 3`) in `job_tracks.can_open_another()` as soon as the user has a **baseline CV** (`has_baseline_cv: bool`), removing the `has_tailored_cv` barrier. Track 2 stays invisible on `/market` until the user explicitly opens one via Mentor or `/market`. |
| **A6** | **Living CV Catch-Up & Dual-Save** | Mentor actively eliminates stale-CV overwhelm via a 1-question-at-a-time `"catch_up"` guided interview (supporting promotions, new roles, tenure updates, STAR/XYZ bullets, and pasted rough/appraisal notes). Whenever a user confirms a new bullet, role, or project via `POST /mentor/commit` (`edit_master_cv`), the commit seam **automatically saves the raw narrative into "Dump your past" (`career_stories`) AND updates "What Myro knows about you" (`user_memory` / `PersonaCanvas` refresh)** in the same 1-tap commit. |
| **A7** | **Free deterministic opener (`$0` LLM)** | Opening the Mentor Drawer calls `GET /mentor/opener` (**0 coins, 0 LLM calls**), returning a deterministic CV freshness & gap summary plus up to 3 tailored starter chips. The `ENG8` charge (`50 coins / 10 turns`, or 1 press on a job pass) fires **only when the user taps a starter chip or sends message #1** to `POST /mentor/converse`. |

### Non-negotiable invariants (never break)
- **Bounded tool-router, never an open ReAct loop ([ADR-0015](../docs/adr/0015-myro-bounded-tool-router.md)):** One LLM call per user turn returning `{ reply, proposals[] }`. No multi-step autonomous loops, no unbounded tool calls.
- **Propose-only; never write silently ([MYRO_MENTOR.md](MYRO_MENTOR.md) Locks 3 & 5):** `POST /mentor/converse` NEVER mutates `user_profiles`, `followed_companies`, `job_tracks`, or `cv_versions`. Only an explicit user tap on a Proposal Card calls `POST /mentor/commit`.
- **Single source of truth for writes:** `POST /mentor/commit` delegates 100% to existing canonical write seams (`targeting_write.apply`, `followed_companies`, `job_tracks`, Master CV structured write). Zero duplicated SQL/business logic.
- **No PII leaks & no empty CVs:** `mentor.context()` never sends raw CV contact PII to external LLMs unnecessarily (keep contact edit proposals scoped to user-stated values), and Master CV commits pass through `prepare_structured_for_write` (`R-CV1`).

---

## 3. Deepened Module Architecture

### 3.1 `mentor.py` — Deep Journey-Aware Conversation Module & `$0`-LLM Opener
**Files:** `backend/app/services/mentor.py`, `backend/app/services/intent_chat_service.py`, `backend/app/routers/mentor.py`

1. **Unified journey context (`mentor.context(db, user_id, turn_text, *, job_id=None)`):**
   Run independent reads concurrently (`run_concurrently`, fail-soft on every secondary leg so a recall hiccup never breaks chat):
   - `user_profiles` (current `target_role_titles`, `target_roles`, `target_locations`, `target_seniority`, `deal_breakers`, `years_experience`, `coin_balance`)
   - `followed_companies` (list of currently followed company names + count)
   - `job_tracks` (`tracks_for(...)` + `can_open_another(...)`)
   - Active Master CV snapshot (`latest_baseline`: non-PII structure summary — role count, company/title/dates list, missing contact field flags `missing_email`/`missing_phone`/`missing_linkedin`, summary snippet, skills count, `created_at`)
   - **Deterministic CV Freshness & Catch-Up Diagnostic (`mentor.freshness_signals(...)`, `$0` LLM):**
     - `cv_age_months`: whole months since `latest_baseline.created_at`
     - `stale_cv`: `cv_age_months >= 3` (90 days)
     - `current_role_drift`: whether top experience row is marked `Present`/`Current` on a baseline ≥ 3 months old (includes top company + role name for a warm opener)
     - `missing_contact_fields`: subset of `["email", "phone", "linkedin"]` empty on `latest_baseline`
     - `unpromoted_stories_count`: count of active `career_stories` ("Dump your past") not yet reflected on `latest_baseline`
     - `pivot_proof_gap`: true when no distinctive word of `target_role_titles` appears in any section of the Master CV (corrected 2026-12-23: "target changed after the CV" was dropped, because onboarding confirms the direction minutes after the upload, so it was true of 192 people and 181 of them had only finished signing up)
   - Semantic `user_memory` facts (`k=5`) + `career_stories` (`k=3`)
   - Optional active job summary when `job_id` is passed (`job_title`, `company_name`, `location`, `match_score`, whether a tailored CV exists)

2. **`GET /mentor/opener` (0 coins, `$0` LLM, fast deterministic read):**
   Called when the user opens `MentorDrawer` (or to render the subtle 90-day stale-CV dot on `[◎ Myro Mentor]`). Returns:
   - `headline` (1 calm line grounded in their real state — e.g. *"Your CV is 7 months old (Capgemini). Spend 2 minutes catching up what you shipped recently?"*)
   - `stale_cv: bool` (drives the subtle dot, dismissible for 30 days in `localStorage`)
   - `chips[]` (at most 3 tailored, zero-overwhelm starter chips; tapping a chip sends its prompt to `POST /mentor/converse` and starts the `ENG8` 10-turn pass):
     - `Catch up my CV (2 min)` *(when `stale_cv` or `current_role_drift`)*
     - `Bridge my CV to {primary_target_role}` *(when `pivot_proof_gap`)*
     - `Fix missing CV details` *(when `missing_contact_fields` non-empty)*
     - Fallback / general chips: `Update my target roles & cities`, `Review my followed companies`, `Open a 2nd job search track`

3. **Guided Living-CV Catch-Up mode (`mode="catch_up"` inside `intent_chat_service.py`):**
   - Asks **at most ONE focused, low-effort question per turn** (never a form or list of questions).
   - Accepts messy brain-dumps, rough voice-to-text paragraphs, or pasted appraisal self-reviews.
   - Uses `mentor_grounding` (STAR/XYZ rules) and **strict ADR-0016 no-fabrication**: if a user shares a win without a scale/metric, Mentor asks *one* optional follow-up (*"Roughly what scale or outcome — or say 'skip number' and I'll keep it clean"*) before emitting any metric.

4. **Typed `MentorActionProposal` discriminated union (returned by `POST /mentor/converse`):**
   Keep backward compatibility with `proposed_diff` for `preflight` (`extract=True`), and add `action_proposals: list[MentorActionProposal]` across ALL surfaces (`market`, `cv`, `skills`, `prep`, `job_intent`):

   ```ts
   type MentorActionProposal =
     | {
         id: string
         kind: "update_targets"
         title: string          // e.g. "Add Bengaluru & Supply Chain roles"
         summary: string        // 1-line before → after preview
         payload: {
           add_roles?: string[]
           remove_roles?: string[]
           locations?: string[]
           seniority?: "intern" | "entry" | "mid" | "senior" | "lead" | "executive" | null
           work_mode?: "remote" | "hybrid" | "onsite" | null
           deal_breakers?: string[]
         }
       }
     | {
         id: string
         kind: "follow_companies"
         title: string          // e.g. "Follow 4 companies, unfollow 2"
         summary: string
         payload: {
           follow: string[]
           unfollow: string[]
         }
       }
     | {
         id: string
         kind: "manage_track"
         title: string          // e.g. "Open Track 2: Bengaluru Fulfilment Ops"
         summary: string
         payload: {
           action: "open" | "rename" | "close"
           track_id?: number | null
           label?: string
           role_titles?: string[]
         }
       }
     | {
         id: string
         kind: "edit_master_cv"
         title: string          // e.g. "Add recent Capgemini project bullet & update tenure"
         summary: string
         payload: {
           contact?: Partial<{ name: string; title: string; email: string; phone: string; location: string; linkedin: string }>
           summary?: string
           skills_line?: string
           role_update?: {
             company: string
             old_role: string
             new_role?: string
             new_dates?: string
             new_location?: string
           }
           add_role?: {
             company: string
             role: string
             dates: string
             location?: string
             bullets: string[]
           }
           bullet_edit?: {
             company: string
             role: string
             old_text?: string   // omit to append a new bullet
             new_text: string
           }
           /** Raw user context captured during catch-up; when present on bullet/role additions,
            *  POST /mentor/commit auto-saves a Career Story ("Dump your past") and refreshes
            *  "What Myro knows about you" (Decision A6). */
           story_context?: {
             title: string
             narrative: string
             result?: string
           }
         }
       }
     | {
         id: string
         kind: "ui_action"
         title: string          // e.g. "Upload updated Master CV", "Drop appraisal notes", or "Tailor CV for Asian Paints"
         summary: string
         payload: {
           action: "open_replace_cv" | "open_dump_past" | "open_tailor" | "open_prep" | "open_companies"
           job_id?: string | null
           href?: string | null
         }
       }
   ```

   **Validation guard (server-side, deterministic):**
   - Drop any proposal with empty/no-op payload before returning.
   - Drop `manage_track(action="open")` if `can_open_another()` is currently `False` (never render a dead button).
   - Drop `edit_master_cv` if the user has no baseline CV yet (substitute `ui_action("open_replace_cv")` instead).
   - Cap to at most **3 proposals per turn** so the drawer stays crisp and tap-driven.

### 3.2 `POST /mentor/commit` — Single Proposal-Commit Seam
**Files:** `backend/app/services/mentor_commit.py`, `backend/app/routers/mentor.py`

One endpoint (`POST /mentor/commit`, token-scoped via `get_principal` + `get_user_db`) executes a confirmed `MentorActionProposal` by delegating strictly to the canonical domain module:

| Proposal `kind` | Canonical Domain Module Called | Invalidated Frontend Scopes |
|---|---|---|
| `update_targets` | `targeting_write.apply(users_repo, user_id, patch)` + enqueue `title_filter` / match refresh where required | `["profile", "market", "tracks"]` |
| `follow_companies` | `followed_companies.unfollow_company(...)` first (freeing slots before adding!), then `followed_companies.follow_company(...)` for each item — returning exact per-company results + `new_coin_balance` | `["followedCompanies", "market", "coins"]` |
| `manage_track` | `JobTracksRepository` + `job_tracks` (`can_open_another` re-checked server-side!) + `title_filter.enqueue_draft(...)` | `["tracks", "market"]` |
| `edit_master_cv` | Load `latest_baseline` → apply surgical patch (`contact`, `summary`, `skills_line`, `role_update`, `add_role`, `bullet_edit`) → validate with `prepare_structured_for_write` (`R-CV1`) → persist new `baseline_upload` row via `CVVersionsRepository` (preserving `SE1` immutability) + enqueue skill/score recompute. **Dual-save (A6):** whenever `story_context` (or a new role/bullet) is committed, also write the raw narrative into `career_stories` ("Dump your past" via `CareerReservoirRepository`) and trigger durable memory / `PersonaCanvas` refresh ("What Myro knows about you") off-path. | `["cvVersions", "cvStructured", "scores", "careerReservoirProfile", "userMemory", "personaCanvas"]` |

Response shape:
```json
{
  "applied": true,
  "summary": "Following Amazon, Asian Paints, Meesho (unfollowed Spotify, Netflix).",
  "new_coin_balance": 2700,
  "invalidated_scopes": ["followedCompanies", "market", "coins"],
  "warnings": []
}
```
Notice why unfollow runs **before** follow in `follow_companies`: if a user swaps 6 stale follows for 6 new follows (like Namitha), freeing the 6 slots first ensures they stay within the 10-free-follow window and pay 0 coins!

### 3.3 App-Shell Mentor Drawer (`MentorDrawerProvider` + `MentorDrawer`)
**Files:**
- `frontend/lib/mentor/mentor-store.ts` — lightweight client context / Zustand store backed by `sessionStorage` (`myro_mentor_session_v1:<userId>`), holding `{ open, surface, jobId, messages, pendingProposals, committedIds, dismissedIds }` + helpers `openMentor({ surface?, jobId?, seedPrompt? })`, `closeMentor()`, `resetSession()`.
- `frontend/components/myro/mentor-drawer.tsx` + `mentor-drawer.css` — the single Mentor UI across desktop (400px right slide-over drawer) and 375px mobile (full-height responsive sheet, `100dvh`, safe-area padding, zero bottom-nav overlap). Loads `GET /mentor/opener` for **0 coins** on open, renders the personalized CV-freshness / gap opener + up to 3 starter chips, shows transparent `ENG8` pricing (`50 coins · 10 turns`) before first message, and supports both pasting messy appraisal/project notes and dropping a file (`Replace Main CV` or `Dump your past` via `POST /cv/reservoir/ingest`).
- `frontend/components/myro/mentor-proposal-card.tsx` — renders 1-tap **Apply** / **Dismiss** cards for all 5 proposal kinds (including role/promotion additions and a subtle `"Also saved to Dump your past & What Myro knows about you"` confirmation line on Master CV commits), inline `Replace Main CV` / `Dump your past` dropzone (reusing `cv-upload-step.tsx` / reservoir upload — zero duplicate upload code), and clean Applied / Error states (including `insufficient_coins` recovery CTA).
- `frontend/components/shell/authed-top-strip.tsx` — add `[◎ Myro Mentor]` `<Button>` in `.tm-topbar-right` immediately left of `<NotificationBell />` (matching Shivam's reference screenshot), with a subtle dismissible dot when `stale_cv` is true (`>= 90` days).
- `frontend/mobile/shell.tsx` — add compact `[◎ Mentor]` pill (≥44px target) in `MobileTopBar` right cluster beside `<NotificationBell />`.
- `frontend/components/preparations/prep-room.tsx` (and job detail header) — add contextual `[◎ Myro Mentor]` button that calls `openMentor({ surface: "prep", jobId })`.
- `frontend/components/cv/builder/memory-panel.tsx` — **delete on the way past**: replace the buried duplicate `<MyroChat />` block with a clean button opening the unified `MentorDrawer` (and remove unused standalone `<MyroChat />` if no other caller remains!).

### 3.4 `job_tracks` Gate Update
**Files:** `backend/app/services/job_tracks.py`, `backend/app/routers/job_tracks.py`, `backend/app/routers/preflight.py`, `frontend/lib/hooks/use-tracks.ts`, `frontend/components/market/jobs-tab.tsx`

- Change `job_tracks.can_open_another(existing, *, has_baseline_cv: bool)` so Track 2–3 (`MAX_TRACKS = 3`) unlock as soon as the user has uploaded a baseline CV (`cv_repo.latest_baseline(user_id) is not None`).
- Keep Track 2 completely invisible on `/market` for single-track users (`tracks.length <= 1`), while letting users open Track 2 from either Mentor chat (`manage_track`) or a subtle `"+ Second search"` link in `/market`'s track bar once they have a CV.

---

## 4. Phased Intern Execution Plan (4 Small, Reviewable PRs)

Per [CLAUDE.md](../CLAUDE.md): intern works on short-lived `intern/<topic>` branches, opens one PR per slice, **never pushes `main`**, and **never applies Supabase migrations** (this entire spec requires **zero migrations**).

| Slice | Branch | Scope | Tests & Proof Required |
|---|---|---|---|
| **MA1** | `intern/mentor-tracks-and-context` | (1) Update `job_tracks.can_open_another` from `has_tailored_cv` → `has_baseline_cv` across router/preflight/tests. (2) Enrich `mentor.context()` with concurrent fail-soft reads of profile, followed companies, tracks, baseline CV summary/gaps, deterministic **CV Freshness & Catch-Up Diagnostic** (`cv_age_months`, `stale_cv`, `current_role_drift`, `missing_contact_fields`, `unpromoted_stories_count`, `pivot_proof_gap`), and optional `job_id`. (3) Add `$0`-LLM, 0-coin `GET /mentor/opener` endpoint returning the personalized headline + up to 3 starter chips. | Backend pytest: `test_job_tracks*.py`, `test_mentor.py` (using `InMemorySupabase` where touching stubs; verify fail-soft when memory/CV missing and 0-coin / 0-LLM opener contract). |
| **MA2** | `intern/mentor-proposals-and-commit` | (1) Extend `mentor.converse()` + `intent_chat_service.py` with `"catch_up"` 1-question-at-a-time guided interview mode (ADR-0016 strict metric honesty, accepts pasted appraisal notes) and bounded `action_proposals[]` (`update_targets`, `follow_companies`, `manage_track`, `edit_master_cv` incl. `role_update`/`add_role`/`bullet_edit`/`story_context`, `ui_action`, max 3/turn, server-validated). (2) Add `backend/app/services/mentor_commit.py` + `POST /mentor/commit` delegating to canonical modules (unfollow-before-follow, `targeting_write.apply`, `job_tracks`, `prepare_structured_for_write` Master CV revision + **A6 dual-save into `career_stories` & `user_memory` / `PersonaCanvas` refresh**). | Backend pytest: full interface tests for all 5 proposal kinds, propose-only invariant (`converse` never writes), dual-save into `career_stories` + memory refresh, commit atomicity/rollback, `ENG8` coin pricing unchanged, `ruff` clean. |
| **MA3** | `intern/mentor-shell-drawer` | (1) Build `mentor-store.ts` (`sessionStorage`), `MentorDrawer` (400px desktop right drawer + 375px full-height mobile sheet) loading free `GET /mentor/opener` with 3 smart starter chips (charging `ENG8` only on chip tap / message #1), top-bar `[◎ Myro Mentor]` trigger in `AuthedTopStrip` (with 90-day stale-CV dot, dismissible 30d) + `MobileTopBar`, and contextual `[◎ Myro Mentor]` trigger in Prep Room header. (2) Replace buried `MemoryPanel` `<MyroChat />` with drawer trigger (delete dead code). | Frontend unit tests (`mentor-store`, free opener before charge, drawer open/close/route persistence) + **desktop (`1280×800`, light + dark) and mobile (`375×812`, light + dark) screenshots** proving zero overflow/nav collision + all 6 gates. |
| **MA4** | `intern/mentor-proposal-cards-e2e` | (1) Build `MentorProposalCard` for all 5 kinds (before/after preview, 1-tap Apply/Dismiss, inline `Replace Main CV` & `Dump your past` dropzone/paste flow, deep-link Tailor/Prep buttons, `"Also saved to Dump your past & What Myro knows about you"` badge, React Query cache invalidation across `tracks`, `followedCompanies`, `userProfile`, `cvVersions`, `careerReservoirProfile`, `userMemory`, `personaCanvas`, `marketFeed` + coin balance sync). (2) Wire `/market` multi-track visibility once Track 2 is opened via Mentor. | Frontend unit tests for card commit/dismiss/error states + **desktop & 375px live QA walkthrough screenshots** (Living CV Catch-Up bullet/role add, target updates, follow swaps, Track 2 creation) + all 6 gates + `BACKLOG.md` updated in same commit. |

---

## 5. Verification Checklist (Every PR Must Pass)

1. `backend/.venv/bin/pytest backend/tests && backend/.venv/bin/ruff check <your files>`
2. `cd frontend && npx tsc --noEmit && npm run lint && npm test`
3. `cd frontend && npm run check:ui-drift && npm run build && npm run check:reach`
4. **UI/UX Proof (MA3 & MA4):** Desktop (`1280×800`) + Mobile (`375×812`) screenshots in both light & dark mode using the QA account (never touch real user accounts on shared Supabase DB).
5. **Anti-Slop & Design Law ([ANTI_SLOP.md](ANTI_SLOP.md), `L5`):** Cast & Stamped `<Button>` (`10px` radius, `font-semibold`), zero raw `<button>` drift (`rawButtonElement` ratchet must not rise), design over words, ≥44px mobile tap targets.
