"""Title Filter (#75 T1) — one test per rule.

Covers:
- positive / negative / seniority_boost matching (career-ops semantics)
- short token boundary guard ("AI" never matches "Retail")
- multi-word phrase outweighs single word (Decision 8)
- current employer NOT auto-excluded (Decision 7 = NO)
- saved-job examples inform the judge prompt (Decision 4)
- one judge call drafts and validates, with fail-soft fallback
- user chip edits (`source = 'user'`) survive non-forced drafts
- multi-search (`track_id` NULL vs non-null) isolation
- forward pass (`forward_pass.ensure_title_filter`) claims & enqueues with zero DB reads
- API endpoints (`GET / PUT /users/me/title-filter`, `POST /users/me/title-filter/redraft`)
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.deps import Principal, get_principal, get_user_db
from app.main import app
from app.repositories.title_filters import TitleFiltersRepository
from app.services import forward_pass
from app.services.llm_provider import LLMProviderError
from app.services.matching import title_filter
from app.services.matching.title_filter import TitleFilter
from tests.supabase_fake import InMemorySupabase


# ── Pure matching & scoring rules ────────────────────────────────────────────


def test_title_must_match_at_least_one_positive_and_zero_negatives() -> None:
    tf = TitleFilter(
        positive=("partner manager", "gtm strategy"),
        negative=("intern", "software engineer"),
        seniority_boost=("senior", "director"),
    )
    assert tf.matches("Senior Partner Manager, Cloud") is True
    assert tf.matches("GTM Strategy Lead") is True
    assert tf.matches("Partner Manager Intern") is False
    assert tf.matches("Software Engineer - GTM Strategy") is False
    assert tf.matches("Accountant") is False


def test_short_phrases_require_word_boundaries() -> None:
    tf = TitleFilter(positive=("AI", "ML"), negative=("HR",))
    assert tf.matches("AI Product Manager") is True
    assert tf.matches("Retail Store Manager") is False
    assert tf.matches("Maintenance Lead") is False
    assert tf.matches("AI Partner - HR Systems") is False
    assert tf.matches("Thread AI Architect") is True


def test_seniority_boost_orders_survivors_and_admits_nothing_alone() -> None:
    tf = TitleFilter(
        positive=("partner manager",),
        negative=(),
        seniority_boost=("senior", "director"),
    )
    passed_none, score_none, boost_none = tf.score_title("Senior Director of Operations")
    assert (passed_none, score_none, boost_none) == (False, 0.0, False)

    passed_plain, score_plain, boost_plain = tf.score_title("Partner Manager")
    passed_senior, score_senior, boost_senior = tf.score_title("Senior Partner Manager")
    assert passed_plain and passed_senior
    assert score_plain == score_senior
    assert boost_plain is False
    assert boost_senior is True


def test_multi_word_phrase_outweighs_single_word() -> None:
    """Decision 8: 'partner manager' says more than 'manager'."""
    tf = TitleFilter(positive=("partner manager", "manager"))
    _, score_multi, _ = tf.score_title("Partner Manager, Cloud")
    _, score_single, _ = tf.score_title("Operations Manager")
    assert title_filter.phrase_weight("partner manager") > title_filter.phrase_weight("manager")
    assert score_multi > score_single


def test_current_employer_is_not_auto_excluded() -> None:
    """Decision 7 (Shivam, 2026-12-13: NO): current employer stays visible by default."""
    profile = {
        "target_role_titles": ["Partner Manager"],
        "target_seniority": "senior",
        "cv_markdown": "Senior Sales Lead at AcmeCorp (2022 - Present)",
    }
    fb = title_filter.fallback_for(profile)
    assert all("acmecorp" not in n.casefold() for n in fb.negative)

    msgs = title_filter._build_draft_messages(profile)
    system = msgs[0]["content"].lower()
    assert "never add the candidate's current employer" in system


# ── Judge drafter (Decision 3 & 4) ───────────────────────────────────────────


class _FakeProvider:
    def __init__(self, response: str | Exception) -> None:
        self._response = response
        self.calls: list[list[dict[str, str]]] = []
        self.last_model = "fake-judge-70b"

    async def complete(self, messages: list[dict[str, str]], **_kw: Any) -> str:
        self.calls.append(messages)
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def test_judge_draft_receives_saved_examples_and_strips_overlap() -> None:
    profile = {
        "target_role_titles": ["GTM Strategy Manager"],
        "target_roles": ["Business Strategy"],
        "target_seniority": "senior",
        "deal_breakers": ["No field cold calling"],
    }
    provider = _FakeProvider(
        json.dumps(
            {
                "positive": ["GTM Strategy", "Partner Manager", "Solutions Engineer", "Pre-Sales"],
                "negative": ["Software Engineer", "partner manager", "engineer", "Intern"],
                "seniority_boost": ["Senior", "Director"],
            }
        )
    )
    tf = asyncio.run(
        title_filter.draft_with_judge(
            profile,
            saved_titles=["EX-27-Cloud-Alliances-Manager-CityA"],
            provider=provider,  # type: ignore[arg-type]
        )
    )
    assert len(provider.calls) == 1
    assert "EX-27-Cloud-Alliances-Manager-CityA" in provider.calls[0][1]["content"]
    assert tf.source == "judge"
    assert tf.model == "fake-judge-70b"
    assert tf.positive == ("GTM Strategy", "Partner Manager", "Solutions Engineer", "Pre-Sales")
    # Both exact overlap ("partner manager") and substring collision ("engineer" inside "Solutions Engineer") dropped.
    assert tf.negative == ("Software Engineer", "Intern")
    assert tf.seniority_boost == ("Senior", "Director")


def test_fallback_splits_compound_family_names() -> None:
    fb = title_filter.fallback_for(
        {"target_roles": ["Sales & Business Development", "Product / Program Management"], "target_seniority": "mid"}
    )
    assert fb.positive == ("Sales", "Business Development", "Product", "Program Management")


def test_judge_two_layer_schema_merges_phrases_and_stems_and_drops_generic_stems() -> None:
    profile = {"target_role_titles": ["Partner Manager"], "target_seniority": "senior"}
    provider = _FakeProvider(
        json.dumps(
            {
                "positive_phrases": ["Partner Manager", "GTM Strategy"],
                "positive_stems": ["GTM", "Partnerships", "Manager", "Analyst"],
                "negative": ["Software Engineer", "Intern"],
                "seniority_boost": ["Senior", "Director"],
            }
        )
    )
    tf = asyncio.run(title_filter.draft_with_judge(profile, provider=provider))  # type: ignore[arg-type]
    assert tf.positive == ("Partner Manager", "GTM Strategy", "GTM", "Partnerships")
    assert tf.negative == ("Software Engineer", "Intern")


def test_judge_failure_falls_back_cleanly_without_raising() -> None:
    profile = {"target_role_titles": ["Product Marketing Manager"], "target_seniority": "senior"}
    provider = _FakeProvider(LLMProviderError("provider down"))
    tf = asyncio.run(title_filter.draft_with_judge(profile, provider=provider))  # type: ignore[arg-type]
    assert tf.source == "fallback"
    assert tf.positive == ("Product Marketing Manager",)
    assert "intern" in tf.negative


# ── Persistence, tracks, and user-edit protection ────────────────────────────


def test_repository_isolates_default_direction_and_named_tracks() -> None:
    db = InMemorySupabase({"direction_title_filters": []})
    # Support generated `track_key` in our fake table check by inspecting stored rows.
    repo = TitleFiltersRepository(db)  # type: ignore[arg-type]
    row_default = repo.upsert(
        "u1",
        direction_hash="h1",
        positive=["GTM Strategy"],
        negative=["Intern"],
        seniority_boost=["Senior"],
        source="judge",
        track_id=None,
    )
    assert row_default["track_id"] is None
    assert row_default["positive"] == ["GTM Strategy"]

    row_track = repo.upsert(
        "u1",
        direction_hash="h2",
        positive=["Product Marketing"],
        negative=["Engineer"],
        seniority_boost=["Lead"],
        source="user",
        track_id=42,
    )
    assert row_track["track_id"] == 42
    assert row_track["positive"] == ["Product Marketing"]


def test_user_edited_filter_is_preserved_by_resolve_even_after_minor_change() -> None:
    class _Repo:
        def get(self, _user_id: str, *, track_id: int | None = None) -> dict[str, Any]:
            return {
                "positive": ["Strategic Partnerships"],
                "negative": ["AcmeCorp", "Intern"],
                "seniority_boost": ["Director"],
                "direction_hash": "old-hash",
                "source": "user",
                "model": None,
            }

    resolved, status_val = title_filter.resolve_for_user(
        _Repo(), "u1", {"target_role_titles": ["GTM Strategy"]}
    )
    assert status_val == "ready"
    assert resolved.source == "user"
    assert resolved.negative == ("AcmeCorp", "Intern")


# ── Forward pass (never backfill, zero DB reads on /users/me) ────────────────


def test_forward_pass_enqueues_once_per_direction_hash_without_db_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claimed: list[str] = []
    enqueued: list[tuple[str, str, dict[str, Any]]] = []

    def _fake_claim(key: str, _ttl: int) -> bool:
        if key in claimed:
            return False
        claimed.append(key)
        return True

    def _fake_enqueue(lane: str, job_type: str, *, payload: dict[str, Any], **_kw: Any) -> None:
        enqueued.append((lane, job_type, payload))

    monkeypatch.setattr(forward_pass.debounce, "claim", _fake_claim)
    monkeypatch.setattr(title_filter.background, "claim", lambda *_a: True)
    monkeypatch.setattr(title_filter.background, "enqueue", _fake_enqueue)

    profile = {"target_role_titles": ["Partner Manager"], "target_seniority": "senior"}
    assert forward_pass.ensure_title_filter("u1", profile) is True
    assert forward_pass.ensure_title_filter("u1", profile) is False
    assert len(enqueued) == 1
    assert enqueued[0][1] == "draft_title_filter"
    assert enqueued[0][2]["user_id"] == "u1"

    # No direction → no enqueue.
    assert forward_pass.ensure_title_filter("u2", {}) is False


# ── API routes: GET / PUT / POST redraft ─────────────────────────────────────


def test_title_filter_api_get_put_and_redraft(monkeypatch: pytest.MonkeyPatch) -> None:
    stored: dict[tuple[str, int], dict[str, Any]] = {}
    enqueued: list[dict[str, Any]] = []

    class _FakeUsersRepo:
        def get_profile(self, _user_id: str) -> dict[str, Any]:
            return {"target_role_titles": ["Partner Manager"], "target_seniority": "senior"}

    class _FakeTfRepo:
        def __init__(self, _db: Any) -> None:
            pass

        def get(self, user_id: str, *, track_id: int | None = None) -> dict[str, Any] | None:
            return stored.get((user_id, track_id or 0))

        def upsert(self, user_id: str, **kw: Any) -> dict[str, Any]:
            key = (user_id, kw.get("track_id") or 0)
            stored[key] = dict(kw)
            return stored[key]

    from app.repositories import title_filters as tf_repo_mod
    from app.repositories import users as users_repo_mod

    monkeypatch.setattr(tf_repo_mod, "TitleFiltersRepository", _FakeTfRepo)
    monkeypatch.setattr(
        title_filter.background,
        "enqueue",
        lambda _lane, _jt, *, payload, **_kw: enqueued.append(payload),
    )

    app.dependency_overrides[get_principal] = lambda: Principal(id="u-api", email="qa@example.com")
    app.dependency_overrides[get_user_db] = lambda: object()
    app.dependency_overrides[users_repo_mod.get_token_users_repository] = lambda: _FakeUsersRepo()
    try:
        client = TestClient(app)

        # GET before any stored filter returns fallback with status="drafting" (zero LLM calls).
        res = client.get("/users/me/title-filter")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "drafting"
        assert body["positive"] == ["Partner Manager"]

        # PUT rejects empty positive list.
        bad = client.put("/users/me/title-filter", json={"positive": [], "negative": ["Intern"]})
        assert bad.status_code == 422

        # PUT saves user-edited chips.
        saved = client.put(
            "/users/me/title-filter",
            json={
                "positive": ["Partner Manager", "Cloud Alliances"],
                "negative": ["Software Engineer", "AcmeCorp"],
                "seniority_boost": ["Senior", "Director"],
            },
        )
        assert saved.status_code == 200
        sbody = saved.json()
        assert sbody["source"] == "user"
        assert sbody["status"] == "ready"
        assert sbody["positive"] == ["Partner Manager", "Cloud Alliances"]
        assert sbody["negative"] == ["Software Engineer", "AcmeCorp"]

        # GET now reads the saved user chips.
        after = client.get("/users/me/title-filter")
        assert after.status_code == 200
        assert after.json()["source"] == "user"
        assert after.json()["positive"] == ["Partner Manager", "Cloud Alliances"]

        # POST redraft enqueues a forced draft.
        redraft = client.post("/users/me/title-filter/redraft")
        assert redraft.status_code == 200
        assert redraft.json()["queued"] is True
        assert enqueued and enqueued[0]["force"] is True
    finally:
        app.dependency_overrides.clear()


def test_judge_draft_drops_broad_single_word_bombs_and_enforces_mid_guardrails() -> None:
    """High-cardinality single words ('business', 'product', 'analysis', 'marketing', 'strategy')
    blow Postgres Micro's statement timeout in `title_scan` and must be stripped.
    Mid-level directions must never boost 'principal'/'staff' and must exclude 'intern'."""
    profile = {
        "target_role_titles": ["Sales Strategy Manager", "Brand Marketing Manager"],
        "target_roles": ["Business Strategy", "Brand Management"],
        "target_seniority": "mid",
        "years_experience": 4.2,
    }
    provider = _FakeProvider(
        json.dumps(
            {
                "positive_phrases": ["Sales Strategy", "Brand Marketing", "business"],
                "positive_stems": ["gtm", "business", "product", "analysis", "marketing", "strategy", "brand"],
                "negative": ["Tax", "Audit", "SAP"],
                "seniority_boost": ["Senior", "Lead", "Principal", "Staff"],
            }
        )
    )
    tf = asyncio.run(title_filter.draft_with_judge(profile, provider=provider))  # type: ignore[arg-type]
    assert tf.positive == ("Sales Strategy", "Brand Marketing", "gtm")
    assert "Principal" not in tf.seniority_boost
    assert "Staff" not in tf.seniority_boost
    assert "Senior" in tf.seniority_boost
    assert "intern" in {n.casefold() for n in tf.negative}
