# UI preview: feedback, one main button, and what to build

**Build guide #80, for the intern. Approved by Shivam, 2026-12-23.** The intern's
UI preview (`UI_PREVIEW_GITHUB.html`) is the plan for the frontend: keep building
from it. This guide is our feedback on it. Where the two differ, this guide wins.

**Open `UI_PREVIEW_GITHUB_v2.html` beside it** (Shivam sends it; never commit
either file, they hold personal contact details). It is the same preview with the
changes from sections 1 to 4. On Preparation, press each room on the right: every
room is a different state, so you can see every main button.

> **VERIFY IN CODE before building.** Paths are from `f8cf8c4c`. If something is
> already built, say so and stop. One slice = one `intern/<topic>` PR, six gates
> green, `BACKLOG.md` moved in the same PR.

## 1 · The rule

**One main button per screen, always at the top right.** On a phone it is a
full-width bar directly above the tabs. Every other button is quiet.

## 2 · What changes, page by page

| Page | Decision (Shivam, 2026-12-23) |
|---|---|
| **Jobs** | **Nothing.** The job card stays: Skip, Save, Tailor CV, Share. |
| **CV** | Page structure stays. Only the button's place is fixed (slice B). |
| **Preparation** | New layout (slice A). |

## 3 · Slice A: Preparation · `intern/prep-main-button`

### The main button follows the job

| Where the job is | Main button | It does |
|---|---|---|
| Saved, no CV for it | `Tailor CV` | `tailorHref(jobId)` |
| Saved, CV ready | `Apply at {company}` | today's apply link, then "Did you submit?" |
| Applied or interviewing, step 1 open | `Add evidence` | opens step 1 |
| … step 2 open | `Practice {skill} L{n}` | starts that drill in place |
| … step 3 open | `Rehearse` | opens step 3 |
| … step 4 open | `Get brief` | opens step 4; the card there still asks for the coins |
| All four clear, or closed | `Find next job` | `/market` |
| Target-role room | `Practice {top skill} L{n}`; none left: `Find jobs` | drill, or `/market` |

If a saved job has a CV but no apply link, skip to its next open step. The first
two rows are the rule Jobs already uses (`lib/jobs/stage-move.ts`, `STAGE_MOVE`):
use it, do not write a second one. Today the same saved job says "Tailor CV" on
Jobs and "Apply" on Preparation.

Write it as one pure function, `roomMove(...)`, in `prep-actions-model.ts`. It
replaces `jobApplyGuidance`. Both room types and both screen sizes read it.

### Header, left to right

Company mark · role title and company line · stage dropdown · **main button**

- It runs the full width of the page, above the rooms list, so the main button
  sits at the same point as on CV.
- The title truncates. It never pushes the buttons to a second line.
- The stage stays a dropdown (`StatusPicker`). The first preview drew it as a
  plain label, which would leave no way to change stage.
- The header's `Tailor CV` / `CV v18` button goes. "CV they have v3" in the
  company line already links there.
- While the stage is Interviewing, the company line also shows "Interview in 5
  days". That needs backend piece W1 (section 8), built in this same PR.

### Remove

- Both top cards: `UpskillLaneCard` ("Upskill next") and `JobApplyLaneCard`
  ("Ready to apply"), and `JobApplyBottomDock`. Delete the components, their CSS
  and their tests in the same PR.
- The filled button on the open or current step (`.prp-step.is-current
  .prp-step-cta`, `.is-open`, `[aria-expanded="true"]`). The tinted card still
  shows which step you are on.

### Keep, but move or quieten

- **"Did you submit?"** (`ApplyCapturePrompt`) moves directly under the header.
  Use one `useApplyCapture` for both the desktop button and the phone bar, so it
  asks once. This is how Myro counts applications: do not lose it.
- **Readiness ring** goes into the checklist band, as the preview draws it.
- **Live jobs in the target-role room** (`RoleApplyLaneCard`) move under the four
  steps, all buttons quiet.
- **₹199 offer** stays at the bottom, `variant="outline"` when `surface="room"`
  (`apply-pack-buy.tsx` passes no variant, and `Button` defaults to solid).
- **"Prep next up · Start"** in the preview's sidebar is quiet while you are on
  Preparation.

### Phone (375px)

- Main button: fixed bar above the tabs, 44px high, 12px side gaps.
- The open room comes first, the list of rooms after it. The first preview had
  the list and the courses above the room.
- The bar and the header's main button hide while a drill is running (the drill
  has its own button), and the bar hides while Mentor is open.

