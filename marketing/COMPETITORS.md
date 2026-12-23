# Competitors — product, story and distribution tracker
### Set 2026-12-15 (Shivam). Canonical log of competitor positioning, UX/motion mechanics, real moats, and Myro counter-moves.

Cockpit: [CLAUDE.md](../CLAUDE.md) · Marketing brief: [AGENT.md](AGENT.md) · Brand rules: [BRAND.md](BRAND.md) · Anti-slop budget: [ANTI_SLOP.md](../specs/ANTI_SLOP.md).
In-app operator view: `/admin/growth` → **Competitions** tab (`frontend/components/growth/growth-competitions.tsx`).
Offline renders, benchmark captures, and interactive prototypes live in `~/Myro-local/marketing/competitors/`.

---

## 1 · Tracked Competitors Matrix

| # | Logged | Competitor | URL | Stage | Core Pitch | Signature UX / Visual Hook | Real Asset vs. Myro | Queued Myro Counter-Move |
|---|---|---|---|---|---|---|---|---|
| 01 | `2026-12-15` | **SeekWise** (`Novi` + `WiseGuides`) | https://www.seekwise.si/#story | Pre-launch waitlist (`#join` form only; India) | AI career & education decision assistant (`Novi`) + human expert calls (`WiseGuides`) + adaptive milestone plan | **11-chapter "Jake's Story" viewport-locked dark stage** (`#12162a`, `Newsreader` italic serif + `Figtree` sans, 4 vanilla HTML5 2D `<canvas>` particle stages, `120ms` staggered messy-quote → signal-chip extraction, inline SVG `stroke-dashoffset` adaptive plan spline, 3D `1400px` journey carousel) | **Packaging leads product today.** Zero live jobs, zero CV parser/rewriter on page, zero named alumni outcomes. Myro already runs **64,990+ verified MNC openings (271 employers)**, anonymous CV gap read, red/green inline CV Tailor, 4-step Prep Room, Shivam's 24h ₹199 Human Check, verified alumni (`LandingOutcomes`), and `/myrology` (`Two Lenses · Never Averaged`). | **Queued post-outreach (`#66 L10–L12`):** Interactive Student Story + `120ms` Live CV Surgery stage, web-only Two-Lens Myrology × Live MNC Compass chapter, and `Newsreader` display contrast on `/`. |
| 02 | `2026-12-23` | **Instagram career accounts**: @interview_prep_here, @career__adit, @internshala, @unstop.world | https://www.instagram.com/interview_prep_here/ | 468K · 818K · 122K · 148K followers | Free lists, CV fixes and office humour that feed a CV service, brand deals or a job board | Hiring lists, a CV marked up by hand, comment-a-word-for-the-file | **Reach is theirs, data is ours.** Their lists are hand-made; ours ranks 266 career pages by track and years asked | [Section 4](#4--entry-02--instagram-career-accounts) and the four weeks in [MARKETING_SCHEDULE.md](MARKETING_SCHEDULE.md) |

---

## 2 · Entry 01 — SeekWise (`https://www.seekwise.si/#story`)

### Positioning & Page Flow (verified `2026-12-14`)
- **Hero (`#top`):** *"Your next move deserves *more than an answer.*"* Subcopy: *"Tell us where you're stuck, however messy. Get a clear, personalised plan, checked by a human expert."* CTAs: `Join the waitlist` (`#join`) and `See it in action` (`#story`). Interactive **Novi** SVG character with cursor-tracking eyes and typewriter bubble (`"Novi: Product, or an MBA?"`).
- **Audience (`#who`):** Soft sage card (`#dce9df`) with 7 persona speech bubbles (`Engineers in IT`, `Students`, `Career changers`, `Project managers`, `Early career`, `Higher-study planners`, `Growth professionals`) in a desktop mouse-parallax orbit / mobile opposing CSS marquees.
- **Stakes (`#stakes`):** 2D `<canvas>` drawing two diverging dotted paths from `"You, today"` (looping guessed dead-end vs. guided upward route): *"One wrong turn can cost years."*
- **Jake's Story (`#story`):** Full-viewport rounded dark theatre (`#12162a`, `border-radius: 36px`, `height: calc(100svh - 100px)`), 11 chapters synchronizing an HTML5 2D `<canvas>` particle bust with right-pinned editorial copy (bottom-pinned on `<=900px`):
  - **Ch 1–5 (Career Fog):** Introduces *Jake (24, B.Tech, 1.5 yrs in IT, torn between product, data, or strategy)* → asks search, AI tools, professional networks, and anonymous forums (4 orbiting glass cards) → filaments tangle into a vortex (*"Information is everywhere. Direction isn't."*) → months slip by in concentric loops.
  - **Ch 6 (Signature Transformation · `"Then he tells Novi"`):** Renders messy human speech (*"umm so I'm in IT, 1.5 years, kinda stuck? thinking product, or maybe data or strategy, idk... and I don't know anyone who's done it"*). Over `120ms` CSS staggers, filler dims with strikethrough while signal phrases highlight semantically and 3 extracted chips (`Goal`, `Background`, `Situation`) slide in at `0.9s–1.1s`.
  - **Ch 7–11 (Layered Plan & Validation):** 4 stacked isometric planes (`01 LLM`, `02 Reasoning`, `03 Memory`, `04 Evolving plan`) → 3 evaluated options (`Data`, `Product / Best fit for Jake`, `Strategy`) → golden particle bridge to `WiseGuide / Has taken this path` → 4-node SVG `stroke-dashoffset` (`pathLength="1"`, `2s`) adaptive timeline (`Step 1` → `Plan adapts` → `Step 2` → `Step 3`) → category close (*"People used to Google it. Now they ChatGPT it. Next, they'll say 'Let's SeekWise first.'"*).
