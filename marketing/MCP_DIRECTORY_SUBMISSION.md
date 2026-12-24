# Myro in the Claude directory — what was submitted (#63)

**Submitted 2026-12-24, in review.** Status, edits and, once live, usage:
claude.ai/directory/manage/myro, from Shivam's account. Review can take a few
weeks. Reviewers write to `hello@himyro.com`. An approved listing goes live when
someone presses **Publish**. Spec: [ARCHITECTURE_MCP.md](../specs/ARCHITECTURE_MCP.md).

This is the record of what was sent, and the text to start from for an edit or a
resubmission. Changing a tool, a description or a data practice is a "material
change" to report (policy 3H).

**If the form is ever filled again:** reconnecting the server resets sign-in to
"Always required" and clears the self-test tick. Set **None** and tick it again.
The form sends the tool list claude.ai saved with the connector: remove the
connector and add it back first, then check the wording on the Content step.

---

## What was sent

| Field | Value |
|---|---|
| Server URL | `https://www.himyro.com/mcp/open`, the same for everyone. Use `www`: the bare domain redirects |
| Sign-in | None (the form detects it) |
| Tools | Five, all read-only: `myro_search_jobs`, `myro_skills_for_role`, `myro_company_profile`, `myro_skill_demand`, `myro_hiring_by_sector` |
| Name · slug | Myro · `myro` (locked in review and after approval) |
| One-liner (158/200) | Live hiring data for India, read from employers' own careers pages: who is hiring for a role, the skills it asks for, and demand by city, sector and employer. |
| Categories | Data & Analytics, Productivity (the form has no careers category) |
| Icon | None uploaded: the directory shows the site's own icon, the Myro mark |
| Documentation · privacy · support | `https://www.himyro.com/ai` · `https://www.himyro.com/privacy` · `hello@himyro.com` |
| Company · website | Myro · `https://www.himyro.com` |
| Review contact | Shivam Pathak, `hello@himyro.com` |
| API ownership | We own the API |
| Personal health data · sponsored content | No · No |
| Self-tested | Yes: all five tools on production through MCP Inspector 2.20.0, 2026-12-24 |

**Description (874/2,000):**

> Myro reads job listings from employers' own careers pages across India every week and answers questions about them in plain words.
>
> Ask who is hiring for a role in a city, and Myro returns live roles with the company, city, work mode and the day it first saw each one. Ask what a role asks for, and it returns the skills most often listed by matching job families, with how many roles are open. Ask about one employer and see the skills its live listings ask for, which are rising or falling, and how many roles it has open. You can also compare skill demand between cities and see which sectors are hiring most.
>
> Every tool is read-only and needs no sign-in. Answers are facts about listings: never a job description's text, and nothing about a person. Each job links to its page on himyro.com, where you can tailor a CV to it, download it and apply on the employer's site.

**Use cases and prompts:** find live roles in a city (*Who is hiring product managers
in Bengaluru right now?*); see the skills a role asks for (*What skills does a data
scientist role ask for?*); check one employer's hiring (*What is Deloitte India hiring
for, and which skills are rising there?*).

**Prerequisites:** None. The server is public and read-only: no account, plan,
permission or setup is needed beyond adding the URL. Coverage is India-first.

**Note to reviewers:** Data source: Myro reads job listings from employers' careers
pages. The server calls only Myro's own API and returns facts about a listing (title,
company, city, work mode, first-seen day) and aggregates (skill counts, sector totals).
It never returns a job description's text, and every link points to himyro.com. No
sign-in or test account is needed. The first answer after an idle period can take a few
seconds.

## The seven statements Shivam agreed to, and the fact behind each

| Statement | What keeps it true |
|---|---|
| Read and understood the developer guidelines | Shivam's own |
| Calls our own first-party APIs | Only `api.himyro.com` |
| Transfers no money or financial assets | No tool does |
| Generates no images, video or audio | No tool does |
| Tool descriptions hold no instructions about model behavior or other tools | `mcp-open-tools.test.ts` fails on one |
| Collects no conversation data beyond its function | A tool receives only its arguments; they sit only in the host's request logs, as `/privacy` §02 D and §05 say |
| Public documentation is live | `/ai` |

## After approval

Listed as **Community** by default. Anthropic may raise it to **Verified** after a
reviewer runs each tool. Questions: `directory@anthropic.com`.

If a reviewer asks about the data: every live listing on 2026-12-24 was crawled from an
employer's careers page, none from a job board and none added by a user.

---

## Policy audit (Software Directory Policy dated 2026-10-27; re-read with the review criteria 2026-12-24)

No page says whether crawled listings are acceptable. The nearest rules are 3F
and the "call your own API" criterion, so the listing text says plainly where the
data comes from.

| Rule | How Myro meets it |
|---|---|
| 1A–B Usage Policy, high-risk areas | Market data only. Nothing decides on a person; no tool judges a CV. |
| 1D–E Privacy; no extraneous data, even in logs | Tools receive only their arguments. Request logs keep the URL; nothing else is stored. |
| 1F Intellectual property | Facts and aggregates only. No job-description text is returned. |
| 1G No reading Claude's memory or chats | Not possible: the connector only receives tool arguments. |
| 2A–B Narrow, accurate descriptions | Each says what it returns and what an empty or null field means. |
| 2C–E No conflict with, or steering to, other software | No tool names another server. |
| 2F–G No remote or hidden instructions | None. |
| 3A Privacy policy covering collection, use, retention | `/privacy` §02 D and §05. |
| 3B Support contact | `hello@himyro.com`. |
| 3C Documentation and troubleshooting | `/ai`. |
| 3D Test account with sample data | Not applicable: public, no account. |
| 3E At least three example prompts | Three sent, below; five on `/ai`. |
| 3F Own or control every endpoint and resource | The connector reaches only `www.himyro.com` and `api.himyro.com`; every returned link is `himyro.com`. |
| 4A–E Unsupported uses | No payments, media, ads, adult content or evasion. |
| 5A Helpful errors | Timeouts, limits and unknown names say what to do next (an unknown company returns close names). |
| 5B Frugal with tokens | Jobs default 10 (max 20), 15 skills, 5 roles and skills a sector. |
| 5C Tool names ≤ 64 characters | Longest is 21. |
| 5E Annotations | Every tool: `title`, `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`. |
| 5F Streamable HTTP | Yes (stateless, JSON responses). |

## Known limits a reviewer may hit

- **The first answer after a quiet minute can take 1–6 s** (cold database cache;
  [ARCHITECTURE_READ_PATH.md](../specs/ARCHITECTURE_READ_PATH.md) §34).
- **Search and role skills share one partner key** at 600 requests a minute across all
  users. The three other tools have no such limit.
- **Coverage is India-first.** Roles outside India are thin.
