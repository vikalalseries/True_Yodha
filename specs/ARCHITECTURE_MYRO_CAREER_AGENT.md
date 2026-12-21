# Architecture #79 — Myro Career Agent Chatbot (Unified In-App Mentor)

> **Status:** Locked architecture (Shivam, 2026-12-21) · Ready for end-to-end intern execution on `intern/<topic>` PRs (`MA1`–`MA4`).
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

### Non-negotiable invariants (never break)
- **Bounded tool-router, never an open ReAct loop ([ADR-0015](../docs/adr/0015-myro-bounded-tool-router.md)):** One LLM call per user turn returning `{ reply, proposals[] }`. No multi-step autonomous loops, no unbounded tool calls.
- **Propose-only; never write silently ([MYRO_MENTOR.md](MYRO_MENTOR.md) Locks 3 & 5):** `POST /mentor/converse` NEVER mutates `user_profiles`, `followed_companies`, `job_tracks`, or `cv_versions`. Only an explicit user tap on a Proposal Card calls `POST /mentor/commit`.
- **Single source of truth for writes:** `POST /mentor/commit` delegates 100% to existing canonical write seams (`targeting_write.apply`, `followed_companies`, `job_tracks`, Master CV structured write). Zero duplicated SQL/business logic.
- **No PII leaks & no empty CVs:** `mentor.context()` never sends raw CV contact PII to external LLMs unnecessarily (keep contact edit proposals scoped to user-stated values), and Master CV commits pass through `prepare_structured_for_write` (`R-CV1`).

---

## 3. Deepened Module Architecture

### 3.1 `mentor.py` — Deep Journey-Aware Conversation Module
**Files:** `backend/app/services/mentor.py`, `backend/app/services/intent_chat_service.py`, `backend/app/routers/mentor.py`

1. **Unified journey context (`mentor.context(db, user_id, turn_text, *, job_id=None)`):**
   Run independent reads concurrently (`run_concurrently`, fail-soft on every secondary leg so a recall hiccup never breaks chat):
   - `user_profiles` (current `target_role_titles`, `target_roles`, `target_locations`, `target_seniority`, `deal_breakers`, `years_experience`, `coin_balance`)
   - `followed_companies` (list of currently followed company names + count)
   - `job_tracks` (`tracks_for(...)` + `can_open_another(...)`)
   - Active Master CV snapshot (`latest_baseline`: non-PII structure summary — role count, company/title list, missing contact field flags `missing_email`/`missing_phone`/`missing_linkedin`, summary snippet, skills count)
   - Semantic `user_memory` facts (`k=5`) + `career_stories` (`k=3`)
   - Optional active job summary when `job_id` is passed (`job_title`, `company_name`, `location`, `match_score`, whether a tailored CV exists)

