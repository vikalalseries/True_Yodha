# Myro in Claude and ChatGPT

**Spec #63. Rewritten 2026-12-25 to what is true that day; history is in git.**

| Part | State on 2026-12-25 |
|---|---|
| **The open door** (§3A): five free market tools, no sign-in | **Live.** `https://www.himyro.com/mcp/open`, set-up page `/ai` |
| **The Claude directory** | **In review** since 2026-12-24 at claude.ai/directory/manage/myro. What was sent: [MCP_DIRECTORY_SUBMISSION.md](../marketing/MCP_DIRECTORY_SUBMISSION.md) |
| **The account tools** (§3): the person's own jobs, tailoring, "I applied" | **Not built.** Plan only |
| **The skills plugin** (P1) | **Not built.** |

**Next, in order.** Answer reviewers at `hello@himyro.com`. Press Publish on
approval. Then P1 or M1, on Shivam's word.

---

## 1 · What this is

**Free now, sign-in later, one listing (Shivam, 2026-12-24).** A stranger who
finds Myro in the Claude directory has no Myro account, so the listing opens
with tools that need none. Claude can already write a bullet and draft interview
questions; it cannot know which employers have a role open today. In an
assistant Myro sells the data, not the model.

The person's own tools join the **same listing** later and ask for sign-in only
when one of them is called. The directory form names that mode "Required when the
server asks". Identity and coins start there. That is Suno's shape: a second door
onto one account.

**What Myro can see until then:** the partner key's last use, and anyone who
signs up through a `utm_source=mcp` link (`growth_attribution_touchpoints`; none
as of 2026-12-24). It cannot tell one caller from another.

---

## 2 · Owners you reuse, never re-create

The adapter is a client of the API, like the website and the extension. It holds
no database client. If a tool needs logic the API does not have, the chunk is
BLOCKED: say so, do not write the logic in the adapter. Names below were checked
on `main` 2026-12-25; find them by name, not by line.

| Question | The one owner | Do not |
|---|---|---|
| Live roles by role and place | `JobsRepository.public_job_query` → `search_live_jobs` (SQL). [ARCHITECTURE_READ_PATH.md](ARCHITECTURE_READ_PATH.md) §34 | filter a place after the window; use `search_jobs_global`, which is ⌘K's |
| Skills a role asks for | `role_families.rank_families` on `role_family_labels.family` | read or return `label`: it is one sample job title |
| Who is calling | `deps.get_current_user` | verify a user anywhere else; give the adapter a Supabase key |
| What a chat token may reach | NEW `security/oauth_client.py` (M1), called only from `deps.py` | per-route checks; a permission list in the adapter |
| The judged list | `GET /jobs/feed` → `published_list.assemble` | read `user_job_matches`; re-rank or filter |
| The line written to the reader | `pick_reason` (ADR-0024 §4) | return `summary`; write a line in the adapter |
| Reading a pasted job | `POST /jobs/import/extract-url`, `/extract-text`, then `POST /jobs/import` | fetch the link in the adapter (the SSRF guard is `job_link_reader`) |
| The verdict on one job | `POST /jobs/{job_id}/brain` | wait on a model; call the judge |
| Tailoring | `routers/cv/weave.py`: `POST /cv/weave`, `GET /cv/weave/{job_id}`, `POST /cv/weave/apply` | compose a CV in the adapter |
| The price | `services/press.py` (DECISIONS ENG8): one job, one pass, **100 coins** at the first press that delivers, 30 presses. Free on an opening posted on Myro (ENG9) | charge, refund or quote a price in chat that `press.py` did not return |
| "I applied" | `application_yes.say_yes`, through `PUT /jobs/applications/{job_id}` | write `job_applications` any other way |
| CV and skills state | `GET /onboarding/checklist` | read `cv_versions` to decide it |
| Loop steps | `core_loop.record_step` with surface `"mcp"` | a new step name; a tool-call table |
| The consent screen's look | `frontend/app/connect/[partner]/page.tsx` | a new visual language |
| API response types | `frontend/lib/api.ts`, type-only imports | re-declare them |

