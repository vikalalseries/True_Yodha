# Myro — Brand, Visual & Multi-Persona Specification
### Canonical Spec · v2.0 · 2026-12-24

This document is the **single specification** governing brand identity, domain isolation, personalities, voice boundaries, vocabulary, and visual rules across every Myro surface. Treat every `MUST` and `NEVER` below as a contract, not a suggestion.

Related specs: [OUTREACH.md](OUTREACH.md) (channel routing & Shruti / Myro Research email contract) · [SHIVAM_VOICE.md](SHIVAM_VOICE.md) (Founder voice registers) · [NEWSLETTER_STANDARD.md](NEWSLETTER_STANDARD.md) (editorial & carousel rules) · [INDIA_JOBS_REPORT.md](INDIA_JOBS_REPORT.md) (monthly report definitions) · [REVENUE_AGENT.md](REVENUE_AGENT.md) (B2B revenue engine) · [DESIGN_SYSTEM.md](../docs/DESIGN_SYSTEM.md).

---

## 1. Domain & Sub-Brand Isolation (`MUST`)

Every domain serves one audience and protects the sender reputation of the others. **Never cross domains.**

| Sub-Brand | Domain / Handles | Audience | Purpose | Hard Boundary (`NEVER`) |
|---|---|---|---|---|
| **Myro** *(Product & Transactional)* | `himyro.com` (`www.himyro.com`, `api.himyro.com`, `hello@himyro.com`) | Students, freshers, early-career job seekers (India first) | Core CV-tailor-apply-prep product, auth & Razorpay transactional email, public proof hubs (`/hiring`, `/ghost-index`, `/partners`, `/mcp/open`) | **NEVER** send cold B2B outreach from `@himyro.com`. Protects transactional inbox deliverability (`AUTH1`). |
| **Myro Research** *(Institutional & B2B)* | `myro.co.in` (`shruti@myro.co.in`, 301 HTTPS → `https://www.himyro.com/partners`) | Tier-2/3 private MBA & Engineering colleges, EdTechs, RPO/staffing & GCC hiring teams | Institutional hiring intelligence, complimentary 30-PDF library, NAAC/Board-of-Studies curriculum audits, B2B data pilots | **NEVER** pitch ₹199 consumer packs or job-board copy from `myro.co.in`. |
| **Myro Social** *(Consumer Distribution)* | `myrojobs.com` · `@myrojobs` (Instagram / YouTube) | Job seekers & students | Verified hiring lists, CV-surgery reels, Myro Owl shorts | **NEVER** use `myrojobs.com` for B2B or institutional outreach (`"jobs"` triggers recruiter-spam framing). |

---

## 2. Canonical Personalities Matrix (`MUST`)

Myro speaks through **four distinct personalities**. Every draft MUST declare its personality before writing. **Never blend two personalities in one message.**

| Personality | Owner / Sender | Pronoun & Tense | Register & Role | Authoritative Spec |
|---|---|---|---|---|
| **1. Myro Brand** | `himyro.com` UI · Newsletter · LinkedIn Company Page · Free PDF Library · Community data replies | UI: `"you"` (imperative, present) · Editorial: `"we"` (past for counts, present for findings) | Calm, precise, observational. Data is the authority. Sits beside the reader and shows what is true. | This file · [NEWSLETTER_STANDARD.md](NEWSLETTER_STANDARD.md) |
| **2. Shruti Pathak — Myro Research** | `Shruti Pathak <shruti@myro.co.in>` (`Partnerships & Research \| Myro Research`) | `"I"` for personal attribution + `"we"` for Myro Research team · present | Senior institutional research desk. Respectful Indian academic/executive etiquette (`Dear Prof./Dr./Mr./Ms.`, `Warm regards`), ~85–100 words, one claim per sentence, zero links/attachments/price in Email 1. Reply-triggered Email 2 delivers free research and hands warm calls to Shivam. | [OUTREACH.md](OUTREACH.md) §2 |
| **3. Shivam Pathak — Founder** | Shivam's LinkedIn profile · personal email · 15-min B2B discovery & close calls | `"I"` · present for asks, past for stories | Direct founder & builder authority. Closes B2B/campus calls, writes personal 1-to-1 founder notes, posts first-person data observations on LinkedIn, and handles alumni/friends in dedicated personal registers. | [SHIVAM_VOICE.md](SHIVAM_VOICE.md) |
| **4. Myro Social Characters** | `@myrojobs` (Myro Owl · CV-on-screen reels) | `"you"` · present | Concrete, visual, zero clickbait. Shows real verified MNC openings or real red-to-green CV fixes. Own Suno audio only. | [COMPETITORS.md](COMPETITORS.md) §4 · [LAUNCH_VIDEOS.md](LAUNCH_VIDEOS.md) |

