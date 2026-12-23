"""Human Check endpoints: the owner sees no WhatsApp number or draft, the
reviewer routes need the admin token, and out-of-coins answers with the
shortfall instead of opening a check."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import human_checks as router_mod
from app.security import admin_auth
from app.services import human_check
from tests.test_human_check import InMemoryChecks

URL = "https://www.linkedin.com/in/someone-real/"


@pytest.fixture(autouse=True)
def _auth() -> None:
    app.dependency_overrides[router_mod.get_principal] = lambda: router_mod.Principal(id="u1", email="u1@example.com")
    app.dependency_overrides[router_mod.get_user_db] = lambda: object()
    yield
    app.dependency_overrides.pop(router_mod.get_principal, None)
    app.dependency_overrides.pop(router_mod.get_user_db, None)


@pytest.fixture()
def store(monkeypatch: pytest.MonkeyPatch) -> InMemoryChecks:
    s = InMemoryChecks()
    monkeypatch.setattr(router_mod, "_store", lambda *_a: s)
    monkeypatch.setattr(human_check, "notify_reviewer", lambda _row: None)
    monkeypatch.setattr(human_check, "notify_user", lambda _row: None)
    return s


def test_my_checks_never_carry_the_whatsapp_number_or_the_draft(store: InMemoryChecks) -> None:
    check = human_check.open_check(store, "u1", billing_payment_id="pay-1", job_id=None)
    human_check.assign_linkedin(store, "u1", check["id"], linkedin_url=URL, whatsapp="9876543210")
    store.rows[check["id"]]["draft"] = {"headline": "reviewer only"}

    with TestClient(app) as client:
        response = client.get("/human-checks", headers={"Authorization": "Bearer t"})

    assert response.status_code == 200, response.text
    [out] = response.json()["checks"]
    assert out["kind"] == "linkedin"
    assert "contact_whatsapp" not in out
    assert "draft" not in out
    assert out["has_contact"] is True  # whether a number is on file, never the number


def test_the_owner_adds_the_call_number_and_never_reads_it_back(store: InMemoryChecks) -> None:
    check = human_check.open_check(store, "u1", billing_payment_id="pay-1", job_id="job-1")
    with TestClient(app) as client:
        response = client.post(
            f"/human-checks/{check['id']}/contact",
            json={"whatsapp": "98765 43210"},
            headers={"Authorization": "Bearer t"},
        )
        bad = client.post(
            f"/human-checks/{check['id']}/contact",
            json={"whatsapp": "call me"},
            headers={"Authorization": "Bearer t"},
        )

    assert response.status_code == 200, response.text
    out = response.json()
    assert out["has_contact"] is True and "contact_whatsapp" not in out
    assert store.rows[check["id"]]["contact_whatsapp"] == "+919876543210"
    assert bad.status_code == 422


def test_spending_a_check_on_linkedin_rejects_a_search_url(store: InMemoryChecks) -> None:
    check = human_check.open_check(store, "u1", billing_payment_id="pay-1", job_id=None)
    with TestClient(app) as client:
        response = client.post(
            f"/human-checks/{check['id']}/linkedin",
            json={"linkedin_url": "https://www.linkedin.com/search/results/people/", "whatsapp": "9876543210"},
            headers={"Authorization": "Bearer t"},
        )
    assert response.status_code == 422


def test_out_of_coins_answers_with_the_shortfall_and_opens_nothing(
    store: InMemoryChecks, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _refuse(user_id: str, amount: int, action: str, **_kw: Any) -> int:
        raise human_check.xp_service.InsufficientXPError(amount=amount, balance=3000, action=action)

    monkeypatch.setattr(human_check.xp_service, "charge_or_raise", _refuse)
    with TestClient(app) as client:
        response = client.post(
            "/human-checks/linkedin",
            json={"linkedin_url": URL, "whatsapp": "9876543210"},
            headers={"Authorization": "Bearer t"},
        )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert (detail["code"], detail["cost"], detail["balance"]) == ("insufficient_xp", 5000, 3000)
    assert store.rows == {}


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/admin/human-checks"),
        ("post", "/admin/human-checks/x/claim"),
        ("post", "/admin/human-checks/x/deliver"),
        ("post", "/admin/human-checks/x/close-call"),
        ("post", "/admin/payments/x/settle"),
        ("get", "/admin/human-checks/x/document"),
        ("put", "/admin/human-checks/x/cv"),
        ("post", "/admin/human-checks/x/file"),
        ("get", "/admin/human-checks/x/file"),
    ],
)
def test_reviewer_routes_need_the_admin_token(method: str, path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admin_auth.settings, "job_switch_admin_token", "the-token")
    with TestClient(app) as client:
        response = getattr(client, method)(path, headers={"X-Myro-Admin-Token": "wrong"})
    assert response.status_code == 401


def test_claim_needs_the_reviewer_name_set(store: InMemoryChecks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admin_auth.settings, "job_switch_admin_token", "the-token")
    monkeypatch.setattr(router_mod.settings, "human_check_reviewer_name", "")
    check = human_check.open_check(store, "u1", billing_payment_id="pay-1", job_id="job-1")
    with TestClient(app) as client:
        response = client.post(f"/admin/human-checks/{check['id']}/claim", headers={"X-Myro-Admin-Token": "the-token"})
    assert response.status_code == 503
    assert store.rows[check["id"]]["status"] == "queued"


def test_a_search_call_on_the_desk_carries_the_buyers_filing_intake(monkeypatch: pytest.MonkeyPatch) -> None:
    """§10.3: the reviewer reads the search call against the role, cities and
    career pages the buyer gave. Other kinds carry nothing extra."""

    class _Query:
        def __init__(self, data: list[dict[str, Any]]) -> None:
            self.data = data

        def select(self, *_a: Any) -> "_Query":
            return self

        def in_(self, _col: str, ids: list[str]) -> "_Query":
            self.data = [r for r in self.data if r["user_id"] in ids]
            return self

        def execute(self) -> "_Query":
            return self

    intakes = [{"user_id": "u1", "target_role": "Product Analyst", "cities": "Pune", "portals": "careers.example.com"}]

    class _Admin:
        def table(self, name: str) -> _Query:
            assert name == "filing_intakes"
            return _Query(list(intakes))

    monkeypatch.setattr(router_mod, "get_supabase_admin", lambda: _Admin())
    rows = [
        {"id": "a", "user_id": "u1", "kind": "search"},
        {"id": "b", "user_id": "u1", "kind": "cv_job"},
    ]

    out = router_mod._with_filing(rows)

    assert out[0]["filing"]["target_role"] == "Product Analyst"
    assert "filing" not in out[1]


def test_cv_rewrite_intake_file_upload_download_and_followup_endpoints(
    store: InMemoryChecks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(admin_auth.settings, "job_switch_admin_token", "the-token")
    monkeypatch.setattr(router_mod.settings, "human_check_reviewer_name", "Shivam Pathak")
    saved_blobs: dict[str, bytes] = {}
    monkeypatch.setattr(router_mod, "_upload_delivered_file", lambda path, data, _ct: saved_blobs.__setitem__(path, data))
    monkeypatch.setattr(router_mod, "_download_delivered_file", lambda path: saved_blobs[path])

    check = human_check.open_check(store, "u1", billing_payment_id="pay-1", job_id=None)

    with TestClient(app) as client:
        # 1. Buyer queues CV rewrite without needing a job_id
        r_queue = client.post(
            f"/human-checks/{check['id']}/cv-rewrite",
            json={"target_role": "Data Analyst", "brief": "Rewriting from LinkedIn request", "whatsapp": "9876543210"},
            headers={"Authorization": "Bearer t"},
        )
        assert r_queue.status_code == 200, r_queue.text
        q_out = r_queue.json()
        assert q_out["kind"] == "cv_rewrite"
        assert q_out["target_role"] == "Data Analyst"
        assert "delivered_file_path" not in q_out

        # 2. Reviewer claims and uploads a finished PDF written outside Myro
        assert client.post(
            f"/admin/human-checks/{check['id']}/claim", headers={"X-Myro-Admin-Token": "the-token"}
        ).status_code == 200

        bad_file = client.post(
            f"/admin/human-checks/{check['id']}/file",
            files={"file": ("cv.pdf", b"not-a-pdf", "application/pdf")},
            headers={"X-Myro-Admin-Token": "the-token"},
        )
        assert bad_file.status_code == 422

        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
        r_up = client.post(
            f"/admin/human-checks/{check['id']}/file",
            files={"file": ("Rahul CV Final.pdf", pdf_bytes, "application/pdf")},
            headers={"X-Myro-Admin-Token": "the-token"},
        )
        assert r_up.status_code == 200, r_up.text
        assert r_up.json()["delivered_file_name"] == "Rahul_CV_Final.pdf"

        # 3. Reviewer delivers with note (no reviewed_cv_version_id needed when file uploaded)
        r_del = client.post(
            f"/admin/human-checks/{check['id']}/deliver",
            json={"note": "Updated your layout and quantified every role."},
            headers={"X-Myro-Admin-Token": "the-token"},
        )
        assert r_del.status_code == 200, r_del.text

        # 4. Buyer downloads the delivered PDF
        r_dl = client.get(f"/human-checks/{check['id']}/file", headers={"Authorization": "Bearer t"})
        assert r_dl.status_code == 200
        assert r_dl.content == pdf_bytes
        assert "Rahul_CV_Final.pdf" in r_dl.headers["content-disposition"]

        # 5. Buyer requests a follow-up update within the 3-month window
        r_fu = client.post(
            f"/human-checks/{check['id']}/followup",
            json={"brief": "Applying to Swiggy Analytics — add SQL case study"},
            headers={"Authorization": "Bearer t"},
        )
        assert r_fu.status_code == 200, r_fu.text
        assert r_fu.json()["status"] == "queued"

        # 6. Buyer marks landed
        r_land = client.post(f"/human-checks/{check['id']}/landed", headers={"Authorization": "Bearer t"})
        assert r_land.status_code == 200
        assert r_land.json()["landed_at"] is not None


def test_reviewer_save_cv_inside_myro_requires_in_review_and_returns_version_id(
    store: InMemoryChecks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(admin_auth.settings, "job_switch_admin_token", "the-token")
    monkeypatch.setattr(router_mod.settings, "human_check_reviewer_name", "Shivam Pathak")
    captured: list[dict[str, Any]] = []

    def _fake_save(row: dict[str, Any], structured: dict[str, Any], reviewer: str) -> dict[str, Any]:
        captured.append({"row_id": row["id"], "reviewer": reviewer, "summary": structured.get("summary")})
        return {"id": 99, "body_text": "Rewritten summary", "cv_structured": structured}

    monkeypatch.setattr(router_mod, "_save_reviewer_cv", _fake_save)

    check = human_check.open_check(store, "u1", billing_payment_id="pay-cv", job_id=None)
    human_check.assign_cv_rewrite(store, "u1", check["id"], target_role="PM", brief="Rewrite", whatsapp="9876543210")

    payload = {
        "cv_structured": {
            "contact": {"name": "Asha", "title": "PM", "email": "a@example.com", "phone": "", "location": "Bengaluru", "linkedin": ""},
            "summary": "Product manager with 4 years shipping B2B analytics.",
            "education": [],
            "experience": [{"company": "Acme", "role": "PM", "dates": "2022-2026", "location": "Bengaluru", "bullets": ["Led funnel redesign lifting activation 18%"]}],
            "projects": [],
            "skills_line": "SQL, Product Analytics, Experimentation",
            "achievements": [],
            "certs": [],
        }
    }

    with TestClient(app) as client:
        # Must be claimed before saving
        before_claim = client.put(
            f"/admin/human-checks/{check['id']}/cv",
            json=payload,
            headers={"X-Myro-Admin-Token": "the-token"},
        )
        assert before_claim.status_code == 409

        human_check.claim(store, check["id"], "Shivam Pathak")
        saved = client.put(
            f"/admin/human-checks/{check['id']}/cv",
            json=payload,
            headers={"X-Myro-Admin-Token": "the-token"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["version_id"] == 99
        assert captured == [{"row_id": check["id"], "reviewer": "Shivam Pathak", "summary": payload["cv_structured"]["summary"]}]


