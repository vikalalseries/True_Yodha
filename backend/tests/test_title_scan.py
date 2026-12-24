"""Full-corpus title scan (#75 T2) — `pile.scan_titles` and `pile.rank_title_hits`.

Verifies the worker-only scan seam over `public.title_scan(...)`:
- sends positive/negative/boost phrases, countries, year span, and followed caps
- skips RPC cleanly when positive phrases are empty
- ranks deterministically by weighted phrase score, seniority boost, real JD,
  freshness, then job_id
- places followed companies first and deduplicates them from the rest of the pile
"""
from __future__ import annotations

from typing import Any

from app.services.matching import pile
from app.services.matching.pile import TitleScanHit
from app.services.matching.title_filter import TitleFilter
from tests.supabase_fake import InMemorySupabase


def test_scan_titles_passes_all_filter_and_scope_params_to_rpc() -> None:
    db = InMemorySupabase(
        rpcs={
            "title_scan_rows": [
                {
                    "job_id": "j-single",
                    "company_name": "Alpha",
                    "title_score": 1.0,
                    "hit_count": 1,
                    "boosted": False,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-12T10:00:00+00:00",
                },
                {
                    "job_id": "j-multi",
                    "company_name": "Beta",
                    "title_score": 2.5,
                    "hit_count": 1,
                    "boosted": True,
                    "has_jd": True,
                    "last_verified_live_at": "2026-12-11T10:00:00+00:00",
                },
            ]
        }
    )
    tf = TitleFilter(
        positive=("Partner Manager", "Manager"),
        negative=("Intern",),
        seniority_boost=("Senior",),
    )

    hits = pile.scan_titles(
        db,
        tf,
        countries=["India"],
        year_span=(8.0, 12.0),
    )

    assert [h.job_id for h in hits] == ["j-multi", "j-single"]
    assert [h.title_rank for h in hits] == [1, 2]
    rpc_name, params = db.rpc_calls[0]
    assert rpc_name == "title_scan_rows"
    assert params["p_positive"] == ["Partner Manager", "Manager"]
    assert params["p_negative"] == ["Intern"]
    assert params["p_boost"] == ["Senior"]
    assert params["p_countries"] == ["india"]
    assert params["p_year_hi"] == 12.0
    assert params["p_centre"] == 10.0


def test_the_jobs_a_person_was_judged_on_are_the_copies_the_scan_keeps() -> None:
    """A repeat posting confirmed later took the judged one's place, and the same
    role was judged again: 10,919 judgements for 8,699 roles on 2026-12-24."""
    import asyncio

    db = InMemorySupabase(
        tables={"user_job_matches": [
            {"id": 1, "user_id": "me", "job_id": "judged-b"},
            {"id": 2, "user_id": "me", "job_id": "judged-a"},
            {"id": 3, "user_id": "someone-else", "job_id": "theirs"},
        ]},
        rpcs={"title_scan_rows": []},
    )
    profile = {"target_role_titles": ["Partner Manager"], "target_location_countries": ["India"]}

    asyncio.run(pile.build(db, "me", profile, tf=TitleFilter(positive=("Partner Manager",))))

    scans = [params for name, params in db.rpc_calls if name == "title_scan_rows"]
    assert scans and all(params["p_prefer"] == ["judged-a", "judged-b"] for params in scans)


def test_scan_titles_empty_positive_skips_rpc() -> None:
    class _GuardDb:
        def rpc(self, *_a: Any, **_kw: Any) -> Any:
            raise AssertionError("empty positive list must not call title_scan")

    assert pile.scan_titles(_GuardDb(), TitleFilter(positive=())) == []


def test_rank_title_hits_tie_breaks_boost_then_real_jd_then_freshness_then_id() -> None:
    hits = [
        TitleScanHit("j-title-only", "Co", 2.5, 1, True, False, "2026-12-12T12:00:00+00:00"),
        TitleScanHit("j-old-jd", "Co", 2.5, 1, True, True, "2026-12-10T12:00:00+00:00"),
        TitleScanHit("j-fresh-jd-b", "Co", 2.5, 1, True, True, "2026-12-12T12:00:00+00:00"),
        TitleScanHit("j-fresh-jd-a", "Co", 2.5, 1, True, True, "2026-12-12T12:00:00+00:00"),
        TitleScanHit("j-unboosted", "Co", 2.5, 1, False, True, "2026-12-12T12:00:00+00:00"),
        TitleScanHit("j-top", "Co", 5.0, 2, False, False, "2026-12-01T00:00:00+00:00"),
    ]
    ranked = pile.rank_title_hits(hits)
    assert [h.job_id for h in ranked] == [
        "j-top",
        "j-fresh-jd-a",
        "j-fresh-jd-b",
        "j-old-jd",
        "j-title-only",
        "j-unboosted",
    ]
    assert [h.title_rank for h in ranked] == [1, 2, 3, 4, 5, 6]
