# Myro career agent

Two things for a person looking for a job, both on live Myro data:

1. **Today** — one interview question a day, from a job they actually saved. They answer, get four
   marks and one fix, and it comes back when it is due. This is the reason to return.
2. **Ask** — a question about a job, their CV, their prep, the market or Myro itself, answered from
   what was looked up, with 2–3 core-loop action options (tailor CV, apply, skill quizzes, interview
   rehearsal, run search, or confirmed edits) so the person always sees what to do next.

Why it is built this way: [docs/adr](docs/adr). The words we use: [CONTEXT.md](CONTEXT.md).
Spec it grew from: `../specs/ARCHITECTURE_MYRO_CAREER_AGENT.md` (#79).

## Try it

```bash
.venv/bin/python dev.py
```

Open http://localhost:8787. It signs in as the QA account. First time on a new machine:

```bash
python3.11 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```

## How it fits together

```text
page or Myro's website ── person's own login ──> server.py
                                                   ├─ coach.py ── Today and marking
                                                   │    └─ journal.py  marks and dates, never answers
                                                   ├─ agent.py ── Ask: look up, then say it
                                                   │    └─ desk.py     lookups, core-loop options, honesty check
                                                   ├─ myro.py  ──────> api.himyro.com, as that person
                                                   └─ model.py ──────> the language model
```

| To change | Go to |
|---|---|
| Which question comes next, when it returns, when ₹199 is offered | `coach.py` |
| What the agent can look up, core-loop next steps, or action buttons | `desk.py` |
| What counts as "I got rejected", "interview on Friday", "sales roles instead" | `intent.py` |
| What it says about Myro's features and prices | `about_myro.md` (pack prices are read live) |
| How it sounds | `voice.py` |
| How Myro's data is read or trimmed | `myro.py` |

## Before every commit

```bash
.venv/bin/ruff check . && .venv/bin/pytest -q
```

When marking or its prompt changes, also run the live check (about 12 model calls):

```bash
PYTHONPATH=src .venv/bin/python -m evals.marking
```

## Before real users

- [x] Hosting: Railway service `career-agent`, in Myro's project (auto-deploys from `main`, root `/career-agent`).
- [x] The journal is on a volume (`/data`). One instance only while it is SQLite.
- [x] A daily limit per person: 30 answers and questions (`AGENT_DAILY_USES`).
- [x] A door in Myro: the Myro Mentor button, top right on every page (a tab on phones). It opens
      one panel with Today and Ask. Myro draws it only when `NEXT_PUBLIC_MENTOR_URL` is set on
      `myro-web-prod`.
- [x] Its own OpenRouter key (`OPEN_ROUTER_BOT_KEY`), with a monthly spending limit.
- [x] `evals.marking` passing on the live models: 6 of 6, 2026-12-24. The backup model alone still falls
      for an answer that asks for full marks.
- [ ] An email on the day a question is waiting. The dot reaches only people already in Myro.
