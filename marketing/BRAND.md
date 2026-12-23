# Myro brand: voice and visual
### Set 2026-12-11. The one brand authority for every surface.

Reduced from the `brand-guidelines` skill (May 2026), `BRAND_IDENTITY.md` (April)
and `docs/BRAND_TYPOGRAPHY_AUDIT.md`, all now in
`~/Myro-local/marketing/archive-2026-12-11/`. Where the code holds a value, the
code wins and this file names where: colour and motion tokens in
[`frontend/app/design-tokens.css`](../frontend/app/design-tokens.css), web layout
and type rules in [DESIGN_SYSTEM.md](../docs/DESIGN_SYSTEM.md), slide type in
`css()` of `scripts/build-newsletter-carousel.py`.

The newsletter's own rules: [NEWSLETTER_STANDARD.md](NEWSLETTER_STANDARD.md).
Who we reach and how: [OUTREACH.md](OUTREACH.md). When things go out:
[MARKETING_SCHEDULE.md](MARKETING_SCHEDULE.md).

## How Myro sounds

Calm, precise, observational. Data is the authority, never an opinion or a
platitude. Myro sits next to the reader and shows what is true; it does not
cheer from the sideline.

1. **Concrete.** "Save a target job", never "engage with opportunities".
2. **One claim per sentence.**
3. **Numbers carry the point.** "78% match", never "strong fit".
4. **Named, dated, specific.** A date and a count beat "recently" and "many".
5. **Calm.** No exclamation marks outside a quote. No hype.
6. **State what a thing is.** "A Mumbai office is a satellite", never "X is not
   Y". The house tell; grep for `is not`, `rather than` before shipping.
7. **One warm human aside** in a long piece, so a person is audibly there.

Never: synergy, leverage, ecosystem, holistic, journey, robust, seamless,
unlock, game-changer, revolutionize, disrupt, cutting-edge, world-class. Never
the AI tells: "In conclusion", "It is worth noting", "rapidly evolving",
"embark on", "at the end of the day", a sentence opening with "Moreover",
"Furthermore" or "Indeed", three adjectives in a row, more than two em-dashes in
a paragraph, emoji in body copy.

Retired product names never appear in copy: **Forge, Intel, Mission Control,
Ninja Name.** Myro Score and XP keep their names.

## Person and tense

| Surface | Person | Tense |
|---|---|---|
| Product UI | "you", imperative | present |
| Newsletter, LinkedIn company page | "we" | past for what happened, present for findings |
| Shivam's LinkedIn profile | "I" | past for stories, present for opinions ([SHIVAM_VOICE.md](SHIVAM_VOICE.md)) |
| Instagram caption | "you" | present |
| Deck | "we" | past for traction; any projection labelled as one |
| Press | "Myro" | present |
| Outreach | "I" | present |

Never mix two in one piece.

## Numbers, dates, people

- Digits for every number in UI and posts. ISO dates (`2026-12-11`) where they
  sort; "11 Dec" in prose. `₹199`, `78%`: no space.
- A published count comes from `loop_reach.py` or the issue's frozen snapshot,
  with its date. No prices in posts (MARKETING_SCHEDULE.md).
- Quoting a person: their written permission first, first name only, verbatim
  with `[…]` for cuts, and an artefact beside it (screenshot, date). A quote
  alone reads as made up.

## One ask

Every surface carries one call to action, and it names a concrete act: "Upload
your CV", "Tailor your CV to jobs like these". Never "Learn more".

- **Posts send people to the CV upload on himyro.com, never to the newsletter**
  (Shivam, 2026-11-22). The issue is the proof; the upload is the ask.
- A link people can read is plain `himyro.com`; tracking tags go only where the
  address is hidden (MARKETING_SCHEDULE.md).
- LinkedIn: the link goes in the first comment. Instagram: the one fixed bio
  link. X: the link in the last post of a thread.

## Each channel

