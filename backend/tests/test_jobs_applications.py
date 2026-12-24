from datetime import datetime, timezone
from typing import Any

from fastapi.testclient import TestClient

from app.deps import CurrentUser, get_current_user
from app.main import app
from app.repositories.cv import get_token_cv_repository
from app.repositories.jobs import get_token_jobs_repository
from app.repositories.notifications import get_notifications_repository


class _FakeJobsRepository:
    def __init__(self) -> None:
        self.dismissed_saved_jobs: list[tuple[str, str]] = []
        self.restored_saved_jobs: list[tuple[str, str]] = []
        self.dismiss_result = True
        self.restore_result = True
        self.apply_intents: list[tuple[str, str, dict[str, str]]] = []
        self.applications_rows: list[dict[str, Any]] = []
        self.skill_keys: set[str] = set()
        self.match_evals: dict[str, dict[str, Any]] = {}
        self.application_rows_by_job: dict[str, dict[str, Any]] = {}
        self.application_upserts: list[tuple[str, str, dict[str, Any]]] = []
        self.pending_intent_job_ids: set[str] = set()
        self.answered: list[tuple[str, str]] = []

    def get_pending_apply_intent_job_ids(
        self, user_id: str, *, older_than: Any, newer_than: Any
    ) -> set[str]:
        assert user_id == "user-123"
        assert newer_than < older_than
        return self.pending_intent_job_ids

    def answer_apply_intents(self, user_id: str, job_id: str) -> None:
        self.answered.append((user_id, job_id))

    def dismiss_saved_job(self, user_id: str, job_id: str) -> bool:
        self.dismissed_saved_jobs.append((user_id, job_id))
        return self.dismiss_result

    def restore_saved_job(self, user_id: str, job_id: str) -> bool:
        self.restored_saved_jobs.append((user_id, job_id))
        return self.restore_result

    def record_apply_intent(
        self,
        user_id: str,
        job_id: str,
        intent: dict[str, str],
    ) -> None:
        self.apply_intents.append((user_id, job_id, intent))

    def get_user_applications(self, user_id: str) -> list[dict[str, Any]]:
        assert user_id == "user-123"
        return self.applications_rows

    def user_skill_keys(self, user_id: str) -> set[str]:
        assert user_id == "user-123"
        return self.skill_keys

    def get_cached_match_evals(
        self, user_id: str, job_ids: list[str], *, full: bool = False,
    ) -> dict[str, dict[str, Any]]:
        assert user_id == "user-123"
        assert full is False
        return {job_id: self.match_evals[job_id] for job_id in job_ids if job_id in self.match_evals}

    def get_application_with_job(self, user_id: str, job_id: str) -> dict[str, Any] | None:
        assert user_id == "user-123"
        return self.application_rows_by_job.get(job_id)

    def upsert_application(self, user_id: str, job_id: str, updates: dict[str, Any]) -> None:
        assert user_id == "user-123"
        self.application_upserts.append((user_id, job_id, updates))
        row = self.application_rows_by_job.get(job_id, _make_application_row(
            app_id=1,
            job_id=job_id,
            company="Acme",
        ))
        row.update(updates)
        self.application_rows_by_job[job_id] = row

    def update_application_interview_date(
        self, user_id: str, job_id: str, interview_on: Any
    ) -> bool:
        assert user_id == "user-123"
        row = self.application_rows_by_job.get(job_id)
        if not row:
            return False
        row["interview_on"] = interview_on.isoformat() if hasattr(interview_on, "isoformat") else interview_on
        return True


class _FakeCVRepository:
    def __init__(self, latest: dict[str, dict[str, Any]] | None = None) -> None:
        self._latest = latest or {}
        self.batch_calls: list[list[str]] = []

    def latest_for_jobs(self, user_id: str, job_ids: list[str] | None = None) -> dict[str, dict[str, Any]]:
        assert user_id == "user-123"
        return self.own_cvs

    #: CVs written for one job each, by job id.
    own_cvs: dict[str, dict[str, Any]] = {}

    def latest_for_thread_batch(
        self, user_id: str, company_names: list[str]
    ) -> dict[str, dict[str, Any]]:
        assert user_id == "user-123"
        self.batch_calls.append(list(company_names))
        return self._latest


