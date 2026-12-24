# Myro — Outreach & Personality Routing Specification
### Canonical Spec · v2.0 · 2026-12-24

This specification defines **who reaches out, from which domain/account, in which personality, under what send caps, and where pipeline state lives**. No personal names, prospect emails, or outreach logs are ever committed to git.

Related specs: [BRAND.md](BRAND.md) · [SHIVAM_VOICE.md](SHIVAM_VOICE.md) · [REVENUE_AGENT.md](REVENUE_AGENT.md) · [REFERRAL_ASKS.md](REFERRAL_ASKS.md).

---

## 1. Canonical Outreach Routing Table (`MUST`)

| Outreach Motion | Target Audience | Personality & Sender | Domain / Channel | Approval Gate | System of Record |
|---|---|---|---|---|---|
| **Wave 1 · Campus Cold Email (Primary)** | **Tier-2 & Tier-3 Private MBA & Engineering Colleges** (TPOs, Placement Heads, Deans – Academics, IQAC/NAAC Chairs) | **Shruti Pathak — Myro Research** (`shruti@myro.co.in`) | `myro.co.in` (Titan Pro Light · 301 → `himyro.com/partners`) | Draft-only (`TITAN_ALLOW_SEND=false`); human review in `email.myro.co.in` → `Drafts` | Shared Google Sheet `B2B_Pipeline` + Shared Doc `YYYY-MM-DD Findings` |
| **Wave 2 · EdTech & GCC/RPO Cold Email** | EdTech Placement Heads, Mid-Market RPO / Staffing & GCC Leaders | **Shruti Pathak — Myro Research** (`shruti@myro.co.in`) or **Shivam** (LinkedIn) | `myro.co.in` (email) / Shivam LinkedIn | Draft-only review before send | Shared Google Sheet `B2B_Pipeline` |
| **Founder 1-to-1 & Closing Calls** | Warm replies, Calendly bookings, Founder-to-Founder LinkedIn DMs | **Shivam Pathak — Founder** ([SHIVAM_VOICE.md](SHIVAM_VOICE.md)) | Shivam's LinkedIn / `calendly.com/himyro/myro-discovery` | Shivam approves & executes | Shared Google Sheet `B2B_Pipeline` |
| **LinkedIn Company Page Invites** | Students & recent grads (<= 5–7 yrs exp, India) | **Myro Brand** (`Myro Career Intelligence` page) | LinkedIn Page Admin (50 free credits/mo, refill on 30th) | Sent from Shivam's Chrome during monthly hiring-list week | LinkedIn Invites screen |
| **Community Data Answers** | Live job-search threads (Reddit / HN, <= 14d old, comment <= 5d) | **Myro Brand** (`"we"`) | Reddit / HN | Shivam approves draft | `~/Myro-local/marketing/outreach/seeding/` |
| **Personal Job Referrals** | Employees at target companies | **Shivam Pathak** ([REFERRAL_ASKS.md](REFERRAL_ASKS.md)) | Shivam's LinkedIn / email | Shivam approves & sends | `~/Myro-local/marketing/outreach/referrals/` |

---

## 2. Personality #2 Spec — Shruti Pathak (`Myro Research`, `shruti@myro.co.in`)

This is the authoritative specification for all institutional and campus email outreach sent under **Myro Research**.

### A. Identity & Infrastructure Contract
- **From Name:** `Shruti Pathak` · **Email:** `shruti@myro.co.in`
- **Signature (exact):**
  ```text
  Warm regards,
  Shruti Pathak
  Partnerships & Research | Myro Research (myro.co.in)
  ```
- **Web landing:** `myro.co.in` permanently redirects (301 HTTPS) to `https://www.himyro.com/partners`.
- **DNS authentication (verified 2026-12-24):** MX (`smtp.secureserver.net`, `mailstore1.secureserver.net`), SPF (`v=spf1 include:secureserver.net -all`), dual DKIM (`secureserver1/2._domainkey`), DMARC (`p=quarantine`).
- **Local MCP safety gate:** Credentials in gitignored `mcp-servers/titan-email-mcp-server/.env.shruti` (`chmod 600`) with `TITAN_ALLOW_SEND=false`. Agents stage drafts via `titan_save_draft` ONLY; nothing sends autonomously.

