"""The desk one answer is worked out on: what was looked up, and what may be said from it.

A turn gets one Desk. The model asks it for things (`do`); it returns text for the model,
keeps everything it handed over, and collects the Cards worth showing. Because the evidence
lives here, so do the two honesty rules (ADR 0002): a Card may only name something looked up
this turn, and `untrue` finds numbers and deeds that came from nowhere.

Buttons follow what the person said (`intent`), about the job they meant. `hear` settles both
before the model writes a word, so the sentence and the button under it cannot disagree.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from importlib import resources
from typing import Any
from urllib.parse import quote, urlencode

from career_agent.intent import heard
from career_agent.model import ToolCall
from career_agent.myro import Myro, MyroError

MAX_LOOKUPS = 8
MAX_CARDS = 3

ABOUT_MYRO = resources.files("career_agent").joinpath("about_myro.md").read_text()


@dataclass(frozen=True)
class Lookup:
    about: str
    #: What the person sees while it runs.
    doing: str
    run: Callable[[Myro, dict[str, Any]], Awaitable[Any]]
    #: Argument name -> what it is. Every argument is required text.
    args: dict[str, str] = field(default_factory=dict)


async def _about_myro(myro: Myro, _: dict[str, Any]) -> Any:
    packs, coins = await asyncio.gather(myro.packs(), myro.balance())
    return {"how_myro_works": ABOUT_MYRO, "packs_on_sale_now": packs, "their_coins": coins}


async def _search_jobs(myro: Myro, args: dict[str, Any]) -> Any:
    words, company = ("" if args[k].strip().lower() == "any" else args[k].strip() for k in ("words", "company"))
    if not (words or company):
        return "Say which role, city or company to look for."
    return await myro.search(words, company)


LOOKUPS: dict[str, Lookup] = {
    "my_cv": Lookup("Their main CV: roles, bullets, projects, education, skills.", "Reading your CV",
                    lambda m, a: m.cv()),
    "my_list": Lookup("The jobs Myro picked for them, best first, with the reason.", "Opening your list",
                      lambda m, a: m.picks()),
    "search_jobs": Lookup("Live jobs matching a role, company or city, from every company Myro tracks.",
                          "Searching live jobs", _search_jobs,
                          {"words": "Job title, plus a city if they named one: 'product manager Mumbai'. "
                                    "Words are matched to titles, so leave out 'MNC', 'jobs', 'remote-friendly'. "
                                    "Results mix multinationals and Indian companies: do not call one the "
                                    "other. 'any' when they only named a company.",
                           "company": "The company they named: 'Morgan Stanley'. Only its jobs come back. 'any' when "
                                      "they named none."}),
    "read_job": Lookup("One job in full: still open, description, their skill levels against it.",
                       "Reading the job", lambda m, a: m.job(a["job_id"]),
                       {"job_id": "A job_id from another lookup"}),
    "job_requirements": Lookup("What one job asks for, and which of their stories answers each point.",
                               "Checking what it asks", lambda m, a: m.requirements(a["job_id"]),
                               {"job_id": "A job_id from their rooms or list"}),
    "my_rooms": Lookup("Every job they are preparing for, with skill levels held and asked.",
                       "Opening your prep", lambda m, a: m.rooms()),
    "my_tracks": Lookup("Their active job searches (tracks) and whether they can open another.",
                        "Checking your searches", lambda m, a: m.tracks()),
    "my_following": Lookup("Companies they currently follow.",
                           "Checking companies you follow", lambda m, a: m.following()),
    "role_skills": Lookup("The skills live jobs for their target role ask for, and where they stand.",
                          "Reading your target role", lambda m, a: m.role_skills()),
    "city_demand": Lookup("The skills live jobs in one Indian city ask for, last 30 days.",
                          "Checking the market", lambda m, a: m.demand(a["city"]),
                          {"city": "City name, e.g. Bengaluru"}),
    "about_myro": Lookup("How Myro works: every feature, where it is, what it costs, their coins.",
                         "Checking Myro", _about_myro),
}

PAGES: dict[str, tuple[str, str]] = {
    "onboarding": ("Upload your CV", "/onboarding"),
    "jobs": ("Open Jobs", "/market"),
    "saved": ("Open Collections", "/collections"),
    "cv": ("Open your CV", "/cv"),
    "stories": ("Add your stories", "/cv?view=stories"),
    "tailor_cv": ("Tailor CV for {company}", "/cv?jobId={job_id_q}"),
    "prep_room": ("Open {company} prep", "/preparations/{job_id_q}"),
    "prep_evidence": ("Add evidence ({company})", "/preparations/{job_id_q}?step=1"),
    "prep_rehearse": ("Rehearse ({company})", "/preparations/{job_id_q}?step=3"),
    "prep_brief": ("Get {company} brief", "/preparations/{job_id_q}?step=4"),
    "role_prep": ("Practise for your role", "/preparations/role"),
    "packs": ("See the packs", "/apply-pack"),
    "coins": ("Open Coins", "/coins"),
    "extension": ("Get the extension", "https://chromewebstore.google.com/detail/paofacokffpipcpljelckndgghkddoph"),
}

_SENIORITIES = frozenset({"intern", "entry", "mid", "senior", "lead", "executive"})
_WORK_MODES = frozenset({"remote", "hybrid", "onsite"})
_TRACK_ACTIONS = frozenset({"open", "rename", "close"})
_CLOSED_CONFIDENCE = frozenset({"closed", "likely_closed"})
#: Where a job can be moved from chat, and what its button says.
_STAGES = {"applied": "applied", "interviewing": "interviewing", "rejected": "rejected", "offer": "offer", "ghosted": "no reply"}
_FIND_NEXT = {"kind": "open", "title": "Find next job", "href": "/market"}
_OPEN_JOBS = {"kind": "open", "title": "Open Jobs", "href": "/market"}
_RUN_SEARCH = {"kind": "run_search", "title": "Review & run search"}

_SUGGEST = {
    "type": "function",
    "function": {
        "name": "suggest",
        "description": (
            "Show one action button under your answer (call 2 to 3 times to give real options, primary move first). "
            "Nothing happens until they tap it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": [
                        "apply_job",
                        "save_job",
                        "set_stage",
                        "follow_company",
                        "remember",
                        "skill_quiz",
                        "practise",
                        "open",
                        "run_search",
                        "update_targets",
                        "manage_track",
                        "edit_master_cv",
                    ],
                    "description": (
                        "apply_job = open the company apply page (or Myro hosted apply) and track submission; "
                        "set_stage = record where one of their jobs now stands; "
                        "skill_quiz = open a Step 2 skill quiz/drill for a drillable skill gap; "
                        "practise = answer an interview question here, now (Step 3 rehearsal); "
                        "run_search = open Myro Search to review and run; "
                        "open = navigate to a Myro page (tailor_cv, prep_room, prep_evidence, prep_rehearse, prep_brief, jobs, cv, onboarding, packs); "
                        "update_targets / manage_track / edit_master_cv = save a confirmed change via Myro"
                    ),
                },
                "title": {"type": "string", "description": "Short button label for update_targets, manage_track, or edit_master_cv"},
                "stage": {"type": "string", "enum": list(_STAGES), "description": "For set_stage"},
                "job_id": {"type": "string", "description": "For apply_job, save_job, set_stage, skill_quiz, practise, tailor_cv, prep_room, prep_evidence, prep_rehearse, prep_brief"},
                "skill": {"type": "string", "description": "For skill_quiz: a drillable skill from their room or role_skills"},
                "company": {"type": "string", "description": "For follow_company"},
                "fact": {"type": "string", "description": "For remember: their words, one sentence"},
                "page": {"type": "string", "enum": list(PAGES), "description": "For open"},
                "payload": {
                    "type": "object",
                    "description": (
                        "For update_targets: {add_roles?, remove_roles?, locations?, seniority?, work_mode?, deal_breakers?}. "
                        "For manage_track: {action: open|rename|close, track_id?, label?, role_titles?}. "
                        "For edit_master_cv (read my_cv first): {summary?, skills_line?, add_role?, role_update?, bullet_edit?, story_context?}."
                    ),
                },
            },
            "required": ["kind"],
        },
    },
}


def tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": lookup.about,
                "parameters": {
                    "type": "object",
                    "properties": {k: {"type": "string", "description": v} for k, v in lookup.args.items()},
                    "required": list(lookup.args),
                },
            },
        }
        for name, lookup in LOOKUPS.items()
    ] + [_SUGGEST]


class Desk:
    def __init__(
        self,
        myro: Myro,
        said: str,
        *,
        latest_user: str = "",
        recent_turns: list[str] | None = None,
        said_before: list[str] | None = None,
        on_screen_job_id: str | None = None,
        today: date | None = None,
    ) -> None:
        self._myro = myro
        self._evidence = [said]
        self._latest_user = latest_user
        self._recent_turns = list(recent_turns or [])
        self._catch_up_open = any(heard(turn, date.min).catch_up for turn in said_before or [])
        self._on_screen = on_screen_job_id
        self.heard = heard(latest_user, today or date.today())
        self._jobs: dict[str, dict[str, Any]] = {}
        self._rooms: list[dict[str, Any]] = []
        self._them: dict[str, Any] = {}
        self._role_skills: list[dict[str, Any]] = []
        self._companies: dict[str, str] = {}
        self._track_ids: set[int] = set()
        self._lookups: list[str] = []
        self._already: set[str] = set()
        self.cards: list[dict[str, Any]] = []

    def set_context(self, them: Any, rooms: Any) -> None:
        """Register the user's current profile and live rooms so next-step options share one truth."""
        if isinstance(them, dict):
            self._them = them
        if isinstance(rooms, list):
            self._rooms = [r for r in rooms if isinstance(r, dict) and r.get("job_id")]
            self.already_theirs([str(r["job_id"]) for r in self._rooms])
            for room in self._rooms:
                self._remember_names(room)

    def note(self, found: Any) -> str:
        """Put something on the desk. Returns it as the text a model reads (raw apply URLs withheld)."""
        self._remember_names(found)
        visible = _strip_urls(found)
        text = visible if isinstance(visible, str) else json.dumps(visible, ensure_ascii=False, default=str)
        self._evidence.append(text)
        return text

    async def do(self, call: ToolCall) -> str:
        if call.name == "suggest":
            return self._suggest(call.args)
        lookup = LOOKUPS.get(call.name)
        if lookup is None:
            return "No such lookup."
        missing = [k for k in lookup.args if not str(call.args.get(k) or "").strip()]
        if missing:
            return f"Needs: {', '.join(missing)}."
        if len(self._lookups) >= MAX_LOOKUPS:
            return "No more lookups. Answer from what you have, and say what you could not check."
        self._lookups.append(call.name)
        try:
            got = await lookup.run(self._myro, {k: str(v) for k, v in call.args.items()})
            if call.name == "role_skills" and isinstance(got, dict) and isinstance(got.get("skills"), list):
                self._role_skills = [s for s in got["skills"] if isinstance(s, dict)]
            return self.note(got)
        except MyroError as exc:
            if exc.status == 401:
                raise
            return f"Could not look this up ({exc.say}). Tell them you could not check it."

    # ── cards ────────────────────────────────────────────────────────────────

    def hear(self) -> str:
        """Act on what they just said, before anything is written: show the button for it, and
        return what the model should know. Empty when they gave no news."""
        stage = self.heard.stage
        if not stage:
            return ""
        meant = self._jobs_meant("")
        cards = [c for job in meant if (c := self._stage_card(job, stage))]
        if not meant:
            return (
                f"They just said a job is now: {_STAGES[stage]}. It is not one of the jobs they saved in Myro. "
                "Acknowledge it in one line, then help with that."
            )
        if not cards:
            return f"They said {meant[0]['company']} is {_STAGES[stage]}. Myro already has that. Move on to what helps now."
        self.cards = cards[:MAX_CARDS]
        which = " and ".join(f"{j['title']} at {j['company']}" for j in meant[:MAX_CARDS])
        ask = "They have more than one job there: say the buttons ask which one it was. " if len(meant) > 1 else ""
        after = {
            "rejected": "One kind line. Never suggest that job again. Point to the next one.",
            "offer": "Congratulate them in one line. Do not suggest applying or preparing for that job.",
            "interviewing": "Say what to do first for this interview, from what that job asks for.",
            "applied": "One good line. Then the first thing to prepare for that job.",
        }.get(stage, "")
        return (
            f"They just said a job is now: {_STAGES[stage]} ({which}"
            f"{f', interview on {self.heard.on.isoformat()}' if self.heard.on else ''}). "
            f"The button that records it is showing and speaks for itself: do not mention recording, saving or "
            f"setting anything. {ask}{after}"
        )

    @property
    def catching_up(self) -> bool:
        """They asked to catch their CV up, now or a few messages ago, and are still on it."""
        if self.heard.catch_up:
            return True
        moved_on = (
            self.heard.stage or self.heard.new_search or self._latest_user.rstrip().endswith("?")
            or _APPLY_WORD.search(self._latest_user) or _SEARCH_INTENT.search(self._latest_user)
        )
        return self._catch_up_open and not moved_on

    def buttons(self, reply: str) -> list[dict[str, Any]]:
        """2–3 core-loop options under every answer, the one that fits what they said first."""
        # A note, a follow or a second search stands alone: a prep step beside it is noise.
        alone = any(c["kind"] in ("remember", "follow_company", "manage_track") for c in self.cards)
        ours = [] if alone else self._options(reply)
        options = [*self.cards, *ours]
        # What they asked for in so many words outranks what the model thought of.
        if _DIRECT_APPLY.search(self._latest_user) and any(c["kind"] == "apply_job" for c in ours):
            options = [c for c in [*ours, *self.cards] if c["kind"] != "practise"]
        elif _QUIZ_INTENT.search(self._latest_user):
            options = sorted(options, key=lambda c: "step=2&skill=" not in str(c.get("href") or ""))
        if any(c["kind"] == "update_targets" for c in self.cards):
            options = [*self.cards, _RUN_SEARCH]
        if self.heard.stage in ("applied", "rejected", "offer"):
            done = {r["job_id"] for r in self._jobs_meant("")}
            options = [c for c in options if c["kind"] != "apply_job" or c["job_id"] not in done]
        return _mark_primary(_dedupe_cards(options)[:MAX_CARDS])

    def _options(self, reply: str) -> list[dict[str, Any]]:
        latest = self._latest_user
        meant = self._jobs_meant(reply)
        job = meant[0] if meant else None
        wants_direct_apply = bool(_DIRECT_APPLY.search(latest))
        wants_apply = wants_direct_apply or (
            bool(_APPLY_WORD.search(latest)) and not _NOT_APPLY_INTENT.search(latest)
        )
        wants_quiz = bool(_QUIZ_INTENT.search(latest))
        wants_practise = bool(_PRACTISE_INTENT.search(latest))

        # 1. News about a job. The button that records it is already first.
        if self.heard.stage == "rejected":
            waiting = next((r for r in self._rooms if r not in meant and r.get("stage") == "saved"), None)
            return [*(self._room_options(waiting)[:1] if waiting else []), _FIND_NEXT, _RUN_SEARCH]
        if self.heard.stage == "offer":
            return [{"kind": "open", "title": "Open Collections", "href": "/collections"}]
        if self.heard.stage == "interviewing":
            if job and len(meant) == 1:
                brief = self._page("prep_brief", job)
                return [{"kind": "practise", "title": "Practise a question", "job_id": job["job_id"]}, *brief]
            return [{"kind": "practise", "title": "Practise a question"}, _OPEN_JOBS]

        # 2. What to look for.
        if self.heard.new_search:
            return [_RUN_SEARCH, _OPEN_JOBS]

        # 3. Their CV itself.
        if self.catching_up:
            return [*self._page("cv"), *self._page("stories")]
        if self.heard.cv and not wants_apply:
            room = next((r for r in meant if r.get("stage") == "saved"), None)
            return [*self._page("cv"), *(self._page("tailor_cv", room) if room else []), *self._page("stories")]

        # 4. A new job they were just told about: Job Card options (Save, Tailor, Apply).
        named = self._fresh_named(reply)
        if len(named) > 1 and wants_apply and all(_says(latest, str(j.get("company") or "")) for j in named):
            return [{**c, "title": f"Apply: {_short(j)}"} for j in named if (c := self._apply_card(j))]
        if fresh := next(iter(named), None):
            save = self._card({"kind": "save_job", "job_id": fresh["job_id"]})
            moves = [save, *self._page("tailor_cv", fresh), self._apply_card(fresh)]
            # Apply leads only for a job they named, never for the nearest thing a search found.
            if wants_apply and (_says(latest, str(fresh.get("company") or "")) or _names(latest.lower(), fresh)):
                moves = [moves[-1], *moves[:-1]]
            return [m for m in moves if isinstance(m, dict)]

        # 5. Price, or how Myro works.
        if "about_myro" in self._lookups:
            return [*self._page("packs"), *self._page("coins")]

        if _SEARCH_INTENT.search(latest) and not job:
            return [_RUN_SEARCH, _OPEN_JOBS]

        if at := self._searched_company():
            return [at, _OPEN_JOBS] if not job else [at, *self._room_options(job)]

        # 6. A job of theirs. Two at one company that cannot be told apart: one button each.
        if len(meant) > 1 and wants_apply:
            return [c for r in meant if (c := self._apply_card(r))]
        if job:
            if _PREPARE.search(latest) and job.get("stage") == "saved":
                job = {**job, "stage": "interviewing"}  # They asked how to get ready, not how to apply.
            if self.heard.stage == "applied":
                job = {**job, "stage": "applied"}  # They say so. Applying again is not the next step.
            return self._room_options(
                job, wants_direct_apply=wants_direct_apply, wants_quiz=wants_quiz, wants_practise=wants_practise
            )
        if wants_apply:  # They named a job Myro does not have for them. Never point at another one.
            return [_OPEN_JOBS, _RUN_SEARCH]

        if "search_jobs" in self._lookups:
            return [_OPEN_JOBS, _RUN_SEARCH]

        # 7. Nothing in particular: the next step on the loop, the same one the model was told.
        hottest = (
            self._room_options(
                self._rooms[0], wants_direct_apply=False, wants_quiz=wants_quiz, wants_practise=wants_practise
            )
            if self._rooms
            else []
        )
        if self._them and not (self._them.get("has_cv") and self._them.get("target_roles")):
            return [*self._early_loop_options(wants_quiz=wants_quiz)[:1], *hottest, *self._early_loop_options(wants_quiz=wants_quiz)[1:]]
        return hottest or self._early_loop_options(wants_quiz=wants_quiz)

    def already_theirs(self, job_ids: list[str]) -> None:
        """Jobs they have saved or applied to: never offered to be saved again."""
        self._already.update(job_ids)

    def offer(self, args: dict[str, Any]) -> dict[str, Any] | None:
        """Show a card ourselves, under the same rules as one the model asks for."""
        card = self._card(args)
        if not isinstance(card, dict):
            return None
        self.cards.append(card)
        return card

    def _suggest(self, args: dict[str, Any]) -> str:
        if len(self.cards) >= MAX_CARDS:
            return "Enough buttons."
        card = self._card(args)
        if isinstance(card, str):
            return card
        if card not in self.cards:
            self.cards.append(card)
        return "The button is showing. It has not been pressed: do not say it is done."

    def _card(self, args: dict[str, Any]) -> dict[str, Any] | str:
        kind = args.get("kind")
        job_id = str(args.get("job_id") or "")
        job = self._jobs.get(job_id)
        if kind == "practise":
            card: dict[str, Any] = {"kind": "practise", "title": "Practise a question"}
            if job:
                card["job_id"] = job["job_id"]
            return card
        if kind == "run_search":
            return {"kind": kind, "title": "Review & run search"}
        if kind == "apply_job":
            if not job:
                return "Look the job up first, and use its job_id."
            if job.get("listing_confidence") in _CLOSED_CONFIDENCE:
                return "That listing looks closed. Suggest Open Jobs or Review & run search instead."
            apply_card = self._apply_card(job)
            return apply_card if apply_card else "No apply link is on file for this job."
        if kind == "skill_quiz":
            return self._skill_quiz_card(job, str(args.get("skill") or "").strip())
        if kind == "remember":
            fact = " ".join(str(args.get("fact") or "").split())[:300]
            return {"kind": kind, "title": f"Remember: {fact}", "fact": fact} if fact else "Needs a fact."
        if kind == "follow_company":
            name = self._companies.get(str(args.get("company") or "").strip().lower())
            if not name:
                return "Look the company up first."
            return {"kind": kind, "title": f"Follow {name}", "company": name}
        if kind == "save_job":
            if not job:
                return "Look the job up first, and use its job_id."
            title = f"Save {job['title']}, {job['company']}"
            return {"kind": kind, "title": title, "job_id": job["job_id"]}
        if kind == "open":
            page = str(args.get("page") or "")
            title, href = PAGES.get(page, ("", ""))
            if not href:
                return f"Pages: {', '.join(PAGES)}."
            if "{job_id_q}" in href and not job:
                return "Look the job up first, and use its job_id."
            fmt = {
                **(job or {}),
                "company": self._called(job) if job else "",
                "job_id_q": quote(job["job_id"], safe="") if job else "",
            }
            if page == "tailor_cv" and job and job.get("has_tailored_cv"):
                label = f"Open {self._called(job)} CV" if job.get("company") else "Open tailored CV"
            else:
                label = title.format(**fmt)
            return {"kind": kind, "title": label, "href": href.format(**fmt)}
        if kind == "set_stage":
            stage = str(args.get("stage") or "")
            if stage not in _STAGES:
                return f"Stages: {', '.join(_STAGES)}."
            if not job or job["job_id"] not in self._already:
                return "That is not one of their saved or applied jobs."
            return self._stage_card(job, stage) or "Myro already has that."
        if kind == "update_targets":
            return self._update_targets_card(args)
        if kind == "manage_track":
            return self._manage_track_card(args)
        if kind == "edit_master_cv":
            return self._edit_master_cv_card(args)
        return "No such button."

    def _page(self, page: str, job: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        card = self._card({"kind": "open", "page": page, "job_id": job["job_id"] if job else ""})
        return [card] if isinstance(card, dict) else []

    def _called(self, job: dict[str, Any]) -> str:
        """What a button calls a job: its company, and its title too when they have two there."""
        company = str(job.get("company") or "").strip()
        same = {r["job_id"] for r in self._rooms if str(r.get("company") or "").strip().lower() == company.lower()}
        if not company or len(same | {job["job_id"]}) < 2:
            return company
        return f"{company}: {re.split(r' [-–|] |[,(_]', str(job.get('title') or ''))[0].strip()[:44]}"

    def _stage_card(self, job: dict[str, Any], stage: str) -> dict[str, Any] | None:
        """The button that records where a job stands. None when Myro already has it."""
        on = self.heard.on if stage == "interviewing" else None
        if job.get("stage") == stage and (on is None or job.get("interview_on") == on.isoformat()):
            return None
        if stage == "applied" and job.get("stage") == "interviewing":
            return None
        called = self._called(job)
        title = f"Save interview: {called}, {on:%a} {on.day} {on:%b}" if on else f"Mark {called} {_STAGES[stage]}"
        return {
            "kind": "set_stage", "title": title, "job_id": str(job["job_id"]), "stage": stage,
            "on": on.isoformat() if on else None,
        }

    def _apply_card(self, job: dict[str, Any]) -> dict[str, Any] | None:
        if not can_apply_job(job):
            return None
        company = self._called(job)
        venue = job.get("listing_venue")
        url = _safe_http_url(job.get("source_url"))
        if venue == "myro":
            title = f"Apply at {company}" if company else "Apply here"
        elif url:
            title = f"Apply at {company}" if company else "Apply now"
        elif company:
            title = f"Find {company} opening"
        else:
            return None
        return {
            "kind": "apply_job",
            "title": title,
            "job_id": str(job["job_id"]),
            "job_title": str(job.get("title") or ""),
            "company": str(job.get("company") or "").strip() or None,
            "source_url": url,
            "listing_venue": venue if venue in ("career_page", "myro") else None,
            "listing_confidence": job.get("listing_confidence"),
        }

    def _skill_quiz_card(self, job: dict[str, Any] | None, requested: str) -> dict[str, Any] | str:
        pool = list(job.get("skills") or []) if job else []
        if not pool:
            pool = list(self._role_skills)
        if not pool and self._rooms:
            pool = list(self._rooms[0].get("skills") or [])
            job = self._rooms[0]
        picked = _pick_skill_quiz(pool, requested)
        if picked is None:
            return "No drillable skill gap was looked up for that job yet. Look up my_rooms, read_job, or role_skills first."
        job_id = str(job["job_id"]) if job and job.get("job_id") in self._already else None
        return _quiz_open_card(picked, job_id)

    def _quiz_card_for(self, room: dict[str, Any] | None) -> dict[str, Any] | None:
        if room:
            quiz = top_skill_quiz(room.get("skills") or [])
            if quiz:
                return _quiz_open_card(quiz, str(room["job_id"]))
        if self._role_skills:
            quiz = top_skill_quiz(self._role_skills)
            if quiz:
                return _quiz_open_card(quiz, None)
        return None

    def _fresh_named(self, reply: str) -> list[dict[str, Any]]:
        """Jobs looked up this turn, not theirs yet, that the answer names, in its order. The company
        may be said once above a list, or only by them."""
        fresh = [j for j in self._jobs.values() if j["job_id"] not in self._already]
        about = f"{reply} {self._latest_user}".lower()
        lines = [*reply.lower().splitlines(), self._latest_user.lower()]
        found = {j["job_id"]: j for line in lines for j in fresh if _names(line, j, about)}
        return list(found.values())

    def _searched_company(self) -> dict[str, Any] | None:
        """The page of the one company they asked about, when a search found its jobs."""
        fresh = [j for j in self._jobs.values() if j["job_id"] not in self._already]
        names = {str(j.get("company") or "").strip() for j in fresh}
        if "search_jobs" not in self._lookups or len(names) != 1 or not (name := names.pop()):
            return None
        return {"kind": "open", "title": f"See {name} jobs", "href": f"/companies/{quote(name, safe='')}"}

    def _jobs_meant(self, reply: str) -> list[dict[str, Any]]:
        """Which of their jobs this is about, best first. More than one only when they have several
        at one company and nothing said tells them apart; empty when it is about none in particular.

        Their own words decide. The answer's words only break a tie or fill a silence, because on
        2026-12-24 "the Cloudflare named account role" opened a different Cloudflare job."""
        on_screen = next((r for r in self._rooms if r["job_id"] == self._on_screen), None)
        spoken = _closest(self._latest_user, self._rooms)
        if not spoken and self.heard.this_one and on_screen:
            return [on_screen]
        if len(spoken) > 1:
            if on_screen in spoken:
                return [on_screen]
            told = _first_named(reply, spoken)
            return told if len(told) == 1 else spoken
        if spoken:
            return spoken
        if on_screen:
            return [on_screen]
        if self._names_other_company():
            return []
        if told := _first_named(reply, self._rooms):
            return told[:1]
        for turn in reversed(self._recent_turns):
            if before := _first_named(turn, self._rooms):
                return before[:1]
        return []

    def _names_other_company(self) -> bool:
        """They named a company looked up this turn that none of their jobs is at."""
        theirs = {str(r.get("company") or "").lower() for r in self._rooms}
        said = self._latest_user.lower()
        return any(name not in theirs and _says(said, name) for name in self._companies)

    def _room_options(
        self,
        room: dict[str, Any],
        *,
        wants_direct_apply: bool = False,
        wants_quiz: bool = False,
        wants_practise: bool = False,
    ) -> list[dict[str, Any]]:
        """Mirror `STAGE_MOVE` + `roomMove` (`prep-actions-model.ts`) as 2–3 actionable options."""
        job_id = str(room["job_id"])
        if room.get("listing_confidence") in _CLOSED_CONFIDENCE:
            return [_FIND_NEXT, _RUN_SEARCH]

        tailor = self._card({"kind": "open", "page": "tailor_cv", "job_id": job_id})
        apply_card = self._apply_card(room)
        prep_room = self._card({"kind": "open", "page": "prep_room", "job_id": job_id})
        quiz_card = self._quiz_card_for(room)
        practise = {"kind": "practise", "title": "Practise a question", "job_id": job_id}

        if room.get("stage") == "saved":
            options: list[dict[str, Any]] = []
            if (wants_direct_apply or room.get("has_tailored_cv")) and apply_card:
                options.append(apply_card)
                if isinstance(tailor, dict):
                    options.append(tailor)
            else:
                if isinstance(tailor, dict):
                    options.append(tailor)
                if apply_card:
                    options.append(apply_card)
            if wants_quiz and quiz_card:
                options.insert(0, quiz_card)
            elif wants_practise:
                options.insert(0, practise)
            elif quiz_card:
                options.append(quiz_card)
            elif isinstance(prep_room, dict):
                options.append(prep_room)
            return options

        # Applied or interviewing (or saved with no apply destination) -> 4-step Prep Ladder
        steps = room.get("steps") or [0, 0, 0, 0]
        step_cards: list[tuple[str, dict[str, Any]]] = []
        if len(steps) > 0 and steps[0] != 2:
            ev = self._card({"kind": "open", "page": "prep_evidence", "job_id": job_id})
            if isinstance(ev, dict):
                step_cards.append(("evidence", ev))
        if (len(steps) > 1 and steps[1] != 2) or quiz_card:
            if quiz_card:
                step_cards.append(("quiz", quiz_card))
            elif isinstance(prep_room, dict):
                step_cards.append(("quiz", prep_room))
        if len(steps) > 2 and steps[2] != 2:
            step_cards.append(("practise", practise))
        if len(steps) > 3 and steps[3] != 2:
            brief = self._card({"kind": "open", "page": "prep_brief", "job_id": job_id})
            if isinstance(brief, dict):
                step_cards.append(("brief", brief))

        if not step_cards:
            return [_FIND_NEXT, _RUN_SEARCH, practise]

        if wants_quiz:
            step_cards.sort(key=lambda item: 0 if item[0] == "quiz" else 1)
        elif wants_practise:
            step_cards.sort(key=lambda item: 0 if item[0] == "practise" else 1)

        out = [card for _, card in step_cards]
        if len(out) < 2 and isinstance(prep_room, dict):
            out.append(prep_room)
        if len(out) < 2:
            out.append(_FIND_NEXT)
        return out

    def _early_loop_options(self, *, wants_quiz: bool) -> list[dict[str, Any]]:
        if self._them and not self._them.get("has_cv"):
            return [
                {"kind": "open", "title": "Upload your CV", "href": "/onboarding"},
                {"kind": "open", "title": "Browse live jobs", "href": "/market"},
            ]
        if self._them and not self._them.get("target_roles"):
            return [
                {"kind": "open", "title": "Set target roles", "href": "/onboarding"},
                {"kind": "run_search", "title": "Review & run search"},
                {"kind": "open", "title": "Open Jobs", "href": "/market"},
            ]
        quiz = self._quiz_card_for(None)
        options: list[dict[str, Any]] = [
            {"kind": "open", "title": "Open Jobs", "href": "/market"},
            {"kind": "run_search", "title": "Review & run search"},
        ]
        if quiz:
            options.insert(0, quiz) if wants_quiz else options.append(quiz)
        else:
            options.append({"kind": "practise", "title": "Practise a question"})
        return options

    def _update_targets_card(self, args: dict[str, Any]) -> dict[str, Any] | str:
        raw = args.get("payload") if isinstance(args.get("payload"), dict) else args
        payload: dict[str, Any] = {}
        for key in ("add_roles", "remove_roles", "locations", "deal_breakers"):
            vals = _text_list(raw.get(key))
            if vals:
                payload[key] = vals
        seniority = str(raw.get("seniority") or "").strip().lower()
        if seniority in _SENIORITIES:
            payload["seniority"] = seniority
        work_mode = str(raw.get("work_mode") or "").strip().lower()
        if work_mode in _WORK_MODES:
            payload["work_mode"] = work_mode
        if not payload:
            return "Needs at least one role, location, seniority, work mode, or deal-breaker to update."
        title = _clean_title(args.get("title")) or _targets_title(payload)
        return {"kind": "update_targets", "title": title, "payload": payload}

    def _manage_track_card(self, args: dict[str, Any]) -> dict[str, Any] | str:
        raw = args.get("payload") if isinstance(args.get("payload"), dict) else args
        action = str(raw.get("action") or "").strip().lower()
        if action not in _TRACK_ACTIONS:
            return "Track action must be open, rename, or close."
        label = " ".join(str(raw.get("label") or "").split())[:60] or None
        roles = _text_list(raw.get("role_titles"))
        if action == "open":
            if not label or not roles:
                return "Opening a search needs a label and at least one role."
            payload: dict[str, Any] = {"action": "open", "label": label, "role_titles": roles}
            title = _clean_title(args.get("title")) or f"Open search: {label}"[:90]
            return {"kind": "manage_track", "title": title, "payload": payload}
        track_id = raw.get("track_id")
        if not isinstance(track_id, int) or isinstance(track_id, bool) or track_id not in self._track_ids:
            return "Look up my_tracks first and use an existing track_id."
        if action == "rename":
            if not (label or roles):
                return "Renaming a search needs a new label or role_titles."
            payload = {"action": "rename", "track_id": track_id}
            if label:
                payload["label"] = label
            if roles:
                payload["role_titles"] = roles
            title = _clean_title(args.get("title")) or f"Update search: {label or ', '.join(roles)}"[:90]
            return {"kind": "manage_track", "title": title, "payload": payload}
        title = _clean_title(args.get("title")) or "Close search"
        return {"kind": "manage_track", "title": title, "payload": {"action": "close", "track_id": track_id}}

    def _edit_master_cv_card(self, args: dict[str, Any]) -> dict[str, Any] | str:
        if "my_cv" not in self._lookups:
            return "Read my_cv first before proposing a CV edit."
        raw = args.get("payload") if isinstance(args.get("payload"), dict) else args
        payload: dict[str, Any] = {}
        for key in ("summary", "skills_line"):
            text = str(raw.get(key) or "").strip()
            if text:
                payload[key] = text
        if isinstance(ar := raw.get("add_role"), dict):
            company = str(ar.get("company") or "").strip()
            role = str(ar.get("role") or "").strip()
            dates = str(ar.get("dates") or "").strip()
            if company and role and dates:
                entry: dict[str, Any] = {"company": company, "role": role, "dates": dates}
                if loc := str(ar.get("location") or "").strip():
                    entry["location"] = loc
                if bullets := _text_list(ar.get("bullets"), cap=8):
                    entry["bullets"] = bullets
                payload["add_role"] = entry
        if isinstance(ru := raw.get("role_update"), dict):
            company = str(ru.get("company") or "").strip()
            old_role = str(ru.get("old_role") or "").strip()
            updates = {
                k: str(ru[k]).strip()
                for k in ("new_role", "new_dates", "new_location")
                if isinstance(ru.get(k), str) and ru[k].strip()
            }
            if company and old_role and updates:
                payload["role_update"] = {"company": company, "old_role": old_role, **updates}
        if isinstance(be := raw.get("bullet_edit"), dict):
            company = str(be.get("company") or "").strip()
            role = str(be.get("role") or "").strip()
            new_text = str(be.get("new_text") or "").strip()
            if (company or role) and new_text:
                entry = {"company": company, "role": role, "new_text": new_text}
                if old_text := str(be.get("old_text") or "").strip():
                    entry["old_text"] = old_text
                payload["bullet_edit"] = entry
        if not payload:
            return "Needs a concrete CV change (summary, skills_line, add_role, role_update, or bullet_edit)."
        known = {_plain(n) for n in _NUMBER.findall(" ".join(self._evidence))}
        if made_up := [n for n in _NUMBER.findall(json.dumps(payload, ensure_ascii=False)) if _plain(n) not in known]:
            return f"They never gave: {', '.join(made_up)}. Leave it out, or ask them for the real figure."
        if isinstance(sc := raw.get("story_context"), dict):
            stitle = str(sc.get("title") or "").strip()
            narrative = str(sc.get("narrative") or "").strip()
            if stitle and narrative:
                story: dict[str, Any] = {"title": stitle, "narrative": narrative}
                if result := str(sc.get("result") or "").strip():
                    story["result"] = result
                payload["story_context"] = story
        title = _clean_title(args.get("title")) or _cv_title(payload)
        return {"kind": "edit_master_cv", "title": title, "payload": payload}

    def _remember_names(self, found: Any) -> None:
        if isinstance(found, dict):
            if isinstance(tracks := found.get("tracks"), list):
                for track in tracks:
                    if isinstance(track, dict) and isinstance(track.get("id"), int) and not isinstance(track["id"], bool):
                        self._track_ids.add(track["id"])
            company, job_id = found.get("company"), found.get("job_id")
            if isinstance(company, str) and company:
                self._companies[company.lower()] = company
                if job_id:
                    jid = str(job_id)
                    existing = self._jobs.get(jid) or {}
                    merged: dict[str, Any] = {
                        **existing,
                        "job_id": jid,
                        "title": found.get("title") or existing.get("title") or "this role",
                        "company": company,
                    }
                    for attr in (
                        "stage",
                        "has_tailored_cv",
                        "cv_version",
                        "source_url",
                        "listing_venue",
                        "listing_confidence",
                        "interview_on",
                        "steps",
                        "current_step",
                        "ready_pct",
                    ):
                        if attr in found and found[attr] is not None:
                            merged[attr] = found[attr]
                    skills = found.get("skills") or found.get("skills_asked")
                    if isinstance(skills, list) and skills:
                        merged["skills"] = skills
                    self._jobs[jid] = merged
            for value in found.values():
                self._remember_names(value)
        elif isinstance(found, list):
            for value in found:
                self._remember_names(value)

    # ── honesty ──────────────────────────────────────────────────────────────

    def untrue(self, text: str) -> list[str]:
        """What `text` says that this desk knows to be false or cannot back: a number nobody
        looked up, or a change said to be made (only a tap makes one)."""
        known = {_plain(n) for n in _NUMBER.findall(" ".join(self._evidence))}
        found = [f"the number {n}, which nothing you looked up contains" for n in _claims(text) if _plain(n) not in known]
        if _DONE.search(text):
            found.append("it says you did something. You did not: it happens when they press the button")
        return found

    def true_only(self, text: str) -> str:
        """`text` without the sentences that say something untrue."""
        return "".join(part for part in _SENTENCE.split(text) if not self.untrue(part)).strip()


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CLAIM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%|percent)?")
#: Words that carry meaning, compared by how they start: "expand" is "expanded".
_WORD = re.compile(r"[a-z]{5,}")
_STEM = 5
_SENTENCE = re.compile(r"(?<=[.!?])(?=\s)|(?<=\n)")
_DONE = re.compile(
    r"\bI(?:['’]ve| have|['’]ll| will)?(?: now| just| also)? "
    r"(?:noted|saved|added|remember(?:ed)?|recorded|updated|followed|applied|set|stored|marked|opened|submitted|"
    r"keep (?:this|that|it) in mind)\b|"
    r"\b(?:I['’]ll|I will|let me)(?: now| just| also| go ahead and)? (?:open|submit|send|apply|mark|update|save|book|schedule)\b",
    re.IGNORECASE,
)
#: "Two things", "step 3", "10 minutes": counting out loud, not a claim about the world.
_SMALL = 10

