"""Who gets in, and how much they may use."""
from __future__ import annotations

from fastapi.testclient import TestClient

from career_agent.server import create_app
from tests.world import Script, World, token


def live(world: World, model: Script | None = None, **env: str) -> TestClient:
    return TestClient(create_app({"AGENT_ENV": "production", **env}, model=model or Script(), transport=world.transport))


def me(person: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(person)}"}


def test_it_is_open_to_everyone_signed_in():
    with live(World()) as http:
        assert http.get("/today", headers=me("asha")).status_code == 200
        assert http.get("/today", headers=me("stranger")).status_code == 401


def test_locked_it_opens_only_for_invited_people_and_people_who_paid():
    world = World()
    world.people |= {"meera"}
    world.paid = {"ravi"}
    with live(world, AGENT_OPEN_TO="paid", AGENT_INVITED="asha, someone-else") as http:
        assert "Apply Pack" in http.get("/today", headers=me("meera")).json()["detail"]
        got = {person: http.get("/today", headers=me(person)).status_code for person in ("asha", "ravi", "meera")}
    assert got == {"asha": 200, "ravi": 200, "meera": 403}


def test_a_day_has_a_limit_per_person_and_todays_question_stays_free():
    said = {"messages": [{"role": "user", "content": "Hi"}]}
    with live(World(), Script("Hi.", "Hi.", "Hi."), AGENT_DAILY_USES="2") as http:
        assert [http.post("/ask", json=said, headers=me("asha")).status_code for _ in range(3)] == [200, 200, 429]
        assert http.post("/ask", json=said, headers=me("ravi")).status_code == 200
        assert http.get("/today", headers=me("asha")).status_code == 200


def test_the_scoreboard_is_for_owners():
    with live(World(), AGENT_OWNERS="ravi") as http:
        assert http.get("/scoreboard", headers=me("asha")).status_code == 404
        assert http.get("/scoreboard", headers=me("ravi")).json()["people_returned"] == 0


def test_due_is_free_requires_auth_and_uses_no_model():
    model = Script()
    with live(World(), model) as http:
        assert http.get("/due", headers=me("stranger")).status_code == 401
        resp = http.get("/due", headers=me("asha"))
        assert resp.status_code == 200
        assert resp.json() == {"due": False, "due_count": 0, "done_today": 0, "next_due": None}
        assert model.shown == []
