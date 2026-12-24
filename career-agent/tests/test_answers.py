"""What a person gets back when they ask the agent something."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from career_agent.agent import MAX_CALLS, NOTHING_SOLID
from career_agent.server import create_app
from tests.world import Script, World, calls, token


def ask(world: World, model: Script, said: str, person: str = "asha") -> list[dict]:
    with TestClient(create_app({}, model=model, transport=world.transport)) as http:
        got = http.post(
            "/ask", json={"messages": [{"role": "user", "content": said}]},
            headers={"Authorization": f"Bearer {token(person)}"},
        )
        assert got.status_code == 200, got.text
        return [json.loads(line) for line in got.text.splitlines()]


def test_it_looks_things_up_says_what_it_is_doing_then_answers():
    model = Script(calls(("search_jobs", {"words": "product manager"})), "Axis Bank has one, out of 120+ open.")
    events = ask(World(), model, "Any product manager jobs?")
    assert [e["doing"] for e in events[:-1]] == ["Looking at where you are", "Searching live jobs"]
    assert events[-1]["reply"] == "Axis Bank has one, out of 120+ open."


def test_a_number_nobody_looked_up_never_reaches_the_person():
    model = Script("Deloitte pays 18 lakh. Your room is 25% ready.", "Deloitte pays 18 lakh. Your room is 25% ready.")
    assert ask(World(), model, "Should I go for Deloitte?")[-1]["reply"] == "Your room is 25% ready."


def test_an_answer_that_is_all_invention_becomes_an_honest_line_with_no_buttons():
    model = Script(calls(("suggest", {"kind": "practise"})), "They pay 18 lakh.", "They pay 22 lakh.")
    last = ask(World(), model, "What does Deloitte pay?")[-1]
    assert last == {"reply": NOTHING_SOLID, "cards": []}


def test_buttons_only_name_jobs_that_were_looked_up():
    model = Script(
        calls(
            ("suggest", {"kind": "save_job", "job_id": "made-up"}),
            ("suggest", {"kind": "open", "page": "prep_room", "job_id": "J1"}),
        ),
        "Start with Deloitte.",
    )
    assert ask(World(), model, "What next?")[-1]["cards"] == [
        {"kind": "open", "title": "Open Deloitte prep", "href": "/preparations/J1"}
    ]


def test_answering_never_changes_anything_in_myro():
    world = World()
    model = Script(
        calls(("search_jobs", {"words": "pm"})), calls(("suggest", {"kind": "save_job", "job_id": "J9"})), "Save it."
    )
    assert ask(world, model, "Save the Axis one")[-1]["cards"][0]["title"] == "Save Product_Manager - Cards, Axis Bank"
    assert world.sent == []


def test_contact_details_never_reach_the_model():
    model = Script(calls(("my_cv", {})), "Your CV shows SQL.")
    ask(World(), model, "What is on my CV?")
    shown = json.dumps(model.shown)
    assert "Analyst" in shown
    assert not any(secret in shown for secret in ("asha@example.com", "9876543210", "Asha Rao"))


def test_a_lookup_that_fails_is_admitted_not_filled_in():
    world = World()
    world.down = {"/jobs/door"}
    model = Script(calls(("search_jobs", {"words": "pm"})), "I could not search just now.")
    ask(world, model, "Any jobs?")
    assert "Could not look this up" in model.shown[-1][-1]["content"]


def test_it_must_answer_by_the_last_call():
    looping = [calls(("my_rooms", {}))] * (MAX_CALLS - 1)
    assert ask(World(), Script(*looping, "Go practise."), "Hm")[-1]["reply"] == "Go practise."


@pytest.mark.parametrize("bad", ["", "nobody", "ravi-forged"])
def test_a_login_myro_refuses_gets_nothing(bad: str):
    with TestClient(create_app({}, model=Script(), transport=World().transport)) as http:
        assert http.get("/today", headers={"Authorization": f"Bearer {token(bad)}"}).status_code == 401
        assert http.get("/today").status_code == 401


def test_a_rambling_answer_is_sent_back_and_loses_its_markdown():
    long = "**Deloitte** is close. " + "It asks for many things. " * 40
    model = Script(long, "## Short\n**Deloitte** is closest.\n* Build one dashboard story.")
    last = ask(World(), model, "What next?")[-1]
    assert last["reply"] == "Short\nDeloitte is closest.\n- Build one dashboard story."
    assert "when 110 is the most" in model.shown[-1][-1]["content"]


def ask_messages(
    world: World, model: Script, messages: list[dict[str, str]], person: str = "asha", job_id: str | None = None
) -> list[dict]:
    body: dict = {"messages": messages}
    if job_id:
        body["job_id"] = job_id
    with TestClient(create_app({}, model=model, transport=world.transport)) as http:
        got = http.post(
            "/ask", json=body,
            headers={"Authorization": f"Bearer {token(person)}"},
        )
        assert got.status_code == 200, got.text
        return [json.loads(line) for line in got.text.splitlines()]


def test_every_answer_leaves_multi_option_core_loop_buttons():
    cards = ask(World(), Script("Deloitte is closest."), "Hm")[-1]["cards"]
    assert cards == [
        {"kind": "open", "title": "Add evidence (Deloitte)", "href": "/preparations/J1?step=1", "primary": True},
        {"kind": "open", "title": "Quiz: SQL L2", "href": "/preparations/J1?step=2&skill=SQL"},
        {"kind": "practise", "title": "Practise a question", "job_id": "J1"},
    ]


def test_one_visit_reads_myro_once_and_a_change_reads_it_again():
    world = World()
    with TestClient(create_app({}, model=Script("Hi.", "Hi."), transport=world.transport)) as http:
        me = {"Authorization": f"Bearer {token('asha')}"}
        said = {"messages": [{"role": "user", "content": "Hi"}]}
        http.get("/today", headers=me)
        http.post("/ask", json=said, headers=me)
        assert world.reads.count("/preparations/ladder") == 1
        http.post("/tap", json={"kind": "save_job", "job_id": "J9"}, headers=me)
        http.post("/ask", json=said, headers=me)
        assert world.reads.count("/preparations/ladder") == 2


def test_a_link_the_model_made_up_never_reaches_the_person():
    model = Script("[Start practising](myro://practise)", "Practise the dashboard question first.")
    assert ask(World(), model, "Interview next week")[-1]["reply"] == "Practise the dashboard question first."


def test_it_never_says_something_is_done_before_the_tap():
    model = Script(
        calls(("suggest", {"kind": "remember", "fact": "No night shifts"})),
        "I have noted that. Deloitte is still your closest.",
        "I've saved that. Deloitte is still your closest.",
    )
    last = ask(World(), model, "No night shifts please")[-1]
    assert last["reply"] == "Deloitte is still your closest."
    assert last["cards"] == [{"kind": "remember", "title": "Remember: No night shifts", "fact": "No night shifts"}]


def test_it_knows_which_job_is_on_their_screen():
    model = Script("Deloitte wants a dashboard story.")
    with TestClient(create_app({}, model=model, transport=World().transport)) as http:
        http.post(
            "/ask", json={"messages": [{"role": "user", "content": "What does this job want?"}], "job_id": "J1"},
            headers={"Authorization": f"Bearer {token('asha')}"},
        )
    note = json.loads(model.shown[0][1]["content"].split("\n", 1)[1])
    assert note["on_their_screen"]["company"] == "Deloitte"
    assert "not CV readiness" in note["on_their_screen"]["prep_room_progress"]
    assert note["core_loop"]["top_priority_job"] == "Business Analyst at Deloitte"
    assert "careers.deloitte.com" not in model.shown[0][1]["content"]


def test_leverage_becomes_use_even_when_the_model_insists():
    model = Script("Leverage your Siemens story.", "Leverage your Siemens story, leveraging the numbers.")
    assert ask(World(), model, "Hm")[-1]["reply"] == "Use your Siemens story, using the numbers."


def test_a_new_job_it_names_offers_job_card_options_and_a_saved_one_offers_room_options():
    named = "Two are open.\n- Product Manager for Cards at Axis Bank"
    got = ask(World(), Script(calls(("search_jobs", {"words": "pm"})), named), "Any jobs?")[-1]
    assert got["cards"] == [
        {"kind": "save_job", "title": "Save Product_Manager - Cards, Axis Bank", "job_id": "J9", "primary": True},
        {"kind": "open", "title": "Tailor CV for Axis Bank", "href": "/cv?jobId=J9"},
        {
            "kind": "apply_job",
            "title": "Find Axis Bank opening",
            "job_id": "J9",
            "job_title": "Product_Manager - Cards",
            "company": "Axis Bank",
            "source_url": None,
            "listing_venue": None,
            "listing_confidence": None,
        },
    ]
    got = ask(World(), Script("Business Analyst at Deloitte is closest."), "Which one?")[-1]
    assert [c["kind"] for c in got["cards"]] == ["open", "open", "practise"]
    assert all(c["kind"] != "save_job" for c in got["cards"])


def test_a_question_about_price_opens_the_packs():
    model = Script(calls(("about_myro", {})), "The Apply Pack is 199 rupees.")
    assert ask(World(), model, "What does it cost?")[-1]["cards"][0]["href"] == "/apply-pack"


def test_saved_job_without_tailored_cv_offers_tailor_apply_and_quiz_options():
    world = World()
    got = ask(world, Script("Tailor your CV for Adobe or apply directly."), "I want to finish and apply to Adobe")[-1]
    assert got["cards"] == [
        {"kind": "open", "title": "Tailor CV for Adobe", "href": "/cv?jobId=J2", "primary": True},
        {
            "kind": "apply_job",
            "title": "Apply at Adobe",
            "job_id": "J2",
            "job_title": "Data Analyst",
            "company": "Adobe",
            "source_url": "https://adobe.wd5.myworkdayjobs.com/jobs/J2",
            "listing_venue": None,
            "listing_confidence": None,
        },
        {"kind": "open", "title": "Quiz: SQL L2", "href": "/preparations/J2?step=2&skill=SQL"},
    ]


def test_direct_apply_follow_up_overrides_practise_only_model_and_resolves_prior_turn_company():
    world = World()
    model = Script(
        calls(("suggest", {"kind": "practise"})),
        "You can apply now on their portal.",
    )
    messages = [
        {"role": "user", "content": "I want to finish and apply to the Data Analyst role at Adobe."},
        {"role": "assistant", "content": "You can tailor your CV first or apply straight away."},
        {"role": "user", "content": "No i directly want to apply"},
    ]
    last = ask_messages(world, model, messages)[-1]
    assert last["cards"][0]["kind"] == "apply_job"
    assert last["cards"][0]["company"] == "Adobe"
    assert last["cards"][0]["primary"] is True
    assert last["cards"][1] == {"kind": "open", "title": "Tailor CV for Adobe", "href": "/cv?jobId=J2"}
    assert all(c["kind"] != "practise" for c in last["cards"])


def test_saved_job_with_tailored_cv_leads_with_apply():
    world = World()
    world.cv_badges["J2"] = {"version_id": 10, "version_number": 3, "kind": "polished", "polished": True}
    last = ask(world, Script("Your tailored Adobe CV is ready."), "What next for Adobe?")[-1]
    assert last["cards"][0]["kind"] == "apply_job"
    assert last["cards"][0]["primary"] is True
    assert last["cards"][1] == {"kind": "open", "title": "Open Adobe CV", "href": "/cv?jobId=J2"}


def test_prep_ladder_steps_surface_skill_quizzes_rehearsal_brief_and_find_next():
    world = World()
    world.room_steps["J1"] = [2, 1, 0, 0]
    world.room_levels["J1"] = [
        {"key": "Leadership", "name": "Leadership", "held": 0, "required": 3, "has_drill": False},
        {"key": "SQL", "name": "SQL", "held": 1, "required": 3, "has_drill": True},
    ]
    step2 = ask(world, Script("Clear SQL next."), "What should I prep for Deloitte?")[-1]["cards"]
    assert step2[0] == {
        "kind": "open",
        "title": "Quiz: SQL L2",
        "href": "/preparations/J1?step=2&skill=SQL",
        "primary": True,
    }
    assert step2[1] == {"kind": "practise", "title": "Practise a question", "job_id": "J1"}

    world.room_steps["J1"] = [2, 2, 2, 0]
    world.room_levels["J1"] = [{"key": "SQL", "name": "SQL", "held": 3, "required": 3, "has_drill": True}]
    step4 = ask(world, Script("Generate the brief."), "Next for Deloitte?")[-1]["cards"]
    assert step4[0] == {
        "kind": "open",
        "title": "Get Deloitte brief",
        "href": "/preparations/J1?step=4",
        "primary": True,
    }

    world.room_steps["J1"] = [2, 2, 2, 2]
    done = ask(world, Script("You are all set."), "Next for Deloitte?")[-1]["cards"]
    assert done[0] == {"kind": "open", "title": "Find next job", "href": "/market", "primary": True}
    assert done[1] == {"kind": "run_search", "title": "Review & run search"}


def test_closed_listing_never_offers_apply_job():
    world = World()
    world.confidences["J2"] = "closed"
    model = Script(
        calls(("suggest", {"kind": "apply_job", "job_id": "J2"})),
        "Adobe closed that role.",
    )
    last = ask(world, model, "Apply to Adobe")[-1]
    assert "closed" in model.shown[1][-1]["content"].lower()
    assert all(c["kind"] != "apply_job" for c in last["cards"])
    assert last["cards"][0]["href"] == "/market"


def test_explicit_skill_quiz_tool_validates_drillable_skills_and_role_skills():
    world = World()
    world.stages = {}
    model = Script(
        calls(("role_skills", {})),
        calls(("suggest", {"kind": "skill_quiz", "skill": "SQL"})),
        "Take the SQL quiz for Business Analyst roles.",
    )
    last = ask(world, model, "Give me a SQL quiz")[-1]
    assert last["cards"] == [
        {"kind": "open", "title": "Quiz: SQL L2", "href": "/preparations/role?step=2&skill=SQL"}
    ]


def test_early_core_loop_stages_guide_upload_targets_and_search():
    no_cv = World()
    no_cv.has_cv = False
    no_cv.stages = {}
    cards = ask(no_cv, Script("Start by uploading your CV."), "What should I do next?")[-1]["cards"]
    assert cards == [
        {"kind": "open", "title": "Upload your CV", "href": "/onboarding", "primary": True},
        {"kind": "open", "title": "Browse live jobs", "href": "/market"},
    ]

    no_rooms = World()
    no_rooms.stages = {}
    cards = ask(no_rooms, Script("Check your matched jobs."), "What should I do next?")[-1]["cards"]
    assert [c["title"] for c in cards] == ["Open Jobs", "Review & run search", "Practise a question"]
    assert cards[0]["primary"] is True


def test_updating_targets_pairs_a_run_search_card_and_writes_nothing_until_tap():
    world = World()
    model = Script(
        calls(
            (
                "suggest",
                {
                    "kind": "update_targets",
                    "payload": {"add_roles": ["Supply Chain Manager"], "locations": ["Mumbai"]},
                },
            )
        ),
        "Tap below to switch your search to Supply Chain Manager in Mumbai.",
    )
    last = ask(world, model, "Switch me to Supply Chain Manager in Mumbai")[-1]
    assert world.sent == []
    assert last["cards"] == [
        {
            "kind": "update_targets",
            "title": "Update search: +Supply Chain Manager · Mumbai",
            "payload": {"add_roles": ["Supply Chain Manager"], "locations": ["Mumbai"]},
        },
        {"kind": "run_search", "title": "Review & run search"},
    ]


def test_cv_edits_require_reading_the_cv_first():
    world = World()
    model = Script(
        calls(
            ("suggest", {"kind": "edit_master_cv", "payload": {"skills_line": "SQL, Python"}}),
        ),
        calls(("my_cv", {})),
        calls(
            ("suggest", {"kind": "edit_master_cv", "payload": {"skills_line": "SQL, Python"}}),
        ),
        "Tap to add Python to your CV skills.",
    )
    last = ask(world, model, "Add Python to my CV skills")[-1]
    assert "Read my_cv first" in model.shown[1][-1]["content"]
    assert last["cards"] == [
        {"kind": "edit_master_cv", "title": "Update CV skills", "payload": {"skills_line": "SQL, Python"}}
    ]


def test_track_rename_requires_looking_up_tracks_first():
    world = World()
    model = Script(
        calls(("suggest", {"kind": "manage_track", "payload": {"action": "rename", "track_id": 7, "label": "Mumbai SCM"}})),
        calls(("my_tracks", {})),
        calls(("suggest", {"kind": "manage_track", "payload": {"action": "rename", "track_id": 7, "label": "Mumbai SCM"}})),
        "Tap to rename your second search.",
    )
    last = ask(world, model, "Rename my Ops track to Mumbai SCM")[-1]
    assert "Look up my_tracks first" in model.shown[1][-1]["content"]
    assert last["cards"] == [
        {
            "kind": "manage_track",
            "title": "Update search: Mumbai SCM",
            "payload": {"action": "rename", "track_id": 7, "label": "Mumbai SCM"},
        }
    ]


def test_following_lookup_returns_followed_companies():
    model = Script(calls(("my_following", {})), "You follow Zepto.")
    events = ask(World(), model, "Which companies do I follow?")
    assert events[1]["doing"] == "Checking companies you follow"
    assert events[-1]["reply"] == "You follow Zepto."


def test_concierge_setup_note_reaches_model_and_keeps_target_options_open():
    world = World()
    world.memory_facts = [
        "[Myro setup 2026-12-24] Myro pre-loaded your updated CV and switched your direction to Strategy & Marketing in Mumbai and Bengaluru."
    ]
    model = Script(
        calls(
            (
                "suggest",
                {
                    "kind": "update_targets",
                    "title": "Focus on Mumbai only",
                    "payload": {"locations": ["Mumbai"]},
                },
            )
        ),
        "Myro loaded your updated CV and set Strategy & Marketing in Mumbai and Bengaluru. Tap below if you want Mumbai only.",
    )
    last = ask(world, model, "What did you set up for me? Switch to Mumbai only.")[-1]
    assert "[Myro setup 2026-12-24]" in model.shown[0][1]["content"]
    assert last["cards"] == [
        {"kind": "update_targets", "title": "Focus on Mumbai only", "payload": {"locations": ["Mumbai"]}},
        {"kind": "run_search", "title": "Review & run search"},
    ]

