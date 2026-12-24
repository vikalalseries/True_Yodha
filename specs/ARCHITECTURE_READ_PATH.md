# The Read Path — one contract for every surface
### Settled 2026-08-07 · Shivam + Claude · supersedes per-endpoint improvisation

This is the design document for how Myro answers a read. It exists because the
same class of bug appeared three times in two days, each time on a different
endpoint, each time "fixed" locally — and because Finlatics is about to send
hundreds of concurrent users at a system that currently supports about 1.5.

Everything here is measured on prod. No estimates.

---

## 1. The scarce resource, named

> "General-purpose products fail because nothing is named scarce." — Brooks

Myro's scarce resource is **concurrent reads against the shared Postgres**.

It is currently **12**, process-wide, shared by admin + authed + batch traffic
(`backend/app/services/read_capacity.py`, `supabase_read_max_inflight=12`,
250ms queue, then a 503).

That number was never a design decision anyone made on evidence. It was built to
fix a diagnosis — "blocked connection capacity, not compute" — that measurement
later disproved: 24 of 60 connections, 2 active. The bulkhead outlived the theory
and became the ceiling.

**Price one user arrival against the budget:**

| | |
|---|---|
| Capacity | **12** concurrent reads |
| `/home/bootstrap` fan-out | **8** concurrent sections, ≥1 read each |
| Concurrent dashboard loads before the 13th read queues 250ms then 503s | **~1.5** |
| Required for Finlatics | **100s** |

No query tuning closes a gap like that. One screen spends two-thirds of the
budget for one user.

**The tell, so it's recognisable next time:** `/public/stats` returning at
exactly `1004, 1004, 1004, 1004, 1003ms`. Identical durations across unrelated
endpoints are never N slow endpoints. They are one queue draining. The same
signature is on the authed cluster — `post-signin 3365ms`, then `scores/me`,
`notifications/unread-count`, `feed-state`, `agent-picks` all landing at
~1,52x ms.

---

## 2. The read contract (LOCKED)

> **Any user-facing request may issue at most 3 concurrent DB reads and must
> answer in under 500ms at p95.**

Anything that cannot be served within that budget does not get an exemption. It
gets precomputed, or it moves off the request path. This is a build-time rule,
not an aspiration — it is the thing to check in review before merging a new
endpoint.

### The three tiers — the whole mental model

A developer must be able to predict what a request costs from a single
consistent model. There is exactly one:

**Tier 0 — Precomputed.** Answers a question about *the corpus*, not about the
user. Lives in a snapshot table or materialized view, refreshed on ingest.
Costs **one indexed read**.
*Every public surface MUST be Tier 0. No exceptions.*
Live examples: `market_analytics_snapshot` (`/public/stats`, 1.2ms),
`job_search_index` (global search, 177ms from 4,284ms).

**Tier 1 — User-scoped point reads.** Answers a question about *one user*, by
primary key. Costs **≤3 reads**.
Examples: `/users/me`, `/scores/me`.

**Tier 2 — Composed.** Anything needing more than 3 reads. Not allowed on a
user-facing path. It either becomes Tier 0 (precompute the answer) or moves to
the worker and stores its result. `/home/bootstrap` is Tier 2 today and is the
single largest consumer of the budget.

### Freshness contract

Tier 0 data is stale by construction. That is fine. **Silently stale is not.**

Every Tier 0 surface carries its computed-at stamp, rendered with the format
already live on the platform — `formatRelativeAge` in `frontend/lib/format.ts`,
the same one behind "Listing confirmed live 2 hours ago"
(`components/jobs/listing-liveness.tsx`). Relative age, plain language. Not a new
format, not an absolute timestamp.

### Degradation contract

**A read path never returns 503.** When budget is exhausted, serve the last
known-good precomputed value with its freshness stamp. A user who sees slightly
old results keeps using the product; a user who sees an error leaves and tells
the partner who sent them.

This replaces today's behaviour, where `ReadCapacityLimiter` sheds real users —
the `/home/bootstrap` and `/scores/map` 503s in the alert mails are Myro
rejecting Myro's own traffic.

### Journey-compute contract

The database tier answers **where** data comes from. Journey priority answers
**when the user has earned the cost**. A visible component or navigation link is
not permission to fetch its data.

| Priority | User meaning | Loading rule |
|---|---|---|
| **J0 — Now** | Required for the decision the user is making on this route | Start immediately; return the smallest useful payload |
| **J1 — Next** | High-probability next action | Reuse cached state or run a cancellable low-priority prefetch only after J0 settles |
| **J2 — Intent** | Optional detail or secondary surface | Fetch on specific intent: open, search, tab selection, or near-viewport intersection |
| **J3 — Offline** | Corpus computation, maintenance, and operational reporting | Worker/precompute path; never compete with J0 |

Priority is contextual, not a permanent label on a route. Intel is J2 while a
user is working in Jobs; its core result becomes J0 when the user explicitly
navigates to `/intel`. Optional drills inside Intel remain J2. Route changes
cancel or abandon lower-priority work from the previous surface.

**Review rule:** every new request must name both its data tier and its journey
priority. "The component mounted" and "the browser is idle" are not user
decisions. Broad page-level pointer/scroll gates are insufficient for J2; the
trigger must belong to the component whose data is being requested.

Verified journey notes, updated 2026-08-14:

- authenticated navigation no longer earns CV-version or applications reads;
  those caches are seeded by their owning journey. The shell's one profile read
  remains J0 because identity and CV presence change the chrome itself;
- `/market` no longer treats scroll, pointerdown, keydown, browser idle, or a
  button click as permission to finish loading visible rails. The Jobs rails
  are mandatory J1 content: they start automatically in a completion-driven
  cascade after identity + first feed settle. Optional drills inside those
  rails remain specific-intent J2.

The former public company-page fan-out is addressed in S11 below. The Market
rail correction is recorded in section 13.

The authenticated-navigation statement remains a standing constraint.

---

## 3. One surface, not a partner fork (LOCKED)

Partner users arrive authenticated: Finlatics → SSO session → magic link →
`/auth/callback`. They never touch the public pages.

**They land on the same job-browse surface a normal user gets when they browse
without uploading a CV.** Not a partner-specific screen, not a partner-specific
code path.

This is the conceptual-integrity decision and it is the most important one in
this document. A separate partner experience would mean two funnels, two sets of
bugs, and two definitions of "fast". One surface means every improvement to it
serves both audiences, and there is exactly one thing to make fast.

**Search is the hook; the CV is the conversion.** Partner traffic feeds stage one
rather than competing with it. Every job card carries "see your real fit for this
role", which requires a CV. That gap — the exact distance between you and a
specific job — is the thing Naukri and LinkedIn cannot show. It is the reason the
CV gets uploaded.

### The single behaviour — ✅ DONE

The nudge on the real browse surface (`jobs-tab.tsx` — `MarketJobsTab` renders
unconditionally, confirmed the actual no-CV landing view in S1) pointed only at
`/cv` and was gated on `hasCv` alone. `onboarding_complete` was returned by the
API and had zero frontend consumers, so a user with a CV who never picked a
target role and saved a first shortlist — `onboarding_complete` only flips on
`credible_job_saved`, per `onboarding_first_role.py` — saw no nudge at all.

