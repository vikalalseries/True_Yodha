# MYRO — Infrastructure

> Servers, domains, environments, DNS, CORS, deploy order.
> Read before touching anything that deploys or any env var.
> Cockpit: [CLAUDE.md](CLAUDE.md)

---

## TOPOLOGY

**Infrastructure (TOPOLOGY — canonical, verified 2026-12-02):**

**One branch, one hosted environment.** `main` is production and the only branch (`Develop`, its dev API and the Vercel previews were removed 2026-12-02, Shivam: work is proved locally, then pushed to `main`). Supabase = 1 DB, shared with every laptop. Only the DB is single — deliberate: <10k users, want all real user data in one place. Do NOT split Supabase until scale justifies it.

Railway project = **`clever-embrace`** (`a15c0013-…`), ONE Railway environment object `production` (`f6a22e25-…`). Every service builds `main`:

| Railway service | Role | Branch | Public URL | Start cmd |
|---|---|---|---|---|
| **`mirror-backend-prod`** (`6f9d873b`) | **PROD API** — the live backend | `main` | **`https://api.himyro.com`** (custom domain, LE cert) + `mirror-backend-prod-production.up.railway.app` | `uvicorn app.main:app --host 0.0.0.0 --port 8000` |
| **`myro-web-prod`** (`a6ecf80e`) | **FRONTEND** — Next.js, since 2026-12-02. Root `/frontend`; build `npm run validate:env && npx next build` (the `prebuild` newsletter steps need `../scripts`, outside the root, so CI runs them instead); healthcheck `/privacy`; 1 GB / 1 vCPU cap | `main` | **`https://www.himyro.com`** (bare `himyro.com` 308s here from Cloudflare) + `myro-web-prod-production.up.railway.app` | `npm run start` |
| **`career-agent`** (`e3f02ccc`) | **CAREER AGENT** (#79): interview coach and Ask. Tracked under `/career-agent` in `True_Yodha` (auto-deploys on `main`, watch pattern `career-agent/**`), its own container, a 5 GB volume at `/data` for its journal; calls this API with the person's own login and holds no database key | `main` (root `/career-agent`) | `https://career-agent-production-9a673832.up.railway.app` | `Dockerfile` |
| **`True_Yodha`** (`1b3dca5a`) | **WORKER** — durable RQ runner (ADR-0008), 2/2 replicas, NOT an API. | `main` | internal | `python -m app.workers.jobs_compute_worker` |
| **`Redis`** (`7f3503cf`) | RQ queue + global provider budget (ADR-0008), has `redis-volume`. | — | `redis.railway.internal:6379` | — |

All services = repo `shivam07-hub/True_Yodha`, root `/backend`, builder RAILPACK — except `myro-web-prod`, root `/frontend`. (`job-listing-verifier` 15-min Railway cron was retired 2026-12-13. Since 2026-12-23 pg_cron keeps listings honest: `listing-check-round` every 10 minutes calls `POST /internal/listings/check`; `listing-hide-unconfirmed` 21:45 UTC runs in the database.) Job ingestion is not here: it is the separate Railway project `myro-job-scraper`, service `daily-poll`.

- **Healthcheck needs `PORT=8000`.** The app binds a fixed 8000 (`backend/Dockerfile` CMD) and the API domains target 8000, but Railway's healthcheck probes the port it injects. `mirror-backend-prod` (since 2026-11-27) runs `healthcheckPath=/health/ready` with `PORT=8000`, so a new container takes traffic only after it answers `ready`; without the variable every deploy fails "service unavailable" while the app is up (2026-09-28, 14h). Set the variable before the path on any service.

- **Frontend = Railway `myro-web-prod` since 2026-12-02.** Vercel's free plan paused the old project `truemirror` on 2026-12-01 at its 4 CPU-hour cap (402 `DEPLOYMENT_DISABLED`), so the site moved. Variables: `NEXT_PUBLIC_API_URL=https://api.himyro.com`, `NEXT_PUBLIC_SITE_URL=https://www.himyro.com`, Supabase URL + anon key, `NEXT_PUBLIC_RAZORPAY_KEY_ID` (the prod backend's live key), `NEXT_PUBLIC_GOOGLE_CLIENT_ID`, `MYRO_MCP_OPEN_KEY` (partner `myro-mcp`, `market.read`, minted 2026-12-02; the Vercel-era key is revoked). `NEXT_PUBLIC_*` is baked at build time, so a change needs a redeploy. No preview frontend.
- **Request chain (prod):** `www.himyro.com` (`myro-web-prod`) → `api.himyro.com` (mirror-backend-prod, `main`) → Supabase + Redis; heavy LLM jobs → Redis → `True_Yodha` worker.
- **The worker and the 15-minute verifier only deploy after Backend CI passes on `main`.** A red `main` leaves them on their last good build while the API and site move on.
- **Worker deploys drain for 60s** (`RAILWAY_DEPLOYMENT_DRAINING_SECONDS=60` on `True_Yodha`, set 2026-10-03): RQ gets SIGTERM and finishes its current job before SIGKILL. Without it a push killed in-flight jobs (`work_lane:story_ingest:AbandonedJobError`, 2026-09-29). A job longer than 60s still dies on deploy, so a long job must survive its own kill — the skill-floor drain does, through its lease.
- **Supabase: `gipvxuugajkugntwkeiz` — ONE DB, shared by the API, the worker and every laptop.** A local test upload writes to prod Supabase. Single by design (see policy above).
- **#16 DB capacity — Pro done, compute stays Micro (Shivam, 2026-10-14).** Pro
  lifted the Free size quota that restricted the project 2026-10-06 22:53 →
  10-09 13:35 UTC. Small compute was declined for cost, so the database keeps
  224MB `shared_buffers` and 60 `max_connections`. **Do not resize.** The ~300ms
  per-call floor, and any read that clears 2s only because of this size, stay
  until a query gets cheaper. The 2026-08-13 measurement still describes this
  class: one warm feed met the 500ms backend target (477ms p95); 10 simultaneous
  Market arrivals (20 reads) measured 2,161ms p95. Re-measure with
  `backend/scripts/run_read_load_probe.py --scenario market_arrival`. Record:
  BACKLOG #16, ARCHIVE 2026-10-02, `ARCHITECTURE_READ_PATH.md` §19.