class _FakeNotificationsRepository:
    def resolve_collection_attention(self, _user_id: str, _job_id: str) -> None:
        return None


def test_remove_saved_job_records_not_interested_without_deleting_match() -> None:
    repo = _FakeJobsRepository()

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_notifications_repository] = _FakeNotificationsRepository

    try:
        with TestClient(app) as client:
            response = client.delete("/jobs/tracker/job-456")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 204
    assert repo.dismissed_saved_jobs == [("user-123", "job-456")]


def test_submitted_application_cannot_be_removed_from_collections() -> None:
    repo = _FakeJobsRepository()
    repo.dismiss_result = False

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_notifications_repository] = _FakeNotificationsRepository

    try:
        with TestClient(app) as client:
            response = client.delete("/jobs/tracker/job-456")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert response.json()["detail"] == "Only saved jobs can be removed from Collections."
    assert response.json()["correlation_id"]


def test_undo_restores_saved_job_and_clears_not_interested() -> None:
    repo = _FakeJobsRepository()

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo

    try:
        with TestClient(app) as client:
            response = client.post("/jobs/tracker/job-456/restore")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 204
    assert repo.restored_saved_jobs == [("user-123", "job-456")]


def test_apply_click_records_an_attempt_without_marking_application_applied() -> None:
    repo = _FakeJobsRepository()

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo

    try:
        with TestClient(app) as client:
            response = client.post(
                "/jobs/job-456/apply-intents",
                json={
                    "client_event_id": "123e4567-e89b-12d3-a456-426614174000",
                    "surface": "market",
                    "destination_type": "direct_role",
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 204
    assert repo.apply_intents == [
        (
            "user-123",
            "job-456",
            {
                "client_event_id": "123e4567-e89b-12d3-a456-426614174000",
                "surface": "market",
                "destination_type": "direct_role",
            },
        )
    ]
    # A click with no row files the job as saved, so the question has a home.
    assert repo.application_upserts == [
        ("user-123", "job-456", {"status": "saved", "source": "user_discovery"})
    ]


def test_apply_click_on_a_tracked_job_leaves_its_row_alone() -> None:
    repo = _FakeJobsRepository()
    repo.application_rows_by_job["job-456"] = _make_application_row(
        app_id=7, job_id="job-456", company="Acme"
    )
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.post(
                "/jobs/job-456/apply-intents",
                json={
                    "client_event_id": "123e4567-e89b-12d3-a456-426614174001",
                    "surface": "collections",
                    "destination_type": "direct_role",
                },
            )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 204
    assert repo.application_upserts == []


def test_not_yet_answers_the_question_so_it_stops() -> None:
    repo = _FakeJobsRepository()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            response = client.post("/jobs/job-456/apply-intents/answer")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 204
    assert repo.answered == [("user-123", "job-456")]


def test_get_applications_flags_an_unanswered_click_on_a_saved_row_only() -> None:
    repo = _FakeJobsRepository()
    applied = _make_application_row(app_id=2, job_id="sent", company="Sent Co")
    applied["status"] = "applied"
    repo.applications_rows = [
        _make_application_row(app_id=1, job_id="owed", company="Owed Co"),
        applied,
    ]
    repo.pending_intent_job_ids = {"owed", "sent"}
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_token_cv_repository] = lambda: _FakeCVRepository(latest={})
    try:
        with TestClient(app) as client:
            response = client.get("/jobs/applications")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    flags = {row["job_id"]: row["pending_apply"] for row in response.json()}
    assert flags == {"owed": True, "sent": False}


def test_saving_a_discovered_job_writes_the_saved_intent() -> None:
    """The canonical claim. This assertion used to ride on the priority heart,
    which also created a saved row as a side effect; the heart is gone (zero
    presses in five weeks live) and `POST /jobs/save` is the one save path."""
    repo = _FakeJobsRepository()
    repo.application_rows_by_job["job-456"] = _make_application_row(
        app_id=1, job_id="job-456", company="Acme",
    )

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo

    try:
        with TestClient(app) as client:
            response = client.post("/jobs/save/job-456")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    assert repo.application_upserts[0][0:2] == ("user-123", "job-456")
    assert repo.application_upserts[0][2] == {"status": "saved", "source": "user_discovery"}


def _make_application_row(
    *, app_id: int, job_id: str, company: str, status: str = "saved",
) -> dict[str, Any]:
    return {
        "id": app_id,
        "job_id": job_id,
        "status": status,
        "source": "user_discovery",
        "applied_at": None,
        "response_at": None,
        "checkin_sent_at": None,
        "followed_up_at": None,
        "closed_at": None,
        "offer_received_at": None,
        "notes": None,
        "created_at": datetime(2026, 5, 1, tzinfo=timezone.utc).isoformat(),
        "last_stage_changed_at": None,
        "jobs": {"job_title": "Senior PM", "company_name": company, "job_description": ""},
    }


def test_get_applications_attaches_cv_badge_for_companies_with_thread() -> None:
    """CV3/CV4 — tracker list carries cv_badge per row from the Company CV Thread."""
    repo = _FakeJobsRepository()
    repo.applications_rows = [
        _make_application_row(app_id=1, job_id="cap-pm-1", company="Capgemini"),
        _make_application_row(app_id=2, job_id="cap-pm-2", company="Capgemini"),
        _make_application_row(app_id=3, job_id="ms-pm-1",  company="Microsoft"),
    ]
    cv_repo = _FakeCVRepository(
        latest={
            "Capgemini": {
                "id": 41,
                "user_version_number": 7,
                "kind": "polished",
            },
        },
    )

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_token_cv_repository] = lambda: cv_repo

    try:
        with TestClient(app) as client:
            response = client.get("/jobs/applications")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 3

    # Same Capgemini badge across both Capgemini rows — Company CV Thread invariant.
    cap_badges = [row["cv_badge"] for row in body if row["job_id"].startswith("cap-")]
    assert cap_badges == [
        {"version_id": 41, "version_number": 7, "kind": "polished", "polished": True},
        {"version_id": 41, "version_number": 7, "kind": "polished", "polished": True},
    ]
    # Microsoft has no thread → null badge.
    ms_row = next(row for row in body if row["job_id"] == "ms-pm-1")
    assert ms_row["cv_badge"] is None
    # One batched lookup with both distinct companies (order-insensitive).
    assert len(cv_repo.batch_calls) == 1
    assert sorted(cv_repo.batch_calls[0]) == ["Capgemini", "Capgemini", "Microsoft"]