- **How It Works (`#journey`), AI Layer (`#ai`), FAQ (`#faq`), Waitlist (`#join`):** 5-step 3D perspective carousel (`Understand you` → `Explore options` → `Meet a WiseGuide` → `Build your plan` → `Keep evolving`), dark particle-globe AI architecture card, sticky 2-column `<details>` FAQ (`interpolate-size: allow-keywords`), sage waitlist form, and persistent bottom-right Privacy modal spotlight FAB.
- **Technical Stack:** Next.js App Router (Turbopack), self-hosted `Newsreader` + `Figtree`, **zero external motion libraries** (no GSAP, Framer Motion, Lenis, Lottie, or WebGL — pure vanilla JS + CSS3 + 2D `<canvas>` + inline SVG `<feTurbulence>` paper grain + full `prefers-reduced-motion` fallbacks).

### Head-to-Head: SeekWise Promise vs. Myro Live Production Asset

| Layer | SeekWise (`seekwise.si`) | Myro (`himyro.com` + `/myrology`) | What Myro Needs |
|---|---|---|---|
| **Market Truth** | Fictional 3-node option diagram | **64,990+ live verified MNC openings across 271 company portals**, `/ghost-index` (61% ghost-ad proof), `/hiring`, 154 role families × 6 seniority bands | Surface live skill-closeness graph visually inside story stage |
| **Broader Life Direction** | Only reacts to user chat prompt | **Myrology (`/myrology`, ₹299):** Vedic + KP + Intuitive 10th-house career pull paired side-by-side with live MNC opening counts (`Two Lenses · Never Averaged`) | Web-only Two-Lens bridge chapter on `/` (hidden on `?shell=android`) + *"Stars × Live MNC Data"* social series |
| **Signal Extraction** | `120ms` strikethrough on fictional chat bubble | **Real anonymous CV parser + `RoleGap` + Tailor red/green inline word diffs** | Choreograph `120ms` live CV bullet surgery on `/` before upload |
| **Execution Plan** | Static/SVG 4-node detour diagram | **Direct MNC portal apply ("N reachable today") + 4-step Prep Room (`#67`) + Finlatics** | Dual-track SVG `stroke-dashoffset` spline (`Apply today` + `Prep ladder`) |
| **Human Validation & Proof** | Promised *"WiseGuides"* (waitlist, 0 outcomes) | **Shivam Pathak's live 24h ₹199 Human Check** (`LandingReviewer`) + **verified alumni Outcome Pyramid** (`Ayush: 14.0 → 32.4`, LinkedIn links) | Connect story stage directly into `LandingOutcomes` + `LandingReviewer` |

---

## 3 · Saved Visual Concepts & Interactive Prototype (`2026-12-15`)

All Nano Banana 16:9 UI renders and the clickable HTML prototype (Desktop + `375px` Phone toggle, 3 switchable student personas, live 2D `<canvas>`, `120ms` semantic CV diff, and SVG spline) are archived offline in `~/Myro-local/marketing/competitors/2026-12-15_seekwise_showcase/`:

1. **`concept_a_dark_console.jpg` · Concept A ("Aarav's Bridge": Precision Dark Console Story Stage):** 5-beat dark console island (`#161a1c` / `#1d2224`, azure `#4fc7f6` + Myro teal `#00f5d4`, `Newsreader` editorial emphasis, `10px` hard corners, zero purple) pairing a 2D Skill Closeness constellation with live CV bullet surgery (`14.0 → 32.4` score jump + `19 MNC Jobs Reachable Today`).
2. **`concept_b_two_lenses_myrology_mnc.jpg` · Concept B ("Two Lenses · Never Averaged": Myrology × Live MNC Observatory):** Split observatory pairing Lens 01 (Vedic/KP 10th-house gold/amethyst orbital career vector) directly beside Lens 02 (`4,196 Verified Openings across 271 MNC Portals` + top demanded skills) and a 4-node action bridge. Web only; hidden on `?shell=android` (`#61`).
3. **`concept_c_daylight_editorial_cv.jpg` · Concept C (Daylight Cool-Paper Editorial + Live A4 CV Sheet):** Stays on Myro's `#f3f7f9` cool-ash daylight canvas with a sticky 4-chapter narrative rail tethered to a floating `#fbfeff` A4 CV sheet animating Grammarly-style red/green inline word diffs against live Deloitte/KPMG/Siemens JDs.
4. **`myro_frontend_showcase_studio.html` · Standalone Interactive Frontend Studio:** Open directly in any browser to compare `Today on himyro.com` vs. `Concept A`, `Concept B`, and `Concept C` across `Desktop` and `375px Phone` viewports.
5. **`seekwise_benchmark_story_ch6.png` & `seekwise_teardown_and_myro_playbook.md`:** Reference capture and full teardown notes.

**Execution timing (Shivam, 2026-12-15):** Held behind the active Branding & Outreach exercise; tracked in [BACKLOG.md](../BACKLOG.md) (`L1` / `G3`) and [ARCHITECTURE_LANDING_STORY.md](../specs/ARCHITECTURE_LANDING_STORY.md) (`#66 L10–L12`).

---

## 4 · Entry 02 — Instagram career accounts

Read from the live pages on 2026-12-23. Every post, with its link and numbers, is in
`~/Myro-local/marketing/competitors/2026-12-23_instagram_career_accounts/reference-posts.csv`;
the weekly read adds rows there.

| Account | Followers | Typical recent reel | Best pinned reel |
|---|---|---|---|
| @career__adit | 818K | 33.5K views (4% of followers) | 7.7M: "HR rounds in corporates", a 56s skit made with another creator |
| @interview_prep_here | 468K, joined May 2021 | 27.1K (6%) | 11.4M: two CVs and their ATS scores, 3 seconds, looping |
| @internshala | 122K | 20.8K (17%) | None pinned |
| @unstop.world | 148K | 7.9K (5%) | 315K: a sad-hamster meme, their one animal character |
| **@myrojobs** | **52** | **258 and 436, our two reels** | |

"Typical" is the median of the 9 to 14 newest reels, pinned ones left out.

### What brings the reach

1. **The hiring list is their best carousel.** Three lists: 3,483, 11,700 and 4,929 likes. Ten
   other carousels: a median of 345. They run it twice in a month ("Companies hiring in
   October", then "in the last 15 days of October").
2. **The cover is one plain sentence with the month in it.** All three lists open on text
   alone; in the October one the photos sit on the slides inside. Their covers that open on a photo got 182, 324 and 604.
3. **One word in the comments gets the file.** "Comment list": 3,249 comments on 1,134 likes,
   an 11-second reel. "HR questions PDF": 71,300 comments on 7.7M views.
4. **A CV on screen beats a talking head.** Their 11.4M reel and one of their three pins are a
   CV being scored or marked with a pen.
5. **A person, a joke or a character, never a branded template.** Unstop's designed posters
   sit near 8K views on 148K followers. Internshala's phone-shot office jokes get 21K on 122K.
6. **They run winners again.** "If you think your job is stressful" went out twice a month
   apart: 2,807 likes, then 2,274.
7. **Volume.** 21 posts in 24 days: 12 carousels, 8 reels, 1 image. We post one or two a week.

### Format by format

| Format | Theirs | Ours today | What we do |
|---|---|---|---|
| Hiring list, carousel | One company a slide, office photo, three facts | Five tracks, ranked, with who hires at 3 years or less | Month in the hook, tracks as bullets, a picture on each track slide |
| Hiring list, reel | 11 to 26 seconds, comment a word | None | The list as an 8 to 12 second reel, "Comment LIST" |
| CV on screen | Pen on a tablet, a score | None, though this is the product | A fictional CV fixed for one job, red to green |
| Character | One hamster meme | The owl, 64 seconds | Keep the owl, cut it to 35 to 45 seconds |
| Person on camera | Most of @career__adit | None | Shivam, one question a week, if he records |
| Sound | Film songs | Our own Suno track | Our own track; a business account may not use film songs |

### What we leave alone

- "High package" with no pay data, "World's 1st", "guaranteed shortlist".
- Forum screenshots where a commenter recommends their own tool.
- Applying on a person's behalf. Myro never does.
- Office pictures that pass for a real company's office. Ours are city or generic scenes, with
  no company logo, and carry Instagram's AI label when they are generated.