### Do not

- Do not lock steps. The first preview blocked step 4 until step 3 was clear; the
  live app lets people open any step, and the line reads "best after step 3".
- Do not set the button colour by hand. Use `<Button variant="solid">`, so it
  matches the main button on every other page in every theme.
- Do not edit `level-rows.tsx` or `level-practice.tsx` (see section 5).

## 4 · Slice B: CV · `intern/cv-button-right` *(Shipped 2026-12-24 in `cv-command-bar.tsx`, `library-view.css`, `library-master.tsx`, `tailored-cv-panel.tsx`.)*

Today "Edit" is top right on the Main CV, but a long job title on a tailored CV
pushes it to the left, under the title. The cause is `flex-wrap: wrap` on
`.tm-lib-command` (`library-view.css`).

- The title truncates; the buttons stay on its line, at the right.
- The main button is the last one: **Edit** on the Main CV, **Download** on a
  tailored CV, as in the preview. The other sits quiet on its left.
- Nothing else on the page moves: the CV list, the sheet, the three-step strip
  and the tailoring editor's header stay as they are.

## 5 · Core's half: built 2026-12-23

Every "Practice" button works. On 2026-12-23 only 43 of 637 skill rows in real
rooms had a drill; the rest answered "still filling" and a Close button.

- The first person to press Practice on a skill has its drill written, and it is
  kept for everyone. The row says "Building your L1 drill" and the quiz opens in
  place (`skill_drill.py`; about 6 seconds on the free models, not yet timed on
  the paid ones a real user gets).
- One model writes, a different one checks without seeing the answer key, and
  only fair questions with a single defensible answer are saved.
- Free, at most 5 new drills per person and 100 in total per day.
- "Request path" is gone, and so is the line that said a course "covers" a skill
  it did not match.
- A skill judged from stories (Leadership, Curiosity) says so and offers no quiz.
- Core owns `level-rows.tsx`, `level-practice.tsx`, `drill-wait.ts` and the backend.

**The join:** keep calling `startDrillNow(skillKey, level)`. It opens step 2 and
starts that drill, whether or not the drill exists yet.

## 6 · Order

1. Slice A, then slice B. Neither touches PR 392's files, and both work in
   today's page frame.
2. Mentor is built (Core, 2026-12-24): a button in the top bar and a phone tab,
   on every page. The Preparation header needs no Mentor button. Its phone panel
   covers the new bar.
3. Then the rest of the preview: the page frame (left menu, top search, sidebar,
   phone tabs) in one PR, then one PR per page. Section 7 is the checklist and
   section 8 says what each piece reads.
4. The five backend pieces in section 8 (W1 to W5) each go in the PR of the
   screen that shows them, never on their own.

## 7 · The rest of the preview, checked against the live app

### Change these as you build

| In the preview | Build it as | Why |
|---|---|---|
| Fit "4.3" out of 5 | today's 0–100 match | One match number everywhere (`MATCH1`) |
| Skills "4.5" with bars | the level held, L1–L5 | Levels are whole, and earned in drills |
| Green main buttons | `<Button variant="solid">` | One accent colour (BRAND.md) |
| "AI Assistant" | "Myro Mentor" | Its name in #79 |
| Small spaced capitals, code-style font | sentence case, the normal font | `check:ui-drift` fails on both for Jobs |
| Job opens as its own page | today's side panel, with the "Ready to apply" checklist inside | Jobs keeps its structure |
| Three Finlatics courses + "All 11" | all eleven, best match first | Decided in ONE_PREP §2.4 |

### Live today, missing from the preview: do not lose

- **Preparation:** the target-role room, "Skills your rooms ask for", the job
  description, Reach, notes, and "How it ended" for a closed job.
- **CV:** the three-step strip (Dump your past, Myro understands you, Tailor per
  job), the LinkedIn check and the ₹199 CV support card.
- **Jobs:** target-role chips, "Where these jobs come from" with the Chrome
  extension, and the undo after Skip.
- **Account menu:** the Myro Coins balance.

### New, and good to build as drawn

Left menu, top search, theme switch in the bar, Collections and Mentor as phone
tabs, the "Ready to apply" checklist, Undo and Redo on the CV, keyboard shortcuts.

## 8 · What every screen runs on

A screen ships with its data, or it does not ship. **Never draw a placeholder
number.** Checked in code and in the live database on 2026-12-23.

### Already live: call it, build no new backend