def test_get_applications_enriches_card_with_skill_split_and_location() -> None:
    """An extension-added job renders the full FeedCard: its skills split into
    ✓matched / ✗missing against the CV, plus location/meta pass-through."""
    repo = _FakeJobsRepository()
    repo.skill_keys = {"python (programming language)", "sql"}
    row = _make_application_row(app_id=7, job_id="ext-1", company="Google")
    row["jobs"].update({
        "main_skills": ["Python (Programming Language)", "SQL", "Kubernetes"],
        "location": "Bengaluru",
        "location_mode": "hybrid",
        "seniority_level": "Senior",
    })
    repo.applications_rows = [row]

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_token_cv_repository] = lambda: _FakeCVRepository(latest={})

    try:
        with TestClient(app) as client:
            response = client.get("/jobs/applications")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    card = response.json()[0]
    assert card["matched_skills"] == ["Python (Programming Language)", "SQL"]
    assert card["missing_skills"] == ["Kubernetes"]
    assert card["skills"] == ["Python (Programming Language)", "SQL", "Kubernetes"]
    assert card["location"] == "Bengaluru"
    assert card["location_mode"] == "hybrid"
    assert card["seniority_level"] == "Senior"


def test_get_applications_carries_the_durable_match_score_for_next_action_ranking() -> None:
    repo = _FakeJobsRepository()
    repo.applications_rows = [
        _make_application_row(app_id=1, job_id="best", company="Best Co"),
    ]
    repo.match_evals = {"best": {"overlap_score": 72.4, "overall_score": 4.6}}

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_token_cv_repository] = lambda: _FakeCVRepository(latest={})

    try:
        with TestClient(app) as client:
            response = client.get("/jobs/applications")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()[0]["match_score"] == 92


