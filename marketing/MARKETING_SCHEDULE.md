# Marketing schedule — the weekly rhythm and the gates

Set 2026-10-22. Since 2026-12-12 Shivam approves each post and the Marketing agent
posts it ([AGENT.md](AGENT.md)). Times are IST.

**Reset on 2026-11-22: [DISTRIBUTION_TEARDOWN.md](DISTRIBUTION_TEARDOWN.md)** (months of
posts, 0 signups). Shivam's answers: the company page, renamed Myro Career Intelligence,
stays the main LinkedIn channel; Shivam's profile posts once or twice a week as the
newsletter's voice and points people to the page. Backlog posts go out with their dates
removed (trends hold over a month or a quarter). New posts reuse the data we already
pulled, even a month old, and never read Supabase to write a post (2026-11-25). Shivam
records a short reel a week, and demo videos of Myro for YouTube, LinkedIn and Instagram.

**What is drafted, planned and posted lives in the Distribution Tracker at
[himyro.com/admin/growth](https://www.himyro.com/admin/growth)**: one row per
post, with its date, copy and tracked link. Mark a post done there with its live
URL. This file only says when things go out and what each must pass first.

Which issue is next: [NEWSLETTER_QUEUE.md](NEWSLETTER_QUEUE.md). What a launch
video may show: [LAUNCH_VIDEOS.md](LAUNCH_VIDEOS.md). How every reel and video is found,
written, shot and grown: [VIDEO_CRAFT.md](VIDEO_CRAFT.md). The Instagram and LinkedIn
profiles, and Instagram's next posts: [INSTAGRAM_PROFILE.md](INSTAGRAM_PROFILE.md).

## The week

| Day | IST | What | Where |
|---|---|---|---|
| Tue | 10:00 | Newsletter issue goes live | himyro.com/newsletter |
| Tue | 10:30 | That issue's post | LinkedIn company page |
| Wed | 19:00 | That issue's carousel | Instagram |
| Thu | 10:00 | Launch video | LinkedIn, Shivam's profile |
| Sat | 10:00 | Same video as a reel | Instagram |

Newsletter posts go on the company page (Shivam, 2026-11-22: he stays employed
elsewhere, so his profile carries one or two posts a week, not the whole load). Launch
videos go on Shivam's profile, so the same post never sits on both within 7 days
([BRAND.md](BRAND.md)). Instagram goes on Saturday morning
because the old brand guide named weekend mornings as the student segment's best window.

X is off the schedule (Shivam, 2026-11-02): 1 post, 0 followers, and every thread
is posted by hand. Revisit once LinkedIn and Instagram hold for a month.

## The next four weeks (proposed 2026-12-23, waiting on Shivam)

What the reference accounts do is in [COMPETITORS.md](COMPETITORS.md), section 4. This runs
over the week above: about five Instagram posts a week, three reels and two carousels.
Targets are what we aim for, set from our two reels at 258 and 436 views. None is a forecast.

| Week | Goes out | Aim by its end |
|---|---|---|
| 1 · 24–30 Dec | December list with the new cover · list reel, "Comment LIST" · CV fixed on screen · Owl EP 02 · one question on camera. The bio, three pinned posts, the 50 LinkedIn page invites (before the refill on the 30th) | One post past 1,000 views, 100 followers |
| 2 · 31 Dec–6 Jan | **January list**, carousel and reel · two CV reels · the software track, ten companies deep | One post past 5,000, 250 followers |
| 3 · 7–13 Jan | The best hook so far, run again with new data · two joint posts with a college club or a creator · the finance track · ghost jobs reel | One post past 10,000, 500 followers |
| 4 · 14–20 Jan | "Companies hiring in the last 15 days of January" · the best post again · Owl EP 03 | One post past 25,000, 1,000 followers, 20 tracked signups |

- **Every Monday:** read the four accounts and our own posts, add rows to `reference-posts.csv`,
  and write down which hook won. Two posts under 500 views in one format, and it changes.
- **"Comment LIST"** gets `himyro.com/companies`. Replies are by hand up to about 50 a post;
  past that Shivam connects a reply tool to the account.
- **The January list needs** the stale-jobs fix and a clean scrape first: Accenture could not
  be counted in December, and `/companies` still shows its old roles.
- **Only Shivam can do:** the bio and pins, stories, one filming session a week, invites to
  creators he knows.
- **After week 4** we keep the two formats with the most sends and signups and drop the rest.

## The monthly hiring list

Asked for by Shivam 2026-12-23, after [@interview_prep_here's October list](COMPETITORS.md)
(11.7K likes). Top five companies in each of five tracks (software and IT, data and AI,
core engineering, finance and risk, sales and marketing), and who hires at 3 years or less.

- **When:** the first week of the month, Instagram and the LinkedIn company page, not on the
  same day. December 2026 went late because the format was new.
- **Then one track a week** in the Wednesday Instagram slot: the same data, ten companies deep.
- **Data:** the month's all-band snapshot (`~/Myro-local/marketing/data/YYYY-MM/`: `snapshot.py`
  one band per run, then `figures.py`). Count only roles seen on the employer's page that
  month. In December that dropped Accenture: 99% of its roles were last seen in November.
- **Page invites go out the same week** ([OUTREACH.md](OUTREACH.md)), so the people invited
  land on a page whose top post is the list.
- **Cover:** the hook in one line, then the five tracks as bullets with their open roles, so
  one look says what the list is (Shivam, 2026-12-23).
- **Copy:** `scripts/newsletter-carousel-specs/YYYY-MM-top-hirers-distribution.md`.

This is the floor: two LinkedIn, two Instagram, one issue a week. The brand guide
allows more. Add slots only once these hold for a month.

## Before anything goes out

- **Newsletter:** angle, chart and heading agreed with Shivam before drafting.
- **Carousel:** Shivam agrees its storyline, the slide headlines in order,
  before the slides are built (NEWSLETTER_STANDARD.md, "Carousel: a story").
  When the issue ships, delete its NEWSLETTER_QUEUE row and add its posts to the
  tracker. Its copy lives in `scripts/newsletter-carousel-specs/issue-NNN-distribution.md`.
- **Ghost Index rates:** issue 023's posts quote them, and the index recomputes.
  Re-read the figures against `/ghost-index` before those posts go out. On
  19 Nov it still showed AB InBev, Palo Alto Networks and Barclays near the
  issue's rates, Cisco at 0% against the issue's 29.4%, and none of the other six.
- **Launch video:** someone listens to the soundtrack first. Nobody had listened
  to any of the three as of 2026-10-22. An extension video waits for the store
  version. Its copy lives beside it in `~/Myro-local/launch-videos/brag-output*/linkedin.txt` and `instagram.txt`.
- **Copy:** [BRAND.md](BRAND.md) for the channel, then
  write-like-human. Both lints in BRAND.md pass (`ai-tells-lint.mjs`, `scripts/lint-vocab.sh`).
  No prices, no counts except `loop_reach.py` with its date, no auto-apply.
  A video's caption adds what the video does not show, never its storyline. Say "we track
  the career pages", never "we read". Name the month, never the day (Shivam, 2026-12-23).
- **Links go to the product, never the newsletter** (Shivam, 2026-11-22). Every
  post sends people to the CV upload on `himyro.com`'s home page; the issue is
  the proof, the upload is the ask. Through 22 Nov, while posts pointed at the
  newsletter, 0 of the 11 attributed signups came from Instagram or LinkedIn.
  **A link people can read is plain `himyro.com`** (Shivam, 2026-12-23): a tracking
  tail in a comment reads as an ad. Tags go only where the address is hidden: the
  Instagram bio, a story's link sticker, a button. Signup stores only tagged visits
  (`frontend/lib/attribution.ts`), so a LinkedIn post's signups are no longer counted.
- **LinkedIn:** no link in the post body. It goes in the first comment, and the
  post carries the carousel as one PDF document (`issue-0NN-linkedin.pdf`
  beside the slides: a Page can boost a document post, never a multi-image
  post), the OG image or the video. The company page is
  posted from `linkedin.com/company/118214305/admin/` (the `himyro` slug
  redirected to an unavailable page when checked on 2026-06-02).
- **Old posts stay up** (Shivam, 2026-12-24): a better version goes out as a new post and
  nothing is deleted, while we post this little and have this few followers.
- **A carousel opens on the owl, moving, with our own track:** the first slide is a video, the
  rest are pictures. Realistic AI scenes carry Instagram's AI label.
- **Instagram stories** go out from Shivam's phone: instagram.com has no story option
  (checked 2026-12-23). Open the post, paper plane, Add to story.
- **Instagram:** a carousel is posted from the laptop in Chrome
  (INSTAGRAM_PROFILE.md, "Posting"). Its caption is the slides'
  story, one line per slide and in slide order, folded into one caption. Its last
  slide carries `Upload your CV: himyro.com`; no slide names the newsletter. A reel
  keeps one caption of two lines. Three to five hashtags go in the first comment.
  The bio holds one fixed link, `https://www.himyro.com/?utm_source=instagram&utm_medium=social&utm_campaign=ig-bio`. Links change only in the app, so it
  never changes: Instagram signups count under `ig-bio`, not per post.
