"""Proof test closing `slow_200:reads_over_budget`.

On 2026-12-23..24, only two routes crossed `READ_BUDGET_PER_REQUEST` (16):
  1. `GET /jobs/feed` (17-18 reads): called `targeting.for_ranking` (fetching
     full CV markdown), read `passed_on_directions` on a second `user_profiles`
     query, and re-read `get_followed_company_names` & `user_skill_keys` inside
     `discover_deterministic_feed`.
  2. `GET /notifications` (17 reads): `SupabaseBellStore` queried
     `job_applications`, `cv_versions`, and `job_apply_intents` once per 100-id
     chunk in `acted_job_ids` AND a second time in `applied_job_ids` /
     `tailored` / `pending_clicks`, plus re-fetched `jobs` for rooms that
     already carried titles.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.repositories.bell_store import SupabaseBellStore
from app.services import bell
from app.services.matching import published_list
from tests.supabase_fake import InMemorySupabase

NOTICE_CAUSE_KEY = "slow_200:reads_over_budget"


class _CountingFeedRepo:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_list_columns(self, _user_id: str) -> dict[str, Any]:
        self.calls.append("get_list_columns")
        return {
            "target_role_titles": ["Product Manager"],
            "target_roles": ["Product Management"],
            "target_seniority": "mid",
            "target_locations": ["Bengaluru"],
            "target_location_countries": ["India"],
            "years_experience": 4,
            "deal_breakers": {},
            "passed_on_directions": [],
        }

    def get_user_profile_targeting(self, _user_id: str) -> dict[str, Any]:
        self.calls.append("get_user_profile_targeting")
        raise AssertionError("assemble() must use get_list_columns, not get_user_profile_targeting")

    def passed_on_directions(self, _user_id: str) -> list[str]:
        self.calls.append("passed_on_directions")
        raise AssertionError("assemble() must reuse passed_on_directions from get_list_columns")

    def get_latest_baseline_id(self, _user_id: str) -> int:
        self.calls.append("get_latest_baseline_id")
        return 1

    def user_skill_keys(self, _user_id: str) -> list[str]:
        self.calls.append("user_skill_keys")
        return ["SQL"]

    def get_cached_pile(self, _user_id: str) -> None:
        self.calls.append("get_cached_pile")
        return None

    def get_followed_company_names(self, _user_id: str) -> list[str]:
        self.calls.append("get_followed_company_names")
        return []

    def get_user_match_stack(self, _user_id: str) -> list[dict[str, Any]]:
        self.calls.append("get_user_match_stack")
        return []

    def discover_deterministic_feed(
        self,
        _user_id: str,
        _profile: dict[str, Any],
        _the_pile: Any,
        *,
        exclude_job_ids: set[str],
        include_non_followed: bool = True,
        user_skills: set[str] | None = None,
        followed_names_loaded: bool = False,
        **_kw: Any,
    ) -> list[dict[str, Any]]:
        self.calls.append("discover_deterministic_feed")
        assert user_skills == {"SQL"}, "assemble() must forward user_skills without re-reading"
        assert followed_names_loaded is True, "assemble() must mark followed companies loaded"
        return []


def test_jobs_feed_assemble_does_not_repeat_profile_skills_or_followed_reads(monkeypatch) -> None:
    from app.services.matching import judgment_meter, recommendations

    monkeypatch.setattr(recommendations, "load_direction_context", lambda *_a, **_k: (frozenset(), ()))
    monkeypatch.setattr(judgment_meter, "can_judge", lambda _u: True)

    repo = _CountingFeedRepo()
    published_list.assemble(repo, "u1")

    assert repo.calls.count("get_list_columns") == 1
    assert repo.calls.count("user_skill_keys") == 1
    assert repo.calls.count("get_followed_company_names") == 1


def test_bell_read_queries_each_user_activity_table_at_most_once() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    recent_click = (now - timedelta(hours=2)).isoformat()
    db = InMemorySupabase(
        {
            "user_profiles": [{"id": "u1", "notify_new_matches": True, "notify_submit_reminders": True}],
            "user_notifications": [
                {
                    "id": i,
                    "user_id": "u1",
                    "kind": "listing_vanished",
                    "title": f"Role {i} closed",
                    "body": None,
                    "job_id": f"gone-{i}",
                    "source_id": None,
                    "action_url": None,
                    "state": None,
                    "match_count": None,
                    "read_at": None,
                    "created_at": now.isoformat(),
                }
                for i in range(1, 160)
            ],
            "job_applications": [{"user_id": "u1", "job_id": "gone-1", "status": "saved", "applied_at": None}],
            "cv_versions": [{"user_id": "u1", "job_id": "j-tailor", "created_at": now.isoformat()}],
            "job_apply_intents": [
                {
                    "user_id": "u1",
                    "job_id": "j-click",
                    "clicked_at": recent_click,
                    "answered_at": None,
                    "listing_closed_at": None,
                }
            ],
            "jobs": [
                {
                    "job_id": "j-tailor",
                    "job_title": "Data Analyst",
                    "company_name": "Acme",
                    "is_active": True,
                    "listing_confidence": "active",
                },
                {
                    "job_id": "j-click",
                    "job_title": "BI Engineer",
                    "company_name": "Beta",
                    "is_active": True,
                    "listing_confidence": "active",
                },
            ],
        },
        strict_filters=False,
    )
    store = SupabaseBellStore(db, db, reconcile=False)

    out = bell.read(store, "u1", now=now)

    assert out["unread_count"] == 1
    tables_queried = [q.table for q in db.queries if q.op == "select"]
    assert tables_queried.count("job_applications") == 1
    assert tables_queried.count("cv_versions") == 1
    assert tables_queried.count("job_apply_intents") == 1
    # Previously 159 gone rows caused 2 chunks x 3 tables + 3 activity reads = 9 reads on those 3 tables alone.
    assert len(tables_queried) <= 7
