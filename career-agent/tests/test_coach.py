"""The daily question: what is asked, how it is marked, when it returns, what it leads to."""
from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest

from career_agent.coach import Coach, TooShort, UnknownQuestion
from career_agent.journal import Journal
from career_agent.myro import Myro
from tests.world import Script, World, marks, requirement, token

DAY = date(2026, 12, 23)
SAID = "I ran three workshops with finance and sales leads, wrote down every request and cut the list to eight."


class Person:
    """One person using the coach over several days."""

    def __init__(self, world: World, journal: Journal | None = None, name: str = "asha") -> None:
        self.world, self.name = world, name
        self.journal = journal or Journal(":memory:")
        self.model = Script()

    def _myro(self) -> Myro:
        client = httpx.AsyncClient(base_url="http://myro", transport=self.world.transport)
        return Myro(client, token(self.name))

    async def today(self, day: date = DAY, **how: bool) -> dict:
        return await Coach(self.journal, self.model).today(self._myro(), self.name, day, **how)

    async def answer(self, question: str, said: str, line: str, day: date = DAY) -> dict:
        self.model.lines.append(line)
        return await Coach(self.journal, self.model).review(self._myro(), self.name, question, said, day)


async def test_the_first_question_is_one_their_cv_can_already_answer():
    got = await Person(World()).today()
    assert got["question"]["ask"] == "Run stakeholder workshops"
    assert got["question"]["company"] == "Deloitte"


async def test_today_costs_nothing_and_asks_no_model():
    asha = Person(World())
    await asha.today()
    assert asha.model.shown == []


async def test_degrees_and_years_are_never_asked_as_questions():
    world = World()
    world.coverage["J1"] = [requirement("Bachelor's degree", "gap"), requirement("5+ years experience", "gap")]
    world.stages = {"J1": "saved"}
    assert "degree" not in str((await Person(world).today())["question"])


async def test_no_saved_job_still_gets_a_question_from_the_target_role():
    world = World()
    world.stages = {}
    question = (await Person(world).today())["question"]
    assert question["text"].startswith("Business Analyst jobs ask for SQL.")


async def test_no_job_and_no_target_says_what_is_missing():
    world = World()
    world.stages, world.targets = {}, []
    got = await Person(world).today()
    assert (got["question"], got["needs"]) == (None, "role")


@pytest.mark.parametrize(
    ("four", "verdict", "days"), [((0, 1, 0, 0), "weak", 1), ((2, 1, 1, 1), "close", 3), ((2, 2, 2, 2), "ready", 7)]
)
async def test_how_it_went_decides_when_it_comes_back(four, verdict, days):
    asha = Person(World())
    question = (await asha.today())["question"]["id"]
    got = await asha.answer(question, SAID, marks(*four))
    assert (got["verdict"], got["next_due"]) == (verdict, (DAY + timedelta(days=days)).isoformat())


async def test_an_interview_on_the_way_brings_everything_back_within_two_days():
    world = World()
    world.stages["J1"] = "interviewing"
    asha = Person(world)
    got = await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2))
    assert got["next_due"] == (DAY + timedelta(days=2)).isoformat()


async def test_a_weak_answer_returns_the_next_day_with_what_to_fix():
    asha = Person(World())
    first = (await asha.today())["question"]["id"]
    await asha.answer(first, SAID, marks(1, 0, 1, 0, fix="Say what you did yourself."))
    done = await asha.today()
    assert (done["question"], done["next_due"]) == (None, (DAY + timedelta(days=1)).isoformat())
    tomorrow = await asha.today(DAY + timedelta(days=1))
    assert tomorrow["question"]["id"] == first
    assert tomorrow["last_time"]["fix"] == "Say what you did yourself."


async def test_another_keeps_going_and_moves_to_what_the_cv_lacks():
    asha = Person(World())
    await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2))
    assert (await asha.today(another=True))["question"]["status"] == "gap"


async def test_a_decent_answer_moves_step_three_of_the_room_and_a_weak_one_does_not():
    world = World()
    asha = Person(world)
    question = (await asha.today())["question"]["id"]
    assert (await asha.answer(question, SAID, marks(0, 0, 0, 0)))["moved_room"] is False
    assert world.sent == []
    assert (await asha.answer(question, SAID, marks(2, 2, 1, 1)))["moved_room"] is True
    assert world.sent == [("PUT", "/preparations/J1/rehearsal", {"story_id": "S1", "rehearsed": True})]


async def test_answering_something_the_cv_lacks_offers_to_save_the_story():
    asha = Person(World())
    await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2))
    gap = (await asha.today(another=True))["question"]
    got = await asha.answer(gap["id"], SAID, marks(2, 1, 1, 1))
    assert got["cards"][0]["kind"] == "save_story"
    assert got["cards"][0]["requirement"] == "Build dashboards for leaders"


async def test_the_better_version_is_dropped_if_it_invents_a_number():
    asha = Person(World())
    question = (await asha.today())["question"]["id"]
    got = await asha.answer(question, SAID, marks(2, 1, 1, 1, better="I cut requests by 40%."))
    assert (got["better"], got["fix"]) == ("", "Say what changed.")


async def test_a_human_is_offered_once_when_the_same_question_stays_weak():
    asha = Person(World())
    question = (await asha.today())["question"]["id"]
    offers = [
        [c["title"] for c in (await asha.answer(question, SAID, marks(0, 0, 0, 0), DAY + timedelta(days=n)))["cards"]]
        for n in range(3)
    ]
    assert offers == [[], ["Get a human check, ₹199"], []]