- **Release tier = `MYRO_ENV` (`sandbox` | `prod`), set per Railway service.** It is the environment boundary; `RAILWAY_ENVIRONMENT` reads `production` on every service, so it can never be the tier. Service-name inference survives as fallback only, and resolves anything unlabelled to `prod` (fail-safe). `backend/app/config.py: release_tier`.
- **CORS is a real exact allowlist (since `9116777f`), NOT a wildcard** — `ALLOWED_ORIGINS` is live config, `allow_credentials=False`, `install_cors` refuses `*`. **Exact origins only**: the Vercel preview pattern was deleted with `Develop` (2026-12-02). A new frontend domain → add it to `ALLOWED_ORIGINS`.
- **Production validates its own config at boot** (`validate_runtime_configuration`): Supabase present + at least one origin a browser can match. Sandbox exempt. Boot logs `boot tier=… origins=…` on `uvicorn.error` — check that line first when an env "looks online but does nothing". **Contract smoke:** `python -m scripts.smoke_env_contract` (backend/) asks from outside whether the frontend can reach the prod API + that foreign origins are still refused; CI runs it on push to `main` and daily.
- **DNS: Cloudflare (free plan) since 2026-12-02; GoDaddy stays the registrar.** Nameservers `aliza.ns.cloudflare.com` / `dexter.ns.cloudflare.com`. All records were copied from GoDaddy's zone (mail: GoDaddy MX + `secureserver*._domainkey` DKIM + SPF + DMARC; Amazon SES/Resend on `send` + `resend._domainkey`; Google site verification). **Every record is grey "DNS only" except the bare domain** — a proxied DKIM CNAME breaks mail signing, and Railway issues its own certs. `api` = CNAME → `rm336p0v.up.railway.app`, `www` = CNAME → `veapkzds.up.railway.app`, each with its `_railway-verify.<sub>` TXT (**single** `railway-verify=` prefix — a doubled one blocked cert issuance 2026-06-03). A Railway custom-domain cert needs the TXT verified, or Railway serves `*.up.railway.app` → TLS name mismatch → curl 000.
- **Bare `himyro.com` never reaches Railway.** Its record is proxied (orange) and the Redirect Rule "Bare domain to www" sends `https://himyro.com/*` → `https://www.himyro.com/${1}` with a **308** (POST stays POST), query string kept; "Always Use HTTPS" turns http into https first; SSL mode **Full** (Railway's guide: Strict breaks). Railway could not certify the bare domain unproxied (2026-12-02, 40 min stuck "validating ownership"), so its Railway custom domain was removed. Login emails, partner SSO links, the Chrome extension and AI-door links that use `himyro.com/...` all land on the same path on `www` (checked 2026-12-02). Prod `APP_BASE_URL` = `https://www.himyro.com`, the canonical host.
- **Railway mgmt = MCP** (`mcp__railway__*`). Pass **snake_case `service_id`** or reads default to the linked service. `remove_service` confirm-boolean is broken via MCP → final service deletion needs a dashboard click.
- **Cutover runbook:** fix DNS → wait cert green (`curl api.himyro.com/health` = 200, not 000) → THEN flip the frontend's Railway variables + redeploy → verify → only then touch the old service. Flipping the frontend before the cert is live = outage.
- **LLM chain:** no single chain — each call picks a lane in `backend/app/services/llm_provider.py` (`get_*_provider`), and each lane is an ordered fallback: OpenRouter tiers → Groq `openai/gpt-oss-120b` → Gemini `gemini-2.0-flash-lite` where the lane allows it. Background work leads with free tiers; anything a person waits on is paid-first; judgment lanes are strong-only and leave out the cheap tiers and Gemini. Groq retired `llama-3.3-70b-versatile`; the fallback moved to `gpt-oss-120b` in `b22c0f4b` (2026-10-14). Models are listed in code, not here.

---

## RAZORPAY — Apply Pack and Settlement (ENG2/ENG3)

Plain orders only; the monthly subscription and `RAZORPAY_ENGAGEMENT_PLAN_ID` /
`ENGAGEMENT_SALES_ENABLED` are gone (#56 S5, 2026-11-23).

- `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` on **both** Railway backends (test-mode
  pair on dev). Missing = every product reads `not_configured` in
  `/api/catalogue` and no buy button renders. `myro-web-prod`'s `NEXT_PUBLIC_RAZORPAY_KEY_ID`
  matches the prod backend's key.
- `RAZORPAY_WEBHOOK_SECRET`, with the dashboard webhook firing
  `payment.captured` and `payment.failed` to `/api/razorpay/webhook`.
- `HUMAN_CHECK_REVIEWER_NAME`, `HUMAN_CHECK_REVIEWER_EMAIL` — the name is on every
  delivered check (claim answers 503 without it); the email gets the
  `/admin/checks?id=` link when a check is queued.
- `JOB_SWITCH_ADMIN_TOKEN` — the one admin token (`X-Myro-Admin-Token`) for the
  reviewer desk and every admin route. Named for history; allowed through CORS.

---

## GOOGLE ONE TAP (FedCM) — code shipped, **config applied 2026-09-05**

**Done, and where it lives:** Google Cloud project **`myro-495307` ("Myro")**,
OAuth client **"Myro Web (One Tap)"** — a SECOND web client, created so the
live-login credential ("HiMyro Web") was never edited. Its ID is in Supabase →
Auth → Providers → Google → **Client IDs** (comma-separated, appended after the
existing one), and on Railway `myro-web-prod` as `NEXT_PUBLIC_GOOGLE_CLIENT_ID`. Authorized JS origins: `https://himyro.com`,
`https://www.himyro.com`, `http://localhost:3000`, `http://127.0.0.1:3000`
(the loopback pair is for local dev — `127.0.0.1` has its own localStorage, so
it is the one origin where a signed-in developer can still see the prompt).
The consent screen is **In production / External**, so no test-user gate.

**Still owed:** the prompt has never rendered for a real Google account: Google warns settings
take "5 minutes to a few hours" to take effect, and a fresh client is silent
until then.

⚠️ **`Skip nonce checks` is ON in the Supabase Google provider.** It accepts an
ID token bearing any nonce. The One Tap code sends a real hashed/raw nonce pair
and does not need it — but it was on before this work and nothing here changed
it, because other clients (iOS) may rely on it.

### The original four steps, for reference

The account-chooser prompt (the dark popup listing Google accounts, the thing
Vercel shows) is built and **inert**: with no `NEXT_PUBLIC_GOOGLE_CLIENT_ID`
the script never loads, the CSP is never widened, and the three auth surfaces
— `/login`, `/signup` and the sign-in modal the public pages open — render
exactly as they do today. Four steps turn it on, and only Shivam can do the
first three.

1. **Google Cloud console → Credentials**, in the SAME project as the Google
   provider Supabase already uses (its client ID is on the Supabase provider
   page — the project it belongs to is the right one). Either add origins to
   that existing **Web application** client, or create a new one
   (**Create credentials → OAuth client ID → Web application**). The consent
   screen must already be configured and **published** — while it is in Testing
   only listed test users ever see the prompt. Authorized JavaScript origins
   (no wildcards allowed):
   `https://himyro.com`, `https://www.himyro.com`, `http://localhost:3000`, plus
   any stable preview domain worth prompting on. No redirect URI is needed —
   One Tap returns the ID token in-page.
2. **Supabase → Authentication → Providers → Google → "Authorized Client IDs"**
   must list that web client ID. The One Tap path is `signInWithIdToken`, which
   validates the token's `aud` against this list — the existing OAuth redirect
   flow does not use it, so it is easy to miss.
3. **Railway `myro-web-prod` → variable `NEXT_PUBLIC_GOOGLE_CLIENT_ID`**, then redeploy.
   `NEXT_PUBLIC_*` is baked at BUILD time — setting the variable without a
   redeploy changes nothing.
4. Nothing else. The CSP widens from the same variable
   (`middleware.ts` → `buildContentSecurityPolicy({ googleOneTap })`), adding
   only the four path-scoped `accounts.google.com/gsi/*` sources.

**Verify:** open `/login` in a Chrome that is signed into Google, in a normal
(not incognito) window. The prompt appears top-right; choosing an account lands
you signed-in via `/auth/callback` — the same finisher the redirect flow uses.

**Do not read absence of the prompt as a broken build.** Google applies an
exponential cooldown after a visitor dismisses One Tap (silenced for hours
after three dismissals), it never shows to a browser with no Google session,
and the code deliberately skips it for anyone already signed in and inside
in-app webviews, where FedCM does not run.

---