| On the screen | Read it from |
|---|---|
| Bell: New, In progress, badge, Mark all read | `GET /notifications`, `/notifications/unread-count`, `POST /notifications/read` |
| Settings: New matches, "Did you submit?" | `GET` and `PUT /notifications/prefs` |
| Settings: name, aiming for · delete account | `PUT /users/me/profile` · `DELETE /users/me` |
| Report a bug, feedback | `POST /feedback` |
| Top search: jobs · companies | `GET /jobs/search/global` · `/jobs/companies/search`. Match pages and the person's own CVs in the browser |
| Myro Score and rank | `GET /scores/me`; draw the rank with `BandPercentileLine` ("Top 30% of AI freshers" is not a group we rank) |
| Skills and levels | `GET /users/me/skills` |
| Companies you follow | `GET`, `POST`, `DELETE /users/me/following/companies` |
| Job list, match, pay, matched skills | `GET /jobs/feed` |
| Saved, Tailored, Applied and their counts | `GET /jobs/collections` (`stages`): the one source for every count |
| New roles since your last search | `new_jobs_count` on `GET /jobs/matches` |
| Skip, Hidden, Restore | `POST` and `DELETE /jobs/feed/{job_id}/skip`, `GET /jobs/feed/hidden` |
| Add a job by link | `POST /jobs/import/extract-url`, then `/jobs/import` |
| "Listing is live, checked 1h ago" | `GET /jobs/{job_id}/liveness`. It can answer `unknown`: say "Couldn't check" |
| Skill gaps on a job | `GET /jobs/{job_id}/skill-gap` |
| Companies hiring now, Intel cards | `GET /jobs/companies/pulse` (open roles, new this week, 30-point line) |
| Ghost Job Index · Hiring by Sector | `GET /public/ghost-index` · `/public/hiring-panel` |
| CV list, "v3, 2h ago" | `GET /cv/versions` |
| Main CV history and restore | `GET /cv/master/revisions`, `POST …/{revision_id}/restore` |
| Changes to review, Accept, Revert | `GET /cv/weave/{job_id}`, `POST /cv/weave/apply` (`use-weave-landing.ts`) |
| ATS check, Undo, Redo, Fit to one page, templates | already in the browser: `ats-checks.ts`, `paper-history.ts`, `trim-confirm.tsx`, `templates.ts` |
| Download PDF, DOCX | `POST /cv/export-pdf`, `/cv/export-docx` |
| Prep rooms, steps, levels, "Across all rooms" | `GET /preparations/ladder` |
| Practice | `startDrillNow` (section 5) |
| Rehearsal · day-of brief | `/preparations/{job_id}/rehearsal` · `/jobs/{job_id}/prep/brief` |
| Mentor reply, first screen | `career-agent` (`lib/mentor.ts`: `/today`, `/practice`, `/ask`, `/tap`) · confirmed writes via `POST /mentor/commit` |
| Today's missions | derived in `profile-surface.tsx`; keep that list |
| Applications in the last 26 weeks | count `applied_at` on `GET /jobs/applications` |

### Not there yet: five pieces to build

**You build both halves, backend and screen, in the same PR**, as you did for
MA1. Where there is a migration, write the file in `database/migrations/` and say
so at the top of the PR. Core applies it before merging; you never run it. Each
piece needs a backend test, and an empty state that shows nothing rather than a
zero.

**W1 · Interview date.** "Interview in 5 days". Goes with slice A. *(Shipped 2026-12-24: migration `20261224150000_job_applications_interview_on.sql`, `PUT /jobs/applications/{job_id}/interview`, `interviewDaysLine` sorting & editing).*

- Migration: `job_applications.interview_on date`, null allowed, no default.
- `PUT /jobs/applications/{job_id}/interview`, body
  `{"interview_on": "2026-12-28"}` or `null` to clear. Returns the usual
  `ApplicationResponse`, which gains `interview_on`. 404 if the person has no
  such application, 422 if the date is in the past.
- Give it its own route. The stage route (`PUT /jobs/applications/{job_id}`)
  stamps `response_at` on every call, so saving a date there would rewrite when
  the company replied.
- Ask once, when the person moves the stage to Interviewing: "When is it?", a
  date field, and Skip. After that the header line shows "Interview in 5 days"
  and pressing it edits the date.
- Show it only while the stage is Interviewing and the date is today or later.
- "Prep next up" in the sidebar picks the room with the nearest interview, else
  the most recent room with an open step.