**Every tool.** Name starts `myro_`. A zod input schema with a description per
field, an output schema, a `title`, all four annotations. An API error becomes a
tool error that says what to do next, never a throw. Return only what the website
shows the reader. Never return job-description text: it is a stranger's writing
going into the person's assistant.

**Descriptions only describe.** They state what a tool takes and returns: no
instruction to the model, no other tool's name, no selling. Shivam signed that in
the directory form and `mcp-open-tools.test.ts` holds it.

**Any change to tools, descriptions or data practices is reported to the
directory** (policy 3H) and may be reviewed again. claude.ai also keeps a
connector's tool list with the connector: after a change, remove the connector and
add it back to see the new one.

---

## 3A · The open door — live

```text
Claude / ChatGPT ──POST https://www.himyro.com/mcp/open──► app/mcp/open/route.ts
                                                           (Railway myro-web-prod)
   anonymous reads ◄───────────────────────────────────────┤
   /companies/* · /jobs/skill-demand · /public/hiring-panel│
   keyed reads ◄───────────────────────────────────────────┘
   /partner/v1/market/*  key MYRO_MCP_OPEN_KEY, scope market.read
```

| Tool | Reads | Answers |
|---|---|---|
| `myro_search_jobs` | `/partner/v1/market/jobs` | live roles at named employers, first-seen day, `tailor_url` |
| `myro_skills_for_role` | `/partner/v1/market/role-skills` | the skills listings for that role ask for, and how many are open |
| `myro_company_profile` | `/companies/{name}/skill-intelligence`, `/companies/{name}/jobs` | what one employer asks for and has open |
| `myro_skill_demand` | `/jobs/skill-demand`, `/jobs/skill-demand/cities` | the most-asked skills in a city; with no city, the cities covered |
| `myro_hiring_by_sector` | `/public/hiring-panel` | which sectors are hiring, largest live pool first |

- **Code.** `frontend/lib/mcp/open-tools.ts` (tools), `market-api.ts` (the one way
  to the API), `backend/app/routers/partner/market.py` (the two keyed routes).
  Stateless, JSON responses, POST only, official MCP TypeScript SDK pinned exact.
- **Why a partner key.** Every chat reaches the API from our own web server, so a
  per-IP limit would be one bucket for all of them. `partner_auth` counts per key
  in Redis (600 a minute, shared by the two keyed tools), fails closed in
  production and revokes in one command. The key reaches no person's data. It is
  partner `myro-mcp`, set on Railway `myro-web-prod` ([INFRA.md](../INFRA.md)).
- **What it never returns.** Job-description text, anything about a person, a Myro
  verdict (that needs a CV), or the employer's own link: each job carries
  `tailor_url`, the Myro page that holds tailor, Download and Apply. Every link
  carries `utm_source=mcp`.
- **No ghost-job tool and no still-advertised rate.** Both were removed on
  2026-12-24, when the rates were withdrawn. They stay out until close evidence is
  tied to the listing's own address.
- **Freshness.** The full crawl lands weekly, with small top-ups between. Never
  write "daily". `new_roles_30d` counts when Myro first saw a role, not when it was
  posted.
- **Address.** Use the `www` host; the bare domain redirects.
- **Known limit.** The first answer after a quiet minute can take 1–6 s
  (ARCHITECTURE_READ_PATH.md §34).

**To check it:** `npx @modelcontextprotocol/inspector --cli
https://www.himyro.com/mcp/open --transport http --method tools/list`, then
`tools/call` for each tool.

### P1 · The skills plugin — not built

Skills ship only inside a plugin from a public GitHub repo
(`.claude-plugin/plugin.json`, `claude plugin validate`) that points at the
connector. They carry the method, never data: `find-my-next-job`,
`skills-gap-for-role`, `market-brief`. `tailor-cv-for-job` and `interview-prep`
wait for M7.

---

## 3 · The account tools — not built

> **VERIFY IN CODE before building.** One chunk is one commit, six gates green.
> Nothing past Gate G is built until it passes. `/security-review` runs on M1–M3
> before Gate G, and Claude reads its private ops note before Shivam turns the
> sign-in server on.

**One listing has one server address**, so these tools are added to `/mcp/open`
beside the free ones. A call with no token still answers the five free tools.

