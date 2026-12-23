# MYRO — Active Backlog (Click-Click-Click Loop · Reliability · Revenue)

> **Closure Rule (Shivam, 2026-12-21):** Keep this file short and honest — **visual/screenshot check holds are retired** (Shivam tests the live platform directly and comes back with feedback); **never close a reliability item without measured DB/latency proof**. Shipped history stays in [ARCHIVE.md](ARCHIVE.md)
> (full pre-prune snapshot: `git show d68423b8:BACKLOG.md`).
> Cockpit: [CLAUDE.md](CLAUDE.md) · Revenue & Backlog Operator: [marketing/REVENUE_AGENT.md](marketing/REVENUE_AGENT.md).

---

## LIVE BASELINE (verified 2026-12-18)

- **Corpus & product live on `main`:** 64,990 live verified MNC jobs · 271 companies · One Home (`/market`) + Title Scan & Fusion Pile (`#75` T0–T5) · CV Tailor + Mentor (`#58`, `#62`) · Prep Room (`#67`) · `/ghost-index` · `/hiring` · `/mcp/open` · `GET /partner/v1/roles` · Android TWA `S1–S8`.
- **Funnel & revenue today:** 1,166 unflagged profiles (`59` in 30d; `10` flagged `is_test_account` incl. intern `vikalal8756@gmail.com` & `xyz@gmail.com`, plus `22` audited obvious fake/intern/temp-mail accounts queued for Shivam's nod → `~1,144` before friends) · **₹0 verified external revenue ever** (2 May ₹99 rows belong to founder test account `shivam.mit20@gmail.com`; 2 external users have clicked Buy since July — a ₹99 pack left unpaid 2026-07-08, and a ₹199 Apply Pack left unpaid 2026-12-18, started from a Preparation room; 0 organic `/apply-pack` visits in 7d) · **0** B2B contracts.

---

## 1 · CLICK-CLICK-CLICK USER LOOP (Small Frontend & UI/UX — Owned by Intern via `intern/<topic>` PRs)

Every step from landing to apply must be one clean click with zero dead ends. `L2` closed 2026-12-21; `L3`, `L4` closed 2026-12-23 ([ARCHIVE.md](ARCHIVE.md)). Per [CLAUDE.md](CLAUDE.md), the intern works on `intern/<topic>` branches and opens PRs (never pushes `main`, never runs DB migrations).

| # | Owner | Loop Step | What Is Still Open | Proof Needed to Close |
|---|---|---|---|---|
| **L1** | **Core + Shivam** | **Upload, Front Door & Direction** (`#57`, `#66 L10–L12`, `AUTH1`) | (1) **Upload screen leak, found 2026-12-23:** all 23 leavers' whole trail is `upload_shown` ~5s after SSO; none opened a file, described a CV or came back (converters upload a median 34s in). The Finlatics page promises "Your matches · 24 jobs" and "no new sign-up"; the first Myro screen is a CV wall with nothing of that. **Fix shipped 2026-12-23 (role door):** the first screen opens on live jobs for a role (`services/role_door`, `GET /jobs/door`); "Upload CV for this job" carries the job through upload to its tailored CV (`onboarding_door` source); the CV upload is one row on top; "Browse jobs instead" removed. SSO takes an optional `programme` that preselects the role (`20261223190000`). Events: `upload_role` / `upload_job_open` / `upload_job_cv`. Finlatics page rebuilt with live counts plus SPEC.md for their team (`Finlatics/04…/Landing Page…`, not in git); Shivam sends it. **Read on 2026-12-30:** partner arrivals since the push who upload a CV or open/upload on a job. (2) Supabase Dashboard `Auth → Providers → Email → Confirm email = ON` (Shivam's hands). (3) `#66 L10–L12` landing showcase, post-outreach (Shivam, 2026-12-15); 1 direct (non-SSO) signup in 30 days. | Partner arrivals who upload a CV or open a job above 57% (30 of 53, Dec 2026), read 7 days after the push; Confirm email ON; `#66 L10–L12` on `main`. |
| **L5** | **Core** (`#59`, notifications) · **Intern** (`#79`, `#80`) | **Bring Them Back** (`#59`, `#79`, `#80`, notifications) | (1) **Notifications v2 shipped 2026-12-23:** the bell has New (rolled up per subject; closures only for roles the person acted on, so the 18,278 untouched "X is gone" rows stop counting) and In progress (Did you submit?, CV ready to send, Prep step N of 4, derived on open), Mark all read, a badge that polls instead of waiting for a click, and Settings › Notifications (new matches, "Did you submit?"). Proof still open: one real user opens the bell and acts on an In progress row. (2) `#59` golden-list digest preview & go-live: pending (Shivam, 2026-12-23, "not right now"); built, 0 sends, no schedule. (3) `#79` career agent ([ARCHITECTURE_MYRO_CAREER_AGENT.md](specs/ARCHITECTURE_MYRO_CAREER_AGENT.md)): taken over by Core 2026-12-23 (Shivam) in its own repo, `career-agent`; MA1 on `main`, MA2 is PR #392, MA3 and MA4 stop. It leads with one interview question a day in the Preparation room (`coach-card.tsx`), marked and brought back when due, open to everyone signed in (Shivam, 2026-12-23: locked to paying people once people come back for it, `AGENT_OPEN_TO`). Hosted on Railway 2026-12-23, `NEXT_PUBLIC_COACH_URL` unset, so nobody sees it yet. **Open:** its own OpenRouter key and the marking check on those models, then set the URL; a door on a page people walk, and a reminder on the day a question is due. (4) **UI preview build (`#80`, [ARCHITECTURE_ONE_MAIN_BUTTON.md](specs/ARCHITECTURE_ONE_MAIN_BUTTON.md), approved 2026-12-23):** Intern builds slice A (Preparation: one main button that follows the job), slice B (CV button stays top right), then the rest of the preview. Section 8 maps every screen to its endpoint and specs the five backend pieces still missing, built by the intern in the same PR as the screen: `W1` interview date, `W2` weekly goal, `W3` skill demand across matches, `W4` followed-company roles in the bell, `W5` score change; Core applies the `W1` and `W2` migrations before merge. Core's half shipped 2026-12-23: the first press on Practice writes that skill's drill for everyone (`skill_drill.py`); time it on the paid models from the first real `metric drill.built`. | A real user acts on an In progress row; approved `#59` preview scheduled; `#79 MA2–MA4` on `main`; `#80` slices A and B on `main`, and one real user passes a drill in a room. |