**W2 · Weekly goal.** "Weekly goal 2 of 5". Goes with the page frame. *(Built 2026-12-24: migration `20261224160000_user_profiles_weekly_goal.sql`, `GET`/`PUT /users/me/weekly-goal` on IST Monday 00:00, `WeeklyGoalCard` in `/market` rail and mobile `/me`.)*

- It counts **applications sent this week**, the number Myro is run on.
- Migration: `user_profiles.weekly_goal smallint`, null allowed, 1 to 20.
- `GET /users/me/weekly-goal` returns `{"goal": 5, "done": 2, "week_start":
  "2026-12-21"}`. `PUT` takes `{"goal": 5}` or `null`.
- `done` counts `job_applications.applied_at` since Monday 00:00 India time, on
  the server. Do not reuse `last_monday()`: it uses the server's clock.
- No goal set: show "Set a weekly goal" with 3, 5 and 10. Never pick one for them.

**W3 · Skill demand across your matches.** Goes with the Jobs page. *(Shipped 2026-12-24 in `matching/published_list.py` + `MatchSkillGapAlert` in `gap-alert-strip.tsx`.)*

- No migration. Added `skill_demand: [{"skill", "jobs", "have"}]` to
  `JobFeedResponse`, top 8, counted in `matching/published_list.assemble`.
- Does not count in the browser: each card carries only its first 8 skills
  (`job_projection.py`), so the total would come out too low.
- "Skill gap alert" renders the top row where `have` is false. No such row, no card.

**W4 · A company you follow posted a role.** Goes with the page frame. *(Shipped 2026-12-24 in `services/followed_company_alerts.py` + `services/bell.py`.)*

- Following exists (44 people do it), and `services/followed_company_alerts.py`
  now writes this bell row.
- No migration. Kind `followed_company_roles`, written beside
  `new_inventory.announce_for_user` on the same visit (`GET /jobs/matches`), off
  the read path. Counts live roles (`listing_liveness.live_only`) at each
  followed company with `ingested_at` after the person's `last_match_run_at`.
- One row per company (`source_id = "company:<lower>"`), updated in place via
  `idx_user_notifications_source`, never stacked. Obeys the "New matches" switch
  (`bell.MATCH_KINDS`), opens `/companies/{slug}`, and resolves on search or
  unfollow.

**W5 · Score change.** "+4 this month". *(Shipped 2026-12-24 via `change_30d` on `GET /scores/me` + `mirror_score_history` 30d window + `ScoreRing` delta.)*

- No migration. Add `change_30d: float | null` to `GET /scores/me`: the score
  now, minus the newest `mirror_score_history` row that is at least 30 days old.
- Ignore rows before 2026-09-20. The formula changed then, so an older row would
  report our change as theirs.
- Null when there is no such row or the change rounds to 0: draw nothing. Label
  it "in 30 days", and show a fall as plainly as a rise.
- Only 1 person would see it today, which is why it is last.

### Leave out, or draw it differently

| In the preview | Do this | Why |
|---|---|---|
| "3 people at Acme Pay, 1 from your college" | the searches from `GET /jobs/{job_id}/reach/search` | We hold no college data, and nobody has uploaded their connections |
| Company demand "+12%, 7d" | "3 new this week" (`weekly_delta`) | We count new roles, not a percentage |
| "About 10 minutes", "Three questions" | "10 questions" | A drill has ten, and nothing measures the time |
| "Searched your CV and this job, 4 passages" | leave out | The reply does not say what it read |
| Attach a file in Mentor | leave out | Mentor cannot read files; CVs go in through Import CV |
| "Judged 2d ago" on a job | leave out | The card does not carry that date |
| Pinned CVs | "Recent CVs": the three newest tailored CVs | Nothing saves a pin |
| Weekly digest email switch | leave out until `#59` sends | A switch for an email that never arrives does nothing |
| Download my data | leave out | No export exists. Privacy requests go through the privacy page |

## 9 · Done when

- `roomMove` has a unit test for every row of the table in section 3.
- Exactly one solid button shows in every state, on desktop and at 375px.
- The main button's right edge is at the same point on CV and Preparation, and
  does not move for a 90-character job title.
- No sideways scroll at 375px with any step open.
- Pressing Apply from the header and from the phone bar both bring up "Did you
  submit?", once.
- Every number on the screen comes from a row in section 8, and a person with no
  data sees no number.
- The PR carries desktop and 375px screenshots, light and dark, from the QA
  account: saved, saved with a CV, applied, target role.