### Non-Mixing Boundaries (`NEVER`)
- **Myro Brand** and **Myro Research** NEVER mention Shivam's personal job history or use `"I"` without a named speaker.
- **Shivam Pathak** NEVER speaks as `"we at Myro"` in personal 1-to-1s or referral asks.
- **Shruti Pathak (Myro Research)** NEVER writes casual consumer copy (`"Hiya"`, `"Hope this finds you well"`, `"Check out our app"`), NEVER pitches B2C ₹199 packs, and NEVER sends autonomously without human review (`TITAN_ALLOW_SEND=false` during draft-only warm-up).

---

## 3. Universal Copy Contract (Applies to All Four Personalities)

### Mandatory Rules (`MUST`)
1. **Concrete.** `"Upload your CV"` or `"May I send the brief over?"` — never `"engage with opportunities"` or `"explore synergies"`.
2. **One claim per sentence.** Split dense multi-stat sentences; every sentence carries one clear point.
3. **Numbers carry the claim.** `"26.0% of finance openings (429 of 1,648)"`, never `"many fresher jobs"`.
4. **Named, dated, with denominator.** Every external stat includes its snapshot date (`1 Dec`, `17 Dec`, `23 Dec`) and denominator (`283 MNC portals`, `802 of 8,845`). ISO dates (`2026-12-24`) in tables/logs; `"24 Dec"` in prose. No space in `₹199`, `78%`.
5. **Calm.** Zero exclamation marks outside a verbatim quote. Zero hype.
6. **State what a thing is.** Write `"A Mumbai office is a satellite; Bengaluru is the engine."` Avoid `"X is not Y"` and `"rather than"` contrast scaffolding.
7. **Privacy (`PV1`).** Every external surface, PDF, newsletter, and B2B outreach note uses **aggregate public employer listings only** — never individual user CVs, emails, matches, or private application records.

### Banned Vocabulary & AI Tells (`NEVER`)
- **Retired product terms (banned everywhere):**
  - `Forge` → use **`Practice`**
  - `Intel` → use **`Live Job Data`**
  - `Mission Control` → use **`Home`** / **`Today`**
  - `Ninja Name` → use **`Public Name`**
  - `XP` → use **`Myro Coins`** *(renamed end-to-end 2026-06-22, `DECISIONS.md` `XP1`)*
- **Banned hype & corporate clichés:** `synergy`, `leverage` (verb), `ecosystem`, `holistic`, `journey`, `robust`, `seamless`, `unlock`, `game-changer`, `revolutionize`, `disrupt`, `cutting-edge`, `world-class`, `best-in-class`, `industry-leading`, `guaranteed shortlist`, `high package`.
- **Banned AI tells & spam openers:** `Hope this finds you well`, `Just wanted to`, `We came across your profile`, `In conclusion`, `It is worth noting`, `rapidly evolving`, `ever-changing landscape`, `embark on`, `at the end of the day`, `we are thrilled/excited/humbled/proud`, sentences starting with `Indeed,`, `Furthermore,`, `Moreover,`, three adjectives in a row, emoji in email/article body copy, **more than 1 em-dash per paragraph** (prefer periods or colons).

---

## 4. Channel Specifications