_APPLY_WORD = re.compile(r"\b(?:apply|applying|application\s+link|portal\s+link|submit)\b", re.IGNORECASE)
_DIRECT_APPLY = re.compile(
    r"\b(?:directly\b.*\bapply|apply\s+(?:now|directly|anyway|right\s+now|first|today|straight)|"
    r"just\s+(?:want\s+to\s+)?apply|want\s+to\s+(?:directly\s+)?apply|give\s+me\s+(?:the\s+)?apply|apply\s+link)\b",
    re.IGNORECASE,
)
_NOT_APPLY_INTENT = re.compile(r"\b(?:already\s+applied|after\s+applying|apply\s+pack|since\s+i\s+applied)\b", re.IGNORECASE)
_QUIZ_INTENT = re.compile(r"\b(?:quiz|quizzes|drill|drills|skill\s+test|skill\s+level|skill\s+check|l[1-5]\s+drill)\b", re.IGNORECASE)
_PRACTISE_INTENT = re.compile(r"\b(?:practis[ei]\s+(?:a|an|interview)|rehears\w*|interview\s+question|mock\s+question)\b", re.IGNORECASE)
_PREPARE = re.compile(r"\b(?:prepar\w*|prep|get ready|interview)\b", re.IGNORECASE)
_SEARCH_INTENT = re.compile(r"\b(?:run\s+(?:the\s+|my\s+)?search|refresh\s+matches|find\s+(?:more\s+|new\s+)?jobs|new\s+search)\b", re.IGNORECASE)


