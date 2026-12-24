"""What a person just told Mentor, when it changes where a job stands or what they want.

    heard(text, today) -> Heard(stage, on, ...)

A button under an answer must follow what was said: "I got rejected by Mindtickle" once
offered "Apply at Mindtickle" (2026-12-24). The model is asked to do this too, but it often
does not, so the plain cases are read here, by rule, where they can be tested.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

Stage = Literal["applied", "interviewing", "rejected", "offer"]


@dataclass(frozen=True)
class Heard:
    #: Where a job of theirs now stands, in their words. None when nothing moved.
    stage: Stage | None = None
    #: The day of an interview, when they named one.
    on: date | None = None
    #: They want to look for something else: other roles, cities, level.
    new_search: bool = False
    #: The question is about their CV itself.
    cv: bool = False
    #: They have done things the CV does not show yet.
    catch_up: bool = False
    #: "this job", "that role": the one on their screen.
    this_one: bool = False


_NOT = r"(?:not|never|n['’]t|no|yet to|did not|have not|if i|when i|before i|what if|how (?:do|to|can))"
_REJECTED = re.compile(
    r"\b(?:(?:got|been|was|am|were|they)\s+(?:just\s+)?reject\w*|reject(?:ed|ion)\s+(?:me|by|from|mail|email)|"
    r"turned me down|didn['’]?t (?:get|make) (?:it|through|the (?:job|role|cut))|did not (?:get|make) (?:it|the (?:job|role|cut))|"
    r"not (?:selected|shortlisted|moving forward))\b",
    re.IGNORECASE,
)
_OFFER = re.compile(
    r"\b(?:got|received|have|made me|gave me|given)\s+(?:an?|the)?\s*(?:job\s+)?offer\b(?!\s+(?:letter\s+)?(?:question|page))|"
    r"\bi got the job\b|\bgot selected\b",
    re.IGNORECASE,
)
_INTERVIEW = re.compile(
    r"\b(?:have|got|have got|scheduled|there['’]?s|my)\s+(?:an?\s+|my\s+)?(?:\w+\s+){0,3}(?:interview|hr round|hr call|final round)\b"
    r"(?!\s+(?:question|questions|tips|prep|practice))|\binterview(?:ing)?\s+(?:is\s+)?(?:with|at|on|tomorrow|today|next|this)\b|"
    r"\b(?:shortlisted|called) (?:me )?for (?:an? )?(?:interview|round)",
    re.IGNORECASE,
)
_APPLIED = re.compile(
    r"\b(?:i(?:['’]ve| have)?\s+(?:already\s+|just\s+)?(?:applied|submitted)|already applied|applied (?:already|yesterday|today|last))\b",
    re.IGNORECASE,
)
_NEW_SEARCH = re.compile(
    r"\b(?:instead|switch (?:me |my )?(?:to|search)|change (?:my )?(?:target|role|roles|city|cities|search|direction)|"
    r"(?:look(?:ing)?|search(?:ing)?) for .+ (?:roles?|jobs?) in\b|update my target|only (?:show|want) .+ (?:roles?|jobs?|in))",
    re.IGNORECASE,
)
_CV = re.compile(r"\b(?:cv|resume|résumé|bullet points?|my summary)\b", re.IGNORECASE)
_CATCH_UP = re.compile(
    r"\bcatch(?:ing)?\b.{0,20}\bup\b|\b(?:cv|resume)\b.{0,30}\b(?:old|outdated|out of date|not updated|up to date|recent)\b|"
    r"\b(?:promoted|new role|changed jobs?|joined)\b.{0,60}\b(?:cv|resume)\b",
    re.IGNORECASE,
)
_THIS_ONE = re.compile(r"\b(?:this|that)\s+(?:job|role|one|company|interview|position|opening)\b", re.IGNORECASE)

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATED = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({'|'.join(_MONTHS)})[a-z]*\b|\b({'|'.join(_MONTHS)})[a-z]*\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)


def heard(text: str, today: date) -> Heard:
    said = " ".join(text.split())
    stage = _stage(said)
    return Heard(
        stage=stage,
        on=day_named(said, today) if stage == "interviewing" else None,
        new_search=stage is None and bool(_NEW_SEARCH.search(said)),
        cv=bool(_CV.search(said)),
        catch_up=bool(_CATCH_UP.search(said)),
        this_one=bool(_THIS_ONE.search(said)),
    )


def _stage(said: str) -> Stage | None:
    # The furthest along wins: "I applied and now have an interview" is an interview.
    ordered: tuple[tuple[Stage, re.Pattern[str]], ...] = (
        ("rejected", _REJECTED), ("offer", _OFFER), ("interviewing", _INTERVIEW), ("applied", _APPLIED),
    )
    for stage, pattern in ordered:
        found = pattern.search(said)
        if found and (stage == "rejected" or not _denied(said, found)):
            return stage
    return None


def _denied(said: str, found: re.Match[str]) -> bool:
    """"I have not applied", "what if I got an offer", "how do I get an interview"."""
    before = said[max(0, found.start() - 24) : found.start()]
    return bool(re.search(rf"\b{_NOT}\b[\s\w'’]*$", f"{before}{found.group(0)}"[: len(before) + 14], re.IGNORECASE))


def day_named(said: str, today: date) -> date | None:
    """The day they mean, always today or later. None when they gave no day we can be sure of."""
    low = said.lower()
    if "day after tomorrow" in low:
        return today + timedelta(days=2)
    if re.search(r"\b(?:tomorrow|tmrw|tmr)\b", low):
        return today + timedelta(days=1)
    if re.search(r"\b(?:today|tonight)\b", low):
        return today
    if found := re.search(r"\bin (\d{1,2}) days?\b", low):
        return today + timedelta(days=int(found.group(1)))
    if found := _DATED.search(low):
        day, month = (found.group(1), found.group(2)) if found.group(1) else (found.group(4), found.group(3))
        for year in (today.year, today.year + 1):
            try:
                meant = date(year, _MONTHS.index(month[:3].lower()) + 1, int(day))
            except ValueError:
                return None
            if meant >= today:
                return meant
    for index, name in enumerate(_DAYS):
        if re.search(rf"\b(?:on |this |next |coming )?{name}\b", low):
            ahead = (index - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)
    return None
