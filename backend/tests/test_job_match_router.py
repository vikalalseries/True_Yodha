from fastapi.testclient import TestClient

from app.deps import Principal, get_principal
from app.main import app
from app.repositories.jobs import get_token_jobs_repository


# The direction every fake person is aiming at, and the CV it was read against.
_DIRECTION = {"target_role_titles": ["Data Engineer"], "target_seniority": "mid", "target_locations": ["Bengaluru"]}
_BASELINE = 7


def _judged(**fields) -> dict:
    """An eval row judged for `_DIRECTION` under today's rules (Verdict Currency
    `current`). A row with neither key cannot say whose it is, and leaves the band."""
    from app.services import onboarding_service

    profile = {**_DIRECTION, "baseline_version_id": _BASELINE}
    return {
        "eval_context_hash": onboarding_service.eval_context_key(profile),
        "target_context_hash": onboarding_service.context_key(profile),
        **fields,
    }


class _FakeJobsRepo:
    def __init__(
        self,
        *,
        stack: list[dict] | None = None,
        new_jobs: int = 0,
        dismissed_ids: list[str] | None = None,
        saved_ids: list[str] | None = None,
        evals: dict[str, dict] | None = None,
        passed_on: list[str] | None = None,
    ) -> None:
        self.dismissed: list[tuple[str, str]] = []
        self._passed_on = passed_on or []
        self.cleared_passed_on = False
        self._stack = stack or []
        self._new_jobs = new_jobs
        self._dismissed_ids = dismissed_ids or []
        self._saved_ids = saved_ids or []
        self._evals = evals or {}
        self.count_markers: list[int] = []
        self.exposures: list[tuple[str, str, list[str]]] = []
        self.dismissed_reads = 0
        self.freshness_profile: dict = {}

    def match_freshness_inputs(self, user_id: str) -> dict:
        # `{}` reads as `no_direction`, the state that changes no verdict — the
        # same answer these tests asserted before Match Freshness existed.
        return dict(self.freshness_profile)

    def get_saved_job_ids(self, user_id: str) -> list[str]:
        return list(self._saved_ids)

    def get_followed_company_names(self, user_id: str) -> list[str]:
        return []

    def get_list_columns(self, user_id: str) -> dict:
        return dict(_DIRECTION)

    def get_latest_baseline_id(self, user_id: str) -> int:
        return _BASELINE

    def passed_on_directions(self, user_id: str) -> list[str]:
        return list(self._passed_on)

    def clear_passed_on(self, user_id: str) -> None:
        self._passed_on = []
        self.cleared_passed_on = True

    def get_cached_match_evals(
        self, user_id: str, job_ids: list[str], *, full: bool = False
    ) -> dict[str, dict]:
        return {jid: self._evals[jid] for jid in job_ids if jid in self._evals}

    def dismiss_dashboard_job_card(self, user_id: str, job_id: str) -> None:
        self.dismissed.append((user_id, job_id))

    def get_user_match_stack(
        self, user_id: str, *, dismissed: set[str] | None = None
    ) -> list[dict]:
        return self._stack

    def get_feed_updated_at(self) -> str | None:
        return None

    def get_dismissed_job_card_ids(self, user_id: str) -> list[str]:
        self.dismissed_reads += 1
        return list(self._dismissed_ids)

    def count_new_jobs_since(self, since) -> int:
        self.count_markers.append(since)
        return self._new_jobs

    def last_match_run_at(self, _user_id: str):
        from datetime import datetime

        raw = self._stack[0].get("computed_at") if self._stack else None
        return datetime.fromisoformat(str(raw)) if raw else None

    def count_new_jobs_for_user(self, user_id: str) -> int:
        computed_at = self.last_match_run_at(user_id)
        if computed_at is None:
            return 0
        return self.count_new_jobs_since(computed_at)

    def record_recommendation_exposures(
        self, user_id: str, rows: list[dict], *, surface: str
    ) -> int:
        self.exposures.append(
            (user_id, surface, [str(row["job_id"]) for row in rows])
        )
        return len(rows)

    # compute_match_health lookups — empty defaults keep the health path at
    # "empty" (no skills → no failure) for these router tests.
    def has_computed_matches(self, user_id: str) -> bool:
        return False

    def get_user_skill_rows(self, user_id: str) -> list[dict]:
        return []

    def get_existing_match_job_ids(self, user_id: str) -> list[str]:
        return [str(row["job_id"]) for row in self._stack]


