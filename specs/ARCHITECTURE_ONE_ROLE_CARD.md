# One role, one card

**Build spec #82. Approved 2026-12-24 (Shivam).** Two repos: this one
and `myro-job-scraper`. Extends CONTEXT.md → the pile's `build`, which already
"collapses duplicate postings (one company + title + place)".

## 1 · What is true, measured 2026-12-24

| Fact | Number |
|---|---|
| Live jobs | 70,018 |
| Cards after today's merge (company + title + place) | 35,900 |
| Jobs in the 16 job lists built this week → different roles in them | 10,869 → 7,408 |
| Different titles hidden behind another title's card | 3,849 |
| "Custom Software Engineer", Bengaluru, on Accenture's own list: jobs → cards by today's merge → different skill and experience | 2,775 → 1 → 772 |
| Judgements people got at Kotak, Axis, Wipro, Accenture → different roles judged | 4,144 → 1,743 |

1. **Repeats inside one city are already merged.** Kotak's cards in Thane are
   mostly different jobs. No merge makes Kotak a small employer there.
2. **Repeats across cities are not.** Axis has 700 roles and 5,057 role-and-city
   pairs. A person open to several cities reads one role many times.
3. **The merge is wrong in the other direction too.** `title_words` drops short
   words: "AI / ML Engineer" and "BI Engineer" are one card, and so are
   "Developer L1" and "Developer L4". Accenture puts the skill in the text, not
   the title, so a Java job hides behind an SAP one.
4. **AI reads the same role again and again.** 58% of the judgements above were
   repeats, and the laptop's tagging shares nothing between identical texts.

**The scraper's role cards are not the fix.** They fold identical texts into one
`jobs` row with a new id. Measured: Accenture rewords each text, so 24,688 jobs
still make 13,425 cards. EY would go from 1,531 cards to 3,939. And new ids would
close every saved job behind them. Their table, `job_postings`, was dropped by our
own cleanup on 2026-12-13 as an unused empty table.

## 2 · The design

**Every opening stays a job, with its own id, link and history. Myro groups them
when it shows them, by one label.**

> **Role** = company + title without its own city + the must-have skill and years,
> where the job states them.

```
scraper ── role_detail ("java full stack development · 5") ──▶ jobs
                                                               │ after each publish
                                               job_search_index.role_key
                                                               │
              ┌────────────────┬────────────────┬──────────────┴─┐
          title_scan        search       recommendations    company page
```

- `public.job_role(title, city, detail)` is the only definition. The index stores
  its answer as `role_key`; `role_key(jobs)` gives it for a row of `jobs`. Each
  reader above drops its own rule and reads it. `candidates_for_user` keeps its
  own: it already takes one job per title in any city, the best on skills.
- A title's short words and levels count ("AI", "L3"). Job codes do not: a word
  with three or more digits is one.