| Channel | Personality | Shape & Ask | Hard Prohibitions (`NEVER`) |
|---|---|---|---|
| **Product UI** | Myro Brand (`you`) | Chrome <= 3 words from user's side. If UI shows state, omit redundant prose. Rules: [ANTI_SLOP.md](../specs/ANTI_SLOP.md). | `"just"`, `"amazing"`, `"experience"`, `"locked"` |
| **Newsletter & Free PDF Library** | Myro Brand (`we`) | Slide-first chapters of [INDIA_JOBS_REPORT.md](INDIA_JOBS_REPORT.md). Full rules: [NEWSLETTER_STANDARD.md](NEWSLETTER_STANDARD.md). | CTA in body prose; predictions/forecasts |
| **Institutional / B2B Email** | Shruti Pathak — Myro Research (`myro.co.in`) | Email 1: 4 short paragraphs (~85–100 words), 1 dated city/sector fact, permission ask. Email 2 (on reply only): free 30-PDF library + Shivam Calendly. Spec: [OUTREACH.md](OUTREACH.md). | Links, attachments, or prices in Email 1; autonomous sends |
| **Founder 1-to-1 & Calls** | Shivam Pathak (`I`) | <= 4 sentences for cold 1-to-1s; 15-min structured discovery-to-pilot script on calls. Spec: [SHIVAM_VOICE.md](SHIVAM_VOICE.md). | Brand `"we"` copy; mass-merge openers |
| **LinkedIn Company Page** | Myro Brand (`we`) | Hook <= 150 chars, 5–7 short lines (<= 1,300 chars), document PDF or visual, link in first comment. Never duplicate Shivam's profile post within 7 days. | `"Excited to announce"`, `"Thrilled"`, `"Humbled"`, >3 hashtags |
| **Instagram (`@myrojobs`)** | Myro Social (`you`) | Carousel: 1 storyline line per slide; Reel: 8–12s hiring list or 35–45s Myro Owl; bio link fixed to `himyro.com` CV upload. | Designed poster templates; fake office photos; commercial film audio |
| **B2B Deck** | Myro Research (`we`) | One claim per slide, evidence + source line under every figure, projections explicitly labelled. | >5 bullets/slide; unsourced claims |
| **Press** | Myro (`Myro`) | Inverted pyramid (who, what, when), one founder quote, contact line (`hello@himyro.com`). | `"We believe"`, `"our mission is"`, speculation |

---

## 5. Visual & Typography Specification

- **Palette contract:** Monochrome base + one functional accent. Canonical colour and motion tokens live ONLY in [`frontend/app/design-tokens.css`](../frontend/app/design-tokens.css) and [DESIGN_SYSTEM.md](../docs/DESIGN_SYSTEM.md).
  - `--tm-brand` (`#00f5d4` teal): Myro mark and completion moments only.
  - `--tm-interactive` (`#4fc7f6` dark / `#0072be` light): interactive controls, links, focus rings.
  - `--tm-success` / `--tm-warning` / `--tm-danger`: semantic state only, never decoration.
- **Mark:** Solid aperture ring + signal dot (`frontend/public/brand/`), never gradient, clear space equal to stroke height.
- **Typography:**
  - Product UI: `--tm-font-sans`; figures in `--tm-font-mono`.
  - Long-form editorial & audits: `Newsreader` (`--tm-font-reading`).
  - CV exports & Research PDFs: clean sans body (`Geist` / system sans) + serif editorial title (`Georgia` / `Newsreader`), minimum 10pt print body / >= 14px web body.
  - Carousels (1080×1350) & OG cards (1200×630): `Geist 500`, strictly two type sizes (`84px` / `38px` on slides), bone ink on dark Myro field, five equal vertical bands.
- **Motion:** Ease-out `200ms` (`--tm-dur`) / `380ms` (`--tm-dur-slow`), zero bounce, `prefers-reduced-motion` always respected.

---

## 6. Mandatory Pre-Publish Gates (`MUST`)

Before any newsletter, outreach template, PDF, or social copy is staged or sent:

```bash
bash scripts/lint-vocab.sh <draft-file>
```

Where installed locally, also run:

```bash
node ~/.claude/skills/write-like-human/scripts/ai-tells-lint.mjs <draft-file>
```

Both MUST pass with zero violations. Fix flagged lines by rewriting cleanly — never argue with a lint.
