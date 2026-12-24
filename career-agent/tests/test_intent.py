"""What a person said, read by rule."""
from __future__ import annotations

from datetime import date

import pytest

from career_agent.intent import heard

FRIDAY = date(2026, 12, 25)


@pytest.mark.parametrize(
    ("said", "stage"),
    [
        ("I got rejected by Mindtickle", "rejected"),
        ("Mindtickle rejected me today", "rejected"),
        ("I didn't get the job at Adobe", "rejected"),
        ("I was not shortlisted by Adobe", "rejected"),
        ("I have an interview with Cloudflare tomorrow, help", "interviewing"),
        ("my interview at Adobe is on Monday", "interviewing"),
        ("got shortlisted for interview at KPMG", "interviewing"),
        ("I have a second round interview on 3 Jan", "interviewing"),
        ("I got an offer from Deloitte!", "offer"),
        ("I already applied to Adobe yesterday", "applied"),
        ("I've applied for the Workday one", "applied"),
        ("I applied last week and now I have an interview on Tuesday", "interviewing"),
        # Not news about a job.
        ("Give me an interview question", None),
        ("How do I get an interview?", None),
        ("I have not applied yet", None),
        ("what if I got an offer, how do I negotiate", None),
        ("Can you give me interview tips", None),
        ("I want to apply directly", None),
        ("What should I do next?", None),
        ("will the 199 pack get me an interview?", None),
        ("How do I prepare after applying", None),
    ],
)
def test_where_a_job_now_stands(said: str, stage: str | None):
    assert heard(said, FRIDAY).stage == stage


@pytest.mark.parametrize(
    ("when", "day"),
    [
        ("tomorrow", date(2026, 12, 26)),
        ("day after tomorrow", date(2026, 12, 27)),
        ("on Monday", date(2026, 12, 28)),
        ("on Friday", date(2027, 1, 1)),
        ("on 28 Dec", date(2026, 12, 28)),
        ("on Jan 5th", date(2027, 1, 5)),
        ("in 4 days", date(2026, 12, 29)),
        ("next week", None),
        ("soon", None),
        ("on 31 Feb", None),
    ],
)
def test_the_day_of_an_interview_is_read_or_left_open(when: str, day: date | None):
    assert heard(f"I have an interview with Adobe {when}", FRIDAY).on == day


def test_other_things_a_person_wants():
    assert heard("I want to look for sales roles in Pune instead", FRIDAY).new_search
    assert heard("Update my target roles & cities", FRIDAY).new_search
    assert not heard("Which job am I closest to?", FRIDAY).new_search
    assert heard("What should I fix on my CV?", FRIDAY).cv
    assert heard("Catch up my CV", FRIDAY).catch_up
    assert heard("my resume is outdated", FRIDAY).catch_up
    assert heard("what is missing for this job", FRIDAY).this_one
