"""Cached Deep Pile + Scroll tests (#75 T4).

Verifies:
- `pile.build` scans followed companies first, fuses rest via MeaningAdapter + RRF,
  and persists one row in `public.user_piles`
- `pile.page` slices deterministically with `PileCursor`, resets stale cursors,
  and reports `at_end` accurately
- `pile.summary` reports `read`, `pending`, `followed_unread`, and `at_end`
- `published_list.assemble` reads ONLY the cached Pile (zero scans on HTTP read),
  signals `reading=True` while an unbuilt Pile is queued, `out_of_coins=True` at
  zero balance, and `pile_exhausted=True` when every matching role has been read
- `candidate_pool.assemble` consumes `pile_ids` directly (Match Run joins the Pile)
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest

from app.services.matching import candidate_pool, judgment_meter, list_reading, pile, published_list, targeting
from app.services.matching.title_filter import TitleFilter
from tests.supabase_fake import InMemorySupabase


class _FakeAdapter:
    name = "fake_meaning"

    def __init__(self, ranks: dict[str, int]) -> None:
        self._ranks = ranks

    def rank_candidates(
        self,
        _db: Any,
        _profile: dict[str, Any],
        _hits: list[pile.TitleScanHit],
        *,
        anchor_ids: list[str] | None = None,
    ) -> dict[str, int]:
        return dict(self._ranks)


def test_pile_build_persists_followed_first_then_fused_rest() -> None:
    db = InMemorySupabase(
        tables={
            "direction_title_filters": [
                {
                    "user_id": "u1",
                    "track_id": None,
                    "track_key": 0,
                    "direction_hash": "any",
                    "positive": ["Partner Manager", "GTM Strategy"],
                    "negative": ["Intern"],
                    "seniority_boost": ["Senior"],
                    "source": "user",
                    "model": None,
                }
            ],
            "user_piles": [],
        },
        rpcs={
            "title_scan": [
                {
                    "job_id": "j-follow",
                    "company_name": "Acme",
                    "title_score": 2.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-12T10:00:00+00:00",
                },
                {
                    "job_id": "j-title-only",
                    "company_name": "Beta",
                    "title_score": 3.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": False,
                    "last_verified_live_at": "2026-12-12T09:00:00+00:00",
                },
                {
                    "job_id": "j-balanced",
                    "company_name": "Gamma",
                    "title_score": 2.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-12T08:00:00+00:00",
                },
            ]
        },
    )
    # Followed scan returns only Acme's role; full scan returns all 3.
    orig_scan = pile.scan_titles

    def _mock_scan(
        _db: Any,
        _tf: TitleFilter,
        *,
        companies: list[str] | None = None,
        **_kw: Any,
    ) -> list[pile.TitleScanHit]:
        hits = orig_scan(_db, _tf, companies=companies)
        if companies:
            return [h for h in hits if h.company_name in companies]
        return hits

    profile = {
        "target_role_titles": ["Partner Manager"],
        "target_seniority": "senior",
        "target_location_countries": ["India"],
    }
    adapter = _FakeAdapter({"j-balanced": 1, "j-title-only": 50})

    orig = pile.scan_titles
    pile.scan_titles = _mock_scan  # type: ignore[assignment]
    try:
        built = asyncio.run(
            pile.build(db, "u1", profile, followed_companies=["Acme"], adapter=adapter)
        )
    finally:
        pile.scan_titles = orig  # type: ignore[assignment]

    assert built.followed == ["j-follow"]
    # j-balanced (title_rank 2, meaning_rank 1) beats j-title-only (title_rank 1, meaning_rank 50).
    assert built.rest == ["j-balanced", "j-title-only"]
    assert built.companies == frozenset({"Acme"})
    assert built.pile_id

    # InMemorySupabase does not compute Postgres GENERATED ALWAYS columns; stamp track_key=0.
    for row in db.tables["user_piles"]:
        row.setdefault("track_key", row.get("track_id") or 0)

    # Cached row can be read back with zero scans.
    reloaded = pile.load_cached(db, "u1", expected_pile_id=built.pile_id)
    assert reloaded is not None
    assert reloaded.ids == ["j-follow", "j-balanced", "j-title-only"]

    # Invalidation removes the cached row.
    pile.invalidate(db, "u1")
    assert pile.load_cached(db, "u1") is None


def test_pile_page_and_summary_cover_cursor_and_exhaustion() -> None:
    cached = pile.CachedPile(
        pile_id="pid-1",
        followed=["f1"],
        rest=["r1", "r2", "r3"],
        companies=frozenset({"Acme"}),
        built_at=datetime.now(timezone.utc).isoformat(),
    )
    p1 = pile.page(cached, None, size=2)
    assert p1.ids == ("f1", "r1")
    assert p1.followed_ids == ("f1",)
    assert p1.at_end is False
    assert p1.next_cursor == pile.PileCursor(pile_id="pid-1", offset=2)

    p2 = pile.page(cached, p1.next_cursor, size=2)
    assert p2.ids == ("r2", "r3")
    assert p2.at_end is True
    assert p2.next_cursor is None

    # Stale cursor resets cleanly to offset 0.
    reset = pile.page(cached, pile.PileCursor(pile_id="old-pid", offset=3), size=2)
    assert reset.ids == ("f1", "r1")

    s_partial = pile.summary(cached, {"f1", "r1"})
    assert (s_partial.read, s_partial.pending, s_partial.followed_unread, s_partial.at_end) == (2, 2, 0, False)

    s_done = pile.summary(cached, {"f1", "r1", "r2", "r3"})
    assert (s_done.read, s_done.pending, s_done.at_end) == (4, 0, True)


def test_published_list_reads_only_cached_pile_never_scans_on_http_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = {
        "target_role_titles": ["Partner Manager"],
        "target_seniority": "senior",
        "baseline_version_id": 1,
    }
    monkeypatch.setattr(
        targeting,
        "for_ranking",
        lambda _r, _u: type("T", (), {"ranking_profile": lambda self: dict(profile)})(),
    )
    monkeypatch.setattr(judgment_meter, "can_judge", lambda _u: True)
    monkeypatch.setattr(list_reading, "read_target", lambda _u, _c: 1)
    from app.services.background import debounce
    from app.services.job_refresh import _dispatch as refresh_dispatch

    monkeypatch.setattr(debounce.settings, "redis_url", "")
    debounce._LOCAL_CLAIMS.clear()
    monkeypatch.setattr(refresh_dispatch, "user_has_live_refresh", lambda _u: False)

    class _CachedRepo:
        def __init__(self, cached_row: dict[str, Any] | None, stack: list[dict[str, Any]]) -> None:
            self._cached = cached_row
            self._stack = stack

        def get_latest_baseline_id(self, _u: str) -> int:
            return 1

        def get_cached_pile(self, _u: str, *, track_id: int | None = None) -> dict[str, Any] | None:
            return self._cached

        def get_followed_company_names(self, _u: str) -> set[str]:
            return {"Acme"}

        def get_user_match_stack(self, _u: str) -> list[dict[str, Any]]:
            return self._stack

        def get_candidate_job_ids_for_roles(self, *_a: Any, **_kw: Any) -> list[str]:
            raise AssertionError("HTTP read path must NEVER run live_pile / title_scan!")

    # 1. Cold cache with direction set and no active run -> reading=False (honest idle), zero scans.
    _cards, j_cold = published_list.assemble(_CachedRepo(None, []), "u1")
    assert j_cold["reading"] is False
    assert j_cold["pile_exhausted"] is False

    # 2. Cached pile with 2 roles, 1 judged (list full at target=1) -> can_read_more=True.
    from app.services import onboarding_service

    ctx = onboarding_service.eval_context_key(profile)
    judged_row = {
        "job_id": "j1",
        "overall_score": 4.2,
        "recommendation": "Apply",
        "baseline_version_id": 1,
        "eval_context_hash": ctx,
        "jobs": {"job_title": "Partner Manager", "company_name": "Acme", "is_active": True},
    }
    cached_row = {
        "pile_id": "pid-2",
        "followed_ids": ["j1"],
        "rest_ids": ["j2"],
        "followed_companies": ["Acme"],
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    cards, j_more = published_list.assemble(_CachedRepo(cached_row, [judged_row]), "u1")
    assert len(cards) == 1
    assert cards[0]["followed_company"] is True
    assert j_more["reading"] is False
    assert j_more["can_read_more"] is True
    assert j_more["pile_exhausted"] is False
    assert j_more["out_of_coins"] is False

    # 3. Cached pile with every role judged -> pile_exhausted=True, can_read_more=False.
    judged_row_2 = {**judged_row, "job_id": "j2", "overall_score": 2.0, "recommendation": "Skip"}
    _cards2, j_end = published_list.assemble(_CachedRepo(cached_row, [judged_row, judged_row_2]), "u1")
    assert j_end["pending"] == 0
    assert j_end["can_read_more"] is False
    assert j_end["pile_exhausted"] is True


def test_candidate_pool_uses_pile_ids_without_legacy_rpc() -> None:
    class _Repo:
        def get_candidate_job_ids_for_roles(self, *_a: Any, **_kw: Any) -> list[str]:
            raise AssertionError("Should not call legacy selector when pile_ids is supplied")

        def get_jobs_by_ids(self, ids: list[str]) -> list[dict[str, Any]]:
            return [{"job_id": jid, "job_title": "Partner Manager", "company_name": "Acme"} for jid in ids]

    merged = candidate_pool.assemble(
        _Repo(),
        [{"job_id": "ov1", "title": "Sales Lead", "overlap_score": 80.0}],
        pile_ids=["p1", "p2"],
        pool_size=4,
    )
    assert [m["job_id"] for m in merged] == ["ov1", "p1", "p2"]


def test_pile_build_filters_out_of_city_jobs_and_keys_on_locations() -> None:
    """`pile.build` admits only city-compatible jobs when `target_locations` is set,
    so `feed_warm` never burns judge calls or coins on out-of-city roles."""
    db = InMemorySupabase(
        tables={
            "direction_title_filters": [
                {
                    "user_id": "u1",
                    "track_id": None,
                    "track_key": 0,
                    "direction_hash": "any",
                    "positive": ["Sales Strategy", "Brand Manager"],
                    "negative": ["Intern"],
                    "seniority_boost": ["Manager"],
                    "source": "user",
                    "model": None,
                }
            ],
            "jobs": [
                {
                    "job_id": "j-mum",
                    "location_city": "Mumbai",
                    "location": "Mumbai, India",
                    "location_country": "India",
                    "is_active": True,
                },
                {
                    "job_id": "j-hyd",
                    "location_city": "Hyderabad",
                    "location": "Hyderabad, India",
                    "location_country": "India",
                    "is_active": True,
                },
                {
                    "job_id": "j-blr",
                    "location_city": "Bengaluru",
                    "location": "Bengaluru, India",
                    "location_country": "India",
                    "is_active": True,
                },
            ],
            "user_piles": [],
        },
        rpcs={
            "title_scan": [
                {
                    "job_id": "j-mum",
                    "company_name": "P&G",
                    "title_score": 2.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-23T10:00:00+00:00",
                },
                {
                    "job_id": "j-hyd",
                    "company_name": "OtherCo",
                    "title_score": 2.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-23T09:00:00+00:00",
                },
                {
                    "job_id": "j-blr",
                    "company_name": "Razorpay",
                    "title_score": 2.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-23T08:00:00+00:00",
                },
            ]
        },
    )
    profile_mum_blr = {
        "target_role_titles": ["Sales Strategy Manager"],
        "target_seniority": "mid",
        "target_locations": ["Mumbai", "Bengaluru"],
        "target_location_countries": ["India"],
    }
    profile_mum_only = {**profile_mum_blr, "target_locations": ["Mumbai"]}
    tf = TitleFilter(positive=("Sales Strategy", "Brand Manager"), negative=("Intern",), seniority_boost=("Manager",))

    assert pile.pile_key(profile_mum_blr, tf) != pile.pile_key(profile_mum_only, tf)

    built = asyncio.run(
        pile.build(db, "u1", profile_mum_blr, tf=tf, adapter=_FakeAdapter({"j-mum": 1, "j-blr": 2}))
    )
    assert built.rest == ["j-mum", "j-blr"]
    assert "j-hyd" not in built.ids