2. **Typed `MentorActionProposal` discriminated union (returned by `POST /mentor/converse`):**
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
         title: string          // e.g. "Update email & summary on Master CV"
         summary: string
         payload: {
           contact?: Partial<{ name: string; title: string; email: string; phone: string; location: string; linkedin: string }>
           summary?: string
           skills_line?: string
           bullet_edit?: {
             company: string
             role: string
             old_text?: string   // omit to append a new bullet
             new_text: string
           }
         }
       }
     | {
         id: string
         kind: "ui_action"
         title: string          // e.g. "Upload updated Master CV" or "Tailor CV for Asian Paints"
         summary: string
         payload: {
           action: "open_replace_cv" | "open_tailor" | "open_prep" | "open_companies"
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
| `edit_master_cv` | Load `latest_baseline` → apply surgical patch → validate with `prepare_structured_for_write` (`R-CV1`) → persist new `baseline_upload` row via `CVVersionsRepository` (preserving `SE1` immutability) + enqueue skill/score recompute | `["cvVersions", "cvStructured", "scores"]` |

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
- `frontend/components/myro/mentor-drawer.tsx` + `mentor-drawer.css` — the single Mentor UI across desktop (400px right slide-over drawer) and 375px mobile (full-height responsive sheet, `100dvh`, safe-area padding, zero bottom-nav overlap).
- `frontend/components/myro/mentor-proposal-card.tsx` — renders 1-tap **Apply** / **Dismiss** cards for all 5 proposal kinds, inline `Replace Main CV` dropzone (reusing `cv-upload-step.tsx` / upload hook — zero duplicate upload code), and clean Applied / Error states (including `insufficient_coins` recovery CTA).
- `frontend/components/shell/authed-top-strip.tsx` — add `[◎ Myro Mentor]` `<Button>` in `.tm-topbar-right` immediately left of `<NotificationBell />` (matching Shivam's reference screenshot).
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
| **MA1** | `intern/mentor-tracks-and-context` | (1) Update `job_tracks.can_open_another` from `has_tailored_cv` → `has_baseline_cv` across router/preflight/tests. (2) Enrich `mentor.context()` with concurrent fail-soft reads of profile, followed companies, tracks, baseline CV summary/gaps, and optional `job_id`. | Backend pytest: `test_job_tracks*.py`, `test_mentor.py` (using `InMemorySupabase` where touching stubs; verify fail-soft when memory/CV missing). |
| **MA2** | `intern/mentor-proposals-and-commit` | (1) Extend `mentor.converse()` + `intent_chat_service.py` to emit bounded `action_proposals[]` (`update_targets`, `follow_companies`, `manage_track`, `edit_master_cv`, `ui_action`, max 3/turn, server-validated). (2) Add `backend/app/services/mentor_commit.py` + `POST /mentor/commit` delegating to canonical modules (unfollow-before-follow, `targeting_write.apply`, `job_tracks`, `prepare_structured_for_write` Master CV revision). | Backend pytest: full interface tests for all 5 proposal kinds, propose-only invariant (`converse` never writes), commit atomicity/rollback, `ENG8` coin pricing unchanged, `ruff` clean. |
| **MA3** | `intern/mentor-shell-drawer` | (1) Build `mentor-store.ts` (`sessionStorage`), `MentorDrawer` (400px desktop right drawer + 375px full-height mobile sheet), top-bar `[◎ Myro Mentor]` trigger in `AuthedTopStrip` + `MobileTopBar`, and contextual `[◎ Myro Mentor]` trigger in Prep Room header. (2) Replace buried `MemoryPanel` `<MyroChat />` with drawer trigger (delete dead code). | Frontend unit tests (`mentor-store`, drawer open/close/route persistence) + **desktop (`1280×800`, light + dark) and mobile (`375×812`, light + dark) screenshots** proving zero overflow/nav collision + all 6 gates. |
| **MA4** | `intern/mentor-proposal-cards-e2e` | (1) Build `MentorProposalCard` for all 5 kinds (before/after preview, 1-tap Apply/Dismiss, inline `Replace Main CV` dropzone, deep-link Tailor/Prep buttons, React Query cache invalidation + coin balance sync). (2) Wire `/market` multi-track visibility once Track 2 is opened via Mentor. | Frontend unit tests for card commit/dismiss/error states + **desktop & 375px live QA walkthrough screenshots** (updating targets, swapping follows, opening Track 2, editing Master CV contact) + all 6 gates + `BACKLOG.md` updated in same commit. |

---

## 5. Verification Checklist (Every PR Must Pass)

1. `backend/.venv/bin/pytest backend/tests && backend/.venv/bin/ruff check <your files>`
2. `cd frontend && npx tsc --noEmit && npm run lint && npm test`
3. `cd frontend && npm run check:ui-drift && npm run build && npm run check:reach`
4. **UI/UX Proof (MA3 & MA4):** Desktop (`1280×800`) + Mobile (`375×812`) screenshots in both light & dark mode using the QA account (never touch real user accounts on shared Supabase DB).
5. **Anti-Slop & Design Law ([ANTI_SLOP.md](ANTI_SLOP.md), `L5`):** Cast & Stamped `<Button>` (`10px` radius, `font-semibold`), zero raw `<button>` drift (`rawButtonElement` ratchet must not rise), design over words, ≥44px mobile tap targets.
