"""The hourly round asks about jobs no list has confirmed, politely, and does not
believe a board that says everything closed at once."""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import listing_rounds
from app.services.job_listing_verifier import VerificationResult
from tests.supabase_fake import InMemorySupabase


def _job(number: int, host: str = "acme.wd1.myworkdayjobs.com") -> dict:
    return {
        "job_id": f"{host}-{number}",
        "job_title": "Engineer",
        "apply_url": f"https://{host}/Careers/job/Pune/Engineer_R{number}",
        "listing_confidence": "active",
    }


@pytest.fixture
def world(monkeypatch):
    """A database that answers the claim, and boards that answer the search."""

    class World:
        due: list[dict] = []
        open_ids: set[str] = set()
        refuses: set[str] = set()
        asked: list[str] = []
        told: list[dict] = []

    state = World()
    state.asked, state.told = [], []
    db = InMemorySupabase(rpcs={
        "claim_listings_to_check": lambda params: state.due[: params["p_limit"]],
        "record_listing_evidence": lambda params: state.told.append(params) or {},
    })
    state.db = db

    def board(request: httpx.Request) -> httpx.Response:
        import json
        state.asked.append(request.url.host)
        if request.url.host in state.refuses:
            return httpx.Response(429)
        wanted = json.loads(request.content)["searchText"]
        found = [{"externalPath": f"/job/Pune/Engineer_{wanted}"}] if wanted in state.open_ids else []
        return httpx.Response(200, json={"total": len(found), "jobPostings": found})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(listing_rounds.httpx, "AsyncClient",
                        lambda **_: real_client(transport=httpx.MockTransport(board)))
    monkeypatch.setattr(listing_rounds, "get_supabase_admin_batch", lambda: db)
    monkeypatch.setattr(listing_rounds, "PAUSE_SECONDS", 0)
    return state


def test_open_jobs_are_confirmed_and_closed_ones_closed(world) -> None:
    world.due = [_job(1), _job(2)]
    world.open_ids = {"R1"}

    summary = listing_rounds.run_round()

    assert {told["p_job_ids"][0][-1]: told["p_kind"] for told in world.told} == {
        "1": "checked_open", "2": "checked_closed",
    }
    assert summary["results"] == {"seen_live": 1, "closed": 1}


def test_a_round_leaves_a_heartbeat_even_with_nothing_due(world) -> None:
    listing_rounds.run_round()

    (row,) = world.db.tables["listing_upkeep"]
    assert row["step"] == "check_round" and row["result"]["claimed"] == 0


def test_a_board_that_refuses_is_left_alone_and_its_jobs_are_not_blamed(world) -> None:
    """Accenture answered eight questions on 2026-12-24 and then refused. Two
    unanswered checks hide a job, and it was us being refused, not the jobs."""
    world.due = [_job(n) for n in range(8)] + [_job(1, "other.wd1.myworkdayjobs.com")]
    world.refuses = {"acme.wd1.myworkdayjobs.com"}
    world.open_ids = {"R1"}

    listing_rounds.run_round()

    # Each question to a refusing board is a search, then the page itself.
    assert world.asked.count("acme.wd1.myworkdayjobs.com") == 2 * listing_rounds.STOP_AFTER_REFUSALS
    assert [told["p_job_ids"] for told in world.told] == [["other.wd1.myworkdayjobs.com-1"]]


def test_one_refusal_among_answers_is_still_reported(world) -> None:
    """A single job that will not answer is about that job."""
    from app.services.job_listing_verifier import VerificationTarget
    import asyncio

    outcomes = iter(["seen_live", "blocked", "seen_live"])

    async def verify(target, _client):
        return VerificationResult(target.job_id, next(outcomes), "strong", "workday", 200, target.apply_url)

    original = listing_rounds.verify_listing
    listing_rounds.verify_listing = verify
    try:
        queue = [VerificationTarget(str(n), "https://a.example/x", "Engineer") for n in range(3)]
        results = asyncio.run(listing_rounds._ask_host(queue, None))
    finally:
        listing_rounds.verify_listing = original
    assert [result.result for result in results] == ["seen_live", "blocked", "seen_live"]


def test_a_board_that_moved_does_not_close_its_jobs(world) -> None:
    """A renamed Workday site answers 200 with nothing for every job."""
    world.due = [_job(n) for n in range(12)] + [_job(n, "other.wd1.myworkdayjobs.com") for n in range(2)]

    listing_rounds.run_round()

    assert {told["p_job_ids"][0].split("-")[0] for told in world.told} == {"other.wd1.myworkdayjobs.com"}


def test_an_ordinary_share_of_closures_is_believed() -> None:
    results = [
        VerificationResult(str(n), "closed" if n < 4 else "seen_live", "strong", "workday", 200, "https://a.example/x")
        for n in range(12)
    ]
    assert listing_rounds.withhold_mass_closures(results) == results


def test_two_rounds_never_overlap(world) -> None:
    assert listing_rounds._running.acquire(blocking=False)
    try:
        assert listing_rounds.run_round() == {"skipped": "already running"}
    finally:
        listing_rounds._running.release()


def test_the_endpoint_needs_the_cron_secret_and_production(monkeypatch) -> None:
    monkeypatch.setenv("MYRO_ANALYTICS_REFRESH_SECRET", "s3cret-value-123")
    ran: list[bool] = []
    monkeypatch.setattr(listing_rounds, "run_round", lambda: ran.append(True))
    with TestClient(app) as client:
        refused = client.post("/internal/listings/check", headers={"X-Myro-Refresh-Secret": "wrong-value-1234"})
        not_here = client.post("/internal/listings/check", headers={"X-Myro-Refresh-Secret": "s3cret-value-123"})
    assert (refused.status_code, not_here.status_code) == (403, 409)
    assert ran == []