async def test_one_line_is_not_marked_and_not_counted():
    asha = Person(World())
    question = (await asha.today())["question"]["id"]
    with pytest.raises(TooShort):
        await asha.answer(question, "I did it once.", marks(2, 2, 2, 2))
    assert (await asha.today())["done_today"] == 0


async def test_one_persons_practice_is_invisible_to_another():
    world, journal = World(), Journal(":memory:")
    asha, ravi = Person(world, journal), Person(world, journal, "ravi")
    question = (await asha.today())["question"]["id"]
    await asha.answer(question, SAID, marks(0, 0, 0, 0))
    with pytest.raises(UnknownQuestion):
        await ravi.answer(question, SAID, marks(2, 2, 2, 2))
    assert (await ravi.today())["done_today"] == 0


async def test_the_journal_never_holds_what_they_said(tmp_path):
    asha = Person(World(), Journal(str(tmp_path / "j.db")))
    await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2, better=SAID))
    assert b"finance and sales" not in (tmp_path / "j.db").read_bytes()


async def test_the_scoreboard_counts_people_who_came_back_on_another_day():
    world, journal = World(), Journal(":memory:")
    for name, days in (("asha", (0, 1)), ("ravi", (0,))):
        person = Person(world, journal, name)
        question = (await person.today())["question"]["id"]
        for n in days:
            await person.answer(question, SAID, marks(1, 1, 1, 1), DAY + timedelta(days=n))
    board = journal.scoreboard(DAY + timedelta(days=1))
    assert (board["people_practised"], board["people_returned"], board["answers"]) == (2, 1, 3)


async def test_a_good_answer_no_story_holds_yet_can_be_saved_even_when_the_cv_covers_it():
    world = World()
    world.coverage["J1"] = [requirement("Beat sales targets", "covered")]
    asha = Person(world)
    got = await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 1, 1))
    assert [c["kind"] for c in got["cards"]] == ["save_story"]


async def test_an_empty_answer_gets_no_better_version_of_itself():
    asha = Person(World())
    got = await asha.answer((await asha.today())["question"]["id"], SAID, marks(1, 0, 0, 0, better="I work hard."))
    assert got["better"] == ""


async def test_a_perfect_answer_still_brings_a_new_question_tomorrow():
    asha = Person(World())
    await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2))
    tomorrow = DAY + timedelta(days=1)
    assert (await asha.today())["next_due"] == tomorrow.isoformat()
    assert (await asha.today(tomorrow))["question"]["status"] == "gap"


async def test_when_everything_has_been_asked_it_waits_for_the_first_one_due():
    world = World()
    world.stages = {"J1": "saved"}
    world.coverage["J1"] = [requirement("Run stakeholder workshops", "covered", "S1")]
    asha = Person(world)
    await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2))
    assert (await asha.today())["next_due"] == (DAY + timedelta(days=7)).isoformat()


async def test_inside_a_room_it_asks_what_that_job_asks_for():
    world = World()
    world.coverage["J2"] = [requirement("Clean messy survey data", "covered")]
    asha = Person(world)
    assert (await asha.today(job_id="J2"))["question"]["company"] == "Adobe"
    assert (await asha.today(job_id="gone"))["question"]["company"] == "Deloitte"


async def test_an_answer_that_needs_no_rewrite_is_not_repeated_back():
    asha = Person(World())
    got = await asha.answer((await asha.today())["question"]["id"], SAID, marks(2, 2, 2, 2, better=SAID))
    assert got["better"] == ""


async def test_the_better_version_keeps_their_story_and_loses_the_padding():
    asha = Person(World())
    theirs = "I ran three workshops with finance and sales leads. I wrote down every request and cut the list to eight."
    padding = " This experience directly translates to managing strategic accounts and complex stakeholder requirements."
    question = (await asha.today())["question"]["id"]
    got = await asha.answer(question, SAID, marks(2, 2, 2, 1, better=theirs + padding))
    assert got["better"] == theirs


async def test_marks_without_a_fix_still_get_one():
    asha = Person(World())
    question = (await asha.today())["question"]["id"]
    got = await asha.answer(question, SAID, marks(2, 0, 2, 2, fix=""))
    assert got["fix"] == "Say what you did yourself, not what the team did."


async def test_due_reports_false_until_the_day_a_practised_question_returns_and_clears_after_answering():
    asha = Person(World())
    coach = Coach(asha.journal, asha.model)

    # Never practised: no phantom due reminder.
    assert coach.due(asha.name, DAY) == {"due": False, "due_count": 0, "done_today": 0, "next_due": None}

    # Practise one weak question on DAY -> due DAY + 1.
    q1 = (await asha.today(DAY))["question"]["id"]
    await asha.answer(q1, SAID, marks(1, 0, 1, 0))
    tomorrow = DAY + timedelta(days=1)

    # Same day: already done today, not due.
    assert coach.due(asha.name, DAY) == {
        "due": False,
        "due_count": 0,
        "done_today": 1,
        "next_due": tomorrow.isoformat(),
    }

    # Next day (exact due day): reminder fires with zero LLM calls.
    before_calls = len(asha.model.shown)
    assert coach.due(asha.name, tomorrow) == {
        "due": True,
        "due_count": 1,
        "done_today": 0,
        "next_due": tomorrow.isoformat(),
    }
    assert len(asha.model.shown) == before_calls

    # After answering on the due day: clears immediately.
    await asha.answer(q1, SAID, marks(2, 2, 1, 1), day=tomorrow)
    assert coach.due(asha.name, tomorrow) == {
        "due": False,
        "due_count": 0,
        "done_today": 1,
        "next_due": (tomorrow + timedelta(days=3)).isoformat(),
    }
