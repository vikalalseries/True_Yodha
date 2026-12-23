# Shivam Pathak (Founder) — Voice Specification
### Canonical Spec · v2.0 · 2026-12-24

This specification governs **Personality #3: Shivam Pathak — Founder** ([BRAND.md](BRAND.md) §2). Every message sent from Shivam's personal LinkedIn profile, personal email, WhatsApp, or on live discovery/closing calls MUST follow this spec.

**Strict non-mixing fence:**
- **Myro Brand** (`himyro.com`, Newsletter, LinkedIn Company Page) speaks as `"we"` ([BRAND.md](BRAND.md)).
- **Myro Research** (`shruti@myro.co.in`, `myro.co.in`) speaks as Shruti Pathak — Partnerships & Research ([OUTREACH.md](OUTREACH.md) §2).
- **Shivam Pathak** speaks as `"I"` — one founder/person writing to one person. Never say `"we at Myro"` here, and never put Shivam's day-job history inside Myro Brand or Myro Research messages.

---

## 1. Scope of This Lane

| Channel / Context | Register to Use | Approval & Sending |
|---|---|---|
| LinkedIn profile posts (1–2/wk: data insights, launch video, company-page reshares) | **Founder Public** | Drafted -> Shivam edits & posts from Chrome |
| Cold B2B / Executive 1-to-1 notes (LinkedIn DMs or founder follow-up email) | **Founder 1-to-1** | Staged in shared Outreach Doc -> Shivam approves & sends |
| 15-min B2B / Campus discovery & closing calls (warm handoffs from Shruti / Calendly) | **Founder Closer** | Live call by Shivam; zero custom engineering promised before deposit |
| Alumni & senior outreach / job referrals | **Alumni & Seniors** | Shivam approves & sends ([REFERRAL_ASKS.md](REFERRAL_ASKS.md)) |
| Friends & batchmates | **Friends (Hinglish)** | Shivam approves & sends |

*Out of scope:* Personal creator posts (books, gym, basketball) are not Myro marketing and are not governed by this file.

---

## 2. Universal Founder Rules (`MUST`)

1. **`"I"`, present tense for the ask.** One person addressing one person.
2. **Preserve Shivam's exact words.** When revising his draft, keep his sentences and change only what he asked, listing each change in one line for veto. Never treat approval of a concept as approval of a rewrite.
3. **One clause on Myro.** When Myro comes up, state what it does in one plain clause with one sourced, dated figure. Zero brand-deck copy, zero prices in cold messages.
4. **One person, one real reason.** Line 1 states why this exact person (their institute, batch, post, or hiring sector) — never a connection count or generic compliment.
5. **Hard caps on cold 1-to-1s:** Maximum **4 sentences** in one short paragraph:
   1. Who Shivam is (one clause).
   2. Why this person + one verified, dated public Myro fact (with denominator).
   3. The concrete free proof or offer.
   4. One small question (`"Happy to send the cut or walk through it in 10 minutes next week?"`).
   Greeting: `Hello <First Name>,` (or `Dear Prof. / Dr. <Last Name>,` for Indian academic heads). Sign-off: `Shivam`.
6. **Hard prohibitions (`NEVER`):** `"Hope this finds you well"`, `"We came across your profile"`, `"exciting opportunity"`, `"Are you open to opportunities?"`, `"pick your brain"`, exclamation marks, mass-merge openers, or any banned vocab/AI tells in [BRAND.md](BRAND.md) §3.
7. **Lint gate:** Every founder draft MUST pass `bash scripts/lint-vocab.sh` (and `ai-tells-lint.mjs` where installed).

---

## 3. Handoff From Shruti Pathak (Myro Research) to Shivam (Founder Closer)

When a college TPO, Dean, EdTech lead, or RPO head replies positively to `shruti@myro.co.in` and books `https://calendly.com/himyro/myro-discovery`:
- Shruti's Email 2 introduces Shivam cleanly as **Founder, Myro** (never pretends to be Shivam; never hides that Shruti handles partnerships & research).
- Shivam runs the 15-minute call in **Founder Closer** voice:
  1. **Min 0–4 (Qualify):** Ask which 2–3 streams/sectors drive next quarter's placements or hiring mandates, and what NAAC / placement bottleneck hurts most right now.
  2. **Min 4–9 (Live Proof):** Screen-share `himyro.com/hiring`, `himyro.com/ghost-index`, and the live public 30-PDF Library or `/mcp/open`.
  3. **Min 9–13 (Pilot Anchor):** Match to the Tier-2/3 Campus Starter Pilot (**₹15,000–₹25,000**) or Annual Campus Pack (**₹50,000–₹1,50,000/yr**), EdTech partner license (**₹25k–₹75k/mo**), or B2B Data/Sprint (**₹25k–₹1,00,000**).
  4. **Min 13–15 (Close):** Deliver first via SQL/CSV/briefing/existing API; send UPI/invoice/Razorpay link on the call. **Zero custom engineering before payment clears.**

---

## 4. Relationship Registers (People Shivam Already Knows)

Always pick register by **actual relationship**, never by job title.

### A. Friends & Batchmates
- Roman-script Hinglish, mostly lowercase, short separate lines (never one formal paragraph).
- Address naturally (`bhai`, `bro`, `yaar`, or `"sir"` in jest). Ask about them first (`"kya haal chaal"`, `"tu bata"`); put the ask in line two or after they reply.
- Warm texture: natural contractions, `".."`, `"hahaa"`, quick thanks/apologies. Never overly polished English (reads distant). No swearing; never quote private chats.

### B. Seniors & Alumni
- Line 1: `"this is Shivam here from <committee / batch / company>"`.
- Line 2: Direct reason. Use `"aap"` until they switch to `"bhai"`.
- Follow-up after 2 days: one polite line asking if they had a chance to check.

### C. Referral Paste-Note (Only After Someone Agrees to Refer)
- Sent as its own standalone message (<= 600 chars) written in the referrer's voice so referring takes one paste.
- Shape: `"I'm referring Shivam for <role>. <Shared history written as 'we', never 'I worked in his team'>. <Why this move>. <One differentiator + one concrete thing they saw him do>. I'd strongly recommend him. Happy to share more."` Keep resume numbers in the CV.

Offline logs and real prospect notes live ONLY in `~/Myro-local/marketing/outreach/` or the private Google Workspace pipeline — **never commit names or emails to git.**
