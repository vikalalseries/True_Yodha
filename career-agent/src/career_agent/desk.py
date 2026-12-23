"""The desk one answer is worked out on: what was looked up, and what may be said from it.

A turn gets one Desk. The model asks it for things (`do`); it returns text for the model,
keeps everything it handed over, and collects the Cards worth showing. Because the evidence
lives here, so do the two honesty rules (ADR 0002): a Card may only name something looked up
this turn, and `unsupported` finds numbers that came from nowhere.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

from career_agent.model import ToolCall
from career_agent.myro import Myro, MyroError

MAX_LOOKUPS = 8
MAX_CARDS = 2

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


LOOKUPS: dict[str, Lookup] = {
    "my_cv": Lookup("Their main CV: roles, bullets, projects, education, skills.", "Reading your CV",
                    lambda m, a: m.cv()),
    "my_list": Lookup("The jobs Myro picked for them, best first, with the reason.", "Opening your list",
                      lambda m, a: m.picks()),
    "search_jobs": Lookup("Live jobs matching a role, company or city, from every company Myro tracks.",
                          "Searching live jobs", lambda m, a: m.search(a["words"]),
                          {"words": "Job title, plus a company or city if they named one: 'product manager Mumbai'. "
                                    "Words are matched to titles, so leave out 'MNC', 'jobs', 'remote-friendly'. "
                                    "Results mix multinationals and Indian companies: do not call one the "
                                    "other."}),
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
    "jobs": ("Open Jobs", "/market"),
    "saved": ("Open Collections", "/collections"),
    "cv": ("Open your CV", "/cv"),
    "tailor_cv": ("Tailor CV for {company}", "/cv?jobId={job_id}"),
    "prep_room": ("Open {company} prep", "/preparations/{job_id}"),
    "role_prep": ("Practise for your role", "/preparations/role"),
    "packs": ("See the packs", "/apply-pack"),
    "coins": ("Open Coins", "/coins"),
    "extension": ("Get the extension", "https://chromewebstore.google.com/detail/paofacokffpipcpljelckndgghkddoph"),
}

_SENIORITIES = frozenset({"intern", "entry", "mid", "senior", "lead", "executive"})
_WORK_MODES = frozenset({"remote", "hybrid", "onsite"})
_TRACK_ACTIONS = frozenset({"open", "rename", "close"})

_SUGGEST = {
    "type": "function",
    "function": {
        "name": "suggest",
        "description": "Show one button under your answer. Nothing happens until they tap it.",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": [
                        "save_job",
                        "follow_company",
                        "remember",
                        "practise",
                        "open",
                        "run_search",
                        "update_targets",
                        "manage_track",
                        "edit_master_cv",
                    ],
                    "description": "practise = answer an interview question here, now; "
                    "run_search = open Myro Search to review and run; "
                    "update_targets / manage_track / edit_master_cv = save a confirmed change via Myro",
                },
                "title": {"type": "string", "description": "Short button label for update_targets, manage_track, or edit_master_cv"},
                "job_id": {"type": "string", "description": "For save_job, tailor_cv, prep_room"},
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
    def __init__(self, myro: Myro, said: str) -> None:
        self._myro = myro
        self._evidence = [said]
        self._jobs: dict[str, dict[str, Any]] = {}
        self._companies: dict[str, str] = {}
        self._track_ids: set[int] = set()
        self._lookups: list[str] = []
        self._already: set[str] = set()
        self.cards: list[dict[str, Any]] = []

    def note(self, found: Any) -> str:
        """Put something on the desk. Returns it as the text a model reads."""
        self._remember_names(found)
        text = found if isinstance(found, str) else json.dumps(found, ensure_ascii=False, default=str)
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
            return self.note(await lookup.run(self._myro, {k: str(v) for k, v in call.args.items()}))
        except MyroError as exc:
            if exc.status == 401:
                raise
            return f"Could not look this up ({exc.say}). Tell them you could not check it."

    # ── cards ────────────────────────────────────────────────────────────────

    def buttons(self, reply: str) -> list[dict[str, Any]]:
        """What goes under the answer. Never nothing: an answer with no next step is a dead end.

        The live models rarely suggest one themselves, so what was looked up decides: a new job
        they were just told about can be saved, a question about price opens the packs.
        """
        if self.cards:
            cards = list(self.cards)
            if (
                any(c["kind"] == "update_targets" for c in cards)
                and not any(c["kind"] == "run_search" for c in cards)
                and len(cards) < MAX_CARDS
            ):
                cards.append({"kind": "run_search", "title": "Review & run search"})
            return cards
        lines = reply.lower().splitlines()
        fresh = [j for j in self._jobs.values() if j["job_id"] not in self._already]
        first = next((j for line in lines for j in fresh if _names(line, j)), None)
        if first:
            wanted: dict[str, Any] = {"kind": "save_job", "job_id": first["job_id"]}
        elif "about_myro" in self._lookups:
            wanted = {"kind": "open", "page": "packs"}
        else:
            wanted = {"kind": "practise"}
        card = self._card(wanted)
        return [card] if isinstance(card, dict) else []

    def already_theirs(self, job_ids: list[str]) -> None:
        """Jobs they have saved or applied to: never offered to be saved again."""
        self._already.update(job_ids)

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
        job = self._jobs.get(str(args.get("job_id") or ""))
        if kind == "practise":
            return {"kind": kind, "title": "Practise a question"}
        if kind == "run_search":
            return {"kind": kind, "title": "Review & run search"}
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
            title, href = PAGES.get(str(args.get("page")), ("", ""))
            if not href:
                return f"Pages: {', '.join(PAGES)}."
            if "{job_id}" in href and not job:
                return "Look the job up first, and use its job_id."
            return {"kind": kind, "title": title.format(**(job or {})), "href": href.format(**(job or {}))}
        if kind == "update_targets":
            return self._update_targets_card(args)
        if kind == "manage_track":
            return self._manage_track_card(args)
        if kind == "edit_master_cv":
            return self._edit_master_cv_card(args)
        return "No such button."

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
            if company and role and new_text:
                entry = {"company": company, "role": role, "new_text": new_text}
                if old_text := str(be.get("old_text") or "").strip():
                    entry["old_text"] = old_text
                payload["bullet_edit"] = entry
        if not payload:
            return "Needs a concrete CV change (summary, skills_line, add_role, role_update, or bullet_edit)."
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
                    title = found.get("title") or "this role"
                    self._jobs[str(job_id)] = {"job_id": str(job_id), "title": title, "company": company}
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
    r"(?:noted|saved|added|remember(?:ed)?|recorded|updated|followed|applied|set|stored|keep (?:this|that|it) in mind)\b",
    re.IGNORECASE,
)
#: "Two things", "step 3", "10 minutes": counting out loud, not a claim about the world.
_SMALL = 10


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
        return f"Update CV bullet for {be['company']}"[:90]
    if ru := payload.get("role_update"):
        return f"Update {ru['company']} role on CV"[:90]
    if payload.get("skills_line"):
        return "Update CV skills"
    return "Update CV summary"


def _names(line: str, job: dict[str, Any]) -> bool:
    """Is this the job a line talks about? By words: postings are titled "Product Manager_MNC_Mumbai"
    and a model tidies that up."""
    words = set(re.findall(r"[a-z0-9]{3,}", job["title"].lower()))
    said = set(re.findall(r"[a-z0-9]{3,}", line))
    return job["company"].lower() in line and bool(words) and len(words & said) >= 0.7 * len(words)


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
