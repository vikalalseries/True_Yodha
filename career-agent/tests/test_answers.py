"""What a person gets back when they ask the agent something."""
from __future__ import annotations

import json
from datetime import date
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from career_agent.agent import MAX_CALLS, NOTHING_SOLID
from career_agent.server import create_app
from tests.world import Script, World, calls, token


def ask(world: World, model: Script, said: str, person: str = "asha", today: str = "2026-12-25") -> list[dict]:
    with patch("career_agent.server._day", lambda: date.fromisoformat(today)), TestClient(create_app({}, model=model, transport=world.transport)) as http:
        got = http.post(
            "/ask", json={"messages": [{"role": "user", "content": said}]},
            headers={"Authorization": f"Bearer {token(person)}"},
        )
        assert got.status_code == 200, got.text
        return [json.loads(line) for line in got.text.splitlines()]


def test_it_looks_things_up_says_what_it_is_doing_then_answers():
    model = Script(calls(("search_jobs", {"words": "product manager", "company": "any"})), "Axis Bank has one, out of 120+ open.")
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
    assert ask(World(), model, "What next?")[-1]["cards"][:1] == [
        {"kind": "open", "title": "Open Deloitte prep", "href": "/preparations/J1", "primary": True}
    ]


def test_answering_never_changes_anything_in_myro():
    world = World()
    model = Script(
        calls(("search_jobs", {"words": "pm", "company": "any"})), calls(("suggest", {"kind": "save_job", "job_id": "J9"})), "Save it."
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
    model = Script(calls(("search_jobs", {"words": "pm", "company": "any"})), "I could not search just now.")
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
    assert last["cards"] == [{"kind": "remember", "title": "Remember: No night shifts", "fact": "No night shifts", "primary": True}]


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
    got = ask(World(), Script(calls(("search_jobs", {"words": "pm", "company": "any"})), named), "Any jobs?")[-1]
    assert got["cards"] == [
        {"kind": "save_job", "title": "Save Product_Manager - Cards, Axis Bank", "job_id": "J9", "primary": True},
        {"kind": "open", "title": "Tailor CV for Axis Bank", "href": "/cv?jobId=J9"},
        {
            "kind": "apply_job",
            "title": "Apply at Axis Bank",
            "job_id": "J9",
            "job_title": "Product_Manager - Cards",
            "company": "Axis Bank",
            "source_url": "https://careers.axisbank.com/J9",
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
    world.tailored["J2"] = 3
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
    assert last["cards"][:1] == [
        {"kind": "open", "title": "Quiz: SQL L2", "href": "/preparations/role?step=2&skill=SQL", "primary": True}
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


def test_changing_the_search_becomes_a_button_even_when_the_model_would_only_ask():
    world = World()
    model = Script(
        calls(("set_targets", {"add_roles": ["Sales Manager"], "remove_roles": ["Business Analyst"], "locations": ["Pune"]})),
        "This moves your search to sales roles in Pune.",
    )
    last = ask(world, model, "I want to look for sales roles in Pune instead")[-1]
    assert world.sent == []
    assert [(c["kind"], c["title"]) for c in last["cards"]] == [
        ("update_targets", "Update search: +Sales Manager · -Business Analyst · Pune"),
        ("run_search", "Review & run search"),
    ]
    assert "Do not ask which roles" in model.shown[1][2]["content"]


def test_asking_to_change_the_search_without_saying_to_what_gets_a_question():
    model = Script(calls(("set_targets", {})), "You search for Business Analyst now. Which role, and where?")
    last = ask(World(), model, "Update my target roles & cities")[-1]
    assert [c["kind"] for c in last["cards"]] == ["run_search", "open"]
    assert "ask one question" in model.shown[1][2]["content"]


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
    assert last["cards"][:1] == [
        {"kind": "edit_master_cv", "title": "Update CV skills", "payload": {"skills_line": "SQL, Python"}, "primary": True}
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
            "primary": True,
        }
    ]


def test_following_lookup_returns_followed_companies():
    model = Script(calls(("my_following", {})), "You follow Zepto.")
    events = ask(World(), model, "Which companies do I follow?")
    assert events[1]["doing"] == "Checking companies you follow"
    assert events[-1]["reply"] == "You follow Zepto."


def test_concierge_setup_note_reaches_model_and_keeps_target_options_open():
    world = World()
    world.memory_facts = ["[Myro setup 2026-12-24] Myro pre-loaded your updated CV and set Mumbai and Bengaluru."]
    model = Script(
        calls(("suggest", {"kind": "update_targets", "title": "Focus on Mumbai only", "payload": {"locations": ["Mumbai"]}})),
        "Myro loaded your updated CV. Tap below if you want Mumbai only.",
    )
    last = ask(world, model, "What did you set up for me? I prefer Mumbai.")[-1]
    assert "[Myro setup 2026-12-24]" in model.shown[0][1]["content"]
    assert [c["title"] for c in last["cards"]] == ["Focus on Mumbai only", "Review & run search"]


# ── what they said decides the button (every sentence here failed live on 2026-12-24) ─────────


def two_at_one_company() -> World:
    world = World()
    world.stages = {"J1": "saved", "J2": "saved"}
    world.jobs = {
        "J1": ("Senior Account Executive, Strategic Pursuits - FSI", "Cloudflare"),
        "J2": ("Senior Named Account Executive, Bengaluru", "Cloudflare"),
    }
    return world


def titles(last: dict) -> list[str]:
    return [c["title"] for c in last["cards"]]


def test_the_job_they_named_opens_and_not_another_one_at_the_same_company():
    world = two_at_one_company()
    last = ask(world, Script("You can apply now."), "Apply now to the Cloudflare named account role")[-1]
    first = last["cards"][0]
    assert (first["kind"], first["job_id"]) == ("apply_job", "J2")
    assert first["title"] == "Apply at Cloudflare: Senior Named Account Executive"


def test_two_jobs_at_one_company_that_cannot_be_told_apart_get_a_button_each():
    last = ask(two_at_one_company(), Script("Which one?"), "I want to apply to Cloudflare directly")[-1]
    assert [(c["kind"], c["job_id"]) for c in last["cards"]] == [("apply_job", "J1"), ("apply_job", "J2")]


def test_this_job_is_the_one_on_their_screen_even_after_talking_about_another():
    world = World()
    messages = [
        {"role": "user", "content": "How far am I for Deloitte?"},
        {"role": "assistant", "content": "Deloitte is close."},
        {"role": "user", "content": "what about this job?"},
    ]
    last = ask_messages(world, Script("Tailor it first."), messages, job_id="J2")[-1]
    assert last["cards"][0]["href"] == "/cv?jobId=J2"


def test_a_second_job_at_a_company_is_not_called_ready_because_the_first_one_is():
    world = two_at_one_company()
    world.tailored["J1"] = 13
    model = Script("Tailor it first.")
    last = ask(world, model, "What next for the Cloudflare named account role?")[-1]
    assert last["cards"][0]["title"].startswith("Tailor CV for Cloudflare: Senior Named")


def test_a_rejection_is_recorded_and_never_answered_with_apply():
    world = World()
    model = Script("Sorry. On to the next one.")
    last = ask(world, model, "I got rejected by Adobe")[-1]
    assert titles(last) == ["Mark Adobe rejected", "Find next job", "Review & run search"]
    assert last["cards"][0]["job_id"] == "J2"
    assert "Never suggest that job again" in model.shown[0][2]["content"]
    assert world.sent == []


def test_an_interview_is_saved_with_its_day_and_leads_to_practice():
    model = Script("Start with the dashboards story.")
    last = ask(World(), model, "I have an interview with Deloitte tomorrow, help", today="2026-12-25")[-1]
    first, second = last["cards"][:2]
    assert (first["kind"], first["stage"], first["on"]) == ("set_stage", "interviewing", "2026-12-26")
    assert first["title"] == "Save interview: Deloitte, Sat 26 Dec"
    assert second == {"kind": "practise", "title": "Practise a question", "job_id": "J1"}


def test_an_interview_at_one_of_two_jobs_there_asks_which():
    last = ask(two_at_one_company(), Script("Which role is it for?"), "I have an interview with Cloudflare tomorrow")[-1]
    assert [c["job_id"] for c in last["cards"][:2]] == ["J1", "J2"]
    assert all(c["kind"] == "set_stage" for c in last["cards"][:2])


def test_a_question_about_the_cv_opens_the_cv():
    last = ask(World(), Script(calls(("my_cv", {})), "Add your job titles."), "What should I fix on my CV?")[-1]
    assert last["cards"][0]["href"] == "/cv"


def test_a_job_myro_does_not_have_never_points_at_another_company():
    last = ask(World(), Script("I could not find it."), "I want to apply directly to the Morgan Stanley job")[-1]
    assert titles(last) == ["Open Jobs", "Review & run search"]


def test_a_job_found_by_asking_applies_on_the_companys_own_page():
    model = Script(calls(("search_jobs", {"words": "pm", "company": "any"})), "Product Manager Cards at Axis Bank is open.")
    apply = next(c for c in ask(World(), model, "Any pm jobs?")[-1]["cards"] if c["kind"] == "apply_job")
    assert (apply["title"], apply["source_url"]) == ("Apply at Axis Bank", "https://careers.axisbank.com/J9")


def test_with_no_target_role_the_words_and_the_button_agree():
    world = World()
    world.targets = []
    last = ask(world, Script("Set your target roles first."), "What should I do next?")[-1]
    assert last["cards"][0]["title"] == "Set target roles"


def test_it_does_not_promise_to_open_a_page_for_them():
    model = Script("Adobe is open. I'll open the application page for you.", "Adobe is open. I'll open it for you.")
    assert ask(World(), model, "Apply to Adobe")[-1]["reply"] == "Adobe is open."


CATCH_UP = [
    {"role": "user", "content": "Catch up my CV"},
    {"role": "assistant", "content": "What did you ship at Infosys this year?"},
]


def test_catching_up_the_cv_starts_with_one_question():
    model = Script(calls(("add_to_cv", {})), "What did you ship at Infosys this year?")
    last = ask(World(), model, "Catch up my CV")[-1]
    assert "exactly ONE short question" in model.shown[1][2]["content"]
    assert last["cards"][0]["href"] == "/cv"


def test_an_answer_in_the_catch_up_becomes_a_line_they_can_add_with_one_press():
    line = {"company": "infosys", "role": "analyst", "line": "Rebuilt the claims report", "story": "I rebuilt the claims report"}
    model = Script(calls(("add_to_cv", line)), "Rebuilt the claims report. How many people used it?")
    world = World()
    world.experience = [{"company": "Infosys", "role": "Analyst", "dates": "2024 - Present", "bullets": []}]
    last = ask_messages(world, model, [*CATCH_UP, {"role": "user", "content": "rebuilt the claims report"}])[-1]
    first = last["cards"][0]
    assert (first["kind"], first["title"]) == ("edit_master_cv", "Add to CV: Infosys")
    assert first["payload"]["bullet_edit"] == {"company": "Infosys", "role": "Analyst", "new_text": "Rebuilt the claims report"}
    assert world.sent == []


def test_a_role_the_cv_does_not_have_is_asked_about_before_anything_is_added():
    line = {"company": "Razorpay", "role": "Manager", "line": "Led onboarding"}
    model = Script(calls(("add_to_cv", line)), "When did you start at Razorpay?")
    last = ask_messages(World(), model, [*CATCH_UP, {"role": "user", "content": "I led onboarding at Razorpay as manager"}])[-1]
    assert "ask only for what is missing" in model.shown[1][2]["content"]
    assert all(c["kind"] != "edit_master_cv" for c in last["cards"])


def test_a_question_about_something_else_leaves_the_catch_up():
    model = Script("Deloitte is close.")
    ask_messages(World(), model, [*CATCH_UP, {"role": "user", "content": "How far am I for Deloitte?"}])
    assert len(model.shown) == 1


def test_after_i_applied_the_next_step_is_preparing_not_applying():
    last = ask(World(), Script("Good. Now the dashboards story."), "I applied to Adobe yesterday")[-1]
    assert last["cards"][0]["title"] == "Mark Adobe applied"
    assert all(c["kind"] != "apply_job" and "/cv?jobId" not in str(c.get("href")) for c in last["cards"])


def test_a_cv_line_may_not_hold_a_number_they_never_gave():
    edit = {"kind": "edit_master_cv", "payload": {"bullet_edit": {"company": "Infosys", "role": "Analyst", "new_text": "Cut claims time by 40%"}}}
    model = Script(calls(("my_cv", {})), calls(("suggest", edit)), "What was the real figure?")
    last = ask(World(), model, "Add that I cut claims time to my CV")[-1]
    assert "They never gave: 40" in model.shown[2][-1]["content"]
    assert all(c["kind"] != "edit_master_cv" for c in last["cards"])


def test_naming_a_company_searches_that_company_only():
    world = World()
    model = Script(calls(("search_jobs", {"words": "product Mumbai", "company": "Axis Bank"})), "Product Manager Cards at Axis Bank.")
    last = ask(world, model, "I want to apply directly to the Axis Bank product job in Mumbai")[-1]
    assert "q=product%20Mumbai&company=Axis%20Bank" in world.queries
    assert (last["cards"][0]["kind"], last["cards"][0]["job_id"]) == ("apply_job", "J9")


def test_apply_never_leads_for_a_job_they_did_not_name():
    model = Script(calls(("search_jobs", {"words": "product Mumbai", "company": "any"})), "Product Manager Cards at Axis Bank is open.")
    last = ask(World(), model, "I want to apply directly to the Morgan Stanley product job")[-1]
    assert last["cards"][0]["kind"] == "save_job"


def test_after_a_rejection_the_next_job_they_saved_comes_first():
    world = two_at_one_company()
    world.jobs["J3"] = ("Growth Lead", "Mindtickle")
    world.stages["J3"] = "saved"
    last = ask(world, Script("Sorry. Cloudflare is still open."), "I got rejected by Mindtickle")[-1]
    assert titles(last) == ["Mark Mindtickle rejected", "Tailor CV for Cloudflare: Senior Account Executive", "Find next job"]


def test_several_jobs_at_the_company_they_named_get_an_apply_button_each():
    world = World()
    world.found = [
        {"job_id": "M1", "title": "Product Owner, Wealth", "company": "Morgan Stanley", "source_url": "https://ms.example/1"},
        {"job_id": "M2", "title": "Product Support Director", "company": "Morgan Stanley", "source_url": "https://ms.example/2"},
        {"job_id": "M3", "title": "Payroll Analyst", "company": "Morgan Stanley", "source_url": "https://ms.example/3"},
    ]
    reply = "Morgan Stanley has two:\n- Product Owner, Wealth\n- Product Support Director"
    model = Script(calls(("search_jobs", {"words": "product Mumbai", "company": "Morgan Stanley"})), reply)
    last = ask(world, model, "I want to apply directly to the Morgan Stanley product job in Mumbai")[-1]
    assert [(c["title"], c["job_id"]) for c in last["cards"]] == [
        ("Apply: Product Owner, Wealth", "M1"), ("Apply: Product Support Director", "M2"),
    ]


def test_a_cv_that_writes_role_and_company_on_one_line_still_takes_the_new_line():
    world = World()
    world.experience = [{"company": "Core Member, Wayanad House, IIT Madras", "role": "", "dates": "2025", "bullets": ["x"]}]
    line = {"company": "Wayanad House, IIT Madras", "role": "Core Member", "line": "Edited the hostel film"}
    last = ask_messages(world, Script(calls(("add_to_cv", line)), "What else?"), [*CATCH_UP, {"role": "user", "content": "I edited the hostel film"}])[-1]
    assert last["cards"][0]["payload"]["bullet_edit"] == {
        "company": "Core Member, Wayanad House, IIT Madras", "role": "", "new_text": "Edited the hostel film",
    }


def test_a_promotion_is_not_written_under_the_old_role():
    world = World()
    world.experience = [{"company": "Infosys", "role": "Analyst", "dates": "2024", "bullets": []}]
    line = {"company": "Infosys", "role": "Delivery Manager", "line": "Led delivery"}
    last = ask_messages(world, Script(calls(("add_to_cv", line)), "Since when?"), [*CATCH_UP, {"role": "user", "content": "I now lead delivery as Delivery Manager"}])[-1]
    assert all(c["kind"] != "edit_master_cv" for c in last["cards"])


def test_asking_what_is_open_at_a_company_leads_to_that_company():
    world = World()
    world.found = [{"job_id": "K1", "title": "Copy Editor, Global Publishing and Media", "company": "McKinsey & Company"}]
    model = Script(calls(("search_jobs", {"words": "any", "company": "McKinsey"})), "McKinsey has jobs open.")
    last = ask(world, model, "Any open jobs at McKinsey?")[-1]
    assert "company=McKinsey" in world.queries
    assert (last["cards"][0]["title"], last["cards"][0]["href"]) == (
        "See McKinsey & Company jobs", "/companies/McKinsey%20%26%20Company",
    )


def test_a_shortened_title_in_a_list_is_still_that_job():
    world = World()
    world.found = [{"job_id": "K1", "title": "Copy Editor, Global Publishing and Media", "company": "McKinsey & Company"}]
    model = Script(calls(("search_jobs", {"words": "any", "company": "McKinsey"})), "Open at McKinsey & Company:\n- Copy Editor")
    assert ask(world, model, "Any open jobs at McKinsey?")[-1]["cards"][0]["job_id"] == "K1"


def test_how_do_i_prepare_leads_to_preparing_not_applying():
    last = ask(World(), Script("Start with evidence."), "How do I prepare for my Adobe interview?")[-1]
    assert all(c["kind"] != "apply_job" for c in last["cards"])
    assert last["cards"][0]["href"].startswith("/preparations/J2")


def test_a_company_with_no_role_named_is_the_newest_role_there():
    world = World()
    world.experience = [{"company": "Core Member, Wayanad House, IIT Madras", "role": "", "dates": "2025", "bullets": ["x"]}]
    line = {"company": "Wayanad House, IIT Madras", "line": "Edited the hostel film"}
    last = ask_messages(world, Script(calls(("add_to_cv", line)), "What else?"), [*CATCH_UP, {"role": "user", "content": "I edited the hostel film"}])[-1]
    assert last["cards"][0]["kind"] == "edit_master_cv"