def test_get_applications_returns_empty_badges_when_no_thread_data() -> None:
    repo = _FakeJobsRepository()
    repo.applications_rows = [
        _make_application_row(app_id=10, job_id="acme-pm-1", company="Acme"),
    ]
    cv_repo = _FakeCVRepository(latest={})

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_token_cv_repository] = lambda: cv_repo

    try:
        with TestClient(app) as client:
            response = client.get("/jobs/applications")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()[0]["cv_badge"] is None


def test_get_applications_short_circuits_enrichment_when_empty() -> None:
    """A user with no saved jobs should pay one read, not five (also speeds up
    GET /home/bootstrap)."""
    repo = _FakeJobsRepository()
    repo.applications_rows = []
    cv_repo = _FakeCVRepository(latest={})
    called: list[str] = []
    repo.get_cached_match_evals = lambda *_a, **_k: called.append("evals") or {}  # type: ignore[method-assign]
    repo.user_skill_keys = lambda *_a, **_k: called.append("skills") or set()  # type: ignore[method-assign]
    repo.get_pending_apply_intent_job_ids = lambda *_a, **_k: called.append("pending") or set()  # type: ignore[method-assign]

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    app.dependency_overrides[get_token_cv_repository] = lambda: cv_repo

    try:
        with TestClient(app) as client:
            response = client.get("/jobs/applications")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == []
    assert called == []
    assert cv_repo.batch_calls == []


def test_update_interview_date_404_when_no_application() -> None:
    repo = _FakeJobsRepository()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            resp = client.put(
                "/jobs/applications/nonexistent-job/interview",
                json={"interview_on": "2026-12-28"},
            )
            assert resp.status_code == 404
            assert resp.json()["detail"] == "Application not found."
    finally:
        app.dependency_overrides.clear()


def test_update_interview_date_422_when_in_past() -> None:
    repo = _FakeJobsRepository()
    repo.application_rows_by_job["job-1"] = _make_application_row(app_id=1, job_id="job-1", company="Acme")
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            resp = client.put(
                "/jobs/applications/job-1/interview",
                json={"interview_on": "2020-01-01"},
            )
            assert resp.status_code == 422
            assert resp.json()["detail"] == "Interview date cannot be in the past."
    finally:
        app.dependency_overrides.clear()


def test_update_interview_date_sets_and_clears() -> None:
    repo = _FakeJobsRepository()
    repo.application_rows_by_job["job-1"] = _make_application_row(app_id=1, job_id="job-1", company="Acme")
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-123", email=None, token="token-123")
    app.dependency_overrides[get_token_jobs_repository] = lambda: repo
    try:
        with TestClient(app) as client:
            # Set interview date to a future date
            resp = client.put(
                "/jobs/applications/job-1/interview",
                json={"interview_on": "2026-12-30"},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["interview_on"] == "2026-12-30"

            # Clear interview date with null
            resp_clear = client.put(
                "/jobs/applications/job-1/interview",
                json={"interview_on": None},
            )
            assert resp_clear.status_code == 200
            data_clear = resp_clear.json()
            assert data_clear["interview_on"] is None
    finally:
        app.dependency_overrides.clear()

