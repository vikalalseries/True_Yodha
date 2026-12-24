# Listing Evidence: one place decides whether a job is live

**Build spec #81. Approved and built 2026-12-23 (Shivam).** Two repos:
this one and `myro-job-scraper`. Extends CONTEXT.md → Listing Liveness, which
gave *reading* "is it live" one definition. This gives *deciding* it one.

> Scraper half: myro-job-scraper#44. The rules are tested in
> `database/tests/listing_evidence.sql`.

## 1 · The defect, measured 2026-12-23

| Fact | Number |
|---|---|
| Places that write a listing's live state, each spelling the columns itself | 4, plus 2 that write half of it |
| Companies whose import crashed on 12-21 | 16 of 251 |
| Live rows unseen since November | 11,670, of which 10,813 at those 16 |
| New December jobs saved but never shown | about 1,060, at 11 of them |
| Rows both active and closed | 15 |
| Stale Accenture jobs closed on Accenture's own search | 9 of 38 (24%) |

1. **A sighting is written as content.** `hold_known_descriptions` sends four
   columns to `ingest_job_observations`, which tries an INSERT first and fails on
   `job_title`. The company's import dies.
2. **A new job goes live in a second, later step.** If the import dies between
   the two, the job stays `uncertain` and nobody sees it.
3. **The 30-day rule lives in the scraper's publish**, so one failed company
   skips it for all of them. It also calls silence "closed".

## 2 · Decisions (Shivam, 2026-12-23)

1. **A job nobody could confirm for 30 days is hidden, not closed.** Out of
   search, feeds and counts; still on the saved list; no "closed" message. After
   60 days it is removed, and people who saved it read "we can no longer confirm
   this job".
2. **The user is correct.** Myro runs on two-way trust. One dead-link report
   closes the job for everyone, and no check overrides it.

## 3 · The module

One database function. Both repos and the user-report trigger already meet
there, and nowhere else.

```sql
public.record_listing_evidence(
  p_kind          text,         -- the table below
  p_job_ids       text[],
  p_observed_at   timestamptz,  -- when it was seen, not when it was written
  p_reason        text  default null,
  p_detail        jsonb default '{}',
  p_source_run_id uuid  default null
) returns jsonb                 -- {moved, confirmed, skipped}
```

A caller says what it saw. It never names a lifecycle column.

| Kind | Sent by | Result |
|---|---|---|
| `listed` | scraper | live |
| `missing` | scraper, only from a complete list | closed |
| `checked_open` | checker | live, unless a user reported it closed |
| `checked_closed` | checker | closed |
| `check_unanswered` | checker | hidden after 2 in a row (today's rule) |
| `check_doubtful` · `reported_doubtful` | checker or user: redirect, wrong role, technical | hidden |
| `reported_closed` | user | closed |
| `reported_open` | user | live |
| `unconfirmed` | the daily step | hidden at 30 days; if already hidden, removed at 60 |

**Rules inside it, and nowhere else**

- **Newer evidence wins.** Older evidence than `lifecycle_updated_at` is skipped.
  On a tie, a check beats a list.
- **After a user's report, only the company's own list brings a job back,** read
  after the report. The reporter is told by the existing `listing_reopened`
  notice. Its text changes from "You reported this listing as closed. Myro just
  verified it live." to "The company lists this job as open."
- **"Last confirmed" is `last_verified_live_at`.** `listed`, `checked_open` and
  `reported_open` move it. This is not `listing_time.confirmed_at`, which still
  means a check and still drives what a card says.
- **An unknown job id is skipped**, never inserted.
- **History:** a `job_listing_observations` row for every change of state and
  every user report. None for a repeat sighting.
- **Only scraped jobs age.** Extension saves and Myro Supported roles do not.

Closing still fires `poof_closed_listing`. It reads the reason, so a 60-day
removal says "we can no longer confirm" and not "closed".

## 4 · What was built

| | Where | What |
|---|---|---|
| **Decide** | `20261223230000_listing_evidence.sql` | The function, the 30/60-day step, the check queue, `companies_unconfirmed` |
| **Callers** | `20261223231000_listing_evidence_callers.sql` | The importer's write (the crash fix; a new job is live in the write that saves it), user reports, both notices |
| **Lock** | `20261223232000_only_evidence_decides_a_listing.sql` | A trigger rejects any other UPDATE of the lifecycle columns on a career-page job |
| **Count** | `20261224010000_companies_unconfirmed_is_counted_nightly.sql` | The nightly step also counts companies nobody confirms. As a live read it took 10.9 s and the alert could not fire |
| **Fair rounds** | `20261224020000`, `20261224030000` | A round every 10 minutes, at most 8 jobs per company. NXP had filled a whole round, and Accenture refuses after 8 questions in a row |
| **Links** | `20261224040000_a_partial_row_updates_and_never_inserts.sql` | A job whose text could not be read still gets its new link |
| **Schedule** | `20261223233000_listing_upkeep_schedule.sql` | The check round and the daily 30-day step |
| **Checks** | `listing_rounds.py`, `POST /internal/listings/check` | Oldest confirmation first. A refusal by the site is never counted against the job |
| **Alerts** | `listing_upkeep_health.py` | `listing_checks`, `listing_age`, `listing_unconfirmed` on /health and in the daily digest |
| **Scraper** | `listing_evidence.py`, `scrape_outcomes.py` | `listed` and `missing` only; a `failed` or `blocked` run row for every company that published nothing |

**Changed while building**

- **No company is special-cased.** The draft kept Accenture out of the 30-day rule
  because its list is cut short. The check round covers any job no list confirms,
  so one rule serves a cut list, a crashed import and a refused board.
- **The order.** The crash fix alone would have let the scraper's old 30-day close
  run and shut about 4,700 Accenture jobs. That close was removed first.
- **A board has to show it is there before its closures count.** The first guard
  asked for ten closures in a round; the fair-rounds cap of eight then made it
  unreachable. Now another open job proves the board, or it is asked to list
  anything at all. Barclays closed 11 of 11 and listed 414 others, so its closures
  were real; a renamed site lists nothing. A board that cannot be asked is
  believed for four closures in a round, no more.
- **The step refuses a bad night.** If it would hide more than 10% of live jobs it
  hides none and opens a Notice. A long gap between runs trips this too.

## 5 · Tests

- The rules live in SQL, so they run on a real Postgres 17: the `listing-evidence`
  job in `backend-ci.yml` applies the migrations to `listing_evidence_schema.sql`
  and runs `listing_evidence.sql`. The same file runs as it stands against
  production, because it rolls itself back; it did, before each migration.
- The rows `hold_known_descriptions` really builds are one of the cases. That
  test would have caught this crash on 12-12.
- The scraper's tests assert which evidence was sent, and its fakes may no longer
  accept a row Postgres would refuse (`tests/ingest_contract.py`).

## 6 · Still open

- **Accenture has two lists and neither is whole.** Workday, where people apply,
  shows 2,000 of 33,280 at a time and refused us after 1,465 pages. The careers
  site gives 24,688 with full text in 70 requests, but lacked 1 in 8 of the jobs
  Workday had listed an hour before. So a run reads the careers site and closes
  nothing. On 2026-12-24 that took its unconfirmed live jobs from 9,197 to 2,240.
  The check round asks about the rest, and what nobody confirms hides at 30 days.

No backfill. Hidden and stuck rows are put right by the next list or check that
sees them.

**Reverse:** each migration says how in its header. No column changed shape.
