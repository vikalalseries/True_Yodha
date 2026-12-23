# MYRO — Cockpit
### The one file every agent reads first · v7.0 · October 2026

This file says what is **true today**. It is short on purpose.
History is in [ARCHIVE.md](ARCHIVE.md). Detail is in the files mapped below.
If something here is wrong, fix it in the commit that proves it wrong.

`AGENTS.md` and `GEMINI.md` are pointers to this file — one cockpit, never three copies.

---

## THE GOAL

> Upload the CV, find the job closest to your aspiration, tailor a CV for that
> job, download the CV, apply with the new CV on the company portal page for
> that job, prepare for the job till the call comes, repeat.
> — Shivam, 2026-09-13

> Myro is a CV-building machine for applying to the jobs you want. How fast and
> how easily they can do it is the entire game. — Shivam, 2026-09-30

**North star: qualified applications sent** (the judge rated the job ≥3.5).
Today: **2 people, 2 applications, ever**, 4 Yeses unrated. Myro's own accounts are flagged
`is_test_account` and excluded from every count (`services/test_accounts.py`).

**The cut rule.** An item stays open only if it fixes a broken or leaking step of
the loop, or brings a user back for the next pass. Everything else is parked in
ARCHIVE with one line saying why. **Myrology is exempt** — a second product line,
judged on its own revenue (Shivam, 2026-09-30).

**Why this is worth owning commercially: [POSITIONING.md](POSITIONING.md).** Reach per loop: [FEATURE_LOOP_REGISTRY.md](docs/FEATURE_LOOP_REGISTRY.md).

---

## THE FORWARD PASS — never backfill

> A user who comes back finds the platform we have now; a user who never comes
> back costs us nothing.

When a capability ships after the data it needs, the people who came earlier are
**brought forward the moment they next arrive**, not migrated while they are
away. Same cost per user, paid only for users who are there; evidence arrives one
user at a time; a bug lands on one person, not everyone at once.

- **A sweep may finish work a user started. It never starts work they did not** —
  the whole line between a heal and a backfill wearing a cron's clothes.
- **Claim first, check cheap, enqueue only.** Never paid for on the read the user
  is waiting on; never run twice; the record it ran is the work's own artefact.
- **Put the door on a path the cohort walks, and state the reach number.** A pass
  on a surface nobody opens is a dead end with a timer.

Every pass is in `backend/app/services/forward_pass.py`; `PASSES` answers "what is a returning user behind on".

---

## SESSION START

1. Read this file.
2. State your plan. Wait for "yes / proceed / go ahead".
3. One task at a time. Commit each when green.
4. **Verify a backlog item in code before building it.** Items get marked "not
   built" and turn out to be shipped. This has cost whole sessions.

---

## ABSOLUTE RULES

- **`main` is the only branch, and it is production.** `Develop` was removed
  2026-12-02 (Shivam): work is proved locally, then pushed to `main`, and Railway
  deploys it within minutes. The six gates below are the only guard, so run all
  of them before every push. A core-loop item is closed when it is on `main` and
  one real user has hit it.
- **Commit finished work to `main` — standing approval, no need to ask.**
  When green, `git add` ONLY your own files, commit, push. **Never `git add -A`
  or `.`** — the tree usually holds someone else's uncommitted work. The same
  commit updates that item's row in [BACKLOG.md](BACKLOG.md).
- **The intern (from 2026-12-09) never pushes `main` and never applies a
  migration.** The standing approvals to push `main` and to apply migrations are Shivam's. The intern pulls `main`
  daily, works on a short-lived `intern/<topic>` branch, and opens a PR; Shivam
  merges, and the merge is the deploy. BACKLOG still moves in the PR's commit.
- **Supabase migrations — apply them yourself, BEFORE pushing the code that
  reads them.** Then `NOTIFY pgrst, 'reload schema';` and spot-check. Additive,
  reversible; destructive needs Shivam. `/health/ready` names a missing column.
- **Never hardcode keys.** `.env` only, never committed.
- **Root-cause only.** No try/except, type cast or `|| undefined` to make a
  symptom disappear. If the trade-off is unclear, ask before writing code.
- **Never backfill.** Existing users are brought forward when they return.
- **Delete on the way past.** If your change makes code unreachable, remove it
  in the same commit — never as a follow-up item.
- **No dead ends. A surface nothing links to is not shipped.** If the link is
  someone else's decision the work is BLOCKED, not done: say so, put it in
  [BACKLOG.md](BACKLOG.md) with an owner, and add it to the reach allowlist's
  `debt`. `check:reach` enforces this.
- **Design over words.** If the UI already shows a state, don't add text saying
  it. A disabled field does not need "cannot be edited".