---

## 2 · RELIABILITY & ZERO-ALERT OPS (Owned by Core / Shivam — Live DB / Latency Proof)

No Railway failure emails, no slow-read alerts, no silent scraper/DB degradation.

| # | Owner | Area | Open Issue | Proof Needed to Close |
|---|---|---|---|---|
| **R1** | **Core** | **Slow Reads, Micro DB & LLM Spend** (`#16`, `#77`, `ADR-0024`, `ADR-0027`, `ADR-0028`) | Clear the open `slow_200` / `capacity_503` notices: `pile.py:scan_titles` (the 12-19 `onboarding_target_refresh` timeout, one sighting). Also user-facing in the 12-22 digest: `/home/bootstrap` and `/jobs/collections` (`db_stall`). Measured 12-23 (§49): `count_new_jobs_for_user` 93ms warm and `pulse_for` 11ms mean, so their sightings follow a contended Micro, not their plans; `list_locations` (5.5s live for the biggest family) now reads once a day from `shared_cache`. Company pages (`fetch_company_jobs_page`, `_company_has_listing`, `companies.py:<lambda>`, the 12-21 MoEngage timeouts, and their share of `capacity_queue`/`db_stall`): ~85% crawler reads, now served from `shared_cache` (read-path §47); read the digest after 12-24. Function reads (`.rpc()`, POST) now counted, gated and retried like table reads (§48). | Fresh `route.latency` + post-reset `pg_stat_statements` read confirming p95 under budget and zero active error Notices. |
| **R3** | **Shivam** | **Scraper & Corpus Health** (`#75 T6`, `R9`) | Daily scrapes + `skill_floor` drain settle cleanly (`20261214` run marker `complete`, `9,101 / 9,101` post-S1 scraped jobs drained); still open in `myro-job-scraper`: Workday 59% null `role_family` / 33% vector share (`T6`), Jobs2Web `#9`, and employer volume-folding. | Live `job_source_runs` showing daily `complete` runs and improved Workday coverage. |

---

## 3 · DISTRIBUTION & REVENUE (Owned by Shivam + Core — Revenue First)

| # | Owner | Track | Exact Action | Done When |
|---|---|---|---|---|
| **G2** | **Shivam + Core** | **B2B Data, EdTech & University Outreach (`#76`)** | Kit live at `/partners` (2026-12-18). Send the first outreach wave pointing to `/partners` + the Year-End Brief PDFs, run Calendly discovery calls, close the first paid pilot. | **₹1,00,000+ collected** in paid B2B/campus/partner contracts. |
| **G3** | **Shivam + Core** | **Live Checkout & Free Distribution (`#56`, `#63`)** | (1) confirm Razorpay Live Dashboard `payment.captured` & `payment.failed` webhooks → `https://api.himyro.com/api/razorpay/webhook`; (2) prove **1 real ₹199 checkout** (coins + Human Check claim + reviewer email + delivery); (3) submit `/mcp/open` ([MCP_DIRECTORY_SUBMISSION.md](marketing/MCP_DIRECTORY_SUBMISSION.md)); (4) handle `"REPORT"` DMs (Owl EP 01 on the LinkedIn page since 2026-12-23), the monthly hiring list (December on @myrojobs 2026-12-23; LinkedIn 29 Dec; January list first week of January, [MARKETING_SCHEDULE.md](marketing/MARKETING_SCHEDULE.md)), ship Myro Owl EP 02, reply to LinkedIn CV writing requests with `https://www.himyro.com/apply-pack?utm_source=linkedin_services`. | 1 verified live ₹199 checkout + `/mcp/open` submitted + weekly installs/signups/₹ scorecard. |

---

## PARKED (Out of Active Scope Until Above Moves)

Non-blocking items parked in [ARCHIVE.md](ARCHIVE.md): **`G1` Google Play Store Launch (`#61 S8–S9`, parked 2026-12-18 until Myro generates revenue — signed `.aab`/`.apk` + keystore + D-U-N-S verified signup kept ready offline at ₹0 cost)**, `#65` target pay C1–C3, `#73 H4c` role-family rail snapshot, `S4` CV Quality score (2026-12-23), `#74` 800-char JD length study, `#60 S5/S6`, `company_key` read-surface migration (0/278 names disagree today), Free PDFs page, legal counsel placeholders (Terms §07/§08 CIN & Grievance Officer check before high-volume consumer billing), and Myrology tiers above ₹299.