**Unproven until Gate G.**
- **U1.** Supabase Auth's OAuth 2.1 server (beta) issues tokens Claude and ChatGPT
  accept through discovery and dynamic client registration.
- **U2.** Those tokens pass `deps._decode_local_jwt` unchanged and carry a
  `client_id` claim.
- **U3.** A `POST /cv/weave` keeps running after its caller stops waiting. A run
  may take 240 s (`paid_run.RUN_SECONDS`); a chat tool call cannot.
- **U4.** Claude and ChatGPT start sign-in when one tool on a server answers 401
  while the rest answer freely.

**Who it can serve.** A person whose CV has confirmed skills: 230 people, 52 of
them active in 30 days, measured 2026-11-15. Measure again before starting.

| In chat, first version | Not in it |
|---|---|
| The judged list, best first, with the line that says why | Taking a CV: Myro judges nothing until the person confirms their skills, on the website |
| Add a job from a link or pasted text; the verdict on one job | Handing over the file: the PDF is drawn in the browser, so chat links to `/cv?jobId=` |
| Tailor the CV, accept changes, record "I applied" | Buying coins |

### M1 · The API knows a chat token and fences it

Supabase hands a chat client an ordinary user token. Unfenced, it can call every
route: delete the account, read payments.

1. `_LocalIdentity`, `CurrentUser` and `Principal` gain `oauth_client_id: str |
   None`, read from the token's `client_id` claim.
2. `security/oauth_client.py` holds `ALLOWED`, a frozen set of (method, route
   template) pairs: exactly the routes M3–M7 name. `get_current_user` checks it when
   `oauth_client_id` is set. Off the list answers 403.
3. A per-person Redis counter for chat tokens, built like
   `partner_auth._enforce_rate_limit`: 60 calls a minute, `POST /jobs/import*` 10 an
   hour.
4. A token with `client_id` that cannot be verified locally is refused. It never
   takes the remote fallback, which drops the claim the fence reads.
5. `GET /jobs/feed` records exposures as `"mcp"` for a chat token and `"market"`
   otherwise; `POST /cv/weave` records `weave_ran` as `"mcp"` and `"mentor"`
   otherwise. If a check constraint refuses `'mcp'`, widen it (additive).

**Do not** add scopes, a second token type or checks inside routers, or change
anything for a token with no `client_id`.

**Tests.** No `client_id`: unchanged. With it: a listed route passes; account
delete and payments answer 403; unverifiable answers 401; the 61st call in a minute
answers 429. Every `ALLOWED` entry matches a real route in `app.routes`.

### M2 · The consent page

1. `app/oauth/consent/page.tsx`. Signed out: the existing login, returning here with
   `authorization_id` kept.
2. `supabase.auth.oauth.getAuthorizationDetails(id)`, then show the client's name and
   the host it returns to. Allow calls `approveAuthorization`; the other button calls
   `denyAuthorization`.
3. Three facts in the reader's words: the assistant sees your jobs and CV lines; it
   can tailor your CV with your coins; it can record that you applied.
4. `lib/mcp/trusted-clients.ts`: the callback hosts of Claude and ChatGPT, from each
   vendor's docs on the day you build. Any other host gets no Allow button.
5. `reach-allowlist.json` `external`: entered by a Supabase Auth redirect.
   `/frontend-design`, `/ux-copy`, 375px.

**Do not** approve without a click, add a second login, or store a token.

### M3 · Sign-in on the adapter, with one tool

1. The RFC 9728 protected-resource document for `https://www.himyro.com/mcp/open`;
   `authorization_servers` is `{NEXT_PUBLIC_SUPABASE_URL}/auth/v1`.