def _safe_http_url(raw: Any) -> str | None:
    text = str(raw or "").strip()
    return text if text.startswith(("https://", "http://")) else None


def can_apply_job(job: dict[str, Any]) -> bool:
    """True when this job can open a company portal, hosted Myro apply page, or careers discovery link."""
    if job.get("listing_confidence") in _CLOSED_CONFIDENCE:
        return False
    return bool(
        job.get("listing_venue") == "myro"
        or _safe_http_url(job.get("source_url"))
        or str(job.get("company") or "").strip()
    )


def top_skill_quiz(skills: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Deepest open drillable skill gap (mirrors `pickUpskillFocus` in `prep-actions-model.ts`)."""
    open_drills: list[dict[str, Any]] = []
    for s in skills:
        if not s.get("has_drill", True):
            continue
        asked = int(s.get("asked") or 0)
        held = int(s.get("you") or 0)
        if asked > 0 and held < asked:
            key = str(s.get("key") or s.get("skill") or "").strip()
            name = str(s.get("skill") or key).strip()
            if key and name:
                open_drills.append(
                    {
                        "key": key,
                        "skill": name,
                        "you": held,
                        "asked": asked,
                        "next_level": min(held + 1, asked),
                    }
                )
    if not open_drills:
        return None
    open_drills.sort(key=lambda d: -(d["asked"] - d["you"]))
    return open_drills[0]


def _pick_skill_quiz(skills: list[dict[str, Any]], requested: str) -> dict[str, Any] | None:
    if requested:
        wanted = requested.casefold()
        for s in skills:
            if not s.get("has_drill", True):
                continue
            key = str(s.get("key") or s.get("skill") or "").strip()
            name = str(s.get("skill") or key).strip()
            if wanted in (key.casefold(), name.casefold()):
                held = int(s.get("you") or 0)
                asked = int(s.get("asked") or max(held + 1, 1))
                return {
                    "key": key,
                    "skill": name,
                    "you": held,
                    "asked": asked,
                    "next_level": min(held + 1, max(asked, 1)),
                }
        return None
    return top_skill_quiz(skills)


def _quiz_open_card(quiz: dict[str, Any], job_id: str | None) -> dict[str, Any]:
    path = f"/preparations/{quote(job_id, safe='')}" if job_id else "/preparations/role"
    query = urlencode({"step": 2, "skill": quiz["key"]})
    return {
        "kind": "open",
        "title": f"Quiz: {quiz['skill']} L{quiz['next_level']}"[:90],
        "href": f"{path}?{query}",
    }


def room_next_move(room: dict[str, Any]) -> dict[str, str]:
    """Single source of truth for a room's next core-loop step (mirrors `STAGE_MOVE` + `roomMove`)."""
    company = str(room.get("company") or "this company").strip()
    if room.get("listing_confidence") in _CLOSED_CONFIDENCE:
        return {"move": "find_next", "summary": f"{company} listing looks closed — open Jobs to find similar roles"}
    stage = room.get("stage")
    if stage == "saved":
        if not room.get("has_tailored_cv"):
            if can_apply_job(room):
                return {
                    "move": "tailor_then_apply",
                    "summary": f"Tailor CV for {company}, or apply directly at {company}",
                }
            return {"move": "tailor_cv", "summary": f"Tailor CV for {company}"}
        if can_apply_job(room):
            ver = f" v{room['cv_version']}" if room.get("cv_version") else ""
            return {"move": "apply", "summary": f"Tailored CV{ver} is ready — apply at {company}"}

    steps = room.get("steps") or [0, 0, 0, 0]
    quiz = top_skill_quiz(room.get("skills") or [])
    if len(steps) > 0 and steps[0] != 2:
        return {"move": "prep_evidence", "summary": f"Add evidence for {company} (Step 1 of 4)"}
    if len(steps) > 1 and steps[1] != 2:
        if quiz:
            return {
                "move": "skill_quiz",
                "summary": f"Take the {quiz['skill']} L{quiz['next_level']} skill quiz (Step 2 of 4)",
            }
        return {"move": "skill_quiz", "summary": f"Clear Step 2 skill drills for {company}"}
    if len(steps) > 2 and steps[2] != 2:
        return {"move": "practise", "summary": f"Practise interview questions for {company} (Step 3 of 4)"}
    if len(steps) > 3 and steps[3] != 2:
        return {"move": "prep_brief", "summary": f"Generate the day-of brief for {company} (Step 4 of 4)"}
    return {"move": "find_next", "summary": f"All 4 prep steps clear for {company} — find the next job on Jobs"}


def describe_room(room: dict[str, Any]) -> dict[str, Any]:
    """Honest room snapshot for the model: separates CV tailoring/apply from 4-step interview prep."""
    move = room_next_move(room)
    quiz = top_skill_quiz(room.get("skills") or [])
    steps = room.get("steps") or [0, 0, 0, 0]
    step_names = ("evidence", "skill_quizzes", "rehearsal", "day_of_brief")
    step_labels = {0: "not_started", 1: "in_progress", 2: "clear"}
    out: dict[str, Any] = {
        "job_id": room["job_id"],
        "title": room["title"],
        "company": room["company"],
        "stage": room["stage"],
        "has_tailored_cv": bool(room.get("has_tailored_cv")),
        "can_apply": can_apply_job(room),
        "recommended_next_step": move["summary"],
        "prep_room_progress": f"{room['ready_pct']}% across 4 interview-prep steps (not CV readiness)",
        "prep_steps": {
            name: step_labels.get(int(val), "not_started")
            for name, val in zip(step_names, steps, strict=False)
        },
        "your_cv_covers": (
            f"{room['requirements_shown']} of the {room['requirements_asked']} things it asks for"
            if room.get("requirements_asked")
            else "not read yet"
        ),
        "stories_left_to_rehearse": max(
            0, int(room.get("stories_to_rehearse") or 0) - int(room.get("stories_rehearsed") or 0)
        ),
    }
    if room.get("cv_version"):
        out["tailored_cv_version"] = f"v{room['cv_version']}"
    if room.get("interview_on"):
        out["interview_on"] = room["interview_on"]
    if quiz:
        out["next_skill_quiz"] = f"{quiz['skill']} L{quiz['next_level']} (you hold L{quiz['you']}, asks L{quiz['asked']})"
    return out


def describe_journey(them: Any, rooms: Any) -> dict[str, Any]:
    """Where this user sits right now on Myro's core loop."""
    if isinstance(them, dict) and not them.get("has_cv"):
        return {"stage": "upload_cv", "next_step": "Upload your CV to unlock matches, tailoring, and prep."}
    if isinstance(them, dict) and not them.get("target_roles"):
        return {"stage": "set_targets", "next_step": "Set your target roles and cities, then run Myro Search."}
    if not isinstance(rooms, list) or not rooms:
        return {
            "stage": "find_and_save",
            "next_step": "Open Jobs or run Myro Search to find and save a role worth applying to.",
        }
    counts = {
        stage: sum(1 for r in rooms if r.get("stage") == stage)
        for stage in ("interviewing", "applied", "saved")
    }
    lead = rooms[0]
    return {
        "stage": lead.get("stage") or "saved",
        "counts": counts,
        "top_priority_job": f"{lead.get('title')} at {lead.get('company')}",
        "next_step": room_next_move(lead)["summary"],
    }


def _strip_urls(value: Any) -> Any:
    """Keep raw apply URLs in Desk for apply_job cards, never in LLM prose context."""
    if isinstance(value, dict):
        return {k: _strip_urls(v) for k, v in value.items() if k != "source_url"}
    if isinstance(value, list):
        return [_strip_urls(v) for v in value]
    return value


def _card_identity(card: dict[str, Any]) -> tuple[Any, ...]:
    return (
        card.get("kind"),
        card.get("href"),
        card.get("job_id"),
        card.get("company"),
        card.get("fact"),
        card.get("title"),
    )


def _dedupe_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for card in cards:
        key = _card_identity(card)
        if key not in seen:
            seen.add(key)
            out.append(card)
    return out


def _mark_primary(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mark at most one primary button (card 0) so the UI keeps one main action + quiet alternatives."""
    if not cards:
        return []
    out = [{k: v for k, v in c.items() if k != "primary"} for c in cards]
    out[0] = {**out[0], "primary": True}
    return out


def _clean_title(raw: Any) -> str:
    return " ".join(str(raw or "").split())[:90]


def _text_list(raw: Any, *, cap: int = 10) -> list[str]:
    if not isinstance(raw, list):
        return []
    seen: dict[str, str] = {}
    for item in raw:
        text = " ".join(str(item or "").split())
        if text and text.casefold() not in seen:
            seen[text.casefold()] = text
    return list(seen.values())[:cap]


def _targets_title(payload: dict[str, Any]) -> str:
    bits: list[str] = []
    if roles := payload.get("add_roles"):
        bits.append("+" + ", ".join(roles[:2]))
    if removed := payload.get("remove_roles"):
        bits.append("-" + ", ".join(removed[:2]))
    if locs := payload.get("locations"):
        bits.append(", ".join(locs[:2]))
    if level := payload.get("seniority"):
        bits.append(level)
    if mode := payload.get("work_mode"):
        bits.append(mode)
    if dbs := payload.get("deal_breakers"):
        bits.append("no " + dbs[0])
    return ("Update search: " + " · ".join(bits))[:90] if bits else "Update search targets"


def _cv_title(payload: dict[str, Any]) -> str:
    if ar := payload.get("add_role"):
        return f"Add {ar['role']} at {ar['company']} to CV"[:90]
    if be := payload.get("bullet_edit"):
        return f"{'Update CV line for' if be.get('old_text') else 'Add to CV:'} {be['company'] or be['role']}"[:90]
    if ru := payload.get("role_update"):
        return f"Update {ru['company']} role on CV"[:90]
    if payload.get("skills_line"):
        return "Update CV skills"
    return "Update CV summary"


def _says(text: str, company: str) -> bool:
    return bool(company) and re.search(rf"(?<!\w){re.escape(company.lower())}(?!\w)", text.lower()) is not None


def _closest(text: str, jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The jobs a piece of writing is about: at a company it names, or with a title it mostly
    spells out. The most title words shared wins; equals come back together."""
    said = set(re.findall(r"[a-z0-9]{3,}", text.lower()))
    scored = []
    for job in jobs:
        words = set(re.findall(r"[a-z0-9]{3,}", str(job.get("title") or "").lower()))
        named = _says(text, str(job.get("company") or ""))
        shared = len(words & said)
        if named or (words and len(words) > 1 and shared >= 0.7 * len(words)):
            scored.append(((named, shared), job))
    best = max((score for score, _ in scored), default=None)
    return [job for score, job in scored if score == best]


def _first_named(text: str, jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The job the first sentence that names one is about."""
    return next((found for part in _SENTENCE.split(text) if (found := _closest(part, jobs))), [])


def _short(job: dict[str, Any]) -> str:
    """A title short enough for a button."""
    title = " ".join(str(job.get("title") or "").replace("_", " ").split())
    return title if len(title) <= 60 else f"{title[:59].rstrip(' ,-&')}…"


def _names(line: str, job: dict[str, Any], about: str = "") -> bool:
    """Is this the job a line talks about? By words: postings are titled "Product Manager_MNC_Mumbai"
    and a model tidies that up. `about` is where its company may be said instead."""
    words = set(re.findall(r"[a-z0-9]{3,}", job["title"].lower()))
    said = set(re.findall(r"[a-z0-9]{3,}", line))
    company = job["company"].lower()
    if not words or not (company in line or company in about):
        return False
    # Most of the title is in the line, or the line is a shortened title and nothing else.
    said -= set(re.findall(r"[a-z0-9]{3,}", company)) - words
    return len(words & said) >= 0.7 * len(words) or (len(said) > 1 and said <= words)


def _plain(number: str) -> str:
    text = number.replace(",", "")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _claims(text: str) -> list[str]:
    return [
        number
        for number, percent in _CLAIM.findall(text)
        if percent or float(number.replace(",", "")) > _SMALL
    ]


def in_their_words(text: str, said: str) -> str:
    """`text` without the sentences that were not made from what the person said.

    A sentence goes when it holds a number they did not give, or when most of its weight is words
    they never used: "This experience directly translates to managing strategic accounts" was
    added to a real answer on 2026-12-24, and they would have repeated it to an interviewer.
    """
    numbers = {_plain(n) for n in _NUMBER.findall(said)}
    theirs = {word[:_STEM] for word in _WORD.findall(said.lower())}

    def is_theirs(sentence: str) -> bool:
        if any(_plain(n) not in numbers for n in _NUMBER.findall(sentence)):
            return False
        words = _WORD.findall(sentence.lower())
        return not words or sum(w[:_STEM] in theirs for w in words) >= len(words) / 2

    return "".join(part for part in _SENTENCE.split(text) if is_theirs(part)).strip()

