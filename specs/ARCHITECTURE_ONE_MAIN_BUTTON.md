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

Company mark · role title and company line · stage dropdown · Mentor · **main button**

- It runs the full width of the page, above the rooms list, so the main button
  sits at the same point as on CV.
- The title truncates. It never pushes the buttons to a second line.
- The stage stays a dropdown (`StatusPicker`). The first preview drew it as a
  plain label, which would leave no way to change stage.
- The header's `Tailor CV` / `CV v18` button goes. "CV they have v3" in the
  company line already links there.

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

## 4 · Slice B: CV · `intern/cv-button-right`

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
2. Mentor's `MA3` after slice A: both edit the Preparation header. Its trigger
   takes the quiet place left of the main button, never the far right. Its phone
   sheet covers the new bar.
3. Then the rest of the preview: the page frame (left menu, top search, sidebar,
   phone tabs) in one PR, then one PR per page. Section 7 is the checklist.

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

### Leave these out until Core gives you the data

The app cannot answer these today. Do not draw them with a placeholder number.

- "+4 this month" on the Myro Score: past scores are saved
  (`mirror_score_history`), but no endpoint returns them yet.
- "Interview in 5 days": no interview date is saved.
- "Weekly goal 2 of 5": no goal is saved.
- "3 people, 1 from your college" on Reach: show only what the Reach panel
  returns today.

"Applications in the last 26 weeks" is fine: count `applied_at`.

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

## 8 · Done when

- `roomMove` has a unit test for every row of the table in section 3.
- Exactly one solid button shows in every state, on desktop and at 375px.
- The main button's right edge is at the same point on CV and Preparation, and
  does not move for a 90-character job title.
- No sideways scroll at 375px with any step open.
- Pressing Apply from the header and from the phone bar both bring up "Did you
  submit?", once.
- The PR carries desktop and 375px screenshots, light and dark, from the QA
  account: saved, saved with a CV, applied, target role.
