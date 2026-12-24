"""The two outside worlds: model lanes, and what a tap does."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from career_agent.model import LadderModel, ModelDown, lanes
from career_agent.server import create_app
from tests.world import Script, World, token


def test_production_only_ever_speaks_to_openrouter():
    env = {"AGENT_ENV": "production", "OPEN_ROUTER_BOT_KEY": "a", "GEMINI_API_KEY": "b"}
    assert {lane.base_url for lane in lanes(env)} == {"https://openrouter.ai/api/v1"}


async def test_the_next_lane_answers_when_one_is_down_and_identifiers_stay_home():
    seen: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if len(seen) == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello"}}]})

    ladder = lanes({"GEMINI_API_KEY": "b"})
    model = LadderModel(httpx.AsyncClient(transport=httpx.MockTransport(answer)), ladder)
    said = "Mail me at asha@example.com or 98765 43210, linkedin.com/in/asha. I led 12 people from 2019-2022."
    assert (await model.reply([{"role": "user", "content": said}])).text == "Hello"
    assert [b["model"] for b in seen] == [lane.model for lane in ladder[:2]]
    left = seen[1]["messages"][0]["content"]
    assert "asha" not in left and "43210" not in left and "12 people from 2019-2022" in left


async def test_no_lane_answering_is_said_out_loud():
    with pytest.raises(ModelDown):
        await LadderModel(httpx.AsyncClient(), []).reply([])


@pytest.mark.parametrize(
    ("card", "sent"),
    [
        ({"kind": "save_job", "job_id": "J9"}, ("POST", "/jobs/save/J9", None)),
        ({"kind": "follow_company", "company": "Adobe"}, ("POST", "/users/me/following/companies", {"company_name": "Adobe"})),
        ({"kind": "remember", "fact": "No night shifts"}, ("POST", "/memory", {"kind": "preference", "text": "No night shifts"})),
        (
            {"kind": "save_story", "job_id": "J1", "requirement": "Dashboards", "answer": "I built one."},
            ("POST", "/cv/jd-coverage/answer", {"job_id": "J1", "requirement": "Dashboards", "answer": "I built one."}),
        ),
        (
            {
                "kind": "update_targets",
                "title": "Update search: +Supply Chain Manager",
                "payload": {"add_roles": ["Supply Chain Manager"], "locations": ["Mumbai"]},
            },
            (
                "POST",
                "/mentor/commit",
                {
                    "proposal": {
                        "kind": "update_targets",
                        "title": "Update search: +Supply Chain Manager",
                        "summary": "",
                        "payload": {"add_roles": ["Supply Chain Manager"], "locations": ["Mumbai"]},
                    }
                },
            ),
        ),
        (
            {
                "kind": "manage_track",
                "title": "Open search: Ops",
                "payload": {"action": "open", "label": "Ops", "role_titles": ["Supply Chain Manager"]},
            },
            (
                "POST",
                "/mentor/commit",
                {
                    "proposal": {
                        "kind": "manage_track",
                        "title": "Open search: Ops",
                        "summary": "",
                        "payload": {"action": "open", "label": "Ops", "role_titles": ["Supply Chain Manager"]},
                    }
                },
            ),
        ),
        (
            {
                "kind": "edit_master_cv",
                "title": "Update CV skills",
                "payload": {"skills_line": "SQL, Python"},
            },
            (
                "POST",
                "/mentor/commit",
                {
                    "proposal": {
                        "kind": "edit_master_cv",
                        "title": "Update CV skills",
                        "summary": "",
                        "payload": {"skills_line": "SQL, Python"},
                    }
                },
            ),
        ),
    ],
)
def test_a_tap_does_exactly_one_thing(card, sent):
    world = World()
    with TestClient(create_app({}, model=Script(), transport=world.transport)) as http:
        got = http.post("/tap", json=card, headers={"Authorization": f"Bearer {token('asha')}"})
    assert got.status_code == 200
    assert world.sent == [sent]


def test_a_commit_rejection_surfaces_myro_detail():
    world = World()
    world.commit_error = (409, "Upload your CV first.")
    card = {"kind": "edit_master_cv", "title": "Update CV skills", "payload": {"skills_line": "SQL"}}
    with TestClient(create_app({}, model=Script(), transport=world.transport)) as http:
        got = http.post("/tap", json=card, headers={"Authorization": f"Bearer {token('asha')}"})
    assert got.status_code == 409
    assert got.json() == {"detail": "Upload your CV first."}


def test_a_commit_tap_without_payload_does_nothing():
    world = World()
    with TestClient(create_app({}, model=Script(), transport=world.transport)) as http:
        got = http.post("/tap", json={"kind": "update_targets", "payload": {}}, headers={"Authorization": f"Bearer {token('asha')}"})
    assert (got.status_code, world.sent) == (422, [])


def test_a_tap_with_a_piece_missing_does_nothing():
    world = World()
    with TestClient(create_app({}, model=Script(), transport=world.transport)) as http:
        got = http.post("/tap", json={"kind": "save_job"}, headers={"Authorization": f"Bearer {token('asha')}"})
    assert (got.status_code, world.sent) == (422, [])


def test_the_test_page_and_qa_login_do_not_exist_in_production():
    with TestClient(create_app({"AGENT_ENV": "production"}, model=Script(), transport=World().transport)) as http:
        assert [http.get("/").status_code, http.post("/dev/session").status_code] == [404, 404]
        assert http.get("/docs").status_code == 404


def test_a_dropped_connection_is_asked_again_for_a_read_and_never_for_a_change():
    world = World()
    me = {"Authorization": f"Bearer {token('asha')}"}
    with TestClient(create_app({}, model=Script(), transport=world.transport)) as http:
        world.dropped = 1
        assert http.get("/today", headers=me).status_code == 200
        world.dropped = 1
        assert http.post("/tap", json={"kind": "save_job", "job_id": "J9"}, headers=me).status_code == 503
    assert world.sent == []


def test_recording_an_interview_moves_the_job_and_saves_the_day():
    world = World()
    with TestClient(create_app({}, model=Script(), transport=world.transport)) as http:
        me = {"Authorization": f"Bearer {token('asha')}"}
        card = {"kind": "set_stage", "job_id": "J1", "stage": "interviewing", "on": "2026-12-26"}
        assert http.post("/tap", json=card, headers=me).json() == {"done": "Recorded"}
        assert http.post("/tap", json={**card, "stage": "hired"}, headers=me).status_code == 422
    assert world.sent == [
        ("PUT", "/jobs/applications/J1", {"status": "interviewing", "surface": "mentor"}),
        ("PUT", "/jobs/applications/J1/interview", {"interview_on": "2026-12-26"}),
    ]