- **Newsletter: agree angle + chart + heading with Shivam BEFORE drafting.**

---

## WHAT MYRO IS

A person uploads a CV, picks the job they want — pasted, saved with the Chrome
extension, or from Myro's judged list — gets a CV tailored to it, downloads it,
applies on the company's own page, prepares, and comes back. The Myro Score and
the gap read are what the machine knows about you, not the product.

Web, mobile-responsive. India first. Coins + the ₹199 Apply Pack: [DECISIONS.md](DECISIONS.md) ENG2.

**Stack:** FastAPI · Next.js 14 · Tailwind + shadcn · Supabase/Postgres ·
Railway (backend + frontend; Vercel retired 2026-12-02) · OpenRouter → Groq → Gemini.

**The one infrastructure fact to hold:** dev and prod share ONE database and ONE
worker. A test upload on dev writes to production data. Full map: [INFRA.md](INFRA.md).
Jobs come from the scraper repo (Shivam's); this repo only reads them.

---

## WHERE EVERYTHING LIVES

| Looking for | File |
|---|---|
| **Why we build this commercially — the bet, scored** | [POSITIONING.md](POSITIONING.md) |
| **What we sell: the ₹199 Apply Pack and its Human Check (CV or LinkedIn)** | [OFFERING.md](OFFERING.md) |
| Locked decisions + data model | [DECISIONS.md](DECISIONS.md) |
| Servers, domains, env, DNS, deploy order | [INFRA.md](INFRA.md) |
| Open work, hard cap ≤5 rows (Revenue & P0 only) | [BACKLOG.md](BACKLOG.md) |
| **Revenue & Backlog Operator: B2B data/AI sales engine, backlog minimalism** | [REVENUE_AGENT.md](marketing/REVENUE_AGENT.md) · skill `revenue-backlog-operator` |
| **Marketing agent: what it owns, who approves, who posts · the golden thread every issue is a chapter of (our Future of Jobs report) · which newsletter next · what goes out when · how Myro sounds and looks · who we reach · tracked competitors** | [AGENT.md](marketing/AGENT.md) · [SHIVAM_VOICE.md](marketing/SHIVAM_VOICE.md) · [INDIA_JOBS_REPORT.md](marketing/INDIA_JOBS_REPORT.md) · [NEWSLETTER_QUEUE.md](marketing/NEWSLETTER_QUEUE.md) · [MARKETING_SCHEDULE.md](marketing/MARKETING_SCHEDULE.md) · [BRAND.md](marketing/BRAND.md) · [OUTREACH.md](marketing/OUTREACH.md) · [COMPETITORS.md](marketing/COMPETITORS.md) |
| **Specs built from** (Cursor stopped 2026-11-23; all Claude's) | `specs/ARCHITECTURE_*.md` — RETURN_LOOP #55 · PAYMENTS #56 · FRONT_DOOR #57 · CV_TIER_A #58 · GOLDEN_DIGEST #59 · SKILL_EVIDENCE #60 · APK #61 · RETENTION #62 · MCP #63 · BRAND_DISTRIBUTION #64 · TARGET_PAY #65 · LANDING_STORY #66 · ONE_PREP #67 · AI_PRICING #68 · MEANING_TEST #69 · JOB_VECTORS #70 · PERSON_VECTOR #71 · MEANING_ORDER #72 · ONE_HOME #73 · TITLE_SCAN #75 · FRONTEND_CI_AND_PERF_RUNNER #77 · CV_RESILIENCE_AND_PERF #78 · MYRO_CAREER_AGENT #79 · ONE_MAIN_BUTTON #80 · LISTING_EVIDENCE #81 |
| **Prep = one ladder, four steps** | [UNIFIED_PREP_V2.md](specs/UNIFIED_PREP_V2.md) |
| Vibecoded tells, ruled against our code | [ANTI_SLOP.md](specs/ANTI_SLOP.md) |
| One Myro voice + one memory writer | [MYRO_MENTOR.md](specs/MYRO_MENTOR.md) |
| Read-path budget · latency ledger · funnel | [ARCHITECTURE_READ_PATH.md](specs/ARCHITECTURE_READ_PATH.md) · [READ_PATH_PLAYBOOK.md](specs/READ_PATH_PLAYBOOK.md) |
| Closed work, parked ideas, history | [ARCHIVE.md](ARCHIVE.md) |
| Domain language and code seams | [CONTEXT.md](CONTEXT.md) |
| The loop as a graph: specs, decisions and the code they name. Rebuild: `scripts/graphify_loop.py` | `graphify-out/GRAPH_REPORT_loop.md` (frontend AST of 2026-06-14, stale: `GRAPH_REPORT_frontend.md`) |
| **Every loop + its production reach number** | [FEATURE_LOOP_REGISTRY.md](docs/FEATURE_LOOP_REGISTRY.md) |
| Upstream repos we build with · launch-video rules (`/myro-brag`) | [repos/README.md](repos/README.md) · [LAUNCH_VIDEOS.md](marketing/LAUNCH_VIDEOS.md) |

**Where a doc goes.** The root holds only the core files this table names. A new
build spec goes in `specs/`, a newsletter or distribution doc in `marketing/`, a
decision in `docs/adr/` (held by `test_adr_numbering.py`). `/docs` and `.claude/`
are otherwise gitignored, so a NEW file there is invisible. Renders, kits and
scratch live outside the repo in `~/Myro-local/`. Skills are local shortcuts, never
a place to keep knowledge.

---

## WHAT WE ARE WORKING ON

Detail and proof gates: [BACKLOG.md](BACKLOG.md) — organized into **Click-Click-Click User Loop (`L1`, `L5`)**, **Reliability (`R1, R3`)**, and **Distribution & Revenue (`G2–G3`)**. **Screenshot holds are retired (Shivam tests the live platform, 2026-12-21); never close a reliability item without live DB/latency proof.**

**Live baseline (2026-12-18, flagged own/intern accounts excluded):** 1,166 unflagged profiles (`59` in last 30d; `10` flagged `is_test_account`, plus `22` audited obvious fake/intern/temp-mail accounts awaiting confirmation → `~1,144` before friends) · **₹0 verified external revenue ever** (the 2 May ₹99 rows are founder test account `shivam.mit20@gmail.com`) · **64,990 live verified jobs across 271 companies**.

Three active pillars (updated 2026-12-18, Shivam):
1. **Click-Click-Click User Loop (`L1`, `L5`)** — Upload & Direction (`L1`: the upload-screen leak, Confirm email, `#66 L10–L12`) and bringing people back (`L5`: notifications v2, `#59` digest, `#79` Mentor). Find, Tailor and Apply closed (ARCHIVE 2026-12-21, 2026-12-23).
2. **Reliability & Zero-Alert Ops (`R1, R3`)** — clear remaining `slow_200` reads on Micro (`#16`), keep daily scraper healthy & improve Workday role-family coverage (`T6`).
3. **Distribution & Revenue (`G2–G3`)** — B2B Data & AI Sales Engine ([marketing/REVENUE_AGENT.md](marketing/REVENUE_AGENT.md)), live ₹199 checkout proof (`#56`), free distribution (`@myrojobs` Reels/Shorts + `/mcp/open` `#63`). Google Play Store (`G1`) parked 2026-12-18 until product generates revenue.

---

## HOW WE WORK

**Python:** 3.11+, async, type hints, Pydantic, Supabase client (no ORM).
**TypeScript:** strict, no `any`, functional components, API via `lib/api.ts`,
TanStack Query, Zustand. **Commits:** `feat:` `fix:` `chore:` `docs:` `test:`
`refactor:` — one scope each. **375px must work.**
**Architecture & tests (ADR-0028):** prefer deep modules over shallow splits (no
hard 300-line file cap); test through a module's interface, never with
`fs.readFileSync` source greps or per-migration SQL text checks; when touching a
backend test with a bespoke Supabase stub, migrate it onto the shared test adapter.

**Before saying done — all six pass:**

```bash
backend/.venv/bin/pytest backend/tests && backend/.venv/bin/ruff check <your files>
cd frontend && npx tsc --noEmit && npm run lint && npm test
npm run check:ui-drift && npm run build && npm run check:reach
```

Gates 1–5 prove the code is **correct**; `check:reach` that anyone can **get to
it**; `match_quality.py` that they were the RIGHT jobs. Reach: `loop_reach.py`.

**Dev:** `PYTHONPATH=backend backend/.venv/bin/uvicorn app.main:app --reload` · `npm run dev`.

**Skills:** `/grill-me` · `/read-path-perf` before any read path · `/tdd` ·
`/frontend-design` · `/review` · `/security-review` · `/improve-codebase-architecture`
· `/qa` · `/graphify` · `/fixing-accessibility` · `/baseline-ui` · `/caveman`

---

## KEEPING THIS FILE TRUE

- **Closed work leaves.** When something ships, delete it here and add one line
  to [ARCHIVE.md](ARCHIVE.md). Do not leave it struck through.
- **No session summaries here.** Git log holds those.
- **Never write "OWED: main merge" or "OWED: deploy".** A push to `main` is
  the deploy; Railway builds it automatically.
- **If you cannot check a claim in seconds, do not write it.** Keep this file
  concise to avoid bloat, without splitting or dropping load-bearing facts to hit
  an arbitrary line count.