- `jobs.role_detail` is one new nullable column. The scraper stamps it from the
  job's own "Must have skills" or "Skill required" line, and the least years
  (23,020 of Accenture's 24,688 state it). Reading it in the index rebuild took
  13.5 s for 2,389 texts, so it is stamped once at write.
- **Which opening stands for the role:** one in the person's cities, then one
  already judged for them, then one with a description, then the last confirmed.
- **The pile** picks per role and city in SQL, applies the person's cities, then
  keeps one per role.

## 3 · What a person sees

- One card per role. When there is more than one: **"456 openings"**.
- On the job page, the cities as choices, theirs first. Choosing one opens that
  opening, with its own apply link.
- Passing on a card passes on the role. Today the next city's copy comes back.
- Saving, tailoring and applying stay on the exact opening they chose.
- "Openings" is always the word. Never "hiring 456 people".

## 4 · Steps

| | What | Proof |
|---|---|---|
| **R0** ✅ 12-24 | Scraper: publish only the Accenture jobs Myro already has, for now. Unblocks the weekly full scrape. | A full Accenture run adds 0 jobs and fills about 6,650 missing descriptions |
| **R1** ✅ 12-24 | `role_detail`, `job_role()`, `role_key` in the index; `title_scan`, search and `dedupe_roles` read it, still per city. The scan keeps the copy a person was already judged on. | "AI / ML Engineer" and "BI Engineer" are two cards. Bengaluru's Java and SAP engineers are two cards. No list shows one role twice in one city |
| **R2** ✅ 12-25 | One card per role in any city, with "N openings", the city choice on the job page, and a pass that covers the role. One step, or a person open to two cities would lose sight of one. | At 375px. A passed role does not come back from another city |
| **R3** ✅ 12-24 | The laptop's tagging model reads one opening per role; the rest take its summary and domain (CONTEXT.md → Role Answer). Judging is R1's `p_prefer`, and across cities R2. Vectors are not shared: their input includes the place, and the laptop makes two a second. | 9,110 waiting jobs cost about 2,900 readings. Accenture's extra jobs cost about 3,776, not 15,674 |
| **R4** | Remove R0's hold: all 24,688 Accenture jobs. | Lists stay one card per role. Title-scan time no worse than before |
| **R5** ✅ 12-24 | Company page lists roles with their openings (`public.company_roles_page`, `job_search_index_live_company_role`, `company_page:roles:v2` 24h Redis cache, `companyRoleSummary` hero/SEO, `openingsLabel` on `FeedCard`). | Axis reads as 700 roles, 9,356 openings |
| **R6** | Delete what this replaces, in the scraper: `job_postings.py`, the folding in `role_card.py`, `ROLE_CARD_COMPANIES`, `create_job_postings.sql`, `_workday_slices.py`, `also_listed`. Here: `jobs.open_postings`. | Both suites pass; a search finds none of the names |

R1 ships before R2, because the count on a card is only as true as the label.
Each step is one PR.

**Live, 2026-12-24:** an Accenture run added 0 jobs and closed 0. 8,752 of its
11,279 live jobs state their skill, and 1,425 still show the placeholder (8,111
before). Bengaluru's live "Custom Software Engineer" jobs are 394 roles, where they
were one card. All of Myro: 35,900 cards became 40,146. Rebuilt with the new label,
three real lists of 404 to 813 jobs hold 30 to 38 from Accenture, none in the
first 100.

**R3 found a bug that mattered more than R3.** A job whose text changed lost its
skills, role family and chips, and nothing read them again: 13,224 live jobs on
2026-12-24, 9,045 of them given their real text by that day's runs. The trigger now
requeues the job, and the stranded ones went back once.

**Live R5, 2026-12-24:** `public.company_roles_page('Axis Bank', 50, 0)` returns
**700 roles · 9,356 openings** (top role: `RB-LS: Business Development Associate`,
2,247 openings; Accenture: 3,042 roles · 11,279 openings). Adding partial covering
index `job_search_index_live_company_role` + `VACUUM ANALYZE` cut cold query time
from **3,368 ms → 341 ms**; execution is locked to `service_role` (0 new Supabase
security/performance advisor warnings) and cached 24h in Redis (`company_page:roles:v2`).

**Live R2, 2026-12-25.** On 12 recently active people, 93 cards became 85; the
most changed list went from 16 to 13.

- **The count** is `job_search_index.openings`, taken when the index is rebuilt:
  after each publish, and at least daily. It is not hourly, as this plan first said.
  A list reads it in the select it already makes (`openings(jobs)`), about 9 ms for
  a typical person.
- **The city choice** is `GET /jobs/{id}/openings`, read off
  `job_search_index_live_company_role` alone. Read off `jobs`, Axis's largest role
  took 4 s the first time; now about 0.1 s.
- **A pass** stores the role (`pass_on_role`), because the listing is deleted later:
  207 of the 239 passes so far name a job that is gone. A reported dead link and a
  job cleared from Saved stay about that one opening.
- **The pile** keeps one opening per role after the person's cities are applied, and
  takes a followed company's ten from the same scan.
- **The scan is read whole** (`title_scan_rows`). The API returns at most 1,000 rows
  of a function, and 7 of 16 piles were cut there before the cities were applied. One
  person had 387 more jobs in their own cities. The pile keeps its best 1,000 after.
- **Myro's take** stays while the person picks a city: the role is not judged again.
- **Search (⌘K, MCP) still lists a role once per place.** A person searching has not
  given Myro their cities.

**Two faults it uncovered.** `/market?jobId=` opened nothing for a job on none of the
person's lists, which is where every "open role like it" link goes. And the job page
said "No description available" for any card, because lists stopped sending it.

## 5 · Risks

- **Swapping the index drops every index on the old one.** R5's was lost for six
  minutes that way on 2026-12-24. Before a swap, list `pg_indexes` for the live one
  and build them all.

- **`job_search_index` is a materialized view**, so a new column means building
  its replacement beside it and swapping in one transaction. Done 2026-12-24: a
  real refresh takes 52 to 123 s, and the label adds about 2.4 s of it.
- **Reads on Micro.** R4 adds 22% more rows to a scan that already opens
  `slow_200` notices (R1 in BACKLOG). Measure `title_scan` before and after.
- **Storage:** about 230 MB on a 2,059 MB database.
- **A role splits wrongly** when a company writes its city oddly. The result is
  two cards, as today, never a lost job.

## 6 · Not in this plan

- Making one employer a smaller share of a city. Top picks already show at most
  one job per company.
- City skill demand counting roles instead of openings. Kotak still writes most of
  Thane's skill list. Worth its own decision after R1, which makes it possible.
- Showing a sibling's description on a job that has none.

**No backfill.** Existing jobs get their role at the next index rebuild, and
their skill detail when their company is next scraped.
