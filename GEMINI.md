# MYRO — Gemini

**Read [CLAUDE.md](CLAUDE.md). It is the cockpit for every agent, Gemini included.**
One cockpit, never two copies: `AGENTS.md` is the same pointer for Codex.

## Status comes from the repo, never from a list in chat

A list pasted into a prompt is a snapshot and goes stale. Before any task:

1. Read the task's row in [BACKLOG.md](BACKLOG.md) and the spec it names.
2. Run `git log --oneline -15`.
3. Verify in code before building.

If a chat list disagrees with the repo, the list is stale. Say so, trust the repo,
and do not build from the list. An item the list names that BACKLOG does not: reproduce
it first, write the numbers into a new BACKLOG row, and let Shivam pick it.

## Where Gemini sessions follow the cockpit

- **Push & migrations follow [CLAUDE.md](CLAUDE.md) directly:** on Shivam's account,
  standing approval applies — when all six gates pass, `git add` only your own files,
  commit with [BACKLOG.md](BACKLOG.md) updated, and push to `main` (and apply
  additive, reversible Supabase migrations before pushing code that reads them;
  destructive migrations still need Shivam). On an intern session, work on
  `intern/<topic>`, open a PR, never push `main`, and never apply migrations.
- **BACKLOG.md moves in the same commit as the code.** Update the item's row, and its
  chunk row in the spec. A commit without BACKLOG.md is not done. Closed work also
  leaves `CLAUDE.md` and gets one line in `ARCHIVE.md`. Absolute dates only.
- **Shared DB:** dev and prod share one database; test only with the QA account.
- **Skills** live in `.agents/skills/<name>/SKILL.md` (and `~/.agents/skills/` for
  global skills like `graphify`), plus Antigravity custom skills (`list_skills` /
  `lookup_skill`); Claude-only skills in `.claude/skills/` are gitignored and may
  be missing from your checkout (if so, work from [specs/ANTI_SLOP.md](specs/ANTI_SLOP.md)).
  **Activate `improve-codebase-architecture` BEFORE fixing issues, implementing
  features, refactoring, or merging PRs** — deepen existing [CONTEXT.md](CONTEXT.md)
  seams instead of adding shallow wrappers or duplicate seams doing the same work,
  delete displaced dead code in the same commit, and test at the interface
  ([ADR-0028](docs/adr/0028-interface-testing-and-module-depth.md)). Also read
  `frontend-design` / `baseline-ui` before UI, `tdd` before logic, `read-path-perf`
  before a backend read path, `grill-me` when a trade-off is unclear. Claude Code
  slash commands (`/review`, `/security-review`) do not exist for you.
- **Finish every task with:** what changed · `git show --stat HEAD` · the six gate
  results verbatim · which BACKLOG and spec rows you touched · what is still open
  and who owns it.
