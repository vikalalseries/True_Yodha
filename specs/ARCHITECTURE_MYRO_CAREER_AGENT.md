# Architecture #79 — Myro Mentor (Core-Loop & Retention Career Agent)

> **Status:** Live on `main` (updated 2026-12-24). Conversation and daily coaching run in the standalone `/career-agent` Railway service inside `True_Yodha` (zero DB key; calls `api.himyro.com` with the user's own bearer token per [career-agent ADRs](../career-agent/docs/adr/)). `True_Yodha` owns the hardened token-scoped write seam (`POST /mentor/commit`) and the app-wide panel (`MentorPanel` + `useMentorStore`). Legacy `POST /mentor/converse`, `GET /mentor/opener`, `services/mentor.py`, `services/mentor_journey.py`, `intent_chat_service.py`, `SayBand`, and `UiActionCard` are retired and deleted.
>
> **Cockpit:** [CLAUDE.md](../CLAUDE.md) · **Domain vocabulary:** [CONTEXT.md](../CONTEXT.md) · [career-agent/CONTEXT.md](../career-agent/CONTEXT.md) · **Core-loop button rules:** [ARCHITECTURE_ONE_MAIN_BUTTON.md](ARCHITECTURE_ONE_MAIN_BUTTON.md) · **Decisions:** [DECISIONS.md](../DECISIONS.md) (`SE1`, `OQ2`, `CVJT1`).

---

## 1. Purpose

Myro Mentor exists to move a signed-in person through Myro's core loop and bring them back to complete it:

```text
Upload CV -> Set targets & run search -> Save jobs -> Tailor CV -> Apply on company page -> Prepare (1 Evidence · 2 Skill quizzes · 3 Rehearsal · 4 Day-of brief) -> Repeat
```

Two jobs, one panel:
1. **Core-loop guidance (`POST /ask`):** reads live Myro state, tells the person honestly where they stand and what is next, and puts **2–3 concrete 1-tap options** beneath every reply (primary move first, quiet alternatives beside it — matching Job Cards, CV, and Preparation).
2. **Daily interview rehearsal (`GET /today`, `POST /practice`):** one free, no-LLM-cost-to-load question from a real job they saved, marked across four rubrics, scheduled back when due, and wired back into Step 3 (`PUT /preparations/{job_id}/rehearsal`) and Step 1 (`POST /cv/jd-coverage/answer`).

---

## 2. Live Architecture & Seams

### 2.1 `/career-agent` (Standalone Python Service, Zero DB Access)
- **`myro.py`** — reads Myro's live API with the user's own token, stripping contact PII:
  - `/users/me`, `/memory`, `/tracks`, `/users/me/following/companies`, `/cv/structured`
  - `/jobs/feed` (`source_url`, `listing_venue`, `listing_confidence`, verdict/fit) and `/jobs/door`
  - `/preparations/ladder` + `/jobs/applications` (`stage`, `has_tailored_cv`, `cv_version`, `source_url`, `listing_venue`, `listing_confidence`, `interview_on`, `steps[0..3]`, `current_step`, drillable `skills[]` with `key` + `has_drill`)
  - `/career-skill-path` (target-role drillable `skills[]` with `key` + `has_drill`)
  - `/cv/jd-coverage`, `/jobs/{id}/skill-gap`, `/jobs/{id}/description`, `/jobs/{id}/liveness`
- **`desk.py`** — the single deep module owning lookups, honesty guards (every number in prose must exist in evidence; raw `source_url` is kept on the desk for `apply_job` cards and withheld from LLM prose), and the **Core-Loop Next-Step & Multi-Option Engine**:
  - `describe_journey()` + `describe_room()` hand the model one canonical snapshot separating **CV tailoring / apply readiness** from **4-step interview-prep progress** (`prep_room_progress` is never called "CV readiness").
  - `room_next_move()` mirrors `STAGE_MOVE` (`frontend/lib/jobs/stage-move.ts`) and `roomMove` (`frontend/components/preparations/prep-actions-model.ts`):
    - No CV -> Upload CV (`/onboarding`) + Browse live jobs (`/market`)
    - No target roles -> Set target roles (`/onboarding`) + `run_search` + Open Jobs
    - No live rooms -> Open Jobs + `run_search` + target-role skill quiz / interview question
    - Unsaved job -> Save + Tailor CV + Apply
    - Saved, no tailored CV -> Tailor CV (primary) + Apply (`apply_job`) + top Skill Quiz / Prep room — **never blocks direct apply**; when the user asks to apply directly, `apply_job` moves to primary immediately
    - Saved, tailored CV ready -> Apply (`apply_job`, primary) + Open tailored CV + top Skill Quiz / Prep room
    - Applied / Interviewing -> Step 1 `Add evidence` (`/preparations/{id}?step=1`), Step 2 `Quiz: {skill} L{n}` (`/preparations/{id}?step=2&skill={key}`), Step 3 `Practise a question` (job-scoped `practise`), Step 4 `Get brief` (`/preparations/{id}?step=4`), or All clear -> `Find next job` + `run_search`
  - `Desk.buttons()` guarantees 2–3 relevant options (up to `MAX_CARDS = 3`, one `primary: true` lead button) even when the live model skips `suggest`, and prevents direct-apply or skill-quiz asks from falling back to a lone `Practise a question` button.
- **`intent.py`** — what the person just said, read by rule ([ADR 0005](../career-agent/docs/adr/0005-what-they-say-decides-the-button.md)): applied, interviewing and the day, rejected, offer, a new search, their CV. `Desk.hear()` settles the job meant and its button before the model writes: `set_stage` -> `PUT /jobs/applications/{id}` (door `mentor`) + `PUT …/interview`.
- **Which job:** their words, then the job on screen, then the answer, then earlier turns. Two at one company that cannot be told apart get a button each. A named company Myro has no saved job for is searched on its own (`/jobs/door?company=`, `search_company_jobs`), never answered with another company's job.
- **CV ready** means *this job's* CV was changed for it (`tailored_version` on `/jobs/applications`). A copy nobody touched is not a tailored CV (47 of 64 were, 2026-12-24).
- **`agent.py`** — bounded read loop (at most 4 model calls, 8 lookups, plus one forced call for a search change or a catch-up line), prompt aligned to the core loop and non-blocking apply behavior. **Catch-up** asks one question at a time and turns each answer into an `edit_master_cv` button.
- **`coach.py` + `journal.py`** — spaced-repetition daily interview question coach (SQLite journal on `/data` storing marks/due dates only — never answer text). `GET /due` is true until today's question is answered, first-timers included.
- **`server.py`** — `GET /due`, `GET /today`, `POST /practice`, `POST /ask`, `POST /tap`, `GET /scoreboard`, `GET /health`. Open to everyone signed in (`AGENT_OPEN_TO=everyone`; switchable to `paid`), daily limit 30 uses (`AGENT_DAILY_USES`), 0 coins per chat message.

### 2.2 `True_Yodha` Backend (`POST /mentor/commit`)
- **`backend/app/routers/mentor.py`**, **`backend/app/services/mentor_commit.py`**, **`backend/app/services/mentor_proposals.py`**, **`backend/app/services/mentor_cv_edit.py`**
- Single token-scoped write seam (`get_principal` + `get_user_db`, `OQ2`, 0 coins) executing only the four confirmed write cards:
  - `update_targets` -> `targeting_write.apply` + `preflight_orders` reconciliation
  - `follow_companies` -> `followed_companies` (unfollow before follow to preserve free slots)
  - `manage_track` -> `job_tracks` (`can_open_another` unlocked on `has_baseline_cv`)
  - `edit_master_cv` -> immutable `baseline_upload` revision (`SE1`) + dual-save into `career_stories` ("Dump your past") and `user_memory` / `PersonaCanvas`
- Navigation, apply, and skill-quiz actions never cross `/mentor/commit`; they run directly in the browser via canonical frontend seams.

### 2.3 `True_Yodha` Frontend (`MentorPanel` + `useMentorStore`)
- **`frontend/lib/mentor.ts`** — typed `MentorCard` discriminated union (`apply_job`, `open`, `practise`, `run_search`, `save_job`, `set_stage`, `follow_company`, `remember`, `save_story`, `update_targets`, `manage_track`, `edit_master_cv`) + `jobInView()`.
- **`frontend/store/mentorStore.ts`** — app-wide thread persisted per user in `sessionStorage` (no server transcript); the panel opens at once and brings today's question first without locking the box (`bringToday`); every open is counted (`mentor_opened`, surface `panel` or `search`); job-scoped `nextQuestion(token, another, jobId?)`, and React Query cache invalidation (`refreshKeysFor`).
- **`frontend/components/myro/mentor-panel.tsx`** — desktop floating panel (top-bar door in `AuthedTopStrip`) and mobile full-height sheet (`MobileBottomNav` tab):
  - Renders `primary` card with Cast & Stamped `<Button variant="solid">` and secondary options with `variant="neutral"`.
  - Renders `apply_job` through the canonical **`useApplyCapture` + `ApplyCapturePrompt` + `applyLinkAttrs`** seam (liveness guard, `POST /jobs/{id}/apply-intents`, hosted vs external link, and "Did you submit?" capture updating `job_applications` and Preparation rooms).
  - Opens Step 2 Skill Quizzes via the canonical `/preparations/{job_id}?step=2&skill={key}` (`prepHref`) seam into `PrepRoom` / `RoleRoom` -> `LevelRows` -> `LevelPractice`.
  - Routes MYRO SEARCH `"Something off?"` chips straight into `useMentorStore.openWithPrompt`.

---

## 3. Non-Negotiable Invariants

1. **Propose, never write silently:** `POST /ask` never mutates Myro state. Every write requires an explicit tap (`POST /tap` -> `POST /mentor/commit` or canonical domain endpoint, or "Yes" on `ApplyCapturePrompt`).
2. **Grounded honesty:** every number in prose must exist in looked-up evidence; every card must reference a job, company, track, or drillable skill looked up on that turn; `prep_room_progress` is never mislabelled as CV readiness.
3. **Never block the core loop:** Mentor never gates applying behind interview rehearsal and never leaves a dead-end single button when the user has clear core-loop options.
4. **No double seams:** apply uses `useApplyCapture`; skill quizzes open Step 2 via `prepHref`; confirmed writes delegate to `mentor_commit.py`.
5. **No transcript table:** active conversation lives in browser `sessionStorage` only; durable facts go to `user_memory` / `career_stories`.