2. An account tool called with no bearer, or one that fails signature or expiry
   against Supabase's public JWKS, answers 401 with `WWW-Authenticate: Bearer
   resource_metadata="…"`. The five free tools never do. The adapter never holds the
   JWT secret.
3. One `call(token, method, path, body)` beside `market-api.ts`, with a timeout. It
   maps 402 (coins, with the balance), 409 (no CV), 429 and 5xx into tool errors.
4. `myro_get_status` (read-only): checklist, coins and jobs by stage. Run
   `/read-path-perf` on its reads first.

**Do not** keep anything about a person in module scope, or log a token or a CV line.

### Gate G · One real sign-in, both assistants

After M1–M3 are on `main`, Shivam does §5. Claude then connects the QA account from
Claude and from ChatGPT, calls `myro_get_status`, and writes here the token's
audience, algorithm, `client_id` and lifetime, the `auth.oauth_consents` row, and a
403 from an unlisted route. Fail: stop and write what failed. The fallback is a small
Python adapter or an OAuth proxy in front of Supabase, and is a new decision.

### M4 · The list and the verdict

- `myro_list_jobs(limit ≤ 20, offset)`: `GET /jobs/feed`, in its order. `why` is
  `pick_reason` or null.
- `myro_get_verdict(job_id)`: `POST /jobs/{job_id}/brain`. `available: false` becomes
  `{status: "checking", retry_after_seconds: 20}`. Otherwise the fields
  `components/jobs/myro-take.tsx` shows, and no others. Never `summary`.

**Done when** the QA account sees /market's top rows in /market's order in Claude, and
SQL shows exposure rows with surface `mcp`.

### M5 · Add a job

`myro_add_job`, exactly one of `url` or `text`: extract, then `POST /jobs/import`.
Unsaved, a pasted job cannot be judged or tailored, so never skip the save. One job a
call. A 422 from the reader becomes "paste the job text instead".

### M6 · Tailor in chat

**First, U3.** With the QA account start `POST /cv/weave` and drop the connection at
5 s. `GET /cv/weave/{job_id}` must later show the finished draft, and the job's pass
must be charged once. If the run died with its caller this chunk is BLOCKED: the weave
moves to the worker first, as its own spec.

- `myro_tailor_cv(job_id, redo = false)`: wait at most 25 s; not done, or 409, answers
  `{status: "drafting", retry_after_seconds: 20}`. The output carries what was charged
  and the coins left.
- `myro_get_tailoring(job_id)`: the same shape, plus whether it is applied or stale.
- `myro_apply_tailoring(job_id, accept_roles, accept_summary, accept_skills_line)`:
  every accept defaults to nothing. Returns `cv_url`, the `/cv?jobId=` page.

**Do not** apply in the same call as tailor, or accept a role the person did not name.

**Done when** the QA account tailors a never-tailored job in Claude and accepts one
role, and SQL shows the `cv_versions` row, `weave_ran` with surface `mcp`, and one
charge.

### M7 · "I applied"

`myro_mark_applied(job_id)`: `PUT /jobs/applications/{job_id}` to `applied`.
Idempotent. **Done when** SQL shows the application and the server's `applied` step.

### M8 · The door, updated

After M4–M7 are verified: `/ai`, the privacy page and the directory listing gain the
account tools, and the listing's sign-in changes to "Required when the server asks".

---

## 4 · Measure

**Now:** the listing's own usage page once it is live, and signups with source `mcp`.

**Weekly after Gate G**, own accounts excluded, no new tables: distinct people in
`auth.oauth_consents`; exposures on surface `mcp`; `weave_ran` on `mcp` followed by a
`cv_versions` row; the `applied` step on a job with a chat weave.

---

## 5 · Shivam's hands

1. **Now:** reviewer mail at `hello@himyro.com`; Publish on approval.
2. **For Gate G, only after M1–M3 are on `main`:** Supabase → Authentication → OAuth
   Server: on, authorization path `/oauth/consent`, dynamic client registration
   allowed. Signing keys: an asymmetric key is the one in use. URL configuration: Site
   URL is `https://www.himyro.com`.

---

## 6 · Not in the first version

Each waits on §4's numbers or on Shivam: a CV pasted in chat (it must show the skills
and take a yes), the tailoring interview in chat, the file itself (needs a server
render, ADR-0020), buying coins in chat, and the same market tools sold to other
companies' AI (`partner_auth` and `roles.read` already exist; spec it when a buyer
asks).

**Accepted limit.** At the API a chat token is fenced (M1). At the database it is not:
row-level security treats it as the person. Only a client whose callback host is on
M2's list can get one.