| Channel | Shape | Never |
|---|---|---|
| **Product UI** | Chrome of three words or fewer, from the reader's side. If the UI shows a state, no text says it (CLAUDE.md). Rules: [ANTI_SLOP.md](../specs/ANTI_SLOP.md) | "just", "amazing", "experience", "locked" |
| **Newsletter** | [NEWSLETTER_STANDARD.md](NEWSLETTER_STANDARD.md) | a CTA in the body, a prediction |
| **LinkedIn** | Hook of 150 characters or fewer, 5 to 7 short lines, under 1,300 characters in all: hook, evidence, one ask. Every post carries an image, the issue's PDF document or a video. The same post never goes on the page and Shivam's profile within 7 days | "Excited to announce", "Thrilled to share", "Humbled", "I've been thinking a lot about", more than 3 hashtags |
| **Instagram** | A carousel caption is the slides' story, one line per slide (NEWSLETTER_STANDARD.md). A single image or reel: two lines, 110 characters. 3 to 5 hashtags, in the first comment: one broad, one niche, one Myro | "Swipe →" with no payoff, "Tag a friend", more than two emoji |
| **X** | Off the schedule since 2026-11-02. If it returns: 280 characters, threads of 7 at most, an image, the link last | hashtag stacks, "Here's why:", "Buckle up." |
| **Deck** | One idea a slide, claim then evidence then ask, explained by a diagram rather than cards of text, a source line under every number | more than 5 bullets, a projection with no basis |
| **Press** | Inverted pyramid: who, what, when up top, one founder quote, a contact line | "We believe", "our mission is", speculation |
| **Outreach** | [OUTREACH.md](OUTREACH.md) | "We came across your profile" |

Audience for every channel: students, freshers and people early in their
careers, India first. Never enterprise HR buyers or career-coach influencers.
Never lifestyle photos, motivational quotes, "day in the life" or memes.

## How Myro looks

**Monochrome, one accent.** Near-black or near-white surfaces; colour is the
exception and carries meaning. At most three accent-coloured elements on one
screen, one on a social image. A wash or a border is not an accent.

| Role | Token | Use |
|---|---|---|
| The mark | `--tm-brand` | The Myro mark and completion moments. Rare |
| Interactive | `--tm-interactive` | Links, primary buttons, focus rings |
| Status | `--tm-success`, `--tm-warning`, `--tm-danger` | State, never decoration |

Values live in `design-tokens.css` for both themes. A literal colour outside
that file is a bug (DESIGN_SYSTEM.md lists the anti-patterns).

**The mark** is the ring with its signal dot, solid, never a gradient, with clear
space the height of its stroke. Files: `frontend/public/brand/` (`myro-mark.png`,
`aperture-m.png`, the icons, `linkedin-cover.png`).

**Type.**

| Surface | Type |
|---|---|
| Product UI | The platform stack, `--tm-font-sans`, at every width. Numbers in mono (`--tm-font-mono`) |
| Long reading (newsletter prose, audit) | Newsreader, `--tm-font-reading` |
| CV sheet and PDF | Geist: a document, not chrome |
| Slides and OG cards | Geist 500, two sizes, all text in bone (NEWSLETTER_STANDARD.md, "Carousel type") |

Small type is for captions and in-product chrome. A first-time reader deciding
whether to trust Myro never gets 11 or 12px copy.

**Motion** is information: things ease in and reveal, nothing bounces.
`--tm-ease`, `--tm-dur` (200ms), `--tm-dur-slow` (380ms), and
`prefers-reduced-motion` always respected.

**Sizes.** Instagram feed 1080×1350 (4:5), stories and reels 1080×1920, OG cards
1200×630. The carousel builder renders slides and OG cards at 2x.

## Before anything goes out

```bash
bash scripts/lint-vocab.sh draft.md
node ~/.claude/skills/write-like-human/scripts/ai-tells-lint.mjs draft.md
```

Both clean, or the draft is revised. A lint is never argued with.