### B. Target Priority & Pricing Anchor (Locked 2026-12-24, Shivam)
- **Primary Priority:** **Tier-2 & Tier-3 Private MBA and Engineering Colleges FIRST** across Greater Noida/NCR, Pune, Navi Mumbai/Mumbai, Bengaluru, Hyderabad, Chennai, followed by Jaipur, Indore, Ahmedabad, and Coimbatore.
- **Deferred:** Tier-1 schools (MDI, SPJIMR, NMIMS SBM, SIBM, etc.) are marked `Deferred_Tier1_Later` until Tier-2/3 pilots convert.
- **Offer Ladder (discussed only after reply / on Shivam's call — NEVER in Email 1):**
  - **Starter Pilot:** `₹15,000–₹25,000` (1-page syllabus-vs-openings skill audit + city recruiter tracker). **Do not offer a batch CV readiness report:** nothing builds one yet, and sending a college its students' CV results needs each student's consent first (`PV1`).
  - **Annual Campus Pack:** `₹50,000–₹1,50,000 / year` (Quarterly MNC Skill Briefs + NAAC Criterion 1 Industry-Alignment Report + Full Graduating Cohort CV Tailoring & Verified MNC Access).

### C. Email 1 Contract — Cold Institutional Hook (`MUST`)
- **Format:** Plain text ONLY. **Zero links, zero attachments, zero tracking pixels, zero prices.**
- **Length:** 4 short paragraphs, **80–105 words total**. Readable in 15 seconds on a phone.
- **Greeting:** Indian academic/executive etiquette: `Dear Prof. <Last Name>,` / `Dear Dr. <Last Name>,` / `Dear Mr./Ms. <Last Name>,`.
- **Four mandatory beats (one claim per sentence):**
  1. **Authority (1–2 sentences):** `"I lead institutional research at Myro Research. We track <live count> live openings directly from <company count> MNC career portals across India."`
  2. **Dated local proof (2 sentences max):** One verified, dated city or stream stat + one entry-level stat from the December edition (`frontend/lib/partners/campus-2026-12.json`: 26.0% of finance openings, 429 of 1,648, accept two years or less; software 7.4%, 336 of 4,535; 23 Dec), every figure with its date and denominator. **Withdrawn 2026-12-24, never quote:** every ghost-job rate (33.1%, 34.3%, BFSI 57.6% / 60.8%). 187 of the 253 roles behind them were CRISIL listings our checker had read at a wrong address, and the index never covered job boards. **Also never write** "posted in the last 30 days": `new_roles_30d` counts when Myro first read a role.
  3. **Complimentary value (2 sentences max):** Mention the free 3-page **December 2026 Campus Hiring Brief** tied directly to **2027 placement prep** and **NAAC / Board of Studies industry-alignment reviews**.
  4. **Permission CTA (1 sentence):** `"May I send the brief over for your team?"`
- **Recipient verification (`MUST`):** Only pre-fill `To:` with an official institutional address verified directly on the college's `.edu.in` / `.ac.in` / `.org` site. Never guess email formats.
- **Lint gate:** Every draft MUST pass `bash scripts/lint-vocab.sh` and `ai-tells-lint.mjs` with zero violations (max 1 em-dash/paragraph — prefer periods/colons).

### D. Email 2 Contract — Reply-Triggered Delivery (`MUST`)
Sent **only after** a prospect replies positively:
1. Deliver the open-access **Myro Research Free India Jobs Library** (zero signup wall, shareable with faculty & students):
   - Master Index Google Doc (Dec 2026 Campus Brief + 27 Research Issue PDFs): `https://docs.google.com/document/d/1Rok-DBM_bdBvN5yg67Ow6V286ZbbKDNs7eqldQr4L3g/edit`
   - Public 30-PDF Google Drive Folder: `https://drive.google.com/drive/folders/142ynaFxJY7iWPBzSexfjAFHMKgTMtrMC`
   - Live hiring dashboard: `https://myro.co.in`
2. Offer a **15-minute live walkthrough with Founder Shivam Pathak** (`https://calendly.com/himyro/myro-discovery`) to pull a live Syllabus-vs-MNC Skill Audit for their exact target recruiters.

### E. Deliverability & Warm-Up Caps (`MUST`)
- **Week 1 (Days 1–7):** Max **5–10 emails/day** from `shruti@myro.co.in`.
- **Week 2 (Days 8–14):** Max **15–20 emails/day** only if bounce rate < 3% and zero spam warnings.
- **Pause trigger:** Immediately halt sending and audit recipient verification if bounce rate exceeds 5%.

---

## 3. Shared Google Workspace Single Source of Truth

All B2B outreach agents (including the **9:00 AM IST Daily Revenue & Outreach Operator**) coordinate exclusively through two Google Workspace trackers:

1. **Pipeline Spreadsheet (`Myro Revenue & Outreach Pipeline`):**
   `https://docs.google.com/spreadsheets/d/1PxvWVbvGZ946wd6cPki9ttdIlyO7UQCpGkQ8RfbhNQo/edit`
   - `B2B_Pipeline` (append-only; read first to prevent duplicate orgs).
   - `Distribution_And_Outreach` (track G2/G3 assets, mailbox status, public library links).
   - `Revenue_Status` (**AUTO-PAUSE CONTROL:** append `Verified_External = YES` with `Amount_INR > 0` ONLY when real external ₹ clears; never log test accounts).
2. **Outreach & Findings Doc (`Myro Daily B2B Outreach & Revenue Packs`):**
   `https://docs.google.com/document/d/1A7dmbhMAQG21fM-PZSy-WXxh3SNiY6X5LzjaQZ4dgkA/edit`
   - Never overwrite `Overview` or existing `YYYY-MM-DD` daily tabs.
   - Hand off research or new protocols via a `YYYY-MM-DD Findings` tab.

---

## 4. Community Seeding & LinkedIn Page Invites (Myro Brand Lane)

### Community Answers (Reddit / HN)
1. Live thread only (posted <= 14d, active comment <= 5d, genuine question, links allowed).
2. Lead with one dated number from a published Myro issue; end with a question back to the OP.
3. One plain `himyro.com` mention near the end as source — never a signup pitch. Speak as `"we"`.

### LinkedIn Page Invites
- Spend all 50 monthly invite credits before they refill (the invite screen shows the date) in the monthly hiring-list week. Executed from Shivam's Chrome.
- **Engineering students and grads only for now, and nobody from IIM Lucknow** (Shivam, 2026-12-24). Leave out his Capgemini colleagues too. Students first, then the most recent graduates.
- The unfiltered list stops near 1,000 people and puts seniors first. Filter by School (an engineering college) and Location (India), press "Show more results" until it ends, and check the picks against the IIM Lucknow school filter, because a headline often leaves it out. Names stay offline in `outreach/page-invites/`.
