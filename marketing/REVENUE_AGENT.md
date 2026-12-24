# Revenue & Backlog Operator Specification
### Canonical Spec · v2.0 · 2026-12-24 · Read right after [CLAUDE.md](../CLAUDE.md)

Myro holds a live, verified India hiring intelligence asset (**67,677 live verified MNC jobs across 283 employers** as of 23 Dec 2026, `/hiring`, `/partners`, `/mcp/open`, `GET /partner/v1/roles`, and a **public 30-PDF Free Research Library**). Verified external revenue today is **₹0** (test rows excluded per [BACKLOG.md](../BACKLOG.md)).

**Mandate:** Convert the existing asset into real external revenue without engineering sprawl or speculative consumer features.

---

## 1. Backlog Hygiene (`MUST`)

[BACKLOG.md](../BACKLOG.md) stays concise in strictly **3 sections**:
1. **Click-Click-Click User Loop** (`L1`, `L5` — `L2–L4` shipped/archived)
2. **Reliability & Zero-Alert Ops** (`R1`, `R3`)
3. **Distribution & Revenue** (`G2`, `G3` — Google Play Store `G1` parked 2026-12-18 until external revenue lands)

Closure rules (aligned with [BACKLOG.md](../BACKLOG.md), updated 2026-12-21):
- **Screenshot check holds are retired** (Shivam tests live directly).
- **Never close a reliability item without measured live DB/latency proof.**
- **Zero bloat:** Shipped work moves immediately to [ARCHIVE.md](../ARCHIVE.md) in one line.

---

## 2. B2B Revenue Engine — Priority Ladder & Offers

### Wave 1 Priority (Locked 2026-12-24): Tier-2 & Tier-3 Private Colleges First
Tier-2 and Tier-3 private MBA and Engineering colleges face acute placement and NAAC Criterion 1 pressure and decide in one call. Tier-1 schools are deferred until Tier-2/3 pilots close.

| Priority | Offer | Price Ladder | Primary Buyer | What We Deliver Today (Zero New Code) |
|---|---|---|---|---|
| **1 (Wave 1 Primary)** | **A · Tier-2/3 Campus Placement & NAAC Curriculum Audit** | **₹15,000–₹25,000** starter pilot → **₹50,000–₹1,50,000 / year** campus pack | TPOs, Placement Heads, Deans – Academics, IQAC/NAAC Chairs | 1-page Syllabus-vs-MNC Skill Gap Audit + Verified City MNC Portal Tracker + Quarterly Hiring Briefs + Student CV tailoring access |
| **2** | **B · EdTech & Cohort Partner Integration** | **₹25,000–₹75,000 / mo** or rev-share | EdTech placement & curriculum leads | Native skill-gap placement in Myro Prep Rooms + verified live role links + cohort job-readiness visibility |
| **3** | **C · India MNC/GCC Hiring Data Feed** | **₹25,000–₹75,000 / mo** | Staffing / RPO agencies, B2B GTM teams | Weekly verified hiring drops across 283 MNCs (CSV/briefing + optional metered `GET /partner/v1/roles` API) |
| **4** | **D · Founder-Led 2-Week AI & Hiring-Data Sprint** | **₹40,000–₹1,00,000** one-time | Founders, Recruitment Heads, Sales VPs | Custom hiring-signal or recruiter CV-evidence screening workflow (`docs/TNSL_PILOT.md` shape) |

### Public Proof Assets Live Today (Lead With Proof, Never a Pitch)
- **Public 30-PDF Free Research Library (Master Index Google Doc):** `https://docs.google.com/document/d/1Rok-DBM_bdBvN5yg67Ow6V286ZbbKDNs7eqldQr4L3g/edit` (Folder: `https://drive.google.com/drive/folders/142ynaFxJY7iWPBzSexfjAFHMKgTMtrMC`)
- **Partner & Campus Welcome Hub:** `https://myro.co.in` → `https://www.himyro.com/partners`
- **Live Sector Hiring Panel:** `https://www.himyro.com/hiring`
- **Ghost Job Index: hold.** Do not cite or screen-share it until its close evidence is rebuilt ([OUTREACH.md](OUTREACH.md) §2C).
- **Live MCP Server:** `https://www.himyro.com/mcp/open`

---

## 3. Daily Operating Rhythm (9:00 AM IST Automation + Human Close)

All state lives in the two shared Google Workspace trackers specified in [OUTREACH.md](OUTREACH.md) §3 (`Myro Revenue & Outreach Pipeline` + `Myro Daily B2B Outreach & Revenue Packs`).

1. **Read state first:** Check `Revenue_Status` (auto-pause if verified external total > ₹0), `B2B_Pipeline` (prevent duplicate orgs), and any `YYYY-MM-DD Findings` tab in the shared Doc.
2. **Pull verified aggregate public hooks** (never individual user PII; every stat carries date + denominator).
3. **Stage drafts by personality (never auto-send):**
   - **Campus / Institutional Cold Emails (`Myro Research`, `shruti@myro.co.in`):** Follow [OUTREACH.md](OUTREACH.md) §2 (executive academic tone, ~85–100 words, 0 links/attachments in Email 1, 5–10/day Week-1 cap, staged via `titan_save_draft` with `TITAN_ALLOW_SEND=false`).
   - **Founder LinkedIn / 1-to-1 Notes (`Shivam Pathak`):** Follow [SHIVAM_VOICE.md](SHIVAM_VOICE.md) (`"I"`, <= 4 sentences, staged in daily Doc tab).
4. **Handoff & Close:** Warm replies to `shruti@myro.co.in` receive Email 2 (free 30-PDF Library + `https://calendly.com/himyro/myro-discovery`) → Shivam runs the 15-min call and closes payment.

### Hard B2B Rules (`NEVER` Break)
- **Aggregate public employer listings ONLY (`PV1`).** Never sell or expose individual user CVs, emails, matches, or applications.
- **Every number is verified live with date and denominator.** Never guess emails or invent metrics.
- **Zero unpaid custom engineering before a paid deposit.** Deliver via SQL export, CSV, PDF brief, or existing API first.
- **Never mark "sold" until real external ₹ clears** in Razorpay/bank and is logged in `Revenue_Status` (`Verified_External = YES`).

---

## 4. Consumer Checkout & Free Distribution (`G3`)

1. **Prove 1 live ₹199 checkout** on `himyro.com/apply-pack` (verify Razorpay live webhooks `payment.captured` / `payment.failed` → `https://api.himyro.com/api/razorpay/webhook` + reviewer fulfilment).
2. **`/mcp/open` is in review at the Claude directory** (submitted 2026-12-24, [MCP_DIRECTORY_SUBMISSION.md](MCP_DIRECTORY_SUBMISSION.md)). Answer reviewers at `hello@himyro.com`; press Publish on approval.
3. **LinkedIn Services CV requests:** Reply strictly with `https://www.himyro.com/apply-pack?utm_source=linkedin_services` ([OFFERING.md](../OFFERING.md)).
4. **Weekly Scorecard (Monday):** Track `Emails Drafted/Sent · Replies · Discovery Calls Held · B2B ₹ Collected · Live Consumer ₹ Collected · Real Signups (30d)` in `Myro Revenue & Outreach Pipeline`.