Fixed: the nudge now gates on `!onboardingComplete`, not `!hasCv`, and always
links to `/onboarding` — which already self-resolves to wherever the user
actually is (upload → result → target/shortlist → `/market` once done; read in
`app/onboarding/page.tsx`). Copy is state-aware (`hasCv` picks between "Upload
your CV" and "Finish setting up your profile") but the destination and the
underlying behaviour are the same for both. One nudge, one destination, correct
for every state without new UI. Verified live with the QA account
(`has_cv=true, onboarding_complete=false`): nudge reads "Finish setting up your
profile" → `/onboarding` → lands exactly on that account's real next step
(confirm-CV-skills), not a generic re-upload prompt.

Confirmed pre-existing and NOT touched: `CVRequiredNudge`
(`components/common/cv-required-nudge.tsx`) is fully built but has zero import
sites anywhere in the app — dead code, flagged separately rather than folded
into this change. Mobile's `JobsSurface` has no equivalent nudge at all today;
also flagged rather than silently left unmentioned, not built in this pass —
new mobile UI needs its own verification pass, not a rushed addition inside a
backend-latency-focused sequence.

---

## 4. Why latency is the strategy, not the plumbing

Delta 4 (Kunal Shah): a product must be ≥4 points better than the alternative on
a 10-point scale, and the improvement must be **irreversible** — once you have
it, you cannot go back to the old way.

For a job seeker the alternative is Naukri or LinkedIn. A 6-second first screen
makes Myro delta-*negative* regardless of how good the matching is. Users do not
file bug reports about this; they leave. Myro's own funnel already says so —
201 of 208 signups never tried a CV.

Finlatics traffic is **borrowed trust**. A slow first screen does not just cost a
user, it spends the partner's credibility. That is the wrong kind of
irreversible.

The read contract above is therefore not infrastructure hygiene. It is the
precondition for the product being better enough to be worth switching to.

---

## 5. Sequence — the order is load-bearing

**S0 — Global search. ✅ DONE, live on prod** (PR #285). `job_search_index` +
`search_jobs_global`. `engineer` 4,284ms → 177ms, `quantum` 12,415ms → 22ms.
Verified on prod: correct hit counts (12/12/0), no 503s across every term shape.

**S1 — The arrival surface. ✅ DB fix live on prod (no deploy needed); one
sequential round trip named and deliberately left open.**

`MarketJobsTab` renders unconditionally regardless of `hasCv` — `/jobs/feed`
IS the no-CV browse surface, confirmed by reading `app/(authed)/market/page.tsx`
(only the heatmap tab gates on `hasCv`). `pickDefaultSort(hasCv, hasTargetRoles)`
returns `"fresh"` for exactly the no-CV cohort, so `sort=fresh, page=1, no
filters` is the literal request a Finlatics arrival sends.

Measured on prod before any change: **8,607ms → 503**, then 2,316ms, 880ms.
Root cause was the fourth instance of the same trap in two days:
`is_active AND listing_confidence='active' ORDER BY first_seen DESC LIMIT 20`
could not be served as an ordered index scan — `first_seen` is a date
marker with only **17 distinct values** across 11,207 live rows, so even a
single-column `(first_seen DESC)` partial index left a 937ms Incremental Sort
inside each ~660-row day-bucket. The composite index
`idx_jobs_live_first_seen_job_id (first_seen DESC, job_id DESC) WHERE
is_active IS TRUE AND listing_confidence = 'active'` matches the query's
`ORDER BY` exactly:

  DB-paginated fresh browse:  3,080ms → **3.2ms**
  in-Python CAP-500 fetch (users with any saved/dismissed job): → **26ms**

Migration `20260807b_jobs_live_feed_index.sql`, applied `CONCURRENTLY`,
already live on prod (DB-side, same as S0's search fix, needs no deploy).
Re-measured end-to-end on prod after: 1,569 / 895 / 603 / 574ms, zero 503s —
correct, but still above the 500ms p95 budget.

**What's left is structural, not a query:** `job_feed` makes three
*sequential* round trips — the personalization prelude, then the feed query
(now ~3–26ms), then `get_cached_match_evals` for the brain-ranked badges.
Each round trip to Supabase appears to carry roughly 150–300ms of fixed
overhead in this path (the same floor `/companies/{slug}` settled at after
its own index fix). Three sequential calls floors this endpoint near
450–900ms regardless of query speed.

The obvious-looking fix — skip `get_cached_match_evals` when the user has no
CV skills, since `_rank_feed_rows(rows, {})` is behaviourally identical to
never calling it — is **not safe as stated**: `canRankByFit` returns true off
`hasCv OR hasTargetRoles`, so a user with target roles set but no CV can still
default to `sort=fit` and have warmed evals. Skipping the read on "no CV
skills" alone would silently drop real badges for that cohort. Left open,
named precisely rather than shipped on an unproven assumption — this is a
business-ranking read path, not a snapshot to overwrite on a hunch.

**S2 — One behaviour.** Surface the onboarding CTA next to the CV CTA in both
nudges, driven by the already-existing `onboarding_complete`. Cheap, and it is
the difference between an app that asks for one thing and an app that asks for
nothing in particular.

**S3 — Shared cache. ✅ Primitive built + three highest-measured-impact caches
migrated; the rest named and left open.**

Built `backend/app/services/shared_cache.py` — one reusable
`get_or_compute(key, compute, ttl_seconds, stale_seconds)`. Redis-backed when
Redis exists (all deployed tiers, ADR-0008 — same `settings.redis_url` +
per-process-dict-fallback pattern already established by
`app.services.background.debounce`, which it also reuses directly for its
single-flight lock rather than inventing new lock logic). Contract:

  fresh    -> return cached, no compute.
  stale    -> return the STALE value immediately, kick a single-flight
              background refresh (`debounce.claim` guards it: at most one
              refresh per key across every replica, not one per request).
  absent   -> compute inline (nothing else to serve), single-flight-guarded
              so a cold-start burst doesn't all pay full cost.
  Redis error -> fail open, compute() runs directly, uncached.

A background refresh has no caller waiting on its `Future` — nothing ever
calls `.result()` on it, so a naive version would let a failed refresh vanish
silently. Fixed before it shipped: `_background_refresh` wraps only the
pool-submitted call and logs `shared_cache.background_refresh_failed`; the
synchronous (cold-miss) path stays exception-transparent, since that caller
is the one thing seeing the error and needs it for its own fallback. Covered
by `test_shared_cache.py` (5 tests: fresh short-circuits, stale serves-then-
refreshes, concurrent stale hits refresh at most once, a failed background
refresh is logged not silent, a broken Redis connection fails open to direct
compute).

Migrated: `/public/stats`, `fetch_indexable_companies`, Company Demand Pulse
(`/jobs/companies/pulse` is now `company_pulse_snapshot`, not a Redis-cached
jobs scan). `indexable_companies` remains on shared_cache around the directory
RPC. The OLD pulse per-process cache keyed on `frozenset(names)` but returned
whatever order the FIRST caller for that set had asked in — a second caller
requesting the same companies in a different order got a cache hit in the
wrong order. The snapshot lookup preserves caller order in Python.

**Still on the old per-process-dict pattern, not yet migrated:**
`_analytics_cache`, `_search_cache` (superseded in spirit by `job_search_index`
from S0, but the repository method still has its own dict), `_heatmap_cache`,
`_heatmap_row_cache`, `_gap_signal_cache`, `_entity_skills_cache`,
`_company_search_cache`, `_feed_page_cache`, `_feed_personal_cache` (the two
that back `/jobs/feed`, S1's remaining sequential-round-trip cost lives
downstream of these), `_user_skill_keys_cache`, `_user_target_locations_cache`.
Each is a mechanical migration onto the same primitive — swap the dict
get/set for `shared_cache.get_or_compute`, pick a `stale_seconds` — not a new
design decision. Left open rather than rushed across a dozen call sites in
one pass; each is real but none was named in a measured incident the way the
three migrated ones were.

**S4 — `/home/bootstrap`. ✅ Re-scoped after tracing real consumers; two
sections fixed, the "≤3 sections" framing was wrong and is corrected here.**

The original plan — decompose 8 concurrent sections to ≤3, defer the rest —
assumed `/home/bootstrap` was still the primary dashboard entry. It is not.
Tracing every frontend caller (`grep` for `home.bootstrap`) found exactly two:
`MissionHeroRail` (the desktop rail that mounts unconditionally alongside
`/market`'s feed — so a no-CV/partner arrival pays for both concurrently) and
mobile's `profile-surface.tsx`. Between them they read profile, score,
matches, applications, evidence, and diary — six of the eight sections,
nearly the whole bundle.

The seventh, `cv_versions`, looked like the obvious cut — neither of the two
direct consumers reads it. It is NOT dead: `use-nav-unlocks.ts` (gates nav on
every authed page) and `prep-room.tsx` each run their own
`useQuery({queryKey: dataKeys.cvVersions(null)})` and rely on this bundle
having already seeded that cache entry. Cutting it would not reduce a single
Postgres read — nav-unlocks needs the data regardless — it would just move
the read to its own uncached round trip on every authed page load. Checked
in code before cutting; not cut.

**The real defect, found by measuring each section standalone (prod,
QA account) against the whole bundle:**

  /home/bootstrap (all 8, concurrent)         1,333–2,011ms
  jobs/matches (standalone)                   1,618ms  <- slowest section
  cv/evidence (standalone)                    1,249ms
  users/me                                      537ms
  jobs/applications                             711ms
  diary/history                                 273ms
  cv/versions                                   211ms
  scores/me                                     234ms

`run_concurrently` is doing its job — 1,333–2,011ms is roughly max(sections),
not sum(sections) (~4,800ms) — so the fan-out design itself is correct, not
the problem. But because all 8 sections' underlying Postgres reads run
**concurrently**, one call to this endpoint can occupy up to 8 of the
process's 12-slot global read-capacity budget at once, for as long as the
slowest section takes. That is the actual contract violation — not the
JSON payload's field count.

Two fixes, evidence-based, both verified safe by reading every line after
the change:

  - `get_job_matches` ran `repo.record_recommendation_exposures(...)` — its
    own docstring calls it "best-effort" — synchronously on the read path.
    Nothing after that call reads its result. Deferred to `background_tasks`,
    the exact mechanism the same function already uses two lines below for
    `new_inventory.announce_for_user`. `TestClient` runs background tasks
    before returning (confirmed empirically — the test asserting
    `repo.exposures == [...]` still passes), so test coverage was
    undisturbed, not weakened.
  - `_evidence_stats` (the `cv/evidence` section) ran SIX repo calls
    sequentially — `latest_baseline`, `list_milestones`,
    `list_diary_log_dates`, `list_user_skill_sources`, `get_current_score`,
    `next_user_version_number`. 1,249ms / 6 ≈ 208ms — matching the ~150–300ms
    fixed round-trip overhead this Railway↔Supabase path carries even for
    trivial queries (the same floor `/companies/{slug}` settled at after its
    own index fix in S1). Only the *filtering* below needs `baseline`'s
    result; every fetch is independent of every other. Parallelized with
    `run_concurrently` — the same primitive `_resolve_feed_scope` already
    uses for an identical shape — filtering logic is unchanged, just fed
    from pre-fetched rows instead of fetching inline.

**Left open, not attempted:** `get_user_match_stack` and
`compute_match_health` (inside `get_job_matches`, the slowest section) are
match-scoring business logic, not a query-shape problem like today's four
index fixes — EXPLAIN-driven root-causing there risks correctness bugs in
scoring, which is worse than a slow read. Needs its own dedicated pass, not a
guess under this pass's time budget.

**S5 — ✅ Cap raised 12 → 40; replica count checked; NOT a load-tested number.**

Verified via Railway rather than assumed: `mirror-backend-prod` runs **one
replica** today. So "adding replicas multiplies stampedes" (S3's original
worry) hasn't started happening yet — it's a real risk for whenever a second
replica is added, not a live one now. That single replica's `12` was the
entire prod service's concurrent-PostgREST-read budget, and it was provably
too tight for the stated target on its own terms: S4 measured that one call
to `/home/bootstrap` can occupy up to 8 of those 12 slots by itself, so two
concurrent dashboard loads already exceeded it before any partner traffic.

Also found while reading `config.py` to make this change: `sync_threadpool_tokens`
(the AnyIO thread limiter under every sync route) was **already** raised
40 → 100 for this exact reason, and its own comment already establishes that
PostgREST pools its own Postgres connections independent of how many
concurrent HTTP requests reach it — so this Python-side semaphore was never a
literal Postgres-connection count, only a self-imposed throttle on top of it.
That significantly de-risks raising it. `supabase_read_max_inflight` raised
`12 → 40`, same file, same reasoning, cited explicitly in the comment so the
two settings tell one coherent story instead of two.

**Named, not hidden: this is a reasoned estimate, not a load-tested
guarantee.** `get_user_match_stack` / `compute_match_health` (inside
`get_job_matches`, S4's slowest section) are still slow and were deliberately
left un-root-caused this pass — scoring business logic, not a query-shape bug
like S0/S1's index fixes, and guessing there risks a correctness bug in
scoring, worse than a slow read. Raising the cap gives more of those
still-slow requests room to run concurrently, which is real residual risk.
Verify under genuine concurrent load before trusting headroom beyond this
number, and revisit alongside the Supabase compute-tier decision `config.py`
already flagged for the sibling setting.

**S6 — Re-measure instance sizing** once `jobs` has left the hot path. Buying
compute before S0–S5 would mask the defects rather than fix them. Not done
this pass — needs the S5 cap change to run under real traffic first.

**S7 — `/jobs/matches`. ✅ Root-caused and fixed. Was the top open risk behind
S5's cap increase; it is not scoring logic and never was.**

S4 deferred this as "match-scoring business logic, needs its own pass". That
framing was wrong, and the measurement says so plainly. Prod, QA account,
15 match rows:

  match-stack join (user_job_matches -> jobs)   29ms  index-backed nested loop
  dismissed-cards read                          1.2ms
  new-inventory count                           2.6ms
  --------------------------------------------------
  total database work                          ~35ms
  measured endpoint floor                   1,242ms

**`compute_match_health` is not a cost centre at all.** It returns on its
first branch whenever `match_rows` is non-empty, doing zero extra reads. The
suspicion recorded in S4 and S5 was simply wrong; corrected here rather than
left to mislead the next reader.

The ~1,200ms was five to six SEQUENTIAL round trips at this path's ~150-300ms
fixed overhead each — the third instance of that shape after `_evidence_stats`
(S4) and `/jobs/feed` (S1). One hop was pure waste:
`get_dismissed_job_card_ids` ran TWICE per request, once inside
`get_user_match_stack` to filter and again to build `dismissed_job_ids`.

Fixed in two steps: read it once and fan out concurrently (890-1,156ms), then
collapse the last dependent hop by fetching the stack unfiltered inside the
same wave and applying the dismissed filter in Python — equivalent, because
exclusion is set membership on `job_id` over an already-deduped stack.
Measured after both: **663-1,017ms warm.** The remaining floor is
`new_inventory.count_for_user`, itself two *dependent* round trips
(`last_match_run_at` -> `count_new_jobs_since`), which now sets the wave's
wall time. Collapsing that pair needs one RPC and is the next honest step, not
done here.

**Payload, a second and separate finding.** `job_description` was **59.8% of
the /jobs/matches payload** — 56KB of 93KB for 15 matches, averaging 3,734
chars. Every consumer but one already truncates it (card snippet 200 chars,
every mobile surface `.slice(0, 260)`); the sole full-text consumer is
desktop's `JdPanel`, which only mounts when the user opens the JD tab. List
payloads now carry 600 chars plus `job_description_truncated`, and `JdPanel`
fetches the remainder from `GET /jobs/{job_id}/description` only when the text
was actually cut. Verified live on dev against the identical 15-job set:
**93,543 -> 46,513 bytes, a 50.3% cut**, `job_description` down from 59.8% to
18.3% of the payload; the on-demand endpoint returns the full 6,149-char JD in
242ms.

**Mobile needed no change, and that is a finding rather than an omission** —
every mobile `job_description` use is already a 260-char slice, so a 600-char
snippet is strictly more than it consumes. A guard test fails if the bound is
ever lowered below 260.

Verified in the browser on the real authed surface: `JdPanel` renders, and
the fetch correctly does NOT fire for an untruncated description (confirmed
via the network log). **Not verified in the browser: the truncated ->
fetch-the-rest path**, because this QA account's Collections has no card with
a long JD (all 15 matches are currently rejected as dead/wrong-level, and its
one added job has a 16-char description). That path is verified at the API
level only.

Also queued, smaller: `run_concurrently` builds a fresh `ThreadPoolExecutor`
per call (unbounded thread creation under load) → one shared bounded pool
(the same defect named and deliberately avoided when `shared_cache.py`'s own
background-refresh pool was built in S3); `get_supabase()` is not
`lru_cache`d while both admin clients are, so every authed request builds a
client whose connection pool starts empty.

**S8 — `new_jobs_count`. ✅ Root-caused and fixed. It was never a slow query;
it was an Index Only Scan that heap-fetched 40% of its rows.**

The 2026-08-08 incident: a real user signs in, and `jobs.matches` reports
`total=8350ms slowest=new_jobs_count:8348ms` — 99.9% of the wave in one
section — while `/jobs/feed` read-timed-out at 12,317ms and `/public/stats`
took 6,942ms in the same seconds.

Measured before theorising, and the section's three hops are NOT equal:

    last_match_run_at (user_profiles)   mean   0ms   max    13ms
    legacy MAX fallback (user_job_matches) mean 1ms   max    15ms
    count live jobs since marker        mean 217ms   max 7,399ms

Two of the three are free. The third is the whole section — and its own
28-day distribution was **min 0ms, mean 217ms, stddev 930ms, max 7,399ms**.
Same query, same plan, 460× apart. A spread like that is never query cost.

`EXPLAIN (ANALYZE, BUFFERS)` on the real shape, median-staleness marker
(2026-06-21, 53,982 matching rows), named it exactly:

    Index Only Scan using idx_jobs_ingested_at_active
      Heap Fetches: 21,438        <- 40% of rows fell through to the heap
      Buffers: shared hit=10,087  <- 79 MB touched to return one integer

The index is right and the plan is right. The **visibility map** was stale, so
"Index Only" was a label rather than a fact. And it stales continuously, not
once: heap fetches on this query grew **19,675 → 21,438 in fifteen minutes** of
ordinary verifier + skill-engine write traffic, watched live.

`shared_buffers` on this instance is **224 MB**; `jobs` is 171 MB of heap plus
248 MB of indexes. A user-facing read that touches 79 MB evicts a third of the
cache every time it runs — which is why unrelated endpoints degraded in the
same seconds, and why this statement's own *min* is 0ms.

One `VACUUM (ANALYZE) public.jobs`, applied to prod:

    Heap Fetches   21,438 -> 705    (30×)
    Buffers        10,087 -> 472    (21×, 79 MB -> 3.7 MB)

Made durable by migration `20260809_jobs_autovacuum_visibility_map.sql`:
per-table autovacuum scale factors 0.2 → 0.05 on `jobs`. Default 0.2 waited for
~18,000 dead tuples on this table, leaving hours-long windows where the map was
badly stale. Additive, reversible (`RESET`), no rewrite.

**Re-measured on prod, same QA account, after** — 5 samples, first cold:

    new_jobs_count   8,348ms (2026-08-08)  ->  2,637 / 525 / 536 / 537 / 503ms
    /jobs/matches                          ->  3.57 / 1.53 / 1.38 / 1.38 / 1.25s

~520ms warm, a 16× move. `new_jobs_count` is still the slowest member, but it
is now **round-trip-bound, not query-bound**: 3 sequential hops × this path's
~165ms floor ≈ 510ms. That makes the `count_for_user` → one-RPC collapse in §7
the next honest step, and for the first time the measurement predicts what it
will buy (~520ms → ~320ms, `raw_stack`-bound) instead of guessing.

**The over-budget line was a real finding, not noise.** `jobs.matches` fanned
out 4 sections against a budget of 3 and logged `fanout.over_budget` on *every*
load. The fourth member was `feed_ts` — `get_feed_updated_at`, a **corpus-wide**
value identical for every user, measured at `feed_ts=0ms` in 4 of 5 samples
because a per-process dict already had it. It was spending a thread and a slot
of the process-wide read budget on every request to return a cached constant.
Migrated to `shared_cache` (S3's primitive — it was already on S3's
not-yet-migrated list) and lifted out of the wave: 4 sections → 3, on budget,
no behaviour change. Guarded by `test_jobs_matches_fanout_is_within_its_budget`,
which counts wave *width* — the existing contract test counted the read *set*,
which never changed while this was wrong for weeks.

**What this did NOT fix, stated plainly.** The count still scans every live job
ingested since the user's marker — 53,982 index entries for a median-staleness
user, growing with the corpus. Post-vacuum that is 472 buffers, but the VM
stales again between vacuums. Bounding it (`LIMIT` at a cap, exact below it) is
a ~19× further cut to 30 buffers, and is **not done** because three surfaces
render the raw integer (`NewInventoryStrip`, `next-action.ts`,
`MatchRefreshGate`) — capping changes user-visible copy to "500+", which is
Shivam's call, not a latency fix to slip in.

**And the load that made a 16ms query take 7.4s is still there**, named with
numbers in §7 — it is background traffic, not users.

---

**S9 — Public Intel industry role families. ✅ Code complete; deployed payload
refresh still unverified.** The requested “jobs by industry” view could have
added another public endpoint over `jobs`, but that would violate the Tier-0
contract. Instead, `MarketAnalyticsCompiler` now counts `role_domain` within
each normalized industry while it already builds `market_analytics_snapshot`.
`/jobs/analytics` exposes the bounded `industry_roles` map from that same
payload, and `/intel` renders it without another request. Selecting an industry
also stops calling the older `/jobs/companies-at?industry=...` read; the city
drill remains on that endpoint.

Snapshot schema evolution is explicit: the dirty guard treats a payload without
`industry_roles` as stale even when job count and `last_seen` are unchanged, so
the next refresh rebuilds it instead of preserving an old-but-marker-current
JSON shape. Covered by compiler, router, and dirty-guard tests. Desktop and
375px browser layouts were verified locally with no overflow or framework error
overlay. The local frontend still read the currently deployed API, which does
not emit `industry_roles` yet, so populated role rows remain unverified until
the backend deploys and the snapshot refresh runs.

---

**S10 — Verifier health stopped counting the corpus. ✅ DB live; Develop API
deployed; worker deployment unverified.**

The 2026-08-11/12 incident mails included `/health` at 8,020ms. Reproduced on
the live services before changing anything:

    prod /health app time     8,016.6ms -> verifier=unknown
    dev  /health app time     4,398.7ms -> verifier=ok

`/health` called `verifier_health_snapshot`, which called
`count_priority_verify_due`. That exact operational progress number rebuilds
the tracked/shown/matched priority set across three tables. It has no bearing on
whether the verifier is alive, yet it ran from the API health probe and again
after every verifier sweep. Over the current `pg_stat_statements` window:

    count_verify_due          1,147 calls  mean 1,934.9ms  total 2,219,314.8ms
    count_priority_verify_due 1,100 calls  mean   344.8ms  total   379,301.6ms

The old health snapshot itself measured **192.7ms and 26,416 shared buffers**
in a warm standalone EXPLAIN. Its replacement asks only the two dead-man
questions — latest claim attempt and latest productive verdict — with ordered
`LIMIT 1` reads matching the existing partial indexes. The candidate plan was
**4.5ms / 9 buffers**. Post-migration standalone execution under concurrent
traffic was **25.5ms / 1,239 buffers**, still a 7.6x time and 21x buffer move
against the old snapshot; the live endpoint is the deciding evidence:

    prod cold app time      8,016.6ms -> 647.3ms
    dev  cold app time      4,398.7ms -> 184.7ms
    prod/dev cached app time             0.7-1.0ms

Migration `20260811190435_verifier_health_heartbeat_fast_path.sql` is applied
and PostgREST reloaded. The JSON keeps `verifier_priority_backlog: null` for
wire compatibility. The worker no longer runs either exact backlog count after
every sweep; claim throughput, productive verdicts, and duration remain its
inline J3 health signals. The old count RPCs remain service-role-only for an
explicit operational investigation, not on a scheduled/user-facing path.

The cached live calls still took roughly 0.4-0.7s end-to-end while the app spent
under 1ms. That remainder is Railway edge/network time, not Postgres, and stays
open for the runtime/region lane. The DB fix must not be credited for it.

---

**S11 — Company-page secondary compute follows user intent. ✅ Develop.**

The alert mail repeatedly showed the same four-route burst for one company
visit:

    /companies/{name}/jobs
    /comments?entity_type=company&entity_id={name}
    /companies/{name}
    /companies/{name}/skill-intelligence

This was the server render graph, not four independent user decisions. The
company page now spends its J0 budget on the crawlable facts needed to answer
the route: live roles and company-level community notes. These still feed the
title/indexability decision, server-rendered role list, ItemList JSON-LD, and
truthful DiscussionForumPosting JSON-LD.

Skill demand and the roll-up of notes from individual job postings are J2.
Their React Query reads use `enabled` flags controlled by their own disclosure
buttons; mount, browser idle, scroll, and generic pointer activity do not earn
the request. The initial backend route graph therefore falls from **four calls
to two**. An anonymous comment thread also reuses the server seed instead of
immediately repeating `/comments`; an authenticated reader alone refreshes the
seed to resolve edit/delete ownership.

The browser pass also found that this public route mounted `useAuth()`, whose
contract is to redirect a resolved anonymous session to `/login`. The component
only needs session presence for Save and note ownership, so it now uses the
passive `useSession()` reader. Anonymous company exploration therefore remains
on the public route instead of paying for a render and then being ejected.

The deliberate SEO trade-off is bounded: company-level notes remain crawlable;
per-job notes are no longer duplicated into the company page's initial HTML or
used alone to make an otherwise-empty company indexable. They remain available
unchanged after the explicit user action. This is demand removal, not an empty
placeholder presented as data.

---

## 6. What this design is NOT for

> "Constraints are friends. Ask what the design is NOT for." — Brooks

- **Not** real-time job data. Tier 0 is stale by construction, stamped honestly.
  If a surface genuinely needs the live row, it is Tier 1 and reads by primary
  key.
- **Not** a partner-specific experience. One surface. If a partner needs
  something different, that is a product decision to re-open here, not a branch
  to add quietly.
- **Not** arbitrary user-defined queries. Search is a fixed shape over a
  precomputed index. Freeform filtering that cannot use the index does not get
  added to the request path.
- **Not** horizontal scale before S3. More replicas without a shared cache
  multiplies stampedes.

---

## 7. Historical open-item audit (superseded by section 8)

The bullets below preserve the measurements that led to the closeout. Their
"open" language is point-in-time evidence, not current status; section 8 is the
authoritative #16 state.

- **The background workers, not users, are what saturate this database.**
  Measured 2026-08-09 over a 28-day `pg_stat_statements` window. Ranked by
  *total* time, the top consumers are not on any user's request path:

      claim_verify_targets RPC   1,353 calls  mean 4,714ms   1.77h DB time
      count_verify_due RPC       1,079 calls  mean 1,867ms   0.56h
      jobs.company_name ILIKE    3,249 calls  mean 2,008ms   1.81h  (486 disk blocks/call)
      jobs, no WHERE, LIMIT/OFFSET 3,323 calls mean 406ms    1.35h  (473 disk blocks/call)
      count_jobs_missing_skill_floor() 8,359+709 calls       0.28h  (841 disk blocks/call)

  `EXPLAIN (ANALYZE, BUFFERS)` on `claim_verify_targets(p_limit := 25)`:
  **3,210ms, 14,645 buffers (114 MB) touched, 927 read from disk, 171 dirtied
  — to claim 25 rows.** It rebuilds three `DISTINCT` scans
  (`job_applications`, `job_recommendation_exposures`, `user_job_matches`) as
  `MATERIALIZED` CTEs on every call. Against a 224 MB `shared_buffers` that is
  the cache-eviction engine, and the verifier is currently *timing out and
  retrying* it (`httpx.ReadTimeout` in `job-listing-verifier` logs,
  2026-08-09 06:31), which multiplies the load.

  The `/companies/{name}` fan-out fires **every ~70 seconds around the clock**
  (continuous `fanout.slow label=companies.detail` in Railway, 2026-08-08
  16:12→2026-08-09 06:34, 500–2,900ms each). That is crawler traffic on a
  public page, sharing one buffer cache with every authed read.

  This is the standing answer to "why did a 16ms query take 7,399ms". Not yet
  fixed — each needs its own pass, and `claim_verify_targets` in particular is
  a background job that should not be competing with a signed-in user at all.
- **`new_inventory.count_for_user` — MEASURED, and it is the fix worth doing.**
  *(Updated 2026-08-09 by S8: the visibility-map fix took this section from
  8,348ms to ~520ms warm on prod, so the numbers below are the pre-vacuum
  picture. The RPC collapse is still the right next step — it is now the
  round-trip cost, ~520ms → ~320ms, and nothing else.)*
  `run_concurrently` now reports per-section timing (`metric fanout.slow`).
  12 samples of `jobs.matches` on dev:

      new_jobs_count   median 710ms   (min 443, max 1000)
      raw_stack        median 345ms   (min 306, max  661)
      dismissed        median 168ms   (min 163, max  463)
      feed_ts          median   0ms   (in-process cached)

  Slowest member in **11 of 12** samples: `new_jobs_count`. Collapsing its
  2-3 dependent hops into one RPC should take the wave to `raw_stack`-bound,
  ~710ms -> ~345ms. `dismissed` (median 168ms, one tiny read) is this path's
  one-round-trip floor, so a single-hop `new_jobs_count` lands near it.
  **Cheaper partial fix first:** 289 of 479 profiles have a null
  `last_match_run_at`, so most users hit the legacy
  `MAX(user_job_matches.computed_at)` fallback — a third hop. Backfilling that
  column removes one hop for ~60% of users with no code change.
  *(I twice guessed at this before measuring — first asserting it set the wall
  time, then reasoning from payload size that it probably did not. The
  instrumentation settled it; the first guess was right and the second was
  wrong. Neither guess was worth acting on.)*
- **`cv.evidence` contention — ✅ FIXED (shared transport), ⚠️ effect not yet
  re-measured.** Whichever section was slowest changed every sample —
  `baseline`, `skill_sources`, `next_version_number`, `current_score`,
  `milestones` all taking turns at ~420-480ms while the other five sat at
  ~160-175ms. Trivial reads cannot cost 430ms of query time; ~165ms is this
  path's one-round-trip floor. Cause: every authed request built a client whose
  httpx pool started empty, so a 6-way fan-out opened six fresh TLS connections.
  Fixed by sharing ONE `_RetryingHTTPTransport` (the pool) across clients.
  **The obvious version of this fix — `@lru_cache` on `get_supabase()` — is a
  cross-user data leak** and was nearly shipped: `get_supabase_for_token`
  mutates the client via `.auth(token)`, so a shared client shares one
  Authorization header and RLS returns another user's rows. Verified
  empirically, then fenced by `test_database_client_isolation.py`.
  **Owed:** re-read `metric fanout.slow` after this deploys and confirm the
  ~430ms outliers collapse toward ~165ms. If they do not, the diagnosis was
  wrong and the transport change is not the fix — say so rather than assuming.
- **Three DB-side items are specified but NOT applied.** The Supabase MCP
  connection dropped mid-session, so these could not be run or verified. Each is
  written out so the next session executes rather than re-derives — but **none
  is safe to apply blind.** Run the check first, in order:

  1. ~~**Backfill `last_match_run_at`**~~ — **DONE, and the reasoning behind it
     was wrong.** Checked 2026-08-09: the backfill UPDATE has already run
     (visible in `pg_stat_statements`), and 289 of 479 profiles are *still*
     null. That is not a missed backfill — those users have **zero
     `user_job_matches` rows**, so there is nothing to backfill from. For them
     the legacy fallback returns `None` and `count_new_jobs_for_user` returns 0
     **without ever running the count**: 2 cheap hops (0ms + 1ms), never the
     expensive one. The "third hop for ~60% of users" framing had it backwards
     — the null-marker cohort is the *cheap* cohort. Nothing left to do here.

  2. **`count_for_user` → one RPC.** Measured the slowest wave member in 11 of
     12 samples (median 710ms vs `raw_stack` 345ms). Collapsing its 2-3
     dependent hops should make the wave `raw_stack`-bound. **Two-step, and the
     order matters:** apply the migration FIRST, verify the function exists,
     THEN ship the code that calls it. Shipping the caller against a missing
     RPC 500s every dashboard load on merge to `main`.

  3. **Dropping the interim search indexes — DO NOT do this blind.** The four
     per-column trigram indexes (`idx_jobs_job_title_trgm_all`,
     `_location_city_`, `_location_country_`, `_role_domain_`) were interim for
     the old `.or_()` search, and prod is now confirmed on the RPC/matview path
     (`q=engineer` 645ms, no 503s). *But* `repositories/scores.py:290` also runs
     `job_title ILIKE`, so `idx_jobs_job_title_trgm_all` may still be
     load-bearing for a different caller. Check usage before dropping anything:
     ```sql
     select indexrelname, idx_scan, pg_size_pretty(pg_relation_size(indexrelid))
       from pg_stat_user_indexes where relname = 'jobs'
        and indexrelname like '%trgm%' order by idx_scan;
     ```
     Only `idx_scan = 0` indexes are safe. The two long-dead ones
     (`idx_jobs_company_name_trgm` partial-predicate, `idx_jobs_job_title_trgm`
     on `coalesce(...)`) the planner has never been able to use are the safest
     candidates.

- **The truncated-JD fetch path is unverified in a browser** — API-level only.
  Needs an authed account holding a collection card with a >600-char JD.
- **The 12 → 40 cap is unverified under real concurrent load.** Reasoned from
  measurement, not load-tested. Prove it before trusting headroom beyond it.
- Whether the 8s `statement_timeout` should move. It is currently a cliff that
  throws away completed work.
- `job-listing-verifier` shares this database: `claim_verify_targets` mean
  4,680ms, `count_verify_due` mean 1,809ms, 2.2h of DB time. Not yet EXPLAINed.
- Every per-process cache not yet migrated to `shared_cache` — see S3's list.
- Mobile's `JobsSurface` has no onboarding/CV nudge at all — see S2.
- `CVRequiredNudge` is dead code (zero import sites) — see S2.
- `SkillDemandPanel` throws a "Maximum update depth exceeded" React warning on
  every `/market` load — found while verifying S2, confirmed pre-existing and
  unrelated by reproducing it with S2's changes stashed out. A fix already
  exists as an uncommitted local diff (`use-skill-demand.ts`, stable
  `EMPTY_SKILLS`/`EMPTY_CITIES` refs) — not authored this pass, not committed
  here; not this document's to claim done.

## 8. #16 closeout and launch-capacity gate (2026-08-13)

This section supersedes the stale open bullets in section 7 for #16. Every
application/database slice discovered by the latency-email audit is complete on
`Develop`, and every forward-only migration below is applied to the one shared
database. The platform is **not yet capacity-cleared for launch** because the
paid compute gate at the end of this section fails.

### Closed software slices

| Slice | Shipped result | Verified evidence |
|---|---|---|
| Verifier contention | Constant-time interest bookkeeping and schedule read models | `claim_verify_targets(25)` 3,210ms / 14,645 buffers → 28.6ms; `count_verify_due` 5.6ms |
| Feed query | Exact active-row index plus active-first plan | SQL plan 8,550ms / 13,670 buffers → 224ms / 499 buffers |
| Feed payload | List reads omit full job descriptions; detail is fetched only when opened | live feed about 14.9KB; route contracts green |
| Current-user hops | Seven feed-context reads collapsed into one RPC | feed-context route/migration tests: 73 passed |
| Cache stampedes | Shared cache cold fills use owner-token leases, bounded loser wait, and stale fallback; a late filler cannot release its successor | shared-cache/repository contracts green |
| Write amplification | Recommendation-exposure batches are debounced | exposure suite: 71 passed |
| Company journey | First render uses company summary + jobs; skill intelligence waits for intent | company journey contract green |
| Market journey | J0 is `/users/me` + `/jobs/feed`; desktop and mobile applications badges are passive, and notifications load one inbox request only after bell intent | Market journey contracts green |
| Read bulkhead | In-flight cap and HTTP keepalive pool agree at 40 | config and database contracts green |
| Fan-out threads | Request-local executors replaced by one process-wide pool bounded to the 40-read bulkhead | concurrent-read contracts green |
| New-inventory truth | Inbox-open re-derives the notification from trusted, browseable jobs; stale or unavailable counts are never rendered | direct count 7,295ms / 13,369 buffers -> 0.84ms / 91 buffers; auth-own 4,094, auth-other 0, anon denied |

Applied migrations:

- `20260813090000_read_path_closeout.sql`
- `20260813091000_verifier_schedule_read_model.sql`
- `20260813092000_verifier_diagnostics_schedule.sql`
- `20260813092500_verifier_schedule_payload.sql`
- `20260813092700_verifier_interest_index_cleanup.sql`
- `20260813092900_verifier_interest_constant_time_triggers.sql`
- `20260813094000_feed_active_first_seen_index.sql`
- `20260813094100_feed_active_index_predicate.sql`
- `20260813095000_feed_context_read_model.sql`
- `20260813114500_trusted_new_inventory_count.sql`
- `20260813115000_rederive_unread_new_inventory.sql`

The 4,095-role notification that prompted the new-inventory audit was not a
torn 12,108-row publish. The larger number counted every `is_active` row,
including listings whose confidence was `uncertain`, `likely_closed`, or
`closed`; jobs RLS correctly exposed only `is_active AND
listing_confidence='active'`. New importer rows default to `uncertain`, so an
in-progress source publish is not part of the promise to a student. The actual
faults were semantic and temporal: the later service-role RPC lost the trust
predicate, and the notification stored a point-in-time count indefinitely.
The corrected invoker RPC names the trust predicate explicitly for both caller
roles, and opening the J2 inbox re-derives the count before rendering it. A
partial trusted-inventory index keeps that explicit-intent read comfortably
inside the 500ms contract.

### Measured acceptance result

The locked acceptance target is zero failures and backend p95 below 500ms for
the current-decision reads. On the deployed dev API:

- warm `/jobs/feed`, five samples: **477ms backend p95 — pass**;
- warm `/users/me`, five samples: **934ms backend p95 — fail**;
- 10 simultaneous Market arrivals, 20 J0 requests: **2,161ms backend p95,
  2,635ms client p95, zero failures — fail**;
- the API's `/v1/status` remains about 1ms backend under a 40-request burst,
  isolating the bottleneck away from FastAPI/Railway request scheduling.

### The remaining launch gate is paid infrastructure

Live control-plane and SQL evidence: Supabase organization plan **Free**,
database compute **Nano**, database size **1,118MB**, `shared_buffers` **224MB**,
`max_connections` **60**, and **11** PostgREST authenticator sessions. Supabase
recommends at most 500MB database size for Nano. This database is already over
twice that recommendation and the concurrent-arrival measurement fails after
the query, payload, hop, cache, and journey work is complete.

Required launch sequence:

1. Move the Supabase organization to a paid plan and choose **Small compute or
   larger**. Micro retains the 60-connection class and is not an adequate
   launch experiment for this workload.
2. Run the read-only probe against dev with `market_arrival` at 10 users, then
   20 users. Require backend p95 <500ms and zero failures in both runs.
3. If Small fails, inspect database CPU/cache-hit/PostgREST wait evidence during
   the probe before choosing Medium; do not guess from endpoint wall time.
4. Only after the gate passes should the current `Develop` release be promoted
   to production by the repository owner.

Do not relabel this as an unfinished cache, index, or hop slice. Conversely, do
not mark launch capacity green merely because the software slices are closed.

## 9. Tier-0 refresh durability (2026-08-13)

Analytics, skill demand, and global search are J3 products. Their refreshes no
longer share one synchronous HTTP deadline or one analytics dirty flag.

- `POST /jobs/analytics/refresh-snapshot` persists refresh intent in one RPC,
  answers `202`, and runs the claimed work after the response.
- `snapshot_refresh_state` records each product's request, lease, attempts,
  last success, and last error. Claims use `SKIP LOCKED`; maintenance work
  cannot make the acknowledgement wait on a long-running refresh.
- Skill demand and global search have separate staggered hourly repair crons.
  The existing daily analytics cron remains unchanged until the asynchronous
  endpoint reaches production.
- The skill-demand read suppresses rows after 48 hours while retaining the
  computed-at stamp for operational truth. Silently stale demand is therefore
  no longer a valid degradation state.

The state table and orchestration functions are service-role-only. The live
ACL smoke test confirms `anon=false`, `authenticated=false`, and
`service_role=true` for all four internal functions; post-migration Supabase
advisors report no finding for this subsystem.

---

## 10. Best-fit warm restored as J1 (2026-08-13)

The `/market` feed had **no brain warm at all**. 3799e114 correctly took it off
the arrival path (it was wait-then-paint on a blocking-judgment LLM call) and
locked that with the "Jobs paints its J0 feed before secondary compute" contract
test; c73aa23a reintroduced it while consolidating something unrelated and left
`Develop` failing that test. What neither restored was a *deferred* warm, so a
first arrival under "Best fit" got pure deterministic overlap under a label
promising the brain's ranking, with `ranked_count = 0` and no path to ever
becoming ranked except opening cards one at a time.

**Restored as J1, not J0.** `components/market/use-feed-warm.ts` is its own
module so the contract test's guard on `use-job-feed.ts` stays meaningful rather
than a string the next refactor trips over. It gates on **J0 having settled** —
the feed query's own success/error — not on browser idle: this document's
journey-compute contract is explicit that "the browser is idle" is not a user
decision. The feed query's own settled state opens the gate, so a timer cannot
fire while J0 is still in flight. Fires at most once per (filters, scope, query)
key, cancellable, and invalidates that exact feed key only when `warmed > 0` —
a re-read that cannot change the answer is pure cost. Desktop and mobile call
the same hook.

**Second defect, found while reading it:** `_rank_feed_rows` floated
brain-warmed cards to the front **regardless of `sort`**. A user who chose
"Newest" got warmed-cards-first, so the two-way toggle was wrong on both of its
settings. Reordering is now gated on the resolved sort being `fit`; badges still
attach under `fresh` (a verdict is information — the order is the user's
instruction, and the two are not the same decision), and `ranked_count` returns
0 there because there is no leading ranked block to draw a divider after.

Also deleted: `useJobFeed`'s `warming: false`, hardcoded for consumers that no
longer existed.

### Measured — live prod, before the change

`GET /jobs/feed`, QA account, first sample discarded as cold (3,686ms):

| Sort | Warm samples (ms) | p95 |
|---|---|---|
| `fit` | 643.5, 548.8, 547.7, 561.3, 546.6 | ~643 |
| `fresh` | 643.9, 551.0, 952.6, 522.1, 523.3 | ~953 |

**This is a baseline, not a win.** The change touches no query — the reorder
gate is in-memory and the warm is a separate request after paint. J0 is expected
to be unchanged; these numbers exist so a regression is visible. Both sorts sit
**above the 500ms contract already**, consistent with section 8's finding that
the remaining gap is the paid compute gate, not application code.

### The cost this adds, stated plainly

The warm runs on `get_click_provider` (paid-strong lane) and ranks
up to `SHORTLIST_SIZE = 10` candidates. So a first `/market` arrival under "Best
fit" now costs up to 10 brain evals where it previously cost none. Bounded by
the eval context key (section: CONTEXT.md "Targeting Brief"): a repeat visit with
unchanged targeting is a full cache hit and costs nothing. The spend lands once
per targeting change per user, which is the behaviour "Best fit should be
brain-ranked on arrival" actually asks for — but it is new spend, not free.

### Open, not silently closed

- Nobody has watched the reorder land in a browser. The feed re-sorts a few
  seconds after paint; CONTEXT.md's Provisional Match reasoning ("a list that
  reorders under someone mid-read is worse than one that sharpens in place")
  argues for an affordance marking it. Deliberately not invented here — it is a
  design call.
- The journey-compute violation formerly named here is closed by section 13.

---

## 11. Follow-up latency-mail audit (2026-08-13)

The follow-up mails did not carry a timestamp or deployed commit SHA, so an
endpoint name alone cannot prove that an old alert describes the current code.
Live six-sample probes separated current route cost from historic/systemic
contention:

- `/public/stats` and `/jobs/companies/indexable` now spend roughly **25–40ms
  in the backend**. Their 2–9 second mail entries are not current query costs;
  they are consistent with an older build or the Nano queue draining under a
  concurrent corpus scan.
- `/jobs/companies/pulse` had one real **5,059ms cold fill**, then **28–37ms**
  warm. This is why the shared stale cache and single-flight lease are
  correctness requirements, not optional acceleration.
- `/companies/Wipro/skill-intelligence` remained roughly **0.8–0.9s**. It is a
  legitimate J2 latency, but it is no longer paid by the initial company-page
  journey; the disclosure action earns it.
- `user_notifications` unread SQL averages **4.11ms** over 1,749 calls in
  `pg_stat_statements`. The 3–5 second route wall times therefore came from
  queue/network contention, not a slow notification predicate. The client was
  nevertheless issuing unread-count and inbox together after bell intent. It
  now makes one inbox request, derives the badge from that response, and the
  compatibility count endpoint uses an exact count with a one-row payload.
- Mobile global chrome was still fetching `/jobs/applications` on every page to
  paint tab badges, and desktop chrome fetched CV versions for gates that no
  longer exist. Both are now passive/removed: Collections, Prep, or CV earns
  and seeds its own data.

This distinction is the operating rule for future mails: repeated multi-second
wall times do not make every named SQL query slow. Correlate the alert with a
build SHA, `Server-Timing`, and `pg_stat_statements`; remove unjustified journey
work, but treat co-timed fast SQL as a capacity/queue signal.

---

## 11. Company lookup — the #1 and #3 database consumers (2026-08-13)

Found by following the playbook's Rule 1 (rank by *total* time) while scoping a
feed precompute. **The feed was not the fire.** `pg_stat_statements`, ordered by
`total_exec_time`:

| # | calls | mean | total | query |
|---|---|---|---|---|
| 1 | 5,694 | 1,268ms | **7,222s** | `jobs WHERE company_name ILIKE $1 AND is_active AND listing_confidence='active' ORDER BY job_id LIMIT/OFFSET` |
| 3 | 3,249 | 2,008ms | **6,524s** | `jobs WHERE company_name ILIKE $1 ORDER BY first_seen DESC LIMIT` |

3.8 hours of database time between them, and `max_exec_time` on both pinned at
**7,9xx** — the `authenticator` role's `statement_timeout=8s` killing them
mid-scan. Per playbook step 2 that is a ceiling, not a cost.

### Cause

`.ilike("company_name", name)` is case-insensitive **exact** match here — no
call site has ever passed a wildcard. But `~~*` cannot use the btree on
`company_name`, so with `ORDER BY job_id LIMIT 50` the planner walked
`jobs_pkey` expecting to fill the limit early. It estimated 1,620 matches and
found 4, filtering 76,545 rows on the way:

```
Limit  (actual time=43884.624..44505.736 rows=4)
  Buffers: shared hit=68925 read=6421
  ->  Index Scan using jobs_pkey on jobs  (rows=4)
        Filter: (is_active AND (company_name ~~* 'Accenture') AND …)
        Rows Removed by Filter: 76545
Execution Time: 44517.826 ms
```

This is the family the playbook already names — an index exists, the plan does
not use it — but a *third* variant: not a partial predicate the planner can't
prove, and not an expression index queried on the bare column, but an operator
(`~~*`) that no available index serves, next to an `ORDER BY` that makes the
wrong index look cheap.

### Fix

Two expression indexes, `CONCURRENTLY`, no lock, additive:

```sql
idx_jobs_lower_company_active_jobid  (lower(company_name), job_id)
    WHERE is_active AND listing_confidence = 'active'
idx_jobs_lower_company_first_seen    (lower(company_name), first_seen DESC)
```

The partial predicate is simple column equality, so the planner can prove it —
unlike `btrim(x) <> ''`, which is what made `idx_jobs_company_name_trgm` dead.

An index only helps if the query names the expression, and **PostgREST cannot
express `lower(company_name) =` in a filter**. So both reads moved behind SQL
functions — `company_open_roles_page`, `company_jobs_for_notes` — both
`SECURITY INVOKER`, so RLS on `jobs` applies exactly as before. This is a plan
fix, not an access change.

### Measured

| | before | after |
|---|---|---|
| #1 shape (SQL) | 44,517ms / 75,346 buffers | **2.07ms / 5 buffers** |
| #1 through the RPC | — | **4.46ms / 5 buffers** |
| #3 shape (SQL) | mean 2,008ms | **27.4ms** |

**The endpoint has not moved yet, and this is why:** migrations reach the one
shared production database immediately, but code does not. `GET
/companies/Accenture` still measures 817/822/848/436ms warm (4,421ms cold)
because the deployed code still calls `.ilike()`, and an index cannot serve a
query that does not name its expression. The endpoint number is expected to fall
when `Develop` deploys; it is not claimed here.

### What this says about the feed precompute (R2)

R2 was scoped on the assumption that the feed's ~550ms was dominated by
recomputing `_fit_scores` per request. The ranking above does not support that —
no feed query appears near the top by total time, and the feed's DB work is far
below its endpoint time, which is playbook trap 3 (sequential round trips), not
query cost. **R2 is not cancelled, but it is no longer justified by this
measurement.** Section 12 adds the instrumentation it needs.

---

## 12. The feed was unmeasurable, and that is why R2 was guesswork (2026-08-13)

`/jobs/feed` fell through every existing instrument:

- `request_timing` fires `metric route.slow` only above **1000ms**. The feed
  measures ~550ms warm, so it never logged.
- `concurrent_reads` emits `metric fanout.slow` above 250ms — but the feed
  prelude never went through `run_concurrently`. It used a raw per-request
  `ThreadPoolExecutor`, so there was no fan-out line to grep, no section count
  against the read contract, and it sat outside the one process-wide pool that
  exists so a burst cannot multiply threads by requests × sections against the
  40-read bulkhead.

So the endpoint that R2 was designed to speed up had **no per-stage number
anywhere**, and R2's premise was never checked against one.

### The missing primitive

`app/services/phase_timing.py`. The two existing primitives cover the ends and
miss the middle: one number per request, or a breakdown of a CONCURRENT wave
where wall time is `max(section)` and every non-max section is free. An endpoint
running stages IN SEQUENCE has wall time `sum(phase)`, so every phase is worth
its own number — the opposite shape.

Emits one `metric phases.slow label=… total=… slowest=…` line at the same 250ms
threshold, sorted slowest-first, and reports **`unattributed`**: time inside the
block that no phase claimed. That line is the point. Four phases summing to
200ms of a 550ms request means the answer is in the 350ms nobody measured, and a
breakdown without it reads as complete — which is precisely how R2 got scoped.

`/jobs/feed` is timed across `prelude`, `query`, `search_log`, `evals`, `rank`,
`serialize`. The prelude also moved onto `run_concurrently` (label
`jobs.feed.prelude`). In production that is 0-2 sections — `get_feed_context()`
collapses the six-read compat path into one RPC — so the move is about
visibility and the shared pool, not width.

### R2 is blocked on data, deliberately

No conclusion is drawn here. Before any precompute is built, `metric phases.slow
label=jobs.feed` needs **10+ samples from prod** (playbook step 5: which member
is slowest varies between samples, and one sample is an anecdote). Two outcomes
are worth naming in advance:

- If `unattributed` dominates, the cost is not in any stage listed — it is
  serialization, middleware, or connection setup, and a precomputed ranking
  would not move it at all.
- If a slowest-phase that **changes every sample** appears, that is contention,
  not a slow query (playbook step 5) — and the answer is the paid compute gate
  in section 8, not application code.

Either outcome would make R2 the wrong build. That is the entire reason for
measuring first.

---

## 13. Visible Market rails finish automatically (2026-08-14)

The locked product behaviour is now explicit: prioritised loading means
**ordered automatic completion**, not optional loading. Every item visibly
present on Jobs must either hold its real data or show its real-shape loading
state while waiting for its turn. No click, scroll, pointer event, keypress, or
browser-idle callback is allowed to start a required visible item.

The regression came from `3799e114`: the left `MissionHeroRail`, company
signals, and target-role counts shared `useIntentWave()`. That hook listened to
page-wide scroll/pointer/key events, so clicking an unrelated control started
the reads. Before the event the left rail was not mounted at all and disabled
right-rail queries reported `loading=false`; priority had become omission.

Jobs now advances from real query completion in this order:

1. J0 profile + first `/jobs/feed` result (success or degraded error state).
2. Left personalised rail through its existing `/home/bootstrap` BFF and leaf
   fallback contract.
3. Tier-0 Skill Demand snapshot and its covered-city index.
4. Tier-0 Company Signals (`/jobs/companies-at`).
5. Per-target-role chip counts (`/jobs/analytics/me`); mobile, which has no
   desktop rails, starts these after profile resolution.

Each stage latches for the current auth token and opens the next only when its
queries succeed or fail, so one degraded item cannot strand the rest of the
page. Waiting left and right rail items stay mounted as `HeroLoading`,
`SkillDemandLoading`, and `MarketRailLoading`. The obsolete idle/interaction
wave hook was deleted. `market-browse-contract.test.ts` locks the order, the
absence of page-wide interaction gates, and the waiting skeletons.

This changes scheduling, not database work, payloads, or endpoints. The code
contract is verified; no live authenticated waterfall or latency movement is
claimed until the Develop deployment is exercised in a browser.

---

## 14. Onboarding latency slices (2026-08-15)

Software slices that remove wait from Direction → Market and reduce public
saturation. **Paid Supabase compute remains the launch capacity gate** (section 8).

| Slice | Shipped |
|---|---|
| P0.1 Slim confirm-skills | Confirm response skips role-family list; Direction loads families itself |
| P0.2 End First-role wait | Onboarding completes on Direction; land `/market`; no shortlist poll |
| P0.3 Score during skill-review idle | `provisional_baseline_score` after upload; confirm skips recompute when unchanged; excludes force recompute |
| P1 Lighter analysis poll | Stream-first; `/onboarding/result` dead-man poll 45s only while analyzing |
| P2 Public stampede / LLM burst | `Cache-Control` on `/public/stats`; landing `refetchOnMount/Focus=false`; anon score/rewrite burst ceilings |

Do not mark platform capacity green until the paid compute gate in section 8 passes.

---

## 15. Open, measured — the standing latency ledger (2026-08-24)

Sections 7-14 are *closed* work. This one is the **open** list, and it is the
file's live edge: everything below has a number next to it, taken on prod, and
none of it is fixed. Add to it when you measure something; delete a row when it
ships and log the close above.

### Fixed this pass, for context

| | Before | After |
|---|---|---|
| `count_new_jobs_for_user` under RLS | 8,740ms | **100ms / 656 buffers** authed, re-measured 2026-08-25 (migration `20260824090000`, trap 5). The `~15ms` this row used to claim was never taken as `authenticated`. |
| `/preflight/order` (modal open) | 9,062-10,495ms | price split to `/preflight/price` |
| `PATCH /preflight/order/lines/*` | 1,500-4,100ms, 5 hops | 2 hops (~330ms floor) |
| `list_role_families` authed | 2,417ms / 13,440 buffers + 335 temp | **5.99ms** (`20260825100000`, Tier 0 — it was 88% baseline, not trap 5) |
| `indexable_companies` anon | 3,257ms / 13,054 buffers | **1.28ms / 493** (`20260825110000`, Tier 0) |
| `POST /partner/v1/sso/session` retry loop | 170 of 613 alert lines (27.7%) | a re-mint demotes its predecessor instead of destroying it (`20260825120000`) |
| Six pipeline RPCs executable by **`anon`** | queue-drain with no auth | revoked (`20260825130000`) |
| `company_open_roles_page` authed | 6,208ms / 13,070 buffers | **5.4ms / 1,341** (migration `20260825090000`, trap 5) |
| `company_open_roles_page` anon | 3,673ms / 13,068 buffers | **11.0ms / 3,026** — this is the SEO surface |
| `POST /v1/telemetry/cv-upload-phase` | 3,806-4,339ms, 3 sequential hops inline | 202 + `BackgroundTask`; off the response path entirely |
| `/roles/families` request count | 15 per typed query | ~2 — `useDebouncedValue`, 60s `staleTime` |
| Saturation alert sample | `[-8:]` "most recent" — 9 windows were 100% partner SSO | stratified by journey stage, slowest-first inside each |
| `ghost_index_payload()` anon (2026-09-05) | 8s statement timeout — the coverage block ran `count(distinct company_name) from jobs`, **6,041ms / 12,276 heap blocks** as `anon` (trap 5, same BitmapOr over the jobs RLS OR) | **3.094ms** — the count moved into `ghost_index_snapshot.companies_in_corpus`, written by the daily refresh under `service_role` (`20260905e`, Tier 0). Caught by calling the endpoint for real; the leaderboard query alone had measured 5.0ms and looked fine. |

**Re-measured 2026-08-25 from 11 days of saturation alerts (2026-08-14→24).**
`/home/bootstrap` and `/jobs/matches` did fall, and the fall is **not** this
pass's work:

| | 14 Aug | 17 Aug | 18 Aug | 19 Aug | 20 Aug | 22 Aug | 24 Aug |
|---|---|---|---|---|---|---|---|
| `/home/bootstrap` | 2,273 | **8,405** | 1,986 | 2,251 / 2,196 / 1,523 | 1,867 / 1,609 | 1,161 / 1,324 | 4,807 |
| `/jobs/matches` | 1,559 | **8,416 / 8,214** | 1,937 / 1,571 | 1,819 / 1,645 / 1,786 | 1,497 / 1,457 | 1,172 / 1,441 | — |

Both dropped to 1.2-2.3s on **18 August — six days before migration
`20260824090000`**. The predicted magnitude was right and the attribution was
wrong: do not credit the trap-5 fix with this. The cause of the 18 Aug drop is
still unidentified. The lone 4,807ms on 24 Aug sits inside a correlated
multi-route window (§16), i.e. queueing, not a regression of the fix.

### Open — ranked by what a user feels

| # | Thing | Measured | Suspected cause |
|---|---|---|---|
| 1 | **Read capacity ceiling** | `supabase_read_max_inflight=`**`40`** (`config.py`) — the `12` this row used to name was stale, raised in S5. `/home/bootstrap` fans out to **8**, and its `matches` section fans out again: ~11 concurrent reads from one request against a ≤3 contract. `test_read_contract.py:179` carries the violation as a constant: `{"home.bootstrap": 8, "cv.evidence": 6}`. | Section 8's paid-compute gate — but three §16 fixes **remove** load rather than absorb it. Re-measure the arrival burst after those before buying compute. |
| 2 | `POST /jobs/feed/warm` | **59,854ms** (2026-08-21 07:18) | Unknown. This is also why `feed.unranked` fires: the warm that would rank the feed has not landed when the user reads it. |
| 3 | `/jobs/my-skills/demand` | **17,452ms**, then 11,940ms, then 10,468ms; `aspiration.role_family_failed reason=ReadTimeout fallback_used=true` | Almost certainly trap 5 via `role_family_*` functions. |
| 5 | **15** invoker functions over `public.jobs` reachable by `authenticated` (17 counted 2026-08-25; `list_role_families` and `indexable_companies` are definer now) | 3 measured, all 3 fixed | Trap 5, for the remainder. The **security** half of this row is closed: six pipeline RPCs turned out to be callable by **`anon`**, not just `authenticated` — revoked in `20260825130000`. Sweep query in playbook §4b. |
| 6 | `raw_stack` / `get_user_match_stack` | **~2,494ms** — the new floor under bootstrap and matches | Trap 4 (payload weight) is the standing suspicion: `job_description` was once 59.8% of `/jobs/matches`. Trace consumers before trimming. |
| 7 | Pre-flight order write | 2 hops now, but every answer still rewrites the whole `lines` jsonb | A per-line write (row-per-line, or `jsonb_set`) removes the document rewrite and the CAS for independent lines. |
| 8 | Supabase Free/Nano | **932MB** (2026-08-25; was 1,118MB) against the tier's 500MB recommended; 224MB `shared_buffers`; `work_mem` **2,184kB**; `max_connections` 60 | Section 8. |

### The pattern worth naming

Two of the seven rows above (3, 5) are still the same trap. It was four; the
company page, `list_role_families` and `indexable_companies` have since
shipped — and only one of those three turned out to be **mainly** trap 5. That
is worth holding onto: the trap is real and it is also an easy thing to blame
without measuring. It is a **design** issue rather than a pile of bugs: this codebase reads user-facing data
through the RLS token client, and its hot indexes are PARTIAL on a predicate
the RLS policy only reaches through an `OR`. Every such read pays a heap
recheck.

The cost has a unit. `jobs` is **69,820 rows / 409MB** (100MB heap ≈ 12,800
blocks, 151MB across **43** indexes, ~158MB TOAST). Every RLS-bound "trusted
active jobs" read touches **12,654-13,440 buffers — the entire heap.** The same
call as `service_role` touches 1,337. `shared_buffers` is **224MB**, so one such
call sweeps 45% of the cache and two concurrent evict everything else. That is
the mechanism behind the correlated multi-route windows in §16.

The per-function fix (`security definer` + caller guard) works and is proven.
The larger question is whether the read path should express authorisation once
— a `jobs_public` view over the policy's public branch, with RLS off it, so the
planner sees a single-branch predicate and the partial indexes become reachable
by construction. Cost: one migration plus a mechanical sweep of ~20-30 read call
sites, each needing its result set proved identical. Risk: a reader that should
see a user's own created job gets moved to the public view and silently returns
empty — assert row counts per moved call site for a user who owns one.

---

## 16. The funnel ledger — what the alert channel actually reports (2026-08-25)

Section 15 is the ledger of things *we measured*. This one is the ledger of what
*production reports*, and the two barely overlap. Source: **613 saturation-alert
lines, 2026-08-14 → 2026-08-24**, tallied per route.

The goal this section ranks against is the one in CLAUDE.md — *users understand
the platform and download their CV as smoothly as possible*. A route's place
here is set by where it sits in that journey, not by its milliseconds.

### Where the wait actually falls

| Bucket | Alert lines | Wait summed | Mean |
|---|---|---|---|
| **Stage 1** — landing → signup → upload → onboarding → arrival | 266 | **718s** | 2,698ms |
| **Post-arrival** — feed extras, company pages, applications | 145 | 507s | 3,497ms |
| **Partner SSO** — Finlatics, stage 2 / B2B | **170** | 383s | 2,253ms |

Top routes by how often they trip the 1,000ms alert:

```
170  1002..6670   mean 2253   POST /partner/v1/sso/session
 85  1009..7500   mean 1690   GET  /users/me                  ← every day, all 11
 54  1085..4815   mean 2343   GET  /jobs/feed                 ← every day, all 11
 40  1037..5843   mean 1822   POST /auth/post-signin
 33  1005..5496   mean 1981   GET  /companies/{X}/jobs
 20  1002..8949   mean 1857   GET  /jobs/agent-picks
 16  1251..14730  mean 3906   GET  /jobs/feed-state
 15  4253..9191   mean 7666   GET  /roles/families            ← worst repeated route
 14  2870..9590   mean 6905   GET  /jobs/companies/indexable
 14  2154..4659   mean 3864   POST /cv/upload/finalize        ← never once under 2.1s
  4  8060..15588  mean 12072  GET  /jobs/companies/pulse      ← worst mean on the board
```

**Only one of those has a §15 row.** Section 15 was built from fan-out
instrumentation on the dashboard; the alert channel reports the funnel. That gap
is the finding, not any single route.

### The stage-one journey, end to end

Every route on the actual goal path, with its worst sample in the window:

| Step | Route | Measured |
|---|---|---|
| landing demo | `POST /public/restructure` | **39,710ms** |
| landing demo | `POST /public/rewrite-bullet/variants` | 4,708-13,604ms ×4 |
| landing | `GET /public/stats` | 1,003-**7,833ms** — §8 records this at 1.2ms Tier-0 |
| signup | `POST /auth/post-signin` | 1,037-5,843ms ×40 |
| **upload** | `POST /cv/upload/finalize` | 2,154-4,659ms ×14, **never under 2,154ms** |
| **upload** | `POST /v1/telemetry/cv-upload-phase` | **3,806 / 4,339ms** — telemetry blocking the goal route |
| analysis | `GET /onboarding/result` | 1,284-2,498ms ×5 |
| skills | `POST /onboarding/baseline/confirm-skills` | **13,084ms** |
| direction | `GET /roles/families` | 4,253-9,191ms ×15 |
| arrival | `GET /users/me` | 1,009-7,500ms ×85 |
| arrival | `GET /jobs/feed` | 1,085-4,815ms ×54 |
| CV download | `GET /cv/evidence` | 1,056-**14,746ms** |

`/jobs/feed` is trending **worse**: day-mean ~1,678ms on 14 Aug → ~3,048ms on
24 Aug. Section 8 records it at 477ms p95 and calls that a pass. It has not been
477ms in production on any day in this window. Diagnose before fixing.

### The cache-eviction signature, twice, unprompted

**20 Aug, one window:**

```
GET /jobs/feed-state      14,730ms
GET /cv/evidence          14,746ms
GET /upskilling/activity  14,713ms
GET /jobs/applications    15,964ms
```

**24 Aug, one window:**

```
GET /jobs/contributions            7,235ms
GET /users/me/following/companies  7,287ms
GET /users/me                      7,500ms
GET /jobs/{id}/liveness            7,929ms
GET /jobs/agent-picks              8,949ms
```

Four and five unrelated routes finishing within 33ms and 1.7s of each other.
**Identical durations are a queue, never real work.** The cause is the buffer
arithmetic in §15's pattern note: `/jobs/companies/pulse` (8,060-15,588ms) and
`/jobs/companies/indexable` (2,870-9,590ms) each sweep the whole 100MB `jobs`
heap through a 224MB `shared_buffers`, and everything behind them lands at the
same wall time. 16 Aug shows `pulse` twice back to back at 15,505 and 15,588ms.

### Priority — ordered against the goal, not against milliseconds

**P0 · Make the alert channel show stage one.** — *CLOSED. Sample stratified
`c766a3a8`; the SSO retry loop root-caused and fixed `0bdc8ef5`, and the
second half of that race — a concurrent call un-linking a seat the first one
just linked, which is what actually stranded the 24 — closed in the commit
that carries this line.* 170 of 613 lines are partner
SSO, and the alert prints only the **5 most recent per 120s window** — so on any
window where Finlatics is active, SSO takes all five slots and the stage-one
route that was also slow never reaches the email. Nine windows in this data are
100% SSO. Split the alert by journey stage, and find the retry loop (runs of 4-6
per window, handful of users, returning 200). Nothing below can be verified
while 28% of the signal is one B2B route.

**P1 · `/roles/families`.** — *CLOSED. Debounce `12d7a6eb`, then Tier-0
`fff99f21`: 2,417ms → 5.99ms. Note the ledger had the diagnosis wrong — see
§15's pattern note.* Worst repeated stage-one route, mean 7,666ms, and it
gates Direction — the last step before `/market`. Three fixes in this order:
**debounce the typeahead** (free; 15 requests per query → ~2), then
`security definer`, then the baseline (13,440 buffers, and it spills 335 blocks
to temp because `work_mem` is 2,184kB). §15 row 4 says two fixes; it is three,
and the free one is first.

**P2 · Get telemetry off the CV upload path.** — *shipped `631fde93`.* `POST /v1/telemetry/cv-upload-phase`
blocks 3,806-4,339ms on the single most important request in the product. Make
it fire-and-forget. One change, near-zero risk.

**P3 · Instrument the CV chain before optimising it.** `/cv/upload/finalize` has
never been under 2,154ms in 11 days and has never been decomposed;
`confirm-skills` hit 13,084ms once and was never investigated *(traced 2026-10-03: N+10 reads, now 8 — §23)*. Point the
existing `fanout.slow` metric at the funnel. **Rule 0 — do not touch these until
a number exists.**

**P4 · Tier-0 the two public aggregates.** — *`indexable_companies` shipped
`2703ee27` (3,257ms → 1.28ms, 13,054 buffers → 493). `/jobs/companies/pulse`
shipped as Company Demand Pulse snapshot `company_pulse_snapshot` (request path
is one indexed IN() lookup; ingest refresh writes the rows). Formula stays in
Python.* `/jobs/companies/pulse` and
`/jobs/companies/indexable` are pure aggregates over public data with no
per-user component, and they are what evicts the cache under the funnel.
Snapshot table refreshed on ingest — the `/public/stats` pattern, playbook fix
order #1. This is what removes the correlated windows above. While there: find
out why `/public/stats` itself measures 1,003-7,833ms when §8 records 1.2ms.

**P5 · Hops.** The evidence is in the alerts: `/users/me/xp` twice per load;
`/jobs/{id}/liveness` three times in one window (per-card N+1); one `/market`
arrival paying `/users/me` + `/jobs/feed` + `/jobs/feed-state` +
`/jobs/agent-picks` + `/jobs/pulses` + `/jobs/feed/warm`. §8 locked J0 as
`/users/me` + `/jobs/feed`; it has drifted to six. The hop problem is drift on a
locked contract, not a missing bundle — re-derive J0 before adding one.

**Shipped alongside** `cad90259`: `company_open_roles_page` → `SECURITY
DEFINER`. 6,208ms → **5.4ms** authed, 3,673ms → **11.0ms** anon. Result set
proved identical first — user 33b66361 owns 16 created jobs across 14
companies, and that owner's md5 signatures matched `anon` before the change
and are unchanged after it.

### What not to do

- **Do not buy compute yet.** Section 8's gate is real, but P1, P2 and P4 all
  *remove* load rather than absorb it. Re-run
  `run_read_load_probe.py --scenario market_arrival` after them; the paid-tier
  decision gets cheaper and better evidenced.
- **Do not sweep all 17 invoker functions.** The one-authorisation-seam design
  in §15 is the destination, but none of P0-P3 depend on it.
- **Do not read `pg_stat_statements` totals as current.** `stats_reset` is
  **2026-07-12**; the totals span 43 days and include everything pre-fix. The
  retired company `.ilike()` still ranks #2 cumulatively and took **7 calls in
  11 days**. Rank by call delta, or you will relitigate closed work.

### What shipped 2026-08-25

| | Measured | Commit |
|---|---|---|
| Company page definer | 6,208ms → 5.4ms authed | `cad90259` |
| Telemetry off the CV upload response path | 3,806-4,339ms → off the path | `631fde93` |
| Role typeahead debounced; `useDebouncedValue`, 3 callers | 15 requests → ~2 | `12d7a6eb` |
| Saturation sample stratified by stage, slowest-first | 9 windows were 100% SSO | `c766a3a8` |
| `list_role_families` → Tier-0 snapshot | 2,417ms → 5.99ms | `fff99f21` |
| `indexable_companies` → Tier-0 snapshot | 3,257ms → 1.28ms | `2703ee27` |
| Partner SSO retry loop root-caused | 27.7% of all alert lines | `0bdc8ef5` |
| Six pipeline RPCs revoked from `anon` | queue-drain with no auth | `3d7e46fd` |

**Still open:** CV-chain instrumentation (P3), the J0 hop re-derivation (P5), and §15 rows 1, 2, 3, 5, 6, 7, 8.

**OWED, outward-facing:** 24 Finlatics seats are stranded in `pending_connect`
with expired tokens. The bug that stranded them is fixed, but they cannot
recover themselves — the partner has to re-issue SSO for those seats.

### Keeping this section true

A row leaves when the alert channel stops reporting it for a full week — not
when a fix ships. That is the distinction §11 got wrong: it closed on a
`service_role` plan, and the route kept alerting for eleven more days.

---

## 17. The 536-alert audit (2026-09-01)

Source: **every saturation alert in the mailbox — 536 messages, 2026-07-23 →
2026-09-01**, parsed rather than sampled. §16 was built from 613 alert *lines*
over 11 days; this is the whole channel over six weeks, so the two agree on
shape and disagree on several specific rows. 2,476 sampled slow requests; the
mail prints at most three per stage, so every count below is a **lower bound**.

### The channel is quieting, and it is not noise

| | alerts/day |
|---|---|
| 2026-07-23 → 08-26 (34 days) | 13.9 |
| 2026-08-26 → 09-01 (7 days) | 9.1 |
| | **−34%** |

Weekly: 63, 102, **131**, 85, 72, 65 — peak in W32, monotonic decline since.

### Rows that earned closure by this file's own rule

*"A row leaves when the alert channel stops reporting it for a full week."*

| Route | Slow samples | p50 | Last alert | Silent |
|---|---|---|---|---|
| `GET /jobs/analytics/skills` | 41 | 4,243ms | 2026-08-05 | 27d |
| `GET /jobs/search/global` | 18 | 8,014ms | 2026-08-07 | 25d |
| `GET /notifications/unread-count` | 56 | 1,873ms | 2026-08-13 | 19d |
| `GET /jobs/analytics` | 43 | 1,186ms | 2026-08-21 | 11d |
| `POST /v1/telemetry/cv-upload-phase` | 6 | — | 2026-08-23 | 9d |
| `GET /jobs/companies/indexable` | **177** | **7,386ms** | 2026-08-25 | 7d |
| `/preflight/*` | 2 | — | 2026-08-16 | 16d |

`indexable_companies` is the cleanest result on the board: 177 slow samples,
**1,302 seconds of summed wait**, stopping dead the day `2703ee27` shipped.
Tier 0 + `SECURITY DEFINER` is the highest-yield move in this file — every
route it was applied to went quiet and stayed quiet.

### Two corrections

**§16 P1 is not closed.** `/roles/families` is marked *CLOSED* on `fff99f21`
(2,417ms → 5.99ms). The alert channel reports it **three more times after
26 August**, up to **8,180ms**, last on **30 August**. The migration is real;
something on that path is not served by it. Re-open and measure the route, not
the function — this is exactly the §11 mistake the file warns about.

**§15 row 3 overstates its route.** `/jobs/my-skills/demand` is recorded at
*17,452ms, then 11,940ms, then 10,468ms*. In 536 alerts it appears **once** —
2026-07-26, at **2,033ms** — and never again. Whatever produced those numbers,
the alert channel has not seen it in 37 days. Re-measure before spending on it.

### What shipped 2026-09-01

| | Measured | Commit |
|---|---|---|
| `/career-skill-path` 19 sequential reads → 11 reads / 5 round trips, max width 3 | p50 5,882ms, max 7,895ms | `f138a5b9` |
| `/jobs/companies/pulse` cached per company, not per requested set | 8,060-**27,409ms** | `d4626bcd` |
| Read-shape guard that counts SEQUENTIAL reads, not just fan-out width | — | `f138a5b9` |

### The finding: the contract only binds code that opted in

`/career-skill-path` shipped `01c14fe2` on **27 August** and was alerting on the
**28th** — one day later, at p50 5,882ms, from **nineteen sequential reads**.
It became the second most frequent alert in the post-fix window.

No guard caught it, and the guards are not weak. `test_read_contract.py` is
thorough about fan-out **width** — but it watches `run_concurrently`, and
`assemble()` never called it. **A route that reads sequentially is invisible to
the entire contract apparatus.** The seam the contract is enforced at only sees
requests that already chose to fan out.

`test_career_skill_path_reads.py` closes it for this route by counting every
round trip through a recording client, asserting depth (≤6 round trips) as well
as width (≤3).

The general version now exists. Every PostgREST read leaves through one place —
the shared transport in `app/database.py` — so that is where the count lives:
the timing middleware opens a per-request counter, the transport increments it,
and a request over `READ_BUDGET_PER_REQUEST` (16) logs `metric reads.over_budget`.
`route.slow` carries `reads=` too, so an alert now says how many reads the wait
was made of. This would have caught /career-skill-path on 27 August rather than
on 1 September.

Two traps it had to avoid, both worth knowing before touching it:

- the counter is a **shared mutable object**, not a `ContextVar[int]`.
  `run_concurrently` runs sections under a COPIED context, and a value written
  in a copied context is invisible to the parent — an int would have counted
  every route except its fan-out reads, exactly backwards.
- **one context copy per section.** A `Context` cannot be entered by two threads
  at once, so a single copy shared across a wave serialises it. The barrier
  assertions in `test_scores_api`, `test_home_bootstrap_router` and
  `test_onboarding_result_parallel_reads` catch this; they earned their keep.

### Still open

`/users/me` is the most frequent alert in the channel and is getting **worse**
(4.1/day → 6.1/day, p50 1,455 → 1,762ms). It is Tier 1 — a user-scoped point
read, the cheapest thing in the model — and it appears in both cache-eviction
windows in §16. The standing hypothesis is that it is a queue **victim**, not a
cause, which the `pulse` fix above should settle. Do not optimise it until the
next week of alerts says whether it survived that change.

`POST /jobs/feed/warm` still peaks at **59,416ms** (§15 row 2, unchanged).
`/jobs/feed` is alerting more often post-fix (2.4/day → 3.7/day). §15 rows 1,
2, 5, 6, 7, 8 remain open.

### Victims, not causes — do not "fix" these

Co-occurrence across the 536 alerts, which the per-line tallies in §16 cannot
show:

- **89% of `/tracks` alerts** (8 of 9) fall in the same window as
  `/career-skill-path`. `/tracks` reads three rows. It was queued behind the
  nineteen-read route, and `f138a5b9` is its fix.
- `/users/me` shares **18 of the 22** `/career-skill-path` windows, and appears
  in both §16 cache-eviction windows. It is Tier 1 and the most frequent alert
  in the channel — and the standing read is that it is a victim of whatever is
  sweeping the buffer cache, not a slow route.

Both predictions are falsifiable in a week of alerts. If `/tracks` and
`/users/me` keep alerting now that `/career-skill-path` and
`/jobs/companies/pulse` are fixed, the queueing theory is wrong and they need
measuring on their own. **Do not optimise either before that week is up** —
that is the §11 mistake in its other direction.

---

## 18. Two front doors, measured (2026-09-11)

Source: 21 `fanout.slow label=home.bootstrap` lines (2026-09-08 → 09-11, two
deployments) and every `/partner/v1/sso/session` line on deployment `bde7986e`.

### `/home/bootstrap` waited on its slowest section

| slowest section | samples | worst |
|---|---|---|
| `matches` | 14 of 21 | 12,389ms |
| `applications` | 7 of 21 | 5,343ms |

`score`, `diary` and `cv_versions` were never the slowest and typically ran
200–600ms. A bundle answers when its slowest member does, so a user's score sat
behind their matches for up to ten seconds — the global gate ADR-0011 was
written to kill, re-created by the BFF.

Projected from the same 21 samples with `matches` removed:

| | median | p90 | max | over 1s |
|---|---|---|---|---|
| before | 1,835ms | 10,098ms | 12,389ms | 20 of 21 |
| `matches` out | 1,280ms | 3,301ms | 5,450ms | 12 of 21 |

`7fd040c9`: `matches` left the bundle. `useJobMatches` is now the one
fetching read of `dataKeys.jobs()` — the hero and the refresh banner each
carried their own copy of that query, and mobile read matches out of the
bundle. The hero's `onSettled`, which unlocks `/market`'s later rails, no longer
waits on matches either; it also never opened while the lane yielded, because a
disabled query never settles. `applications` stayed on purpose: the hero prints
an active-targets count from it and would print "0" while loading.

**Not yet measured live.** Compare the next `home.bootstrap` totals against the
table above. If the p90 does not fall toward ~3.3s, the projection was wrong.

### Partner SSO: 1.1–9.7s on a route that makes 2–4 reads

Measured, in this order, before changing anything:

- DB: no partner-table query appears in pg_stat_statements' top 12 by mean.
- GoTrue: 145ms warm median and flat under a burst of five (144–236ms) —
  faster than a PostgREST read from the same vantage (312ms).
- The API was not queued: the fan-outs beside both SSO bursts ran 288–602ms.

The new-account path walked every hop in series, including a three-round-trip
profile seed that nothing before the url needs (`partner_users.user_id`
references `auth.users`). `6f75ebf7` runs the seed after the response;
`/auth/post-signin` seeds again on landing, so either order converges.

Every `metric partner_sso.*` line was INFO and so was never emitted — the app
namespace drops everything below WARNING (`main.py`). A call over 1s now logs
`metric partner_sso.slow` at WARNING with each remote hop's duration.

**Still unexplained, and now observable:** the returning-user path is one read
plus one mint and still took 1.9–5.7s inside bursts. The next
`partner_sso.slow` line names the hop.

### The verifier: plan clean, cause unproven — to be settled by a test

`claim_verify_targets` is the #1 consumer by total time (2,895ms mean) and is
live — its call count moved mid-session. Its plan is clean: cost 3,108,
`idx_job_verification_schedule_due` on both branches, a hash anti-join over 88
rows. The cost is the write: each claim UPDATEs up to 200 rows'
`last_attempt_at`, the column its ordering index is built on. That it causes
the `capacity_queue` victims is **not shown**, and the verifier runs in its own
process, so an in-process lane cap would reserve nothing for the API.

**Decision (Shivam, 2026-09-12): settle it with a test, not an argument.**

- **Switch — env only, reversible.** On the service that runs
  `app/workers/job_listing_verifier.py` (`job-listing-verifier`), set
  `JOB_VERIFY_STALE_DAYS=3650`. The corpus branch of the claim then finds no row
  old enough and claims nothing; the priority branch (tracked, shown, matched —
  `job_verification_interest`) runs unchanged. That IS the interest-only scope.
  Revert: unset it (default 7). Rows never attempted (`last_attempt_at IS NULL`)
  are still claimed — 0 of 65,952 at the time of writing.
- **Order — control first, and only after the production ship.** The /home
  (`7fd040c9`) and SSO (`6f75ebf7`) fixes cut slow requests on their own. Run a
  7-day control after they are live with the verifier untouched, THEN 7 days
  with the switch on. Measured against today's numbers instead, those fixes
  would be credited to the verifier.
- **Measure:** `notices.occurrence_count` for `slow_200:capacity_queue` and
  `capacity_503:upstream.read_timeout`, snapshotted at the start and end of each
  window, as a rate per day. If traffic differs by more than ~20% between the
  windows, divide by that window's `/users/me` request count. Also take the
  `claim_verify_targets` delta from pg_stat_statements, and count the Ghost
  Index closures recorded in each window — that is the coverage the test costs.
- **Baseline, 2026-09-11 19:51 UTC** (context only; the control week is the
  comparison): `capacity_queue` 2,523 since 09-06 06:15 (~453/day);
  `upstream.read_timeout` 37 since 09-05 23:23 (~6.3/day);
  `reads_over_budget` 100 since 09-06 06:14 (~18/day).
- **Pre-registered verdict.** `capacity_queue` per day falls **≥40%** in the
  switch week versus control → the verifier is a cause: keep interest-only in
  the day and move the corpus sweep to a nightly window so the Ghost Index keeps
  growing. Falls **<15%** → it is not: revert, and take the next suspect from
  that window's pg_stat_statements delta. In between → inconclusive; run a
  second week before deciding.

### Control week — started 2026-09-12 09:58 UTC

Ship verified before starting the clock: `origin/main` is `25440fa0` (PR #324)
and contains `6f75ebf7`, `7fd040c9`, `1361683f`, `82a32e57`; prod deployment
`d26eb294` logged "Application startup complete" at 09:52:45 UTC.

**Window: 2026-09-12 09:58 → 2026-09-19 09:58 UTC. The verifier is untouched.**

| T0 counter | value |
|---|---|
| `notices` · `slow_200:capacity_queue` | **2,681** |
| `notices` · `capacity_503:upstream.read_timeout` | **41** |
| `notices` · `slow_200:reads_over_budget` | **112** |
| `claim_verify_targets` | 4,380 calls · 12,465,876ms total · 2,846ms mean |
| `listing_close_events` | 11,294 total · 1,362 in the prior 7 days (~195/day) |

`pg_stat_statements` has not been reset since 2026-07-12, so every number from
it is cumulative — take deltas, never the raw total (that mistake is in "What I
got wrong", below).

**The restart rule.** This window measures the post-ship system with the
verifier unchanged. If any latency-affecting change reaches `main` before
09-19, the control week **restarts** — otherwise its effect is credited to the
verifier in week 2. Doc-only commits do not restart it; `origin/Develop` was 2
commits ahead at T0 and both touch `CONTEXT.md` only.

**Also observed this window, as observations and not changes:** the first live
`fanout.slow label=home.bootstrap` totals, against the projection of p90 toward
~3.3s from 10,098ms; and the first `metric partner_sso.slow` lines, which name
the hop in the unexplained 1.9-5.7s returning-user path.

**A verdict is possible before week 2 even begins.** If `capacity_queue` per day
falls sharply during the control week itself — with the verifier untouched —
then the queue was largely our own slow routes, the 8-section /home bundle and
SSO, and not the verifier. The switch week would then only have to confirm it.

### What I got wrong in this pass

- Called SSO latency "upstream GoTrue" from a `reads=` counter that counts
  neither auth calls nor writes. Measured, GoTrue was the fastest hop.
- Reported production as 859 commits behind from a local `main` eight weeks
  stale; `origin/main` was 3 behind. Fetch, then compare `origin/` refs.
- Ranked a 58-day cumulative pg_stat_statements row — the company `ILIKE` —
  whose fix had already shipped. Check `stats_reset`, then take a delta.

---

## 19. Closeness on the score path, and the sweep it prompted (2026-09-14)

**BACKLOG #46 S5.** `compute_gap_skills` ranked by demand × level-gap and knew
nothing about what the person already holds, so "learn what is next to what you
know" existed as a product claim and nowhere in code. `skill_closeness` — 7,287
bonds over 1,122 skills, built 2026-09-12 — had **zero readers**.

### What the graph can and cannot say

Measured over 37 users with a target:

| | |
|---|---|
| candidates with a bond, whole family-demand vocabulary | **4.3%** |
| candidates with a bond, top 25 — where the 5 slots are decided | **15.1%** |
| distinct skills users hold | 1,294 |
| … clearing the ≥20-live-jobs bonding floor | 588 |
| … actually carrying a bond | 423 |

55% of what people hold appears in fewer than 20 live jobs and is excluded from
bonding deliberately — below that a bond is lift noise on a rare pair, and
20260912110000 already found 67.4% of raw bonds were one employer's template.

**So closeness only ever LIFTS.** Absence of a bond is not evidence of distance,
and demoting the unbonded would let a silent 85% decide the list. The lift is
capped at 0.5, so a maximally close skill needs two thirds of a rival's
demand × gap to overtake it — it picks BETWEEN worthwhile skills and cannot make
an unwanted one worth learning. Effect: **7 of 15 users see a different top five,
one slot each.**

`ln(1 + lift)`, not lift: raw lift is decided by one lucky edge — for a real user
it put Gitlab (216.7, ONE bond) above Kubernetes (67.4, two).

### The read

`skill_closeness_for(text[])` — **6.0ms as `authenticated`** (112 rows for a
15-skill caller, index-only on `idx_skill_closeness_skill`). Runs inside the
recompute's wave beside the family-market read, not after it: both depend only
on the same inputs, and a sequential hop on this path is ~165ms. Keyed on
`taxonomy_key`, so it takes no user id, reads nothing user-scoped, and stays
SECURITY INVOKER rather than becoming an oracle for its own parameter (§4b of
the playbook).

### The dead-end sweep, and what it got wrong twice

103 public functions, cross-checked against this repo, other SQL functions,
triggers, views and `cron.job`.

⚠️ **A pg_proc + repo grep is not a caller list.** It said
`close_evidence_is_admissible` had zero callers — it is applied in the VIEW
`listing_close_events`, which `refresh_ghost_index` reads. It said
`run_snapshot_sql_refresh` was dead — it is on **four cron jobs**. Check
functions, triggers, views AND cron before calling anything dead.

**Nothing was deleted, deliberately.** 14 functions have no caller in this repo,
no SQL caller, no trigger, no view and no cron — and they are the enrichment,
embeddings and verifier-queue surfaces, which the **scraper repo** calls over
PostgREST. `job_enrichment_queue_metrics` shows 15 real calls in
`pg_stat_statements`, proving the pattern. `track_functions` is `none`, so
per-function call counts are not available to settle the rest. Resolving them
needs the scraper repo, not this one:

```
apply_job_embeddings · claim_job_embeddings · retry_job_embeddings
job_embedding_metrics · claim_job_enrichment · read_job_enrichment_queue
read_priority_job_enrichment · request_job_enrichment_priority
retry_job_enrichment_message · archive_job_enrichment_message
job_enrichment_queue_metrics · count_verify_due · count_priority_verify_due
refresh_company_skill_profiles
```

`role_family_for_job` and `refresh_job_role_family` (trigger) stay until #46 S4
ships — that retirement is graded fit's, and it is gated on paid DB compute.

---

## 19. The instruments, audited (2026-09-24)

Before building a per-route latency recorder, Rule 0: measure what already
reports. Two of the three instruments this codebase believes it has do not
work, and the one that does was never being read.

### 19.1 Railway already answers the question S5 was going to build

`http-response-time` returns **p50/p90/p95/p99 per path**, bucketed over up to
7 days, at the edge — no code, no DB writes. Measured 2026-09-24,
`mirror-backend-prod`, last 168h, 15 buckets:

| | range across buckets |
|---|---|
| p50 | **48 – 548ms** |
| p95 | **1,869 – 14,993ms** |
| p99 | 3,679 – 10,988ms |

`/users/me` alone, same window: p50 **345–642ms**, p95 **2,750–4,202ms**.

**The read contract is p95 < 500ms (§ the contract). Every bucket in the last
seven days breaches it, by 4× to 30×.** §16 ranked `/users/me` by alert count
and mean 1,690ms; this is the same route with percentiles, and the p95 is
worse than the mean suggested.

One bucket reports p95 **14,993ms** and p99 14,997ms. Per playbook Rule 2, a
figure clustering at a round number is a **ceiling, not a cost**.

**The layer is ours, and it is the client.** Filtering the same window to
status **499 (client closed request)** puts p95 at 14,971 / 14,996 / 15,006ms:
`frontend/lib/api.ts:63`, `const REQUEST_TIMEOUT_MS = 15_000`, aborting via
`controller.abort()` at line 84. No server layer timed out. The browser gave up
at 15s and hung up, and the proxy recorded the abort as the response time.

Three consequences, and the third is the one that matters:

1. The p95 above is **censored at 15s** — the real tail is unbounded and
   invisible, so "p95 = 14,993ms" understates the worst case rather than
   overstating it.
2. Every 499 is a user shown a failure while the backend kept working and 200'd
   into a connection that had gone.
3. LLM endpoints already opt into 60s (`LLM_REQUEST_TIMEOUT_MS`). **15s is what
   every ordinary read gets**, including `/users/me` at p95 2,750–4,202ms —
   within 3.5× of the abort on the route that loads on every authed page.

A **second ceiling sits at exactly 30,000ms and is not identified.** It is not
a doubling of the first: the retry at `api.ts:191` fires on 401, not on
timeout. Find it before raising the 15s default, or the raise just moves the
wall.

**A bucketed-counts TABLE was considered and deliberately not built.** It would
have been a second instrument answering a question the first already answers,
on the one resource that is compute-constrained (BACKLOG #16), measuring the
read path by writing to it.

### 19.2 `route_perf_events` has never recorded a row, and could not

The client-side RUM pipe is dead three times over:

1. **Nothing calls `useRoutePerfMarks`.** The hook is exported and has no
   caller anywhere in `frontend/`.
2. **If it were called, every beacon would 401.** It uses `navigator.sendBeacon`
   whenever available — which cannot send an `Authorization` header — while
   `POST /v1/telemetry/route-perf` requires `get_principal`. The hook's own
   comment says "endpoint must accept unauthenticated posts". It does not.
3. **If both were fixed, the number would still be wrong.** `ttfa_ms` is
   `performance.now()`, i.e. time since page load, not since the route change.
   Meaningless after the first page of a client-side session.

So the platform has **no measurement of what a user actually waits for** —
network plus render — and ~10% of uploaders are on 3G or 2G (32 of 328 by
`cv_upload_phase_events.network_type`), where a 300ms server response is not a
300ms wait. That is S4.

### 19.3 What shipped instead: `route.latency` bucket counts

`app/route_latency.py`, from `RequestTimingMiddleware`, every response:

```
metric route.latency method=GET path=/users/me n=412 p50=300 p95=1500 buckets=200:80,300:190,...
```

- **Counts, not percentiles**, because percentiles cannot be summed: each
  process holds its own histogram, so a per-process p95 is the p95 of a slice.
  Counts sum across processes and windows; the true p95 comes from the summed
  buckets. Same rule as `role_family_scope`.
- Keyed on the **route template** the router resolved, so `/jobs/{job_id}` is
  one series, not one per job.
- To the **log**, not a table — the repo already aggregates this way
  (`railway logs → grep "metric fanout.slow"`), and WARNING because the `app`
  namespace drops INFO.
- Bounded at 300 route keys: a 404 carries no template and keeps its raw path.

This measures **server time**. Railway measures **edge time**. Neither replaces
the other, and the gap between them is the queueing — which is the number §16's
"capacity queue victim" classification has been inferring without measuring.

## 20. Retrieval: the first read that searches instead of sampling (2026-09-24)

`candidates_for_user(p_user_id, p_limit)` — migration
`20260924120000_retrieval_searches_instead_of_sampling.sql`. **Wired**: it is what
`GET /jobs/feed` serves, through `JobsRepository.shortlist_jobs`, and what
`POST /feed/warm` and the partner alert payload read. One retrieval, three
surfaces.

**What it replaces.** The authed `/market` feed built its candidate pool with
`order(first_seen desc).limit(500)` and filtered it for the user afterwards.
`first_seen` was restamped by every crawl until 2026-09-20, so 34,022 of 38,824
live listings shared one value and that `limit(500)` returned an arbitrary slice
— the same slice for every user on the same filters. One user's whole feed was
34 jobs out of 38,824 and her Match Quality recall was **0%**.

**Measured, in the order the shapes failed.** Every number here is from
`explain (analyze, buffers)` on production data:

| shape | time | buffers |
|---|---|---|
| lateral `job_skills` lookup per candidate | 29,562ms | 1,117,150 |
| inverted to one grouped pass by `skill_id` | 20,659ms | 40,201 |
| same, warm | 1,745ms | 43,359 |
| `cardinality(x)=0 or col = any(x)` — partial index UNUSED | 7,206ms | 43,376 |
| empty choice → full set, scalar subqueries | 269ms | 37,874 |
| PL/pgSQL locals (planner sees the value) | 300ms | 21,183 |
| same shape, `explain (analyze, buffers)` | 4,979ms / 8,584ms | 20,994 |
| same shape, **`timing off`** | **165ms** | **19,942** |
| same shape, six calls in one statement | **131–139ms** | — |
| same shape, one plain call, fresh session | **193ms** | — |
| over PostgREST, from a laptop (WAN RTT included) | 340–680ms | — |

**~165ms is the number** — measured three independent ways that agree, and every
wildly larger reading in this table is the same plan on the same buffers.

**`EXPLAIN ANALYZE`'s own timing cost was inflating this by up to 50×.** The same
call is 8,584ms with timing on and 165ms with `timing off`. Instrumentation
`clock_gettime()`s every node iteration, and a query that pushes ~20k rows through
a UNION, four CTEs and two window functions has millions of them; on this VM the
clock source is slow enough to dominate. It cost most of a session here: the 8.5s
reading was diagnosed as heap fetches, a covering index on `job_skills (skill_id)
include (job_id, is_primary)` was built to fix it, and it moved buffers 20,994 →
19,942 — 5%, for 16MB and a write cost on every scraper insert. Dropped.

**Use `explain (analyze, buffers, timing off)`** on this path, take the steady
value over several calls, and compare buffers rather than milliseconds. The rows in
the table above this one were all taken with timing ON, so they are like-for-like
with each other and overstated in absolute terms.

Three traps from the playbook fired, all worth naming:

- **Cold vs warm nearly became a wrong diagnosis.** The identical filter measured
  7,468ms cold and 342ms warm, and the cold number was read as regex cost. It is
  not: the regex is ~free.
- **Trap 1, twice.** A predicate the planner cannot prove leaves the index
  unused and says nothing about it. `idx_jobs_candidate_band` sat idle first
  behind an `OR`, then behind a scalar subquery. With a literal array the same
  filter is an index scan: 14,173 buffers, 99ms.
- **A `stable` function is evaluated once per query.** Six timed calls inside one
  statement all reported 0ms, because Postgres called it once and reused the
  result. Timing a loop of identical calls measures nothing; vary an argument.
- **One 8s PostgREST timeout was real**, and self-inflicted: it fired while a
  `CREATE INDEX CONCURRENTLY`, a schema reload and the full backend suite were all
  hitting the same instance. `authenticated` and `authenticator` both carry
  `statement_timeout=8s`, so this path has a hard ceiling no retry can widen — the
  reason the query cost is worth keeping at ~165ms rather than merely under 500ms.

**A ranking experiment that did not earn its place.** Weighting skill overlap by
rarity — `ln(corpus / document frequency)`, so Payment Systems at 22 listings
outscores Python at 2,683 — was built, measured and removed the same day. It
moved recall 20% → **18%** and warm latency 139ms → 1,108ms (the corpus count
alone cost 10× until it read `pg_class.reltuples`, and the `job_skills` CTE read
twice materialised and spilled to temp until it became one windowed pass). The
top of the list looked better to a human eye. That is not evidence, and the
metric moved the wrong way. The reasoning is kept as a comment in the migration
so the next agent measures before rebuilding it.

**The level rule is what recall turns on.** Both sides are a range and must
overlap — the person's is `[years-1, years+1]`, or the band's implied span when
her years are unknown; the listing's is `[min, max]` with an unstated bound
spanning `[0,40]`, so an untagged listing stays a candidate. Three bugs here were
caught by reading the output rather than reasoning about it: judging the
employer's stated range *only* when years were known sent NPCI's "Senior
Associate, 2-6 years" back to its title word and dropped every payments role;
falling back to no rule at all put an 8-14 year role and a VP requisition in a
3.2-year candidate's top three; and then *dropping the seniority tag entirely*
over-corrected, because where the employer states no range at all the tag is the
only signal the listing has — nine senior roles reached a 3.5-year list.

**Absence is not a rejection, and it had a second shape.** 1,557 live listings
carry no `career_band`, and `career_band = any(array)` never matches NULL, so
they were invisible to every user alive — Airbus's "Full
Stack_Python_Pyspark_AWS", MongoDB's "Associate TSE II". A band nobody tagged is
a tagger that did not run; where the role family is one the person chose, the
family has already proved relevance. It is a `UNION ALL` of two index-backed
branches and NOT an `OR`, which is precisely the predicate the planner cannot
prove: +3ms.

### What the gate measures, and what it could not

Recall against a 40-item yardstick conflates two faults with different fixes, and
that nearly sent a ranking experiment out as a reachability win. The gate now
reports both: `admissible` is how much of the yardstick survives the filters at
all — a miss there is unreachable at any depth — and `recall` is how much makes
the list shown, where a miss is two 40-item picks from one admissible pool
disagreeing. `thresholds.json` keys on `<persona> · <retrieval>`, because one
shared row would mean ratcheting the better path fails the worse one while the
swap is in flight.

Measuring it also found the answer key was not the human it claimed to be. The
hand-built shortlists capped an employer at two roles; `reference_matcher` did
not, so it handed a person three Google roles and counted the product wrong for
obeying a rule they shared. Fixing the yardstick flatters production, which is
why it is written down here.

| Rupanjana Mitra, same yardstick | shown | admissible | shown ∩ yardstick | off-level |
|---|---|---|---|---|
| `/market` 500-row sample | 96 | 0% | **0%** | 72% |
| retrieval, first cut | 40 | 30% | 20% | 52% |
| + yardstick shape rules *(answer key fixed)* | 40 | 60% | 25% | 52% |
| + untagged band admitted | 40 | 62% | 30% | 48% |
| + seniority tag as a fallback | 40 | **68%** | **35%** | **30%** |

**The read path it replaced.** `GET /jobs/feed` took eleven query parameters and
made ~6 prelude reads, then the 500-row sample, then the eval batch. It now makes
three reads in two sections: `current_user_feed_context` (CV skill keys + target
roles), `candidates_for_user`, then one `in_` for the card columns of the forty it
named, and the eval batch. The exclusion sets, follow set and location prefs no
longer cross the wire at all — retrieval reads them itself.

Deleted with it, because nothing else called them: `feed_jobs`, `_fit_scores` and
`_FIT_WEIGHTS` (the browse composite, whose own register entry said it would
retire), `_empty_feed`, `_feed_search_patterns`, both feed caches, `JobQuery.feed`,
`FilterSpec.feed_kwargs` and its four feed-shaping fields, and
`job_is_browse_eligible` — a third reading of level that only its own test called
once retrieval admitted in SQL.

**Open.** Every one of the 12 remaining off-level jobs
has one cause: `years_experience` is NULL for all 911 accounts, so a mid-band
person gets `[2,5]` where her own `[2.2,4.2]` belongs. `forward_pass.cv_years`
reads it off the CV she already uploaded when she next opens it — finishing work
her upload started, never a backfill — so this number should fall on its own as
people return. The 33% between admissible and shown is the employer cap, where
both sides keep two and disagree on which two; that is ranking, and ranking has
already had one confident change measured and reverted, so it waits for a second
persona rather than another guess.

## 21. The Match Run pool: ids first, then jobs (2026-09-28)

**Report.** Notice `work_lane:initial_match:APIError`, 16 since 2026-09-20: a new
user's first Match Run died on `57014` inside `candidate_jobs_for_user`. The
one traced (user `2edd93f4`) recovered on retry two minutes later.

**Measured.** `pg_stat_statements`, first page (no cursor): 119 calls, mean
3.3–3.7s, **max 7,983ms** — the authenticator's 8s `statement_timeout`, a
ceiling, not a cost. Cursor pages: mean 122–174ms.

EXPLAIN on that user's real 30 skills (two generic: "Communication",
"Customer Service"), service role:

| Shape | Probes into `jobs` | Buffers | Sort | Time |
|---|---|---|---|---|
| old: join all, distinct-on, limit | 29,853 | 125k | 23,977 rows, **external merge to disk** | 7,595ms warm · 17,727ms cold |
| new: distinct ids sorted, lateral probe to the limit | 2,809 | 23k | 3.5k tuples, in memory | 1,858ms warm (342ms as `authenticated`) |

The planner estimated 404 rows for the join and got 29,853 — skill frequency is
skewed, and a generic skill touches ~1,000 jobs each. Only ~36% of the jobs a
skill touches are active, which is why probing in id order and stopping at the
page wins.

**Through the function**, six timed samples each (a SQL function with a `SET`
clause is not inlined; its body is planned with parameters): a data-science
key set, old body then new function — old `3674 220 219 218 219 218`ms, new
`1046 77 77 77 77 76`ms. First call cold in both; I/O dominates cold, and the
new shape reads a fifth of the buffers.

Result sets proven identical for page 1, a cursor page, and a country filter
(`EXCEPT` both ways, 0 rows). Migration
`20260928100000_candidate_jobs_ids_first.sql`; shape pinned by
`test_candidate_jobs_rpc.py::test_the_pool_sorts_ids_before_it_opens_a_job`.

**Not done, on purpose.** A covering `job_skills (skill_id, job_id)` index would
make the ids half index-only, but it is ~20MB more on the instance whose memory
is #16's launch gate, and the rewrite already clears the ceiling. Measure the
next Notice before adding it.

**Open.** The caller still re-runs the ids half on every page (up to 20); a
generic-skill CV's pool is ~8.6k active jobs, ~9 pages. Collapsing that into one
read needs the 1,000-row PostgREST cap answered first.

## 22. The Field card's evidence rides the band read (2026-09-30)

**Change.** `career_band_options` (`GET /roles/bands`, and the onboarding
`awaiting_target` payload) now returns, per band, how many of the caller's CV
skills a family in the band lists among its twelve `core_skills`, out of how
many the CV holds, and the three most widely asked. Same function, same single
round trip. Migration `20260930100000_career_band_evidence.sql`.

**Measured**, warm, service role, the heaviest CV in the table (73 skill ids;
the mean is 15):

| Shape | Time |
|---|---|
| before, body inlined | 9.3ms |
| evidence half alone | 4.6ms |
| after, body inlined | ~14ms |
| after, through the function (body planned per call) | 26ms warm · 88ms first call |

**What I got wrong first.** Ranking evidence by the fit weights gave Design &
Creative (fit 0.56) three skill names, because generic skills carry a trace
weight in nearly every family — a card claiming a fit that is not there. The
evidence now uses `core_skills`, the vocabulary Direction Fit grades against.
And a draft that read the parameter through a `caller` CTE referenced twice got
it materialised: the planner lost the array's size (98 estimated, 3,795 real)
and flipped the labels join to a 2,709-loop nested scan, 23.5ms. Reading the
parameter directly keeps the hash join.

**Not measured.** The live endpoint: it needs an authed token, and the QA login
goes to the real API. Take five warm `x-process-time` samples on
`/roles/bands` after the next deploy.

## 23. The 2026-10-03 Notice pass: four reads that were not what they were filed as

Every one of these sat in the digest as capacity, a queue, or a timeout. Each
was a single piece of code.

| Route / lane | Before | After | Cause |
|---|---|---|---|
| `GET /jobs/feed-state` | 12,264ms (one cold scan, killed at 8s) | one indexed audit read | `jobs ORDER BY batch_date` with no index, for a field no client read — deleted |
| `GET /jobs/at/{company}` | 10,633ms (Axis Bank) | 1.5ms | no index behind `ORDER BY first_seen LIMIT 6`; also listed closed jobs — `idx_jobs_live_company_first_seen` |
| `POST /onboarding/baseline/{id}/confirm-skills` | 16 reads (6-skill CV; N+10) | 8 reads, flat in N | per-skill `ensure_skill_in_db`; baseline read 3×; keys read back after review dropped them |
| Stage A drain (worker) | 603ms CPU / job | 15.6ms / job | `re.search` on strings thrashed `re`'s 512 cache; then a full regex scan per candidate term |

**confirm-skills, traced** — every PostgREST round trip of the real function
for the QA account, writes stubbed, from a laptop (~300ms/trip): 16 reads,
5,295ms → 8 reads, 2,488ms on the no-target branch; the has-target branch
(`get_result`) is 12. Prod logged 18 reads and 4,338ms for user 640.
`get_result` still re-reads the profile and the baseline the confirm already
holds — under budget, left for the next pass.

**What was filed wrong, and the fix to the filing.** All four were invisible
because a slow 2xx inside the read budget was always `slow_200:capacity_queue`,
opened `blocked`. The transport now times each round trip (inside the
read-capacity claim, so a wait for a slot never counts) and a 2xx whose own
trip took ≥500ms opens `slow_200:slow_read:<file>:<function>`. ADR-0021
amended.

**Prod `route.latency`, 2026-10-12 08:57Z → 2026-10-13 19:33Z** (server time,
bucket upper edge; deployments `81171d0a` then `bf56cb84`). `GET /jobs/feed-state`:
28 requests, p50 in 300–500ms, p95 in 750–1,000ms. `GET /jobs/at/{company}`: no
requests. `POST …/confirm-skills`: 5 requests, p50 in 2–3s, p95 in 3–5s. The
pre-merge baseline was p50 ≤50 · ≤50 · ~3,000ms. The next scrape's drain wall
time is still unmeasured — newest `jobs.ingested_at` is 2026-10-05.

## 24. Partner SSO: the front door pays a ~300ms floor per hop (2026-10-03)

**Why it matters.** 199 of the 209 signups in the 30 days to 2026-10-03 came
through `POST /partner/v1/sso/session` (Finlatics). 84 calls over four days:
21% under 1s, median 1.5-2s, **23% between 3 and 5s** — the partner's user waits
through all of it before the redirect.

**Where the time goes.** `metric partner_sso.slow` names the hops: `get_link`
210-680ms, `create_user` 200-1,560ms, `link_seat` 220-670ms, `mint` 200-990ms;
the route ran 0.5-1.3s longer than the gate, which is the credential read before
it. From a laptop next to the Cloudflare edge (10ms), a one-row PostgREST read
is ~390ms and `/auth/v1/health` — no database — ~330ms. The floor is the
project's own compute (gateway, PostgREST and GoTrue share the Nano instance),
not distance. **Hops are the lever in code; compute (#16) is the lever under
every hop.**

**Shipped.** The partner credential is kept 60s per process — 474 of 717 SSO
calls followed the previous one within 60s, so two in three skip a hop; a
revoke lands within the minute (PARTNER_API.md). On a new account the seat write
and the magic-link mint run side by side. Returning user: 3 hops → 2 for two
calls in three. New account: 5 → 3-4.

**What I got wrong first.** I read the bimodal hop times (≈250 vs ≈650ms) as
cold vs warm connections — httpx drops idle connections after 5s — and raised
the shared pool's keepalive to 120s, with GoTrue moved onto it. An A/B of the
returning-user hops, four calls 20s apart: 1,138ms old vs 1,140ms new. TLS ends
at the nearby edge, so a cold handshake is cheap. Reverted.

**Prod `route.latency`, 2026-10-12 08:57Z → 2026-10-13 19:33Z.**
`POST /partner/v1/sso/session`: 25 requests, p50 in 1.5–2s, p95 in 2–3s.
Pre-merge baseline was p50 ~1,000ms. No `AuthRetryableError` or `CreateRaced`
in these logs. The seven-day watch runs to 2026-10-19.

## 25. Company pages: the count was the cost (2026-10-03)

`/companies/{name}/jobs` opened two `slow_200:slow_read` Notices the morning the
classifier shipped: the roles RPC and the page's primary-skill read, two hops at
the ~300ms floor (§24). Inside the RPC, `count(*) over ()` read every matching
row to number fifty — **Axis Bank, 14,259 live: 10,480ms** for a page whose
index scan is 14.8ms; an exact live count alone was 3,456ms (14,678 heap fetches
— `jobs` churns all day, so its visibility map is never current).

One call now: the page, primary skills per row (top five by required level),
and the count from `company_directory` — the Tier-0 per-company live count,
refreshed by the 06:15 cron and exact against live that day (every other
day until §26). `has_next` comes
from one extra row, never the snapshot; a company newer than the directory
counts the rows it shows. Axis Bank: **228ms, one hop**. Migration
`20261003150000`.

`company_pulse_snapshot` was the obvious source and was wrong: it had never
refreshed (§26). Read `snapshot_refresh_state` before trusting a Tier-0 table.

**Prod `route.latency`, 2026-10-12 08:57Z → 2026-10-13 19:33Z.**
`GET /companies/{company_name}/jobs`: 766 requests, p50 in 300–500ms, p95 in
1–1.5s. Three requests were ≥2s. Pre-merge baseline was p50 ≤100ms.
`fetch_company_jobs_page` is failed-close (n=689), last
`GET /companies/Citibank/jobs` at 2026-10-13 13:40Z.

**Prod `route.latency`, 2026-10-26 18:24Z → 2026-11-02 18:17Z** (BACKLOG R3: server
time, buckets summed across 7,360 lines, upper edges, cold and warm together).
Railway keeps deploy logs 7 days, so the 10-12 → 10-19 week can no longer be read.

| Route | n | p50 | p95 | Pre-merge p50 |
|---|---|---|---|---|
| `GET /jobs/feed-state` | 62 | ≤500 | ≤1000 | ≤50 |
| `GET /jobs/at/{company}` | 2 | ≤500 | ≤500 | ≤50 |
| `GET /companies/{company_name}/jobs` | 2,693 | ≤750 | ≤1500 | ≤100 |
| `POST .../confirm-skills` | 14 | ≤3000 | ≤5000 | ~3000 |
| `POST /partner/v1/sso/session` | 21 | ≤3000 | ≤3000 | ~1000 |
| `GET /jobs/feed` (not on R3's list) | 420 | ≤3000 | over 8000 | not recorded |

## 26. Three Tier-0 refreshes could not finish where they ran (2026-10-04)

`snapshot_refresh_state`, 2026-10-03: `role_families` last succeeded **09-07**
(52 attempts, `21000 DELETE requires a WHERE clause`); `skill_closeness` never
(38, same); `company_pulse` never (36, `57014` statement timeout). Every
`company_pulse_snapshot` row was the 09-17 migration seed — Axis Bank 9,893 open
roles against 14,259 live. Direction's labels, weights, profile and band counts
were 26 days old. Each failure was written to a row nobody read.

**Cause.** They ran on the HTTP rail: the 06:15 cron posts to the API, which
calls each refresh over PostgREST — as `authenticator`, whose role config
preloads `safeupdate` (a WHERE-less DELETE is refused) and stops every statement
at 8s. Measured as postgres, each in a rolled-back transaction:

| task | runtime | output |
|---|---|---|
| role_families | **58.0s** (52.4s + 2.3s core_skills) | 332 families, 75,479 weights, 130,170 profile rows, 4 bands |
| skill_closeness | **22.7s** | 8,953 bonds (7,287 stored) |
| company_pulse | **15.7s** | 280 companies (268 stored) |

All three are over 8s: `WHERE true` alone would have swapped 21000 for 57014.

**Fix (`20261004100000`).** They run inside the database, on the rail
skill_demand, job_search, ghost_index and sector_panel already use: pg_cron as
postgres (no `safeupdate`, no timeout) → `run_snapshot_sql_refresh(task)`,
hourly at :20 / :45 / :55. The run claims only a pending or failed task, so it
works after a scraper finalize (`force=true` marks every task pending), after
20h without a success, or to retry a failure. The three left `REFRESH_TASKS`;
service_role lost EXECUTE on them, so the PostgREST path cannot be wired back.

Found on the way, same migration:

- **`refresh_direction_core_skills` had no caller.** Its migration (09-16) says
  it "runs after [the labels refresh], never instead of it", and wired it to
  nothing. Direction Fit's 12-skill vocabulary was a one-off. It now runs inside
  the `role_families` task (+2.3s).
- **"Due" was 24h, and the daily cron missed it by seconds.** At 06:15:00 a
  success stamped 06:15:08 the day before is 23h59m52s old — not due. analytics
  and company_directory refreshed every *other* day. Due is now 20h.
- **anon and authenticated held EXECUTE on six SECURITY DEFINER refreshes**,
  each of which rewrites a table. company_directory (~2.5s) fits inside anon's
  3s. Revoked; the HTTP rail keeps service_role on the two it still calls.

**The dead-man.** `services/snapshot_health.py`, on `/health` and in the
closer's harvest: a task with no success in 48h (`snapshot_refresh.STALE_AFTER`,
the status route's rule), or none ever, opens `dead_man:snapshot.<task>` — one
Notice per task, so the digest names the snapshot, and each closes when its own
task is fresh again. 48h is a missed daily run plus most of another; the hourly
retry has had ~24 attempts by then.

**Verified live, 2026-10-04 — first pg_cron runs** (`cron.job_run_details`):

| task | cron run | `last_success_at` | result |
|---|---|---|---|
| skill_closeness | 08:45, **16.1s** | never → 10-04 08:45 | 8,953 bonds, 1,233 skills, every bond ≥3 companies |
| company_pulse | 08:55, **12.2s** | never → 10-04 08:55 | 280 rows, all stamped 08:55 |
| role_families | 09:20, **71.8s** | 09-07 → 10-04 09:20 | 332 families, 75,474 weights, 130,157 profile rows, 4 bands, core_skills on all 332 |

The WHERE-less DELETEs ran, and two runs went past 8s: the cron session has
neither limit. The dead-man, evaluated read-only against live state, flagged
`role_families` alone before 09:20 and nothing after.

**One definition of open roles (`20261004120000`).** Once the pulse refreshed,
it disagreed with the directory: `open_roles` counted rows with `last_seen`
within 21 days, `company_directory.active_count` counts live rows. /companies
put both on one screen — Axis Bank's pulse card 10,496, its row beneath 14,259.
`last_seen` is retired as a time signal (ARCHITECTURE_LISTING_TIME, locked
09-27), so this was a stale reader, not a product fork. The pulse now counts
the directory's predicate verbatim (`is_active` and `listing_confidence =
'active'`) under its own case-and-whitespace fold.

| | before | after |
|---|---|---|
| pulse sum vs live | 50,260 vs 57,522 | **57,522 = 57,522** |
| companies counted wrong | 82 of 280 | **0** |
| rows counted, not live / live, not counted | 1,188 / 8,450 | 0 / 0 |
| pulse 0-100 changed | — | 35 companies; 8 "—" → a score (Wipro, 2,768 live → 50), 4 a score → "—" (EY India 81, BDO 73, Meta 71, PMI 21), the rest ≤14 points |
| refresh, rolled back as postgres | 13.9s | **11.6s** |

`weekly_delta`, the inflow series and `last_seen_at` are unchanged on all 280
rows (checked against the prior snapshot in the same transaction). Seeded
through the rail, marking only `company_pulse` pending — `force` queues every
task, role_families' 58s too.

**Freshness is the last check on a live row (`20261006090000`, Shivam
2026-10-06).** Freshness, 20% of the pulse, aged `last_seen_at` =
`max(coalesce(last_seen, first_seen))` over every row, live or not: the
scraper's run date, near-identical for every company. Wipro's 2,768 live roles
scored freshness 0 off a 09-09 marker; on 10-07 the 239 companies on 09-30
would reach day 7 together. `compute_pulse` already decays over
`CONFIRM_WITHIN`, a confirmation window. Three inputs measured, 267 scored
companies, 10-06 08:53:

| input | inside 7d | pulses changed | what it is |
|---|---|---|---|
| the marker (before) | 259 | — | scraper run date |
| `max(ingested_at)` | 225 | 256, ≤6 pts | 0.998 correlated with the marker: the same run date |
| `max(last_verified_live_at)` | 157 | 265 | two writers: the crawler's feed sighting and the verifier; 43k of 51k live stamps are the crawl's, and `listing_time`'s same-day guard let 1,457 through on 10-01 |
| **`max(last_conclusive_verification_at)`, live rows** | **179** | **257, −6…+20, mean +8.9** | a verifier opened the page and a live posting answered: `listing_trust`'s "checked" |

The last one fed freshness for a day, in a new column `last_checked_at`; the API
field renamed with it (`CompanyPulseItem.last_checked_at`) — one name, one meaning.
Wipro 50 → 70, Accenture 83 → 100, Amazon 80 → 97. The cost: 28 companies no
verifier has ever opened (20,030 live roles — Axis Bank 14,259, Infosys,
LTIMindtree, Cognizant, Deloitte India, KPMG India, Google) read freshness 0
until it reaches them: 83 → 80, where the marker would have put them on 10-07.

Applied and seeded through the rail: 280 rows, one `refreshed_at`, 228 with a
check, 179 inside 7 days, `open_roles` sum = live count (56,135), ACL postgres
only. The refresh no longer writes `last_seen_at`; prod (`main`) reads it,
frozen at its 10-06 value, until the merge. The column drop waits on that
(BACKLOG · agent chores). The same-day guard's leak in `listing_time.verdict` is its
own item, not this one's.

**Then freshness left the pulse (`20261007090000`, Shivam 2026-10-07,
DECISIONS PULSE1).** The 28 never-checked companies were not waiting their
turn: the verifier had tried them and failed. Axis Bank 7,127 errors, Infosys 1,231,
Cognizant 923 blocked, KPMG India 477, Google 155; last attempt 09-15
(Ripplehire, Oracle Cloud and custom career sites). A check-based freshness
docked them 20 points for Myro's coverage, not their hiring. The pulse is
volume and momentum at 5:3, scaled to 100 (0.625 / 0.375): 36 companies at 100,
median 75; Axis Bank 80 → 100, Wipro 70 → 62 (no new roles this week), Bain
46 → 32. The refresh reads no time column; `last_checked_at` is dropped (no
reader once Develop served `17b5533d`); `last_seen_at` waits for main (BACKLOG
· agent chores). Verifier coverage itself is parked with a reopen trigger
(ARCHIVE).

## 27. Reliability close-out, measured 2026-10-11

`main` has carried this since `81171d0a` (2026-10-12 08:57Z). Prod opens a
slow read at ≥2s. The live `route.latency` for the five routes is in §23–25.
What follows was measured against the shared database from a laptop, writes
stubbed, QA account `04a07845-d812-4f7b-8717-8155ea2ca2a6`.

**`GET /jobs/analytics/me`.** With no family the snapshot is already one
read (1,089ms, 61,673 jobs). With a family the route treated the name as an
l2 cluster, resolved a role_domain, and paged every job in it.
`slow_200:slow_read:…fetch_all_rows` is failed-close on this path, 36
sightings, last 2026-10-10. Sales & Marketing is 13,890 jobs (14 pages). A
`count=exact` on that domain, as the signed-in role, timed out at 8s. The
family totals now ride on the snapshot (`by_family`, 322 families). The same
call for Software Development: **1 read, 512ms, 2,322 jobs, 129 companies.**

**Company page and partner SSO.** `fetch_company_jobs_page("Practus")`:
350 / 306 / 315ms. `get_link` is one indexed row. Both clear 2s and sit on
the ~300ms floor (§24). Those openings were prod's 500ms line. Since the 2s
deploy, `get_link` is retired and `fetch_company_jobs_page` is failed-close
(§25). Code does not move the floor. Compute stays Micro (Shivam, 2026-10-14, cost).

**`/cv/versions`.** Eight 500s, 12:32:25–12:32:48 UTC on 2026-10-05, all
`GET /cv/versions?job_id=INFSYS-EXTERNAL-247996`. The body was
`APIError: JSON could not be generated / Bad Request` from the company-wide
`in_`. The restriction started 2026-10-06 22:53 UTC. None of the eight, and
none of the three `feed_warm` abandons (09:42–10:08 UTC the same day, seven
Develop pushes, tick ~80s against a 60s drain), fall inside it.

**No scrape to time.** Newest `jobs.ingested_at` is 2026-10-05 15:29 UTC.
Newest `skill_floor_attempted_at` is 2026-10-03 08:19 UTC. R9 waits on the
scraper.

## 28. Micro load, one window (2026-10-15)

Compute stays Micro (`shared_buffers` 224MB, `max_connections` 60, database
1,471MB). The lever is load. `pg_stat_statements` still resets at
**2026-07-12 01:22:53 UTC**, the same instant as postmaster start, so a
lifetime total is not current load. Two snapshots,
**03:00:28 → 04:41:50 UTC** (101m 22s), same `stats_reset`:

| | |
|---|---|
| queryids that moved | 171 |
| delta `total_exec_time` | **352.5s** |
| delta `shared_blks_read` | 70,407 |
| `jobs` updates in the window | 2,714, of which **134 HOT (4.9%)** |
| `jobs` updates since 07-12 | 3,238,435, of which **87,499 HOT (2.7%)** |
| `jobs` heap / indexes at 03:00 | 133MB / 280MB (51 indexes) |

`9d4ad00d` (inert verifier results stop rewriting `jobs`) is on `Develop` and
is not an ancestor of `origin/main`. The HOT share above is still the old
write path. (It reached `main` in #342, 2026-10-17; the next window measures
the new path.)

**Top 15 by delta `total_exec_time`.**

| # | ms | calls | mean | reads | what |
|---|---:|---:|---:|---:|---|
| 1 | 104,476 | 427 | 245ms | 10,475 | `jobs.job_id` where `listing_confidence` and `deletion_eligible_at <=` — `_due_ids_without_history` |
| 2 | 49,280 | 133 | 371ms | 7,092 | `retire_closed_jobs(p_limit, p_job_ids)` |
| 3 | 28,000 | 439 | 64ms | 875 | `apply_job_enrichment` |
| 4 | 17,024 | 8,665 | 2.0ms | 700 | `user_job_matches.job_id = ANY` — the unload history check |
| 5 | 16,137 | 7 | 2,305ms | 9,516 | `claim_verify_targets(p_limit, p_stale, p_priority_stale)` |
| 6 | 16,068 | 1,016 | 16ms | 5,762 | verifier `UPDATE jobs` (`confidence_reason`, `consecutive_complete_misses`, …) |
| 7 | 12,930 | 446 | 29ms | 1,416 | scalar RPC `(p_job_id, p_source_content_hash)` |
| 8 | 12,037 | 266 | 45ms | 4,878 | wide `jobs` select (id, title, description, company, industry, …) |
| 9 | 7,966 | 1 | 8.0s | 4,502 | one statement: `last_conclusive_verification_at` and `is_active` |
| 10 | 7,750 | 1 | 7.8s | 11,921 | one statement: scraper `fill_blank_summaries` |
| 11 | 7,701 | 244 | 32ms | 1,217 | `INSERT job_listing_observations` |
| 12 | 7,268 | 458 | 16ms | 6 | scalar RPC `(p_msg_id)` |
| 13 | 6,982 | 1 | 7.0s | 1 | one catalog read (`pg_class`) |
| 14 | 6,803 | 266 | 26ms | 3,097 | `job_skills` by job — the archive's skill fetch |
| 15 | 6,114 | 2 | 3.1s | 0 | `pg_available_extensions` |

Row 1 is **29.6%** of the window. Rows 1, 2 and 4 are one path:
`job_listing_verifier` calls `retire_eligible(500)` every sweep, and
`_due_ids_without_history` restarts at offset 0, pages 1,000 ids
(`listing_confidence = closed`, `deletion_eligible_at <= now`, order by that
clock), then probes history 40 ids at a time. 427 pages and 133 deletes in
this window is about three pages per sweep. `idx_jobs_deletion_eligible`
scanned 433 times, so the index is in use. Mean 245ms with ~25 shared-buffer
reads is the 133MB heap plus 280MB of indexes against a 224MB cache.

**Shipped** (superseded by §41). `unload` calls `list_unload_candidates`: one statement returns the
next closed, quarantined, history-free ids. The offset loop and the per-chunk
history probes are gone. The bundle is still written before `retire_closed_jobs`.
`claim_verify_targets` was 2.3s a call in this window, fifth, behind the unload.

**`jobs` indexes.** Counts below are `pg_stat_user_indexes` since
2026-07-12 01:22 UTC. The three that key `last_verification_attempt_at` did
not scan in this window. Live `claim_verify_targets` does not mention that
column; the schedule table is the queue. The app still writes the column
(`record`, `mark_attempted`) and reads it by primary key (`snapshot`,
liveness). The sync trigger copies `NEW.last_verification_attempt_at`. None
of those is an index scan.

| index | size | scans since 07-12 | this window | reader |
|---|---:|---:|---:|---|
| `idx_jobs_verification_queue` | 47MB | 1,305 | 0 | no live claim. Created 2026-07-11 for the old confidence queue |
| `idx_jobs_verify_due` | 36MB | 7,104 | 0 | no live claim. The 7,104 include every scan before the schedule table (2026-08-13) |
| `idx_jobs_verify_pending` | 8.1MB | 2 | 0 | no live claim |
| `idx_jobs_job_content_hash` | 4.8MB | 0 | 0 | column is written by `apply_job_enrichment` and copied into the archive select. Nothing looks up by the hash |
| `idx_jobs_has_summary` | 1.1MB | 0 | 0 | expression `(job_summary IS NOT NULL)`. No filter in `backend/app` |
| `idx_jobs_location_states_gin` | 528kB | 0 | 0 | **keep.** `jobs.py` feed location clause filters `location_states.cs` |
| `idx_jobs_job_title_trgm` | 20MB | 1 | 0 | expression on `coalesce(job_title,'')`. Still 1 scan since the 2026-09-15 baseline. The column index is `idx_jobs_job_title_trgm_all` |

A 52nd index, `idx_jobs_company_name_job_id` (3.2MB), appeared during the
window with 0 scans. It is new, so it is not on the drop list.

**Dropped 2026-10-15**, `DROP INDEX CONCURRENTLY`, after Shivam's yes: the three
verification indexes, `idx_jobs_job_content_hash`, and `idx_jobs_has_summary`.
Rollback is the `CREATE` commented in `20261015140000_drop_idle_jobs_indexes.sql`.
`idx_jobs_job_title_trgm` stays (one lifetime scan; the live title index is
`idx_jobs_job_title_trgm_all`). `idx_jobs_location_states_gin` and
`idx_jobs_deletion_eligible` stay.

## 29. What the digest said, and what happened (2026-10-18)

Read from `notices`, Railway logs and `auth_logs`, not from the digest.

**"Closed this run" was not evidence.** The closer reads every
`NOTICE_CAUSE_KEY` in the tests production ships, on every run. A cause that
fired again after its fix became `failed-close`, and the next run closed it
with the same test. `fetch_company_jobs_page` was listed as closed on 10-17
and 10-18 at 701 sightings; it fired again at 04:48 on 10-18. `fetch_all_rows`
was re-closed 10-18 02:30 and fired at 14:11. Fixed on `Develop` (`49654b13`):
a failed close refuses the test in `proof_test`. Live after the next merge.

**R4's 500 was a stall, not the disconnect.** 2026-10-16 15:33:57 UTC,
`POST /partner/v1/sso/session`, correlation `ad35b339…`. GoTrue `POST
/admin/users` ran 4.8s and logged "unable to find user email address for
duplicates: error finding user: context canceled". Our ReadTimeout came first;
gotrue re-raised it as `AuthRetryableError` with the same message. The same
second, `job_provenance: count failed: The read operation timed out` and
`/jobs/feed` p50 5,000ms. No account was created. Fixed on `Develop`
(`c5014040`): a relabelled timeout is the 503 upstream-timeout path.

**One stall opened many slow reads.** Bursts by `last_seen_at`: 10-16
05:08–05:15 (5 call sites by last sighting, the scraper landing at 04–05
UTC; the Railway log shows 4 different routes over 2s at 05:09 and 3 at
05:15, with `/jobs/feed` alone in between), 10-17 15:49–15:50 (4), 10-13
14:52:13–14 (3, one second), 10-11 03:15:32–57 (4), 10-11 18:18–18:24 (3).
None of the 10-13, 10-16 or 10-17 bursts lines up with a long pg_cron
refresh. 18 of the 31 open or failed-close slow reads on 10-18 had n ≤ 4. Fixed on `Develop`
(`971217e0`): three or more sites inside a minute are one `slow_200:db_stall`,
opened blocked. Rows already opened by past stalls stay until re-proven.

**Ingestion could not close.** `dead_man:job_ingestion` last seen dead
2026-10-14 02:30; 2–3k rows a day landed from 10-15. A harvest sample may not
clear a failed close and the cause lives in the scraper repo. Fixed on
`Develop` (`b3242a86`): a week without a dead sighting clears it.

**Load, for R12.** `pg_stat_statements` since 07-12, top by total:
`claim_verify_targets` 18,313s (7,594 calls, mean 2,412ms) — over twice the
next. `/companies/{c}/jobs` and `/public/stats` are R12: measure who calls
them before caching.

## 30. Public pages: who reads them, and what the database pays (2026-10-18)

R12 asked whether crawlers read public pages that hit the database on every
request. Measured before building anything. Sources: Railway HTTP logs for
`mirror-backend-prod` across the five deployments `2992f690` → `6f16cbeb`,
**2026-10-12 09:00Z → 10-18 18:24Z** (6.4 days, 14,814 requests, no slice
truncated); `metric route.latency` (14,700 requests counted) and
`metric route.slow` (1,483 lines) over the same span; `pg_stat_statements`
snapshots below.

### Who asks

| route | requests, 6.4 days | per day | Vercel server (`node`) | browser | named bot |
|---|---:|---:|---:|---:|---:|
| `GET /companies/{c}/jobs` | 3,403 | 207–699 | 3,403 | 0 | 0 |
| `GET /companies/{c}` (from 10-15) | 2,152 | 472–695 | 2,152 | 0 | 0 |
| `GET /public/stats` | 739 | 61–151 | 682 | 24 | 33 (30 Bytespider) |
| `GET /jobs/contributions` | 4 | — | 0 | 4 | 0 |

Every company request is the Vercel server rendering `/companies/[slug]`, so
**the API never sees the reader.** Who the reader is lives in Vercel's request
log, which no tool in this session can read — unknown, not inferred. What the
API does see: no browser asked for page 2 of any company in 6.4 days; 263
companies are indexable (the sitemap); **264–293 distinct companies were
rendered each day**, each about twice a day (1.7–2.5 on full days), never twice
inside 10 minutes.
The whole sitemap is re-rendered daily. That is the shape of a crawl sweep.

`route.latency`: the two company routes are **37.7% of all server requests**
(`/companies/{c}/jobs` 23.1%, p50 300–500ms, p95 1–1.5s, 343 of 3,390 over 1s;
`/companies/{c}` 14.6%). `slow_200:capacity_queue` (11.7k, blocked) names the
company route as its last path because it is the most frequent route that
reads the database (`/jobs/analytics`, 24.6%, is served from a snapshot), not
because it queues the others. It is a victim label here.

### What Next caches, and why it misses

- `/companies/[slug]` sets `revalidate = 3600`, and both fetches pass
  `next: { revalidate: 3600 }`. The root layout reads `headers()` for the CSP
  nonce, so the HTML is rendered on every request and only the fetch Data
  Cache applies. **It works and almost never hits.** Since 10-15 there were
  2,329 renders (counted by `/jobs/analytics`, which `RelatedCompanies`
  fetches without a cache option on every render) and 2,158 company-jobs
  fetches from origin: ≤7% hits. An hourly cache cannot catch a page that
  comes back every ~14 hours.
- `/public/stats` reaches the API from the newsletter rail
  (`components/newsletter/rail.tsx` → `publicStats.get()` → `request()`, no
  `next` option, so no-store in a dynamic route). The landing hook is
  client-side.
- **No CDN sits on either path.** 13,863 of 14,814 requests addressed
  `mirror-backend-prod-production.up.railway.app` directly; `api.himyro.com`
  is a CNAME to Railway (`server: railway-hikari`). Railway's edge does not
  cache. An `s-maxage` header has nothing to honour it on the server path, and
  the browser path asked for these routes 28 times in 6.4 days.

### `/public/stats` is cached and still recomputes inline

The route sits behind `shared_cache` (1h fresh, 30 min stale) and its edge p50
is **42ms**. The requests come in bursts (gap p50 4.9 min, p90 33 min, max
159 min), and whenever none lands inside the 30-minute stale window the next
caller finds the entry gone and computes inline. Replaying the cache contract
over the real request times predicts **26 inline computes and 88 background
refreshes** in 6.4 days; the edge shows **27 requests of 7.9–15.0s, and 4 more
ended 499** (the caller's 15s abort). So the cache does what it was built to do,
and the database still runs the whole payload ~18 times a day on prod — close
to the 19.6 a day `pg_stat_statements` gives for `verified_live` since
2026-09-23 (503 calls, which also include dev and the signed-in card).
Inline means the `_count` reads in `job_provenance` run while the newsletter
render waits: the `slow_200:slow_read:…job_provenance.py:_count` Notice (75
sightings, open). They also fail: **37 `job_provenance: count failed: The read
operation timed out`** in 6.4 days, at the 8s client ceiling
(`_POSTGREST_TIMEOUT_SECONDS`). `_count` returns 0 on failure, and that 0 is
cached with the rest of the payload for the next hour.

**A build is a stampede when the key is cold.** `newsletter/[slug]` has
`generateStaticParams`, so every Vercel build prerenders ~48 issues and each
calls `/public/stats` at once, from one build IP. Seven bursts of 48 reached
the dev backend from 10-15 18:10 to 10-18 18:49, and prod shows 44 from one IP
at 10-15 06:20. Six of the seven found a warm key (~30ms each). One, dev at
10-18 18:4x, found it cold: 40 of 48 took over 1s (max 5.9s), and all 48 ended
499 when the build went away. The cold-fill wait is 1.5s (`_COLD_FILL_WAIT_SECONDS`) and the payload
takes 2–6s, so the peers stop waiting and compute themselves: **45
`verified_live` counts on the shared database inside one minute.** Dev and prod
share that database.

The playbook's "`/public/stats` is 1.2ms this way" stopped being true when the
provenance counts joined the payload (2026-08-06) and got worse when
`verified_live` became a conclusive-check count (2026-09-23).

### What it costs the database

Two `pg_stat_statements` snapshots, **18:39:31 → 21:49:07 UTC** (3h 10m), same
`stats_reset` (2026-07-12 01:22:53), `dealloc` 8 at both, so nothing was
evicted. The window holds 65 company renders and the one cold dev build.

| statement | calls | ms | share of time | mean | blocks read |
|---|---:|---:|---:|---:|---:|
| all statements | 23,823 | **256,344** | 100% | — | 74,270 |
| `company_open_roles_page` (`/companies/{c}/jobs`) | 65 | 12,155 | **4.7%** | 187ms | 1,564 |
| `company_jobs_for_notes` (`/companies/{c}`) | 65 | 1,652 | 0.6% | 25ms | 48 |
| `application_reviews` by company (`/companies/{c}`) | 65 | 85 | 0.0% | 1ms | 0 |
| provenance `verified_live` count | 45 | 38,965 | **15.2%** | 866ms | 5,078 (6.8%) |
| provenance total count | 42 | 17,966 | **7.0%** | 428ms | 287 |
| provenance community count | 44 | 10 | 0.0% | 0.2ms | 1 |

Company pages: **5.3%** of the window. Provenance: **22.2%**, almost all of it
the one dev build, because prod asked `/public/stats` three times in the window.
Since 07-12 the `verified_live` statement averages **3,329ms** with a 7,997ms
max (the 8s ceiling) and reads **~886 blocks per call** from disk (445,820 over
503); 866ms in this window is the quiet evening, not the morning.

Per day on prod, from the HTTP counts and those means: company pages ≈ 532
renders × (150–190ms + 25ms) ≈ **95–115 s/day** in ~150ms pieces. Provenance ≈
18 recomputes × (0.9–3.3s + 0.4–1.2s) ≈ **25–80 s/day** in multi-second
statements that hit the ceiling, plus ~55s inside a minute for each cold build.
The window's rate is 1,947 s/day for the whole database. For scale,
`claim_verify_targets` alone is 18,313s since 07-12 (§29).

### Recommendation: the provenance counts become Tier 0

One row, `public_provenance_snapshot` (`total`, `community`, `verified_live`,
`computed_at`), filled by a `public_provenance` task on the in-database rail
(`run_snapshot_sql_refresh`, 20261004100000 / 20261010130000), with an hourly
`*-refresh-retry` job like the other tasks and a `dead_man:snapshot.public_provenance`
belt. `request_snapshot_refresh` marks a task pending only when ingest asks or
its last success is over 20 hours old, so it runs about once a day.
`read_provenance` reads the row; `/jobs/contributions` keeps its live `mine`
count (1.3ms).

- **Cost.** One migration (table, refresh function, the rail's task list, one
  `cron.schedule`), a one-function repository change, the belt, tests. The
  refresh is the same three counts once a day inside pg_cron, ~2–5s with no 8s
  line. The public number is up to a day old; it is floored for display
  ("4,300+") and the corpus lands once a day.
- **What it removes from the Micro database.** Every `_count` on a request or a
  cache refresh: ~18 multi-second recomputes a day on prod (25–80 s/day,
  ~886 disk blocks each), every cold-build stampede (~55s in a minute), the 37
  timeouts cached as 0, and the 8–15s inline waits on newsletter renders. The
  rest of the payload is snapshot-backed or a count over a small table, so a
  cold fill should finish inside the 1.5s wait and stop stampeding — measure it
  when built. The `_count` Notice closes.

**Built 2026-10-19.** Migration `20261019090000` applied 04:21:58 UTC: the row
holds total 71,852, community 8, verified-live 6,221 (7-day window). One
refresh through the rail, timed: **3,177ms** for all three counts, once a day
instead of ~18 times. The read that replaces them: an index scan on the row's
key, **0.08ms, 5 buffers**. `read_provenance` reads the row and counts nothing;
`refresh_public_provenance()` is now the one definition of "verified live" and
its window, so `VERIFIED_WINDOW_DAYS` left Python. No row, or a failed read,
returns every field 0 together, which the rail card already shows as "Myro is
counting the pool".

What is not yet measured: prod runs `main`, so prod keeps counting until the
next merge, and dev until `Develop` deploys. The proof to read after both:
`verified_live` (queryid `3154336291968442631`) stops gaining calls (552 at
2026-10-19 04:25:09 UTC), the `_count` Notice stops sighting, and a cold
`/public/stats` fill comes in under the 1.5s cold-fill wait. The rest of that
payload is four sequential reads at 7–29ms mean in Postgres (analytics
snapshot, seekers, role families, this row), so the fill is round trips —
roughly 0.7–1.2s at §24's per-hop floor. Close to the wait; measure it. The
stampede has its own log line: `metric shared_cache.cold_fill_wait_expired
key=public_stats`, one per caller that stopped waiting. Before: **47** in the
cold dev build of 10-18 18:4x, **4** on prod in 6.4 days. After: 0. The dev
deploy of `03f6aa41` (`e6e45e53`, 10-19 04:27) drew its build's 48 prerenders
onto a warm key (28–42ms each), so it did not test the cold fill.

**Not chosen, with the number that rules it out.**

- **Edge `Cache-Control: s-maxage`.** No CDN on the path. Removes nothing.
- **Next ISR on company pages.** Already on at 1h, ≤7% hits, because a page
  returns every ~14h. At 24h it would remove up to about half of the 95–115
  s/day, in 150ms reads that never hit the ceiling. The next lever if company
  share grows; not the one that matters now.
- **A company-page snapshot.** Page one for 263 companies is ~263 × 187ms ≈ 50s
  of refresh a day to save ~100 s/day of reads already under 200ms. Small win,
  new table per page shape.

### Still open

- Who the company-page reader is: Vercel's request log (unknown here).
- `RelatedCompanies` fetches `/jobs/analytics` with no cache option on every
  company render (3,595 calls, 24.6% of server requests). The backend serves it
  from a snapshot (p50 under 100ms), so it costs a request, not the database.
- `jobs.companyJobs` in `frontend/lib/api.ts` has no caller on `main` or
  `Develop`.

---

## 31. One live predicate, and the spelling the planner proves (2026-10-27)

Listing Liveness (CONTEXT.md) moved the live rule into `public.listing_is_live(jobs)`
(LANGUAGE sql, IMMUTABLE, no SET — so it inlines) and `listing_liveness.live_only`
for PostgREST. What the move turned up about the planner:

- **`is_active IS TRUE` and bare `is_active` do not prove each other.** Postgres
  17 cannot match a partial index predicate spelled one way from a query spelled
  the other. Six live indexes said `IS TRUE`, four said `is_active` (one said
  `= true`, which is the same as bare). Routed through the function,
  `candidates_for_user`'s band lookup fell from `idx_jobs_candidate_band` to a
  **seq scan**. Fix: IS TRUE twins built `CONCURRENTLY` first
  (`20261027120500`), then the callers.
- **PostgREST `eq.true` reaches the database as `is_active = true`** — it could
  only ever use the bare-spelled indexes. `live_only` sends `is.true`.
- **What I nearly reported wrong:** the role-family read measured 3,818ms with
  `= true` and 254ms with `IS TRUE`. Both were cold. Warm: **16ms vs 10ms**,
  ~3,200 buffers either way. No speed claim is made for the spelling.
- **After the swap**, warm, same rows: `candidates_for_user` 9.3–14.7s (was
  10.2–21.8s — the worker's pool read, heavy before and after; noise, not a
  win), `candidate_jobs_for_user` ~23ms, `company_open_roles_page` ~1.7ms,
  `top_companies_at` ~44ms, `roles_met_by_skill_level` ~44ms,
  `list_role_family_locations` ~1ms, `count_jobs_awaiting_judgment` ~242ms.
- **RLS:** the policy calls the function and the plan shows the inlined
  expression (`(is_active IS TRUE AND listing_confidence = 'active') OR …`) — as
  `authenticated`, the company read used `idx_jobs_live_company_first_seen_v2`,
  21 buffers, 6.8ms. Trap 5 is unchanged, not worsened.

### Closed 2026-10-30

The bare-spelled `idx_jobs_candidate_band`, `idx_jobs_lower_company_active_jobid`,
`idx_jobs_live_company_first_seen` and the duplicate
`idx_jobs_feed_active_first_seen` were dropped once their `idx_scan` had not moved
for three days (458 / 23,346 / 2,154 / 1,337, last used 10-27 18:13), and the
`_v2` twins took their names (`20261030120000_live_indexes_swap.sql`). The four
read shapes kept their plans at 21–54 buffers. `idx_jobs_ingested_at_active` stays
bare: it answers ingestion, not liveness.

## 32. Paid internships on Jobs, and two wrong guesses (2026-11-08)

`GET /jobs/internships/for-you` is one RPC, `hosted_internships_for(user)`: the
live, cleared internships hosted on Myro, plus how many are live in all. Since
2026-11-08 it returns every one (ceiling 20, a payload guard), ordered by
`hosted_fit` then skill overlap then newest. Ordering costs one `hosted_fit` per
live internship, **~1ms each warm** (20 stand-in rows: ~15ms), so this read grows
with the number live: re-measure when it passes ~50. It is a band above the judged list, not rows in `/jobs/feed` (that
list stays judge-only), so `/jobs/feed` gained no read. The live scan uses
`listing_is_live(j)` and walks `jobs_internships_live_idx` (1 buffer, 0.3ms).
Measured warm: **~2.4ms** per call (first ~10ms), with 0 hosted rows live.

Fit is `private.hosted_fit`, shared with the recruiter's live count
`hosted_match_count`, so the two numbers cannot disagree. Adding the level rule
there took the count from **~1ms to ~87ms** warm. What I got wrong on the way:

- **Guess 1: `SET search_path` blocks inlining of `hosted_fit`.** Partly true, but
  a level pre-filter (a strict subset of the fit's own clause) moved nothing:
  91 → 87ms. The diagnosis was wrong.
- **Measured: `skill_ids_for` alone was 70ms.** It compared against
  `any(select … from unnest())`, a subquery, so the planner scanned all 35k
  skills instead of probing `idx_skills_lower_display_name` /
  `idx_skills_lower_bare_name`. Normalising the names into an array first
  (plpgsql) and comparing against that array: **~5ms** per count warm. The
  pre-filter stays; it trims per-row calls.

## 33. One quiet hour after the snapshot fix (2026-11-23)

Two `pg_stat_statements` snapshots, **13:03 → 13:55 UTC**, summed per `queryid`
(see the playbook: the first diff, joined on `queryid` alone, reported company
pages at 39% — a lifetime, not the window). The whole database spent **~16s**
in 52 minutes.

| | calls | time | mean |
|---|---:|---:|---:|
| `company_open_roles_page` (`/companies/{c}/jobs`) | 19 | 3.2s | 169ms |
| `claim_verify_targets` | 3 | 4.9s | 1,619ms |
| one queue claim (`p_qty`, `p_max_attempts`) | 1 | 2.9s | 2,860ms |

Company pages: ~450 renders a day at ~170ms, unchanged from §30. They are not
the alarm source, and a Tier-0 company page model would save about a minute of
database time a day. The hourly `role_families` refresh (2 minutes an hour,
rolled back on 140 of 168 runs the week before) is gone (ARCHIVE 2026-11-23,
migration `20261123120000`). `slow_200:capacity_queue` and `slow_200:db_stall`
are bursts this window did not contain.

**Next.** Read their growth in the digest for three days. Before: capacity_queue
~323/day (25,220 since 09-06), db_stall ~32/day (1,137 since 10-19). If neither
drops, take a window across a scraper landing, where the bursts are.

## 34. The public job search filters the place before the window (2026-11-23)

`public_job_query` (landing `/public/job-search`, the MCP's `myro_search_jobs`)
read `search_jobs_global`: the newest N rows matching ANY role word,
nationally, then filtered the city in Python. "Data analyst" + Mumbai: the
window held 400 rows from four days (11-19 → 11-22), 8 data analyst titles,
no Mumbai row, and 17% closed listings. It answered Noida while Mumbai had five
live data analyst jobs from 09-09 and 11-07.

`search_live_jobs` (migration `20261123140000`) puts the place, the mode and
liveness ahead of the window and requires every role word. The repository
walks a ladder (every word in the place → every word anywhere, relaxed
"location" → any word in the place → any word anywhere); each rung only adds
rows below the ones above. A title holding the whole role ranks first.
`global_job_search` (⌘K) is unchanged.

Measured warm on prod, `explain (analyze)` of the function, `p_limit` 120:

| search | before | after |
|---|---:|---:|
| data analyst · Mumbai | 0 Mumbai rows | 10ms, 56 rows |
| software engineer · Bengaluru | — | 83ms (5,875 matches) |
| product manager · national | 446ms (`search_jobs_global`, 480) | 65ms |
| engineer · remote | — | 22ms |

What I got wrong on the way:

- **OR-then-filter in SQL: 7,269ms.** 11,680 primary-key lookups into `jobs`,
  mostly read from disk. Putting the city inside the blob's trigram match,
  and every word ANDed, made the candidate set 104 rows.
- **`lower(btrim(location_mode))`: 19,282ms** for engineer + remote. The
  wrapper hid `idx_jobs_location_mode` and the row estimate. Values are clean
  lowercase; plain equality: 148ms. 'onsite' (62,581 of 62,941 live) keeps
  the windowed shape instead.
- **`p_limit` 400: 1,449ms**, all of it fetching full `jobs` rows. The caller
  keeps 60; 120 measured 83ms.
- **A country next to a city: 83 → 699ms.** "india" matches nearly every
  row. With a city named, the country is checked in Python only.
- **The first ladder replaced a rung's rows** instead of adding below them:
  the one Morgan Stanley IB Analyst in Mumbai vanished behind 60 newer
  Mumbai banking rows.

**Open.** The blob carries `location_city` only: 698 multi-city live rows
match on their first city, 7 with no city match on none. ⌘K still reads the
OR window, closed rows included.

### Role words in the title (2026-11-24)

Matching the whole blob let the category stand in for the title: Delhi's
window of 120 held 1 of its 14 live Marketing Manager titles, behind bank
jobs filed under "Marketing". `20261124090000` keeps the blob's trigram index
for narrowing and requires the words in the title part, cut from the blob
(the blob less its last four ` | ` segments, measured with `split_part` on
`reverse(blob)`). Delhi now returns 14 of 14; Mumbai data analyst 15 rows,
all titled (the 41 dropped had "data" only in the category).

Warm, after the calibration query read its usual 8.9ms: every word + Mumbai
10.5ms, any word + Mumbai 79ms, marketing manager + Delhi 36ms, software
engineer + Bengaluru 121ms. Wrong turns:

- **`regexp_replace(blob, '( \| [^|]*){4}$', '')`** cut the same titles but
  backtracked, ~10ms a row: Delhi's 530 candidates took 5,510ms.
- **Reading titles from `jobs` directly** (`idx_jobs_job_title_trgm` AND
  `idx_jobs_location_city_trgm`) was right for Delhi (172ms) and wrong for
  big sets: Bengaluru software engineer read 2,966 heap blocks of the
  771 MB table, 12.4s.
- **Timings taken during an autovacuum of `jobs`** ran 100× slow (the 9ms
  calibration query read 1,362ms). Calibrate first; compare paired runs.

**Open: the first search after a quiet minute reads from disk.** Through the
dev API, a search called again 65s later (past the app's 60s cache) took
0.6–6.7s server-side; the same SQL back to back took 27–36ms. The pre-existing
blob query shows the same split (2,043ms first, 5.7ms third). `shared_buffers`
is 224MB; the search's matview and trigram index are 41MB, but the worker and
autovacuum keep reading the 772MB `jobs` table and push them out. Not caused
by `search_live_jobs`; ⌘K and the landing search pay it too. Compute stays
Micro (Shivam, 2026-10-14, cost), so the levers are smaller reads: a live-only
narrow index (63k of 107k rows) or a cheaper worker poll.

---

## 35. The landing's role chips ride the market snapshot (2026-11-26)

Spec #66 L1, `GET /public/landing-roles`. The landing needs, before any CV: the
eight busiest role families, open jobs and top employers per family, and the
skills employers ask for per experience band. Counting that live is a scan of
`jobs` per visitor; `list_role_families` (principal-only, `roles.py:90`) also
ranks by the caller's CV, which an anonymous visitor does not have.

**Built Tier 0 from the start.** `MarketAnalyticsCompiler.compile` already walks
every live row once for `market_analytics_snapshot`; it now also builds
`landing_roles` (`services/landing_roles.py`) when the snapshot write passes the
editorial lists (`LandingCuration`: `role_family_labels.is_catch_all` and
`skill_demand_skill_deny`, two small reads at refresh time). The endpoint is a
`shared_cache` slice of the snapshot with the `/public/stats` Cache-Control. A
snapshot written before L1 serves `{"roles": []}`; the dirty guard treats a
payload without `landing_roles` as stale, like `industry_roles` (S9).

**Measured, read-only dry run on live rows (2026-11-26):** 116,049 rows,
fetch 184.9s (the existing snapshot fetch; `seniority_level` added to its
columns), compile **824ms**, payload **19 KB** (snapshot was 179 KB). The
existing fetch dominates; the landing work is under 1% of the write.

**What the data says, so the page does not promise otherwise:** stated seniority
on a 5% sample of active jobs — mid 28%, blank 27%, senior 19%, lead 13%, entry
8%, executive 5%, intern 0.3%. Most intern bands come out `thin` (greyed): the
corpus has few internships, and the page should show that, not hide it.

**Open:** the snapshot is written by whichever API receives the refresh call.
Until L1 reaches `main`, a prod-side write rebuilds the payload without
`landing_roles` and the endpoint serves `[]` until a `Develop`-side write. Live
endpoint latency is measured once a populated snapshot exists.

## 36. The reviewer's open slots, one cached read for every visitor (2026-11-26)

Spec #66 L5, `GET /public/human-check`. The landing's reviewer chapter shows how
many of the five Human Check slots are free, live (Q15–Q16), so the read is
unauthenticated and on a page every visitor loads.

**The query is already cheap; the cost is the round trip.** `open_due_ats()` is
`human_checks where status in ('queued','in_review')`. EXPLAIN ANALYZE on live
(2026-11-26): bitmap index scan on `idx_human_checks_status_due`, **0.07ms**,
2 buffers, 0 rows (no check has ever been bought). A visitor would still pay a
~165ms round trip, so the endpoint is a `shared_cache` entry, 60s fresh, 600s
stale, with `Cache-Control: public, max-age=60` and no stale-while-revalidate:
an hour-old count on the page would be a wrong number, a minute-old one is not.
Staleness is safe because the page never refuses a sale on it (ENG3: a check
sells in every state, "ready by" shown before paying).

**Measured locally against the shared DB:** first call 11.7ms process time,
then **0.8ms** cached; payload 112 bytes.

**Open:** `/payments/catalogue` reads the same slots uncached on every call, and
it renders on public `/intel` too (`intel-apply-pack.tsx`), not only on the
signed-in `/apply-pack`. Left as is in L5; it could read this cached entry.

**Trap seen while verifying:** opening the endpoint URL directly in a browser
caches a response with no `Access-Control-Allow-Origin` (no `Origin` header, so
no `Vary: Origin` either); the landing's CORS fetch then reuses it and fails
with `net::ERR_FAILED` for 60 seconds. A visitor never does this; a tester does.

## 37. Within reach after upload: one index per role family, shared (2026-11-26)

Spec #66 L7, `POST /public/score-cv` with `role` + `level`. After an upload that
carried a landing pick, the score comes back with the CV read against that role:
matched and missing skills (from the cached `landing_roles` slice, no DB) and how
many live listings at that level name 2+ skills the CV holds.

**The naive read is a scan per visitor.** Counting reach needs every live
listing's `main_skills` in the family. EXPLAIN ANALYZE on live (2026-11-26):
Banking Services at one band, bitmap heap scan, **4.2s**, 5,350 heap blocks for
1,241 rows (the band filter runs on the heap, so one band costs the whole
family). Paged on `idx_jobs_live_role_family` by `job_id`: **1.2s per 1,000
rows**, ~1,050 buffers a page.

**Built as a shared index per family** (`services/landing_reach.py`): one
`shared_cache` key per family, `{jobs, vocab, sets}` — per level, each distinct
skill set once with its count, by position in one vocabulary. 6h fresh, 7 days
stale, background refresh, so a family is paged at most once per 6h and only
when a visitor picks it. Only the landing's own roles and the six bands are
read: a crafted `role` reads nothing.

**Measured against the shared DB with the real code (2026-11-26):**

| Family | live rows | first read | index | count |
|---|---|---|---|---|
| Banking Services | 6,293 | 10.8s | 26 KB | 0.4ms |
| Business Analysis | 2,301 | 3.8s | 114 KB | 1.5ms |
| Software Development | 3,094 | 5.3s | 142 KB | 1.6ms |

**Open:** the first visitor to pick a family after its key expires (a week
without a pick, or a Redis flush) waits the first read on top of the parse.
Overlapping it with the parse was left out: it would start a DB read before
Turnstile verifies the request.

## 38. The hero's role search: names in the chip read, a family on pick (2026-11-27)

Spec #66 L2b. The hero searches every qualifying family past the eight chips.
The snapshot write compiles them all (spread rule, plus the band floor of 10
live openings), and the public reads stay slices of it:

- `GET /public/landing-roles` keeps one cached read per visit, now carrying
  `more`: every other family by name and count, filtered client-side as the
  visitor types (no request per keystroke). Key versioned by
  `LANDING_ROLES_VERSION`, so a deploy never serves the older shape.
- `GET /public/landing-role?family=` is the searched family in full (bands,
  companies, skills): one `shared_cache` key per family, from the in-process
  snapshot payload, no DB on a warm process. A name the offer does not list
  reads and caches nothing.
- `POST /public/score-cv` reads a searched family's gap and reach like a chip
  (§37): the reach index pages that family's live rows on its first pick.

**Measured on live rows (2026-11-27, 117,434 rows):** 154 families qualify, 8
chips + 146 searched. Chip read 17 KB → 24 KB (`more` is 7 KB). A searched
family's read: median 1.1 KB, max 2.8 KB. The snapshot's `landing_roles` grows
17 KB → 203 KB; compile time unchanged at 824 ms.

## 39. The Direction save was never slow in production (2026-11-27)

`PUT /onboarding/target` (Direction's last button) was logged as 31 reads
against the 16 budget and 28.6 s against the client's 15 s timeout. Both
numbers came from a laptop. **Wrong diagnosis, caught before any fix.**

- **Why the laptop lied:** local `REDIS_URL` is empty, so `background.enqueue`
  falls back to `_invoke_inline`. The route is a sync `def`, so its threadpool
  thread has no running loop and `asyncio.run` runs `onboarding_target_refresh`
  (score recompute, demand counts, cohort read) inside the request. 29 round
  trips; 20 of them were the refresh. Any route that enqueues is inflated the
  same way locally: measure it in production, or count only the trips before
  the enqueue.
- **Production, measured:** `route.slow` 2.4 s, 2.7 s, 2.8 s, every one
  `reads=9`, inside the budget. `cv_upload_phase_events`, real users, 60 days:
  89 people opened Direction, 74 saved, 0 timeouts (the only failures were 2
  people on 2026-09-29, `Request validation failed.`). `started` fires when the
  screen opens, so the 15 who did not finish left before pressing save.
- **Left alone:** the same profile row is read five times per save (twice
  identically back to back: `save_target` and `targeting_write.commit`), about
  0.6–0.9 s that could be cut. That is not worth taking until a slow save shows
  up in `route.slow` from real users.

## 40. The Match Run pool reads two narrow indexes (2026-11-27)

**Report.** Notice `capacity_503:db.statement_timeout:app/repositories/candidate_jobs.py:fetch_candidate_jobs`,
open since 2026-11-02, 150 hits. On the worker on 2026-11-27, 12 of 12
`initial_match` runs died on 57014. That is the Match Run every Direction save
starts; /market still filled only because the page starts the drain itself.
§21's 09-28 rebuild and the three 11-02 migrations had each moved it under the
ceiling for the CV in front of them.

**Measured** (117,434 jobs, 66,970 live, 59,865 live in India), the real
failing users' skill keys and countries. Rows 2 and 4 through PostgREST with
the worker's batch client; row 3 is `EXPLAIN (ANALYZE, BUFFERS)` in the editor:

| What | Before | After |
|---|---|---|
| planner's estimate of live India jobs | 196 | 33,409 (real 59,865) |
| rare-skill CV (7 skills, 290 matches), page 1 | cancelled at 8 s, every time | 413 ms |
| generic CV (14 skills), mid page | 3,555 ms, 1,329 disk reads | 906 ms, 437 |
| six real users' whole pools | 4 failed; 2 took 62–66 s, pages to 8.8 s | all complete, 0.4–13 s, slowest page 1.6 s |

**Causes, and what I got wrong on the way.**

- `lower(btrim(location_country))` had no statistics: its only index is
  partial, and Postgres collects expression statistics from expression
  indexes, not partial ones. Every plan over the country key was built for a
  few hundred rows. Fix: `create statistics jobs_country_key_stats`.
- `country = any(array)` gave up the (country, job_id) index's order, so a
  page read every live India job, then sorted. My first rewrite (a lateral per
  country, compared as a scalar) fixed the order and **still timed out through
  PostgREST**: the editor's 266 ms warm number hid the cold one.
- The walk read the wide `jobs` row for every job it passed, ~10 MB a page,
  on an instance whose disk baseline is 5 MB/s. Postgres does not do an
  index-only scan on an expression index. Fix: `idx_jobs_live_pool_cover`, live
  jobs by `job_id` carrying every column the pool returns and the two it
  filters on (9.5 MB).
- A rare-skill CV walks the whole corpus to fill a page. Fix: start from its
  skills on `idx_job_skills_skill_job (skill_id, job_id)` (32 MB), index-only.
  Skill-first is worse for a generic CV (2.3 s for 30k ids against the walk's
  0.9 s), so the function counts the skill rows (index-only, stopping at
  30,001) and takes the cheaper way in; on the generic CV both cross near
  30,000 rows, about 2 s.
- `job_skills` was half all-visible (70,535 dead rows), so its index-only probe
  made 13,780 heap fetches a page. Vacuumed on the day; it now has `jobs`'
  0.05 autovacuum scale factors.
- The cursor `p_after_job_id is null or job_id > …` cannot be an index
  condition in a cached generic plan. It is `job_id > coalesce(…, '')`, and the
  function plans each call with its real arrays (`force_custom_plan`).

Rows proven identical against the live function (`EXCEPT` both ways, 0 rows) on
both paths: page 1, a cursor page, no country, two countries, unknown skills.
Migration `20261127140000_candidate_pool_reads_indexes_only.sql`; shape and the
Notice proof in `test_candidate_pool_indexes_only.py`.

**Left alone.** `idx_jobs_live_country_jobid` and the blank-country index from
11-02 are still scanned by other reads (`live_list`), so they stay. The Match
Run still reads the whole pool (up to 16 pages for a generic CV) to rank it;
scoping it by direction is ADR-0027's open item, not a read-path fix.

## 41. Unload reads a window, not the first N it may delete (2026-11-30)

The drain of 42,600 due closed listings died at 17,400: `list_unload_candidates`
hit the 8s `statement_timeout` three times running. Listings a person has
touched stay in `jobs` and sort first by `deletion_eligible_at`, so every call
walked past all of them before it found a deletable one. Measured on the stalled
call: 8,562 rows off `idx_jobs_deletion_eligible` (8,326 held by
`user_job_matches`) for 236 candidates, 9.7 s, 3,988 buffers read. The cost
grew with every batch the drain finished.

**Shipped.** `list_due_closed_jobs(p_limit, p_after_at, p_after_id)` reads at
most `p_limit` due closed rows after a `(deletion_eligible_at, job_id)` cursor
and flags each `deletable`. `unload` archives the deletable ones, deletes them,
and returns the cursor of the last row read, so one drain reads each held
listing once. Worst case (no cursor, held rows first): 150 rows, 494 buffers,
339 ms. Live: the first two windows were all held rows, 2.1 s and 0.8 s
end to end. The cursor is `>= coalesce(p_after_at, '-infinity')` so it stays an
index condition (§40). The largest tie on `deletion_eligible_at` is 968 rows,
so the single-column index plus a `job_id` filter is enough.

Both functions are `SECURITY DEFINER` and were executable by `anon` and
`authenticated`. They are now service-role only. Migration
`20261130090000_unload_reads_a_window.sql`; `test_unload_window_migration.py`.

## 42. The skill-floor alarm counts the stall, not the backlog (2026-12-05)

The daily closer's skill-floor count hit the 8s `statement_timeout` (57014);
`harvest_into` logged `notice.harvest_skill_floor_failed`, so
`dead_man:skill_floor` could neither open nor close. The web heartbeat calls the
same RPC every six hours and was blind the same way.

`count_jobs_missing_skill_floor()` counted three numbers in one bitmap heap scan
of every floorless row, to read the filter columns: **14,920 rows on 10,562 of
26,803 heap pages, 7,082 ms cold (1,601 disk reads), 2,241 ms warm.** On
2026-10-03 it was 4,827 rows and 1.5 s. Jobs Stage A tried and found no skill in
stay in that set until their listing closes, so the cost grew with the backlog.
The alarm reads one of the three numbers: jobs never tried, **0** that day. Its
cost was the backlog's, for a count of the stall.

**Shipped.** `count_jobs_awaiting_stage_a()` counts only the stall set, through
`idx_jobs_skill_floor_pending`, index-only. `job_description` is `NOT NULL` on
`jobs`, so PG 17 drops that qual and the WHERE is exactly the index predicate.
Prod via PostgREST as `service_role`: 3 calls, mean 6.2 ms, max 10.3 ms, 32
buffers in all. The closer and the heartbeat call it; a dry run of
`harvest_into(NoticeBook.testing(), "dry-run")` against prod logged no harvest
failure and produced `harvest:skill_floor_recovered`. The backlog RPC keeps its
shape for the drain CLI: three scalar subqueries, each index-only on its own
partial index (`idx_jobs_floorless_live`, new), 5,112 buffers and 1.2–1.3 s
warm. It still pays for heap pages the visibility map has not caught up on
(2,620 of 14,920 rows that day), so it stays off every alarm.
Migrations `20261205130000_floorless_live_index.sql`,
`20261205131000_skill_floor_alarm_reads_the_stall.sql`;
`test_skill_floor_alarm.py`.

**Still open.** The stall count costs the stall's size. Freshly inserted rows
sit on pages that are not all-visible until autovacuum, so a stall of several
thousand jobs read cold may cost seconds again. That is the case where the
alarm must answer.

**Not explained.** On this instance 2,712 shared-buffer *hits* took 1.1–4.2 s
(`timing off`), and planning on ~1,000 hits took 127–224 ms. A million-row
`generate_series` took 260 ms, so this is not general CPU starvation.
Unmeasured, so no cause is claimed. It makes every page a read touches more
expensive than the buffer count suggests.

## 43. A Stage A chunk pays for 58 indexes per job (2026-12-05)

The open Notice `capacity_503:db.statement_timeout:app/services/skill_floor.py:write_skill_floors`
(52 sightings) last fired at 04:11 on 2026-11-30. That was before the
statement-level trigger (20261130140000) went live at 07:47. No drain has run
since, because the scraper last ingested at 03:32 that day. So the first job was
to measure the write as it stands now.

**Measured in prod, rolled back.** The sequence is a 100-job claim, a 1,000-row
`job_skills` upsert (10 skills a job), then settle. Three fresh batches:
claim 452–955 ms, **write 2,839–3,954 ms**, settle 240–282 ms. Without the
claim before it, the write took 3.9–6.0 s. Inside the write, timed step by step
in the trigger: role_family_for_job 0.62 ms a job, main skills 0.23, the floor
check 0.05. The rest is one UPDATE of each job's row.

**Why that UPDATE costs what it does.** EXPLAIN on the same 100 rows, after
the claim had warmed them:

| Write to `jobs` | Buffers | Pages dirtied | Time |
|---|---|---|---|
| claim (`skill_floor_claimed_*`, not indexed) | 2,084 | 160 | 379 ms |
| floor (`role_family`, `has_skill_floor`, `main_skills`) | 13,379 | 567 | 2,167 ms |
| settle right after (`skill_floor_attempted_at`, `role_function`) | 13,610 | 120 | 315 ms |

The floor and settle writes change indexed columns, so neither can be HOT.
Each adds an entry to all 58 indexes on `jobs` (378 MB of index against a
209 MB heap, 33 of the indexes partial, 9 of them GIN). The floor write is the
first to touch those leaf pages. It reads them cold and dirties them, and each
page dirtied for the first time since the checkpoint goes to WAL as a full
page. Settle lands on the same pages already dirty. Across all writes, 2% of
`jobs` updates are HOT (173,915 of 8,591,394).

**Wrong twice, on the way.** (1) I read the trigger's per-job loop as the
cost: one UPDATE statement per job, each paying a fixed setup for 58 indexes.
A probe with one set-based statement took 293 ms where the loop had taken
4,849 ms. The live trigger, rewritten the same way, took 3,047–4,186 ms. In an
A/B inside one transaction the loop took 1,340–2,371 ms and one statement
982–1,772 ms. The probe's batch had landed on warm pages. The set-based body
shipped anyway (20261205140000): it is about a quarter faster and has no loop.
(2) 20261130140000 timed a *re-write* of 40 existing floors. Those UPDATEs
changed no value, wrote nothing, and hid this cost.

**Collateral, not separate faults.** The claim's 57014s (9, last 2026-11-29
20:30) and settle's one (2026-11-21) fired while the per-row trigger
recomputed each job about twelve times, and boot drains ran on both replicas.
Measured alone today, claim is 0.4–1.0 s and settle 0.24–0.32 s for 100 jobs.

**Open.** A 100-job chunk costs about 3–4 s on a quiet Micro, so ingest
load can still push it past 8 s. I took the number of indexes to be what
sets the cost. Section 44 tested that: it is not.

## 44. Thirteen fewer indexes, and the write did not move (2026-12-05)

**Dropped** (20261205151000): 10 on `jobs`, 7 of them GIN, and 3 on
`job_skills`. Each was a duplicate or had no reader, checked against live
function bodies, `backend/app` and `pg_stat_statements`. `jobs` went from 58
indexes and 378 MB to 48 and 298 MB, GIN 9 → 2. `job_skills` went from 8 and
187 MB to 5 and 150 MB. The public search's remote branch had spelled
`coalesce(j.job_title, '')`, the only reader of the coalesce trigram index.
It now spells the bare column (20261205150000; `job_title` is NOT NULL), and
`idx_jobs_job_title_trgm_all` serves every title search. Same rows; remote
"software engineer" 303 → 72 ms. The importer's
`company_name ILIKE` with its LIMIT still uses the trigram index: 174 ms cold,
4 ms warm.

**Same harness, before → after** (100 jobs, rolled back):

| | Before | After |
|---|---|---|
| claim | 427–1,001 ms | 352–1,081 ms |
| Stage A write (1,000 rows + trigger) | 1,942–3,843 ms | 2,058–3,436 ms |
| settle | 166–224 ms | 107–167 ms |
| simulated floor update, buffers | 13,074 hit / 305 read | 10,515 hit / 490 read |

Settle is about 30% faster and the floor update touches 20% fewer buffers.
The write is unchanged within noise. The floor update still read 490 pages
from disk for 100 rows and took 1.3 s. Those cold reads are the cost. Each
non-HOT update needs the btree leaf for its key in every index keyed by
`job_id` or another per-row value, plus a heap page with room for the new
row version. On a 224 MB buffer pool most of those are cold at ~3 ms. GIN
inserts go to a pending list whose tail page is already in memory, so the
seven GIN indexes were cheap to maintain all along. I had counted them as the
expensive ones.

**What is left.** One non-HOT write per job is unavoidable while
`role_family` and `has_skill_floor` live on `jobs` and are indexed. A
100-job statement therefore costs ~1.3 s of cold reads plus the rest, and
under load that can still pass 8 s. Two ways to bound it: size the Stage A
statement by jobs rather than by rows, or keep the floor's derived columns
off the `jobs` row so the write can be HOT.

**From now on** a migration that adds an index to `jobs` or `job_skills`
names its reader in a `-- Reader:` line (`test_jobs_index_budget.py`). Not
every live `jobs` index is in this repo's migrations. If a dropped one comes
back, look at the scraper first.

## 45. A Stage A write is 25 whole jobs (2026-12-07)

The drain still claims 100 jobs a batch and settles them in one call.
`write_skill_floors` now sends their skills in upserts of at most 25 whole
jobs (`_JOBS_PER_WRITE`), and still at most 1,000 rows. Measured in prod,
rolled back, two batches of four 25-job upserts: 1,581 / 1,118 / 992 / 846 ms
and 698 / 766 / 716 / 646 ms. The first of each was cold. One 100-job
statement had taken 1.9–3.8 s quiet. That leaves about 5× headroom under the
8 s ceiling where there was about 2×. It does no less work in total: 4
statements and 3 extra round trips per batch.

A job's rows are never split across two statements. The role-family trigger
floors each job in the statement that wrote its rows, and a job split in two
would be floored twice. The old 1,000-row cut did split them.

Still open: the per-job cost itself. That needs the floor's derived columns
off the `jobs` row (section 44).

## 46. The Skill Floor Queue, S1 (2026-12-09)

The skill-tagging bookkeeping moved off `jobs` into `public.skill_floor_queue`
(`20261209120000`, `20261209121000`): one row per job, 11 MB, RLS on,
service_role only. All 67,873 jobs were copied. 0 rows differed from the `jobs`
columns, and the counts were unchanged (backlog 14,417 / 13,970 live /
0 awaiting).

**Measured in prod.** Claim → four 25-job writes → settle, rolled back:

| Step | Old (jobs), rows warmed by the reset | New (queue), jobs rows cold |
|---|---|---|
| claim 100 | 92–197 ms | 151–210 ms |
| write 100 | 779–1,467 ms | 1,670–3,514 ms |
| settle 100 | 133–188 ms | 107–250 ms |
| dead-man count | 1–2 ms | 0–1 ms |

Not a like-for-like comparison. The old run's reset wrote the `jobs` rows first,
so they were warm. The new run's reset wrote only the queue, so the claim read
cold job text and the trigger wrote cold rows. The latency of one batch was not
what S1 was for. What changed is where the writes land. A lease no longer
writes `jobs`, so it takes no lock on a `jobs` row and adds no index entries.
Settle's verdict is a narrow queue row. Its only `jobs` write is
`role_function`, made only when the value changes. The dead-man counts a
narrow table, so it cannot go blind on `jobs` heap pages again. Through
PostgREST: dead-man 301–341 ms (the hop), the CLI backlog 336 ms (was 1.2 s
warm, 7.1 s cold on 12-05). A closer dry run against prod logged no harvest
failure and produced `harvest:skill_floor_recovered`. The enqueue trigger,
the cascade on delete and Stage B's lease, stamp and release were each checked
on a cloned job, rolled back.

**Wrong once, fixed before shipping.** Stage B's count first used a per-job
`EXISTS` over `job_skills` and a join to `jobs` rows: 23–34 s for 50,424 jobs.
The old body took 6.6 s, because it read the live columns from the 11 MB
`idx_jobs_awaiting_judgment`. Now it reads the Stage A job ids once and joins
the ids of live jobs, never visiting a `jobs` row: 1.9 s cold, 0.76 s warm,
same numbers.

**Owed.** The next scrape is the first real run through the queue. Then S2
(BACKLOG R14, Shivam's call) drops the 5 columns and 4 partial indexes from
`jobs`.

## 47. Company pages: cached in Redis, fresh for a day (2026-12-23)

**Problem.** The 12-23 digest's largest rows were company pages:
`slow_200:capacity_queue` (34,567 sightings, last on
`/companies/Asian Paints/jobs`), `slow_200:db_stall` (1,493, last on
`/companies/Unilever/jobs`), `slow_read:…fetch_company_jobs_page` (1,231,
failed close), `_company_has_listing` (149), `companies.py:<lambda>` (79), and
two read timeouts on MoEngage on 12-21.

**Who reads them.** RailQL, 12-22 10:00Z → 12-23 10:47Z. The web's HTTP log is
readable since the frontend moved to Railway on 12-02.
- 3,356 web renders of `/companies/*` for 298 companies. Named crawlers made
  2,855 of them (85%): `meta-webindexer` 2,550; ExaSearch, Perplexity, Seznam,
  Keenable and bing 305.
- The API served 1,586 roles reads (p50 473ms, p95 997ms) and about 800 summary
  reads (p50 519ms) for 297 companies: about five reads per company per day,
  hours apart. On 12-22, only 40 of 1,572 roles reads repeated a company within
  the same hour.

**Why the web did not absorb them.** The page's `revalidate = 3600` uses Next's
fetch cache, which lives on the web container's disk. Every web deploy empties
it, and there were 20 web deploys on 12-22/23.

**What one read costs.** `company_open_roles_page` was the second-largest query
by total time since the 12-13 stats reset: 12,620 calls, 1,431s, mean 113ms,
max 3.0s. Its plan is fine: 2.5ms inline, 2.7ms as a generic plan. The first
call per company reads about 46 cold heap blocks (99–125ms); later calls take
2–3ms. The rest of each request is the ~300ms Supabase round trip (§24). When a
crawler fetched eight pages at once (03:04:05Z), each took 2.0–3.4s.

**Fix.** `app/services/company_page_cache.py` serves `/companies/{name}` and
page 1 of `/companies/{name}/jobs` from `shared_cache` (Redis), keyed on the
lower-cased, trimmed company name.
- Fresh for 24h. For the next 24h the stored answer is served at once and one
  background refresh runs. After 48h the next read goes to the database.
- A new review clears that company's summary (`insert_application_review`
  calls `forget_summary`). Nothing else clears an entry, so a job that closed
  today can show until the next refresh.
- Pages 2 and later are not cached.
- The web page keeps `revalidate = 3600`: a render that finds the API down
  caches an empty page, and that must not stand for a day. Each hourly
  re-render is a cache hit.
- `test_company_page_cache.py` fails if a repeat visit reaches the database,
  if a crawler's return within a day reaches it, if the page does not refresh
  after a day, or if a new review is missed.

**Why a day, not an hour.** The first version (`7e180024`, live 10:58Z) was
fresh for one hour. Crawlers return every four to five hours, so nearly every
return came after the hour and triggered a database read; the hour saved only
the 40 same-hour repeats. Jobs are scraped once a day, so a day matches the
data. Shivam chose a day on 12-23 (`cf7d5b1b`, live 14:32Z).

**Measured after.**
- A cache hit takes 6–30ms on the server; before, 167–794ms.
- A first visit is unchanged: 250–900ms, 2–2.9s during a crawl burst.
- At 14:32Z, eight companies last refreshed 1.25–3.5h earlier answered in
  5–26ms, and `company_open_roles_page` calls stayed at 12,893.

**Cost.** Redis holds about 2.5MB at full fill (page-1 payloads 3.5–14KB,
summaries about 120 bytes): about $0.03 a month at Railway's $10 per GB-month.
The Micro database is a flat ~$10 a month, covered by Supabase's compute
credit; the number of queries does not change the bill.

**Not chosen.**
- Blocking or throttling `meta-webindexer`: AI-search reach is Shivam's
  decision, not a latency fix.
- A company snapshot table: still one database round trip per read, and it
  needs its own refresh job.

**To verify.** In the first digest after 12-24 10:58Z, the company rows above
stop growing.

**Reading Railway logs.** Railway stamps a batch of log lines with the time it
flushed them, not the time each happened. Eight `route.slow` lines at
03:04:08.228 after ten silent seconds are one flush. Read each line's `ms=`
before calling a burst a stall.

## 48. Function calls count as reads (2026-12-23)

**Problem.** supabase-py sends every `.rpc()` call as POST, and
`_RetryingHTTPTransport` decided what is a read by HTTP method (GET or HEAD).
So every function call that only reads was handled as a write:
- not counted by `read_budget`, so slow requests logged `reads=0`;
- not admitted through `_read_capacity`, so a crawl burst skipped the 40-slot
  read gate;
- not retried on a dead pooled connection, so a dropped connection was a 500
  instead of one silent retry.

From 12-22 14:00Z to 12-23 14:46Z, 94 of 412 `route.slow` lines said
`reads=0`. 90 were routes whose only reads are function calls:
`/companies/{name}/jobs` (86), `/roles/family-locations` (2, at 6.9s and
3.2s), `/public/ghost-index` (1) and `/jobs/internships/reach` (1). The other 4
made no database read at all: two telemetry POSTs, `/auth/refresh` and
`/users/me/active-work` (which reads Redis).

**Which functions read.** The app calls 75 functions from 81 places. The
database already declares which ones read: 45 are STABLE and none of their
bodies writes; the other 30 are VOLATILE and every one writes. Postgres refuses
INSERT, UPDATE and DELETE inside a STABLE or IMMUTABLE function, so a call to
one is safe to count, gate and retry.

**Fix.**
- Migration `20261223210000_read_only_function_names.sql` adds
  `read_only_function_names()`: every public function whose overloads are all
  STABLE or IMMUTABLE. 179 names on 12-23, including all 45 read functions the
  app calls and none of the 30 writing ones. Only the service role can call it.
- `app/database.py` fetches that list once per process, with GET, so fetching
  it is itself an ordinary read. `_is_read` treats a POST to
  `/rest/v1/rpc/<name>` as a read when `<name>` is on the list: it is counted,
  gated and retried once.
- Until the list arrives, or if fetching it fails, every function call is
  handled as a write, which is the old behaviour. A failed fetch logs
  `metric db.read_only_functions_unknown` and is tried again after 60s.
- No list of function names is kept in code. A new STABLE function counts as a
  read from the first deploy after its migration.
- `test_database_function_reads.py` fails if a function read is not counted,
  not gated or not retried, or if a write is ever sent twice.

**Slow requests that read nothing.** Now that function reads are counted,
`reads=0` means the request made no database read, so it never waited at the
read gate. Such a request is filed as `slow_200:no_reads` (blocked), no longer
as `slow_200:capacity_queue`. `test_request_timing_notice.py` covers both.

**Measured after** (`3dd9f7c2`, live 14:52:58Z). Company and function routes
log `reads=1` or more. Through 15:01Z: no `ReadCapacityExceeded` and no
`db.read_only_functions_unknown`. The 4–8s signed-in page loads at
14:51–14:52Z were served by the previous container (`cf7d5b1b`), before this
change took traffic, and the same routes took about as long afterwards. That
is R1's open slowness (`/home/bootstrap`, `/jobs/collections`), not this change.

**Read-gate headroom.** No `ReadCapacityExceeded` in the seven days before the
change, so admitting function reads through the 40-slot gate should refuse
none. If it starts refusing, the log line is `ReadCapacityExceeded` and the
Notice is `capacity_503:read_capacity`.

**Not chosen.**
- `rpc(..., get=True)` at each call site. GET puts the arguments in the URL:
  Python `None` would arrive as an empty string, lists as repeated keys, and
  `match_user_memory` would send a 1,536-number embedding in the query string.
- A list of read functions in code. The database already holds the answer, and
  a list goes stale the first time someone adds a function.

## 49. The rest of the 12-23 digest: one cache, one vacuum, two non-reads (2026-12-23)

After §47 and §48, the open rows were read as Notices, not as one digest line
each. 30 rows; most are single sightings that retire after seven quiet days.
The recurring ones, measured:

- **`role_families.py:list_locations`** (73 sightings, last 12-22). The
  onboarding location picker's opening list for a family: 53 calls since the
  12-13 reset, mean 1.3s, max 6.5s. `EXPLAIN ANALYZE` for the biggest family
  ran 5.5s inside the function. The answer is the same for everyone choosing
  that family and moves when the daily scrape lands, so `/roles/family-locations`
  without `query` now goes through `shared_cache`, fresh 24h and stale 24h, the
  §47 rule. A typed `query` (Direction's exact-city check in `direction_read`)
  stays live: it is the reader's own question. `test_role_family_locations_route.py`
  fails if two users choosing one family reach the database twice.
- **`count_new_jobs_for_user`** (22, failed-close). 72 calls, mean 850ms. The
  count over a 30-day marker is 30k index entries: with `timing off` it ran
  93ms, but 9,188 heap fetches on `idx_jobs_trusted_ingested_at` because the
  day's writes (the scraper's upserts, and the 1,792-row band repair below)
  had cleared the visibility map. `VACUUM (ANALYZE) public.jobs` at ~15:10Z:
  heap fetches 0, buffers 8,089 → 158. No code change; the sightings track
  the contended Micro (`capacity_queue`/`db_stall`, blocked on the paid-compute
  call), not the plan.
- **`company_signals.py:pulse_for`** (10). 577 calls, mean 11ms, max 169ms.
  Same reading: the slow lines are the hop and the contention, not the read.

Two Notices that were not reads:

- **`disagreement:career_band` / `career_band_unstored`** (17 days). 1,784 live
  jobs had a band that was not their role function's. 20261213170000 had
  reconciled 1,417 and made Stage A stamp both; the scraper still sends its own
  `career_band` (its guess, or `''`) on every upsert, after Stage A. Migration
  `20261223200000_canonical_career_band_trigger.sql`: a BEFORE trigger sets the
  band from `role_function` whenever there is one, and repaired the 1,792
  stamped rows. A scraper-shaped write of `''` was checked in a rolled-back
  transaction: the band held.
- **`work_lane:drill_write:UnregisteredJobTypeError`** (6, at 07:37Z). The API
  deploys on push; the worker only after Backend CI, minutes later. `drill_write`
  shipped at 07:35Z and the old worker spent the 65s retry ladder on six jobs it
  could never run. `run_job_sync` now puts a job type its build does not know
  back on its lane a minute later, up to fifteen times, then fails as before.
  `test_background_dispatch.py` holds both halves.

## 50. Failures after a scraper batch, and two that were always failing (2026-12-23)

A sweep of production after the 12-23 deploys (CI runs, Railway deploys, 5xx
responses, error logs, open Notices) found these. Each entry is the symptom,
the cause, and the fix.

**The feed-state cache never reached Redis.**
- Symptom: `metric shared_cache.write_failed key=jobs:feed_state:v1
  exc=DataError`, nine times from 12-22 15:40Z to 12-23 14:55Z. No other key
  failed.
- Cause: `SharedFeedStateCache` passes its windows as floats (60.0 and 300.0).
  redis-py 5.0.7 accepts only an int or a timedelta for `EX` and raises
  `DataError` before sending. `_write` then stored the entry in the process's
  local dict, which `_read` never consults while Redis is configured, so every
  reader recomputed the feed state.
- Fix: `shared_cache._write` sends `math.ceil(ttl + stale)` seconds, so an entry
  never expires inside its window. The unread local fallback is gone.
  `test_shared_cache_redis_write.py` runs redis-py's own client with only the
  wire replaced, and fails with the production `DataError` without the fix.

**skill_demand and job_search reached each batch one to two hours late.**
- Symptom: `metric snapshot_refresh.failed task=skill_demand` and
  `task=job_search`, trigger `batch-finalize`, at 12-22 19:58Z and 12-23 15:29Z:
  `canceling statement due to statement timeout` (57014).
- Cause: both ran on two paths. The HTTP path runs as `authenticator`, with an
  8s statement timeout, right after a batch lands, when these refreshes take
  longer than 8s; the pg_cron path took up to 40s and 50s for them in the
  48 hours to 12-23. The HTTP failure set `consecutive_failures = 1`, and
  `claim_snapshot_refresh` then refuses a new claim for 50 minutes after the
  failed start, so the hourly pg_cron run, which would have succeeded, was
  skipped (job_search at 15:30Z, skill_demand at 16:10Z); they refreshed at
  16:30Z and 17:10Z. On 12-22 the batch failed at 19:58Z and the snapshots
  refreshed at 21:10Z and 21:30Z.
- Fix: the HTTP path keeps only `analytics` (`REFRESH_TASKS`). skill_demand and
  job_search run only on pg_cron, like company_directory since 10-10. A batch
  still marks them pending, and the next hourly run refreshes them.
  `SkillDemandRepository.refresh`, used only by that path, is deleted.

**Partner alerts walked every seat for a partner that cannot receive them.**
- Symptom: `partner_broadcast failed slug=None: The read operation timed out`
  after every batch: four times at 12-22 19:58–20:00Z, once at 12-23 15:28Z.
- Cause: the broadcast listed up to 500 linked seats and ran
  `candidates_for_user` for each before `enqueue_event` checked for an endpoint.
  Timed directly on 12-23, that function took 16.7s, 7.6s and 7.5s for the first
  three Finlatics seats. The first call passed the 8s read timeout, and
  `shortlist_jobs` catches only `APIError`, so the walk stopped there. Neither
  partner (`finlatics`, `myro-mcp`) has a webhook, and `partner_job_deliveries`
  has never had a row.
- Fix: `broadcast_new_jobs` asks `partner_webhooks.accepts(partner,
  job.matches)` first and does no seat work without an endpoint. A dry run
  still resolves matches, because that is how a partner previews them before
  registering. `accepts` and `enqueue_event` share one check.
  `test_partner_broadcast.py` holds all three cases.
- Still open: at 7–17s a seat, `candidates_for_user` cannot serve 500 seats
  when a partner registers an endpoint. That needs a set-based selection before
  the first endpoint goes live.

**The site's share image was a 502 on every request.**
- Symptom: `/opengraph-image` on the web returned 502 for all 215 requests from
  12-17 to 12-23; none returned 200. Every shared himyro.com link had no image.
- Cause: Satori (`next/og`) supports neither `conic-gradient` nor a sized
  `radial-gradient(1100px 700px at …)`, and it fails while streaming the PNG,
  after the 200 header, so the edge reports a 502. The file had not changed
  since 2026-08-10.
- Fix: `linear-gradient` for the brand mark and `radial-gradient(ellipse at …)`
  for the backdrop. `tests/opengraph-image.test.tsx` renders the image and
  checks it is a 1200×630 PNG; it fails on the old gradient.

**Not failures.**
- `jd_coverage: embed failed (EmbeddingError)` on every `/cv/jd-coverage` on
  12-23: those requests came from a flagged test account, which `llm_spender`
  refuses OpenRouter on purpose. Real users' embeddings work: 97 of 98 career
  stories from the 14 days to 12-23 have vectors. The log line now includes the
  reason.
- `npm error command failed … signal SIGTERM` and `healthcheck failed …
  connection refused` on each web deploy: the first is the old replica being
  stopped after the new one is healthy; the second is Railway's first probe
  arriving before Next listens, followed by `healthcheck succeeded`.

## 51. Candidates covering indexes & single-wave collections/applications (2026-12-24)

Three remaining user-facing and partner read-path bottlenecks from §48 and §50
were measured and fixed:

- **`public.candidates_for_user` (`24.6s → 389 ms`, 63× speedup).** §50 noted
  `candidates_for_user` ran 7–17s per seat and blocked partner alerts from
  scaling past a handful of seats. Live `EXPLAIN (ANALYZE, BUFFERS)` on
  2026-12-24 (`194de64b-8bfb-4e69-88bf-918e50ce55bc`, 40 rows) measured
  **`24,661.9 ms`** (`shared hit=8892 read=16981`) for two reasons: (1) `pool`
  did a full Seq Scan of `public.jobs` (209 MB heap, 67,679 rows) before
  discarding ~87% of rows lacking skill overlap or `role_family`, and (2)
  `overlap` did a 4,349-block Bitmap Heap Scan on `public.job_skills` solely to
  read 1-byte `is_primary`. Additive migration
  `20261224140000_candidates_for_user_covering_indexes.sql` adds
  `idx_job_skills_skill_job_primary` (`(skill_id, job_id) INCLUDE (is_primary)`)
  and partial `idx_jobs_live_candidates_cover` (`(job_id) INCLUDE (...)` for
  live rows, excluding large JD/vector columns) and inverts the drive order
  (`overlap ∪ idx_jobs_live_role_family → jobs`). Measured live after
  `ANALYZE`: **`4,393.7 ms`** cold (`shared hit=10375 read=1862`), **`389.3 ms`**
  warm (`shared hit=12214`), **`453.9 ms`** on a second test user
  (`e91eef0b-05df-4514-944c-6eb578ca847d`), with **40/40 bit-for-bit identical
  rows** and zero new Supabase security/performance advisor warnings.
- **`GET /jobs/collections` (`routers/jobs/collections.py`, 2 waves → 1 wave).**
  Previously ran `list_dismissed` sequentially before fanning out
  `list_applications`, `get_user_match_stack`, `list_active_for_user`, and
  `list_tailored_job_ids`. Now runs all five reads in one `run_concurrently`
  wave (passing `dismissed=set()` to `get_user_match_stack` and filtering
  dismissed IDs in memory immediately after), removing a full DB round trip on
  every Collections load. Held by `test_collection_currency.py`.
- **`GET /jobs/applications` & `GET /home/bootstrap` (`routers/jobs/apply.py`).**
  `get_applications` previously executed 4 sequential enrichment reads
  (`cv_versions`, `job_apply_intents`, `jobs`, `user_job_matches`) even when a
  user had 0 saved applications — burning 4 wasted DB round trips on every fresh
  user's `/home/bootstrap` load. Now short-circuits immediately when `rows` is
  empty and fans out all 4 enrichment reads via `run_concurrently` when
  non-empty. Held by `test_jobs_applications.py`.

## 53. Production Notice sweep — active 500s, `company_skill_demand` timeout, and over-budget reads (2026-12-24)

A live audit of `public.notices`, `snapshot_refresh_state`, and Railway
`route.latency` / error logs on 2026-12-24 surfaced five active reliability
issues that were blocking `R1` closure:

- **`GET /human-checks` & `GET /human-checks/{id}/file` (`42501 permission denied`, 7× today).**
  Commit `2bf7e8a8` moved both endpoints onto the caller's token client
  (`get_user_db`, DECISIONS OQ2), while `SupabaseHumanCheckStore.for_user` and
  `by_id` still ran `.select("*")`. `public.human_checks` intentionally grants
  column-level `SELECT` to `authenticated` (withholding `contact_whatsapp` and
  `draft`). Additive migration `20261224230000_human_checks_user_read_columns.sql`
  adds stored generated booleans `has_contact` and `has_delivered_file` and
  grants `SELECT (call_closed_at, has_contact, has_delivered_file, delivered_file_path)`
  to `authenticated` (keeping `contact_whatsapp` and `draft` revoked, verified
  as `authenticated` in a rolled-back transaction). `for_user()` now selects
  `USER_READ_COLUMNS` explicitly and `download_my_delivered_cv` calls
  `user_file_by_id()`. Held by `test_notice_close_human_checks_read.py`
  (`NOTICE_CAUSE_KEY = "unhandled_500:APIError:app/services/human_check.py:for_user"`).
- **`POST /internal/listings/check` post-response `RuntimeError` (2× today).**
  `listing_rounds.run_round` ran directly inside Starlette `BackgroundTasks`
  after `202 Accepted`; when `claim_listings_to_check` hit `57014` under
  contention, Starlette raised `RuntimeError: Caught handled exception, but
  response already started` through `AuthRateLimitMiddleware.__call__`.
  `internal.py` now schedules `listing_rounds.run_round_safely`, logging
  `metric listing_rounds.failed` cleanly so the next 10-minute tick retries.
  Held by `test_notice_close_listings_check_bg.py`
  (`NOTICE_CAUSE_KEY = "unhandled_500:RuntimeError:app/security/auth_rate_limit.py:__call__"`).
- **`company_skill_demand` 3-day timeout (`>120s → 14s`) + `dead_man:unknown`.**
  `refresh_company_skill_demand()` hit pg_cron's 2-minute `statement_timeout`
  for two consecutive days (`last_success_at = 2026-12-21`,
  `consecutive_failures = 2`). Live `EXPLAIN (ANALYZE, BUFFERS)` measured a
  17,642 ms Seq Scan on `public.jobs` (26,803 buffers) and a 20,049 ms
  aggregation with 33-batch temp disk spill. Additive migration
  `20261224231000_company_skill_demand_fast.sql` adds partial covering index
  `idx_jobs_live_jobid_company` (built `CONCURRENTLY`), replaces redundant
  `COUNT(DISTINCT j.job_id)` with `COUNT(*)` (`job_skills` is `UNIQUE (job_id,
  skill_id)`), indexes temp tables `_company_demand` and `_company_latest_run`,
  and sets `work_mem = '32MB'` locally. Measured live: `jobs` scan **17,642 ms
  → 627 ms (28×)**, aggregation **20,049 ms → 2,331 ms (8.6×)**, full
  `run_snapshot_sql_refresh('company_skill_demand')` **succeeded in 14s**
  (`live = 82,278`, `dormant = 1,380`, `consecutive_failures = 0`). Also added
  `"company_skill_demand"` to `probe.SNAPSHOT_TASKS` and made
  `test_snapshot_health.py` match `ADD CONSTRAINT snapshot_refresh_state_task_check`
  case-insensitively so `company_skill_demand` can never again emit
  `dead_man:unknown`.
- **`skill_floor.py:write_skill_floors` DB statement timeouts (6× today).**
  Under 2-replica drain contention during `#82 R3`'s 13,224-job re-floor wave,
  25 jobs/statement crossed the 8s timeout inside `trg_refresh_job_role_family_*`.
  `_JOBS_PER_WRITE` is now `10`, held by `test_notice_close_skill_floor_write_timeout.py`
  (`NOTICE_CAUSE_KEY = "capacity_503:db.statement_timeout:app/services/skill_floor.py:write_skill_floors"`).
- **`slow_200:reads_over_budget` (`GET /jobs/feed` 17–18 reads, `GET /notifications` 17 reads) & `/health` event-loop blocking.**
  - `GET /jobs/feed` (`published_list.assemble` + `JobsRepository.get_list_columns`
    + `discover_deterministic_feed`): switched from `targeting.for_ranking` to
    `targeting.for_currency` (eliminating `get_user_cv_markdown`), folded
    `deal_breakers`, `passed_on_directions`, `target_career_band`, and
    `explored_career_bands` into `get_list_columns`'s single PK read, stopped
    re-reading `get_followed_company_names` up to 3× per request, and forwarded
    already-loaded `user_skills` into `discover_deterministic_feed` (cutting 4–5
    redundant round trips).
  - `GET /notifications` (`SupabaseBellStore` + `bell.read`): memoized the three
    per-user activity tables (`job_applications`, `cv_versions`,
    `job_apply_intents`) per request so `acted_job_ids`, `applied_job_ids`,
    `tailored`, and `pending_clicks` share one read per table instead of 6–9
    reads, skipped re-fetching `jobs` for rooms that already carry titles, and
    fanned out `bell.read` in a 3-section `run_concurrently` wave. Held by
    `test_notice_close_reads_over_budget.py`
    (`NOTICE_CAUSE_KEY = "slow_200:reads_over_budget"`).
  - `GET /health` (`main.py`): switched from `async def` (which ran 4 serial
    synchronous Supabase probes directly on the uvicorn event loop, reaching
    5.4s p95) to sync `def` running a 3-section `run_concurrently` wave.

## 54. Post-deploy R1 verification, `role_family_demand` cache & `#82 R5` company roles page (2026-12-24)

- **Post-deploy live verification of §53 (`4abb5f6e`, `15:06Z → 15:19Z` on `mirror-backend-prod`):**
  - `0` HTTP 5xx responses (`http_status >= 500`).
  - `0` `metric reads.over_budget` lines (`GET /jobs/feed` dropped to `reads=12`;
    `GET /notifications` dropped to `reads=11`).
  - `0` `listing_rounds.failed`, `snapshot_refresh.alert`, or `human_checks` error lines.
  - All 11 rows in `public.snapshot_refresh_state` show `consecutive_failures = 0`,
    `last_error = null` (including `company_skill_demand`: `live = 82,278`,
    `dormant = 1,380`, refreshed in 14s).
- **`ScoresRepository.family_demand_rows` (`1,012 ms → shared_cache`).**
  Post-deploy logs surfaced a fresh `open` Notice
  `slow_200:slow_read:app/repositories/scores.py:family_demand_rows` on
  `GET /skills/role-standing` (`5,320 ms` wall). Live `EXPLAIN (ANALYZE, BUFFERS)`
  of `role_family_demand(ARRAY['Banking Services','General Finance','Business Operations'], NULL)`
  measured **`1,011.9 ms`** (`shared hit=8846 read=202`, 2,685 rows). Because
  `role_family_profile` refreshes once an hour via `cron:role-families` and
  contains no per-user data, `family_demand_rows` now serves normalized
  `(sorted families, seniority)` keys from `shared_cache` (`ttl_seconds=3600`,
  `stale_seconds=3600`), held by `test_notice_close_family_demand_cache.py`.
- **`#82 R5` `public.company_roles_page` (`3,368 ms → 341 ms`).**
  Additive migration `20261224232000_company_roles_page.sql` replaces raw
  per-opening pagination with role-grouped `company_roles_page` over
  `job_search_index` (with a live `public.jobs` fallback for employers arriving
  between hourly refreshes), backed by partial covering index
  `job_search_index_live_company_role` + `VACUUM ANALYZE`. Measured live on
  Axis Bank (700 roles · 9,356 openings): **`3,368 ms` Seq Scan → `341 ms` cold**,
  verified present in `public.read_only_function_names()`, locked to
  `service_role` only (0 new security/performance advisor warnings), and cached
  24h in Redis under `company_page:roles:v2`.
- **Remaining before `R1` can honestly close:**
  1. Wait for the `02:30Z` daily Notice closer to verify and mark `closed` the 6
     proof-tested fixes landed today (`human_checks`, `listings/check`,
     `skill_floor`, `reads_over_budget`, `company_skill_demand`,
     `family_demand_rows`) and confirm `upload_guarantee:cv_layout_missing` /
     `08:14Z` upstream timeouts stay quiet.
  2. `GET /jobs/collections` (`slow_200:slow_read:app/repositories/job_skills_read_model.py:fetch_all_rows`,
     3,961 ms post-deploy): live SQL `EXPLAIN` on a 598-row match stack
     confirmed `get_user_match_stack` pulls **`2,271 kB`** of raw TOAST
     `job_description` (`2,717 ms` with JD vs **`8.5 ms`** without — 320×), while
     `to_job_match` truncates to 600 chars + `has_description`. Needs a safe
     SQL snippet/boolean projection (avoiding full TOAST detoast).
  3. Micro DB paid compute gate (`slow_200:capacity_queue`, 35,307 hits,
     `status = 'blocked'` — 11 concurrent authenticated routes during a single
     user session still queue 1.0–3.96s) + fresh post-reset `pg_stat_statements`
     baseline (last reset `2026-12-13 18:27Z`).