def test_matches_new_jobs_count_skipped_when_never_matched() -> None:
    # No persisted matches → no baseline → "new since last match" is meaningless,
    # so the count is 0 and the (potentially expensive) count query never runs.
    repo = _FakeJobsRepo(stack=[], new_jobs=99)
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/matches")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["new_jobs_count"] == 0
    assert repo.count_markers == []


def test_matches_new_jobs_count_uses_landing_timestamp() -> None:
    """The count is "landed after MY last match", to the second. It used to round
    the user's match time down to a YYYYMMDD int and compare against the scraper's
    own date marker — which made a batch imported the day after its scrape run
    permanently invisible to everyone who had matched since."""
    repo = _FakeJobsRepo(
        stack=[{"id": 1, "job_id": "j1", "computed_at": "2026-06-04T09:00:00+00:00"}],
        new_jobs=7,
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/matches")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["new_jobs_count"] == 7
    # The exact compute instant, not a date bucket.
    assert [dt.isoformat() for dt in repo.count_markers] == ["2026-06-04T09:00:00+00:00"]
    assert repo.exposures == [("u1", "dashboard", ["j1"])]
    # The dismissed-card set is read ONCE per request. It used to be read twice
    # — inside get_user_match_stack to filter, and again to build the response's
    # dismissed_job_ids — which on this Railway<->Supabase path costs a whole
    # extra ~150-300ms round trip for a set already in memory.
    assert repo.dismissed_reads == 1


def test_retry_accepted_when_overlap_only(monkeypatch) -> None:
    # Matches exist but none vetted → free re-vet is allowed and enqueues work.
    repo = _FakeJobsRepo(stack=[{"job_id": "j1", "overall_score": None}])
    enqueued: list = []
    from app.services import background
    monkeypatch.setattr(background, "enqueue", lambda *a, **k: enqueued.append((a, k)))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.post("/jobs/matches/retry")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body == {"accepted": True, "match_health": "overlap_only"}
    assert len(enqueued) == 1


def test_retry_refused_when_vetted(monkeypatch) -> None:
    # A vetted user can't use the free re-vet to dodge the paid refresh.
    repo = _FakeJobsRepo(stack=[{"job_id": "j1", "overall_score": 4.5}])
    enqueued: list = []
    from app.services import background
    monkeypatch.setattr(background, "enqueue", lambda *a, **k: enqueued.append((a, k)))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.post("/jobs/matches/retry")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json() == {"accepted": False, "match_health": "vetted"}
    assert enqueued == []


def _pick_stack_row(
    job_id: str,
    *,
    company: str = "Paytm",
    title: str = "Growth Management - Manager",
    city: str = "Bengaluru",
    score: float = 4.4,
    rec: str = "Apply",
    overlap: float = 70.0,
    seniority: str = "compatible",
    pick_reason: str | None = "A direct mirror of your growth work.",
    summary: str | None = None,
    eval_fields: dict | None = None,
) -> dict:
    return {
        "job_id": job_id,
        "overall_score": score,
        "recommendation": rec,
        "grade": "A",
        "overlap_score": overlap,
        "seniority_compatibility": seniority,
        "legitimacy_tier": "high_confidence",
        "pick_reason": pick_reason,
        "summary": summary,
        "matched_skills": ["Revenue Growth"],
        **_judged(**(eval_fields or {})),
        "jobs": {
            "job_title": title,
            "company_name": company,
            "location_city": city,
            "location_country": "India",
            "main_skills": ["Revenue Growth"],
            "first_seen": 20260915,
            "is_active": True,
            "listing_confidence": "active",
            "job_description": "Full role description " * 25,
        },
    }


def test_agent_picks_empty_when_no_picks() -> None:
    # No qualifying picks → empty band → the frontend never renders it.
    repo = _FakeJobsRepo(stack=[])
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/agent-picks")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 0
    assert body["picks"] == []


def test_agent_picks_derives_live_shortlist_and_blanks_duplicate_comment() -> None:
    repo = _FakeJobsRepo(
        stack=[
            _pick_stack_row("j1", score=4.5, pick_reason="A direct mirror of your growth work."),
            # Downgraded Grade D / 58 Stretch job must NEVER appear as a pick.
            _pick_stack_row("downgraded", company="Google", score=2.9, rec="Skip", pick_reason="Diverges from Data & AI."),
            # 3rd-person evaluator summary without clean pick_reason must NEVER leak.
            _pick_stack_row("third-person", company="Meta", score=4.8, pick_reason=None, summary="Strong fit for the candidate."),
        ]
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/agent-picks")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    pick = body["picks"][0]
    assert pick["job_id"] == "j1"
    assert pick["agent_rank"] == 1
    assert pick["agent_tier"] == "bullseye"
    assert pick["agent_comment"] == ""
    assert pick["pick_reason"] == "A direct mirror of your growth work."
    assert pick["verdict"] == "strong"
    assert pick["match_score"] == 90
    assert pick["is_strong"] is True
    assert pick["rereading"] is False
    assert repo.exposures == [("u1", "agent_pick", ["j1"])]


def test_agent_picks_carry_the_match_verdict() -> None:
    repo = _FakeJobsRepo(
        stack=[
            _pick_stack_row(
                "j1",
                company="Accenture",
                title="Data Engineer",
                score=4.2,
                overlap=70.0,
                pick_reason="Your Python pipeline work directly fits.",
            )
        ]
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/agent-picks")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    pick = response.json()["picks"][0]
    assert pick["verdict"] == "strong"
    assert pick["match_score"] == 84
    assert pick["is_strong"] is True
    assert pick["agent_rank"] == 1


def test_dismiss_match_card_marks_card_removed_for_current_user() -> None:
    repo = _FakeJobsRepo()
    app.dependency_overrides[get_principal] = lambda: Principal(id="user-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo

    try:
        with TestClient(app) as client:
            response = client.delete("/jobs/matches/job-456")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 204
    assert repo.dismissed == [("user-123", "job-456")]


def test_matches_excludes_dismissed_cards_after_concurrent_fetch() -> None:
    """The dismissed filter moved OUT of get_user_match_stack and into the
    router, so the stack read no longer has to wait for the dismissed read
    (ARCHITECTURE_READ_PATH.md S4-followup: both now run in one concurrent
    wave). This guards the relocated behaviour — a dismissed job must still
    never reach the response, and must not be counted in `total`.
    """
    repo = _FakeJobsRepo(
        stack=[
            {"id": 1, "job_id": "keep-1", "overall_score": 80},
            {"id": 2, "job_id": "dropped", "overall_score": 90},
            {"id": 3, "job_id": "keep-2", "overall_score": 70},
        ],
        dismissed_ids=["dropped"],
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/matches")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    returned = [j["job_id"] for j in body["jobs"]]
    assert returned == ["keep-1", "keep-2"]
    assert body["total"] == 2
    # Still surfaced to the client, and still read exactly once.
    assert body["dismissed_job_ids"] == ["dropped"]
    assert repo.dismissed_reads == 1
    # The exposure ledger records what the user actually saw, not the dropped card.
    assert repo.exposures == [("u1", "dashboard", ["keep-1", "keep-2"])]


def _stub_dispatch(monkeypatch, seen: list) -> None:
    """Stand in for compute so these tests exercise pricing + serialization only."""
    from app.services.job_refresh import _dispatch
    from app.services.job_refresh.types import RefreshTicket

    async def _fake(*, user_id, batch_week, excluded_job_ids, xp_charged, new_coin_balance):
        seen.append({"xp_charged": xp_charged, "new_coin_balance": new_coin_balance})
        return RefreshTicket(
            id="ticket-1",
            state="queued",
            xp_charged=xp_charged,
            new_coin_balance=new_coin_balance,
            batch_week=batch_week,
            progress_label="Waiting to start",
        )

    monkeypatch.setattr(_dispatch, "cannot_run", lambda: False)
    monkeypatch.setattr(_dispatch, "dispatch", _fake)


def test_refresh_free_run_reports_a_null_balance(monkeypatch) -> None:
    """A Myro-initiated run is free, so no charge happens and there is no new
    balance to report — the client keeps the number it has.

    This 500'd in prod (2026-08-08 08:09:36) because `RefreshTicketResponse`
    demanded an int. The dispatch-layer test already asserted None; nothing
    exercised the response model, which is where it actually raised.
    """
    repo = _FakeJobsRepo(
        stack=[{"job_id": "j1", "computed_at": "2026-06-04T09:00:00+00:00"}],
        new_jobs=7,
    )
    seen: list = []
    _stub_dispatch(monkeypatch, seen)
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.post("/jobs/refresh")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 202
    body = response.json()
    assert body["xp_charged"] == 0
    assert body["new_coin_balance"] is None
    assert body["id"] == "ticket-1"
    # The wallet was never touched — free means free, not "charged 0 then read".
    assert seen == [{"xp_charged": 0, "new_coin_balance": None}]


def test_refresh_run_has_no_flat_charge_and_refuses_at_zero_coins(monkeypatch, judgment_wallet) -> None:
    """#68 P4: Match Run's flat charge is gone; judging meters 1 coin per job
    and refuses upfront at 0 coins so the ₹199 door opens."""
    repo = _FakeJobsRepo(
        stack=[{"job_id": "j1", "computed_at": "2026-06-04T09:00:00+00:00"}],
        new_jobs=0,
    )
    seen: list = []
    _stub_dispatch(monkeypatch, seen)
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.post("/jobs/refresh")
            assert response.status_code == 202
            body = response.json()
            assert body["xp_charged"] == 0
            assert body["new_coin_balance"] is None

            judgment_wallet.balance = 0
            short = client.post("/jobs/refresh")
            assert short.status_code == 400
            assert short.headers.get("X-Myro-Error-Code") == "insufficient_xp"
            assert short.json()["detail"]["code"] == "insufficient_xp"
    finally:
        app.dependency_overrides.clear()


def test_the_band_names_the_directions_it_stopped_picking() -> None:
    """A rule the user can only infer from what is missing is not one they can
    argue with — so the band says it, and the way back is one call that keeps
    every skip they made."""
    repo = _FakeJobsRepo(stack=[], passed_on=["Engineering & Data"])
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            assert client.get("/jobs/agent-picks").json()["passed_on"] == ["Engineering & Data"]
            assert client.delete("/jobs/agent-picks/passed-on").status_code == 204
            assert repo.cleared_passed_on is True
            assert client.get("/jobs/agent-picks").json()["passed_on"] == []
    finally:
        app.dependency_overrides.clear()


def test_retry_accepted_when_the_direction_was_never_searched(monkeypatch) -> None:
    """The row that looks vetted was written by the /market warmer, not by a run
    for this direction. Meera Iyer read `vetted` for 78 days on exactly
    this shape — a stack of rows and a `last_match_run_at` older than her target."""
    repo = _FakeJobsRepo(stack=[{"job_id": "j1", "overall_score": 4.5}])
    repo.freshness_profile = {
        "target_role_titles": ["Digital Marketing"],
        "target_updated_at": "2026-09-19T08:03:29+00:00",
        "last_match_run_at": "2026-07-03T11:25:31+00:00",
    }
    enqueued: list = []
    from app.services import background
    monkeypatch.setattr(background, "enqueue", lambda *a, **k: enqueued.append((a, k)))
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            retry = client.post("/jobs/matches/retry")
    finally:
        app.dependency_overrides.clear()
    assert retry.json() == {"accepted": True, "match_health": "stale_direction"}
    assert len(enqueued) == 1


def test_a_pick_from_a_left_direction_leaves_the_band_and_a_stale_one_is_reread() -> None:
    """#55 S2. Picks are derived live from `user_job_matches`, so a verdict for
    a left direction is dropped immediately and a stale one sorts after current
    verdicts with `rereading=True`."""
    from app.services import onboarding_service

    left = {**_DIRECTION, "target_role_titles": ["Sales Manager"], "baseline_version_id": _BASELINE}
    repo = _FakeJobsRepo(
        stack=[
            _pick_stack_row("now", company="Firm A", score=4.4),
            _pick_stack_row(
                "left",
                company="Firm B",
                score=4.8,
                eval_fields={
                    "eval_context_hash": onboarding_service.eval_context_key(left),
                    "target_context_hash": onboarding_service.context_key(left),
                },
            ),
            _pick_stack_row(
                "older-prompt",
                company="Firm C",
                score=4.9,
                eval_fields={"eval_context_hash": "an-older-prompt"},
            ),
        ]
    )
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            body = client.get("/jobs/agent-picks").json()
    finally:
        app.dependency_overrides.clear()

    assert [(p["job_id"], p["rereading"]) for p in body["picks"]] == [
        ("now", False), ("older-prompt", True),
    ]
    assert repo.exposures == [("u1", "agent_pick", ["now", "older-prompt"])]


def test_a_pick_the_list_would_not_admit_leaves_the_band() -> None:
    """A pick in a city the person stopped looking in is barred by Admission."""
    repo = _FakeJobsRepo(stack=[_pick_stack_row("chennai", city="Chennai", score=4.4)])
    repo.get_list_columns = lambda _uid: {**_DIRECTION, "target_locations": ["Bengaluru"],  # type: ignore[method-assign]
                                          "target_location_countries": ["India"]}
    app.dependency_overrides[get_principal] = lambda: Principal(id="u1")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            body = client.get("/jobs/agent-picks").json()
    finally:
        app.dependency_overrides.clear()

    assert body["picks"] == []
