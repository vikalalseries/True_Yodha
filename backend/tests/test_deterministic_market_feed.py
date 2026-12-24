"""Interface tests for the $0-LLM deterministic /market feed (ADR-0027 amended, ADR-0028).

Before a seeker pulls 'Run Myro Search', GET /jobs/feed serves an instant
deterministic feed in three tiers, each ordered by maximum deterministic fit
with the seeker's direction, CV skills, experience span, and locations:
  1. Followed Companies first
  2. Deterministic Pile (Title Filter + vector fusion / direction families)
  3. 1-per-company Verified MNC Top Openings
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

import app.repositories.jobs as jobs_module
from app.repositories.jobs import JobsRepository
from app.services import forward_pass
from app.services.matching import deterministic_feed, published_list
from app.services.matching.role_card import RoleSet
from tests.supabase_fake import InMemorySupabase


@pytest.fixture(autouse=True)
def _clear_caches() -> Any:
    jobs_module._user_skill_keys_cache.clear()
    deterministic_feed.clear_mnc_pool_cache()
    yield
    jobs_module._user_skill_keys_cache.clear()
    deterministic_feed.clear_mnc_pool_cache()


def _live_job(
    job_id: str,
    *,
    title: str,
    company: str,
    role_family: str = "Business Analysis",
    skills: list[str] | None = None,
    city: str = "Mumbai",
    country: str = "India",
    min_years: int | None = 1,
    first_seen: int = 20261210,
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "job_title": title,
        "company_name": company,
        "job_description": f"Detailed responsibilities for {title} at {company}. " * 8,
        "location": f"{city}, {country}",
        "location_raw": city,
        "location_city": city,
        "location_country": country,
        "location_mode": "onsite",
        "location_quality": "ok",
        "locations": [city],
        "location_states": [],
        "role_domain": "Finance & Strategy",
        "role_family": role_family,
        "career_band": "business_product_operations",
        "industry": "Financial Services",
        "industry_group": "Financial Services",
        "apply_url": f"https://careers.example.com/{job_id}",
        "seniority_level": "entry",
        "min_years_experience": min_years,
        "max_years_experience": 3,
        "main_skills": skills or ["SQL", "Business Analysis"],
        "first_seen": first_seen,
        "date_posted": "2026-12-10",
        "last_verified_live_at": "2026-12-13T10:00:00Z",
        "is_active": True,
        "listing_confidence": "active",
    }


def test_followed_companies_lead_ranked_by_deterministic_fit_then_pile_then_one_per_mnc() -> None:
    jobs = [
        # Followed company 1 (Barclays): an unrelated DevOps role vs an exact-fit BA role
        _live_job(
            "barc-devops",
            title="Senior DevOps Kubernetes Engineer",
            company="Barclays",
            role_family="DevOps",
            skills=["Kubernetes", "Terraform"],
            min_years=6,
            first_seen=20261213,
        ),
        _live_job(
            "barc-ba",
            title="Business Analyst - Markets",
            company="Barclays",
            role_family="Business Analysis",
            skills=["SQL", "Financial Modeling", "Excel"],
            min_years=1,
            first_seen=20261211,
        ),
        # Followed company 2 (Accenture): exact-fit BA role vs SAP admin
        _live_job(
            "acc-sap",
            title="SAP Basis Administrator",
            company="Accenture",
            role_family="Enterprise Resource Planning (ERP)",
            skills=["SAP"],
            min_years=4,
            first_seen=20261213,
        ),
        _live_job(
            "acc-ba",
            title="Strategy & Business Analyst",
            company="Accenture",
            role_family="Business Analysis",
            skills=["SQL", "Business Process"],
            min_years=1,
            first_seen=20261210,
        ),
        # Deterministic Pile (unfollowed companies in Business Analysis)
        _live_job(
            "gs-ba",
            title="Operations Business Analyst",
            company="Goldman Sachs",
            role_family="Business Analysis",
            skills=["SQL", "Financial Modeling"],
        ),
        # Verified MNC pool (multiple postings from Novartis — only 1 per unfollowed MNC should appear)
        _live_job(
            "nov-fin-1",
            title="Financial Planning Analyst",
            company="Novartis",
            role_family="Financial Analysis",
            skills=["Financial Modeling", "Excel"],
        ),
        _live_job(
            "nov-fin-2",
            title="Junior Financial Analyst",
            company="Novartis",
            role_family="Financial Analysis",
            skills=["Excel"],
        ),
        _live_job(
            "ss-risk",
            title="Risk & Analytics Associate",
            company="State Street",
            role_family="Risk Management",
            skills=["SQL"],
        ),
    ]
    db = InMemorySupabase(
        {
            "user_profiles": [
                {
                    "id": "u1",
                    "target_roles": ["Business Analysis"],
                    "target_role_titles": ["Business Analyst"],
                    "target_seniority": "entry",
                    "years_experience": 1,
                    "target_locations": ["Mumbai"],
                    "target_location_countries": ["India"],
                }
            ],
            "cv_versions": [{"id": 10, "user_id": "u1", "kind": "baseline_upload", "body_text": "SQL Financial Modeling " * 20}],
            "followed_companies": [
                {"user_id": "u1", "company_name": "Barclays"},
                {"user_id": "u1", "company_name": "Accenture"},
            ],
            "user_piles": [
                {
                    "user_id": "u1",
                    "track_id": 0,
                    "pile_id": "pile-u1",
                    "followed_ids": ["barc-ba", "acc-ba"],
                    "rest_ids": ["gs-ba"],
                    "followed_companies": ["Barclays", "Accenture"],
                }
            ],
            "user_skills": [
                {"user_id": "u1", "matched_level": 3, "skills": {"taxonomy_key": "sql", "display_name": "SQL"}},
                {
                    "user_id": "u1",
                    "matched_level": 3,
                    "skills": {"taxonomy_key": "financial_modeling", "display_name": "Financial Modeling"},
                },
            ],
            "user_job_matches": [],
            "user_dismissed_job_cards": [],
            "jobs": jobs,
        },
        strict_filters=False,
    )
    repo = JobsRepository(db=db, admin_db=db)
    cards, judgment = published_list.assemble(repo, "u1")

    assert judgment["ranked_count"] == 0
    assert judgment["reading"] is False
    ids = [c["job_id"] for c in cards]

    # 1. Followed companies lead, with best deterministic fit first (barc-ba > acc-ba),
    #    and incompatible senior DevOps (6 yrs) excluded or ranked behind matching roles.
    assert ids[0] == "barc-ba"
    assert ids[1] == "acc-ba"
    assert cards[0]["followed_company"] is True
    assert cards[1]["followed_company"] is True
    assert "SQL" in cards[0]["matched_skills"]
    assert cards[0]["match_score"] > cards[1]["match_score"]

    # 2. Deterministic Pile comes next (Goldman Sachs BA).
    assert ids[2] == "gs-ba"

    # 3. 1-per-company Verified MNC fallback fills remaining slots without duplicating Novartis.
    novartis_cards = [c for c in cards if c["company_name"] == "Novartis"]
    assert len(novartis_cards) == 1
    assert novartis_cards[0]["job_id"] == "nov-fin-1"  # higher skill overlap than nov-fin-2


def test_directionless_cv_uploader_gets_one_per_company_mnc_roles_matched_to_cv_skills() -> None:
    jobs = [
        _live_job("acc-1", title="Software Engineer", company="Accenture", role_family="Software Development", skills=["Java"]),
        _live_job("acc-2", title="Cloud Analyst", company="Accenture", role_family="Software Development", skills=["AWS"]),
        _live_job(
            "barc-fin",
            title="Financial Analyst",
            company="Barclays",
            role_family="Financial Analysis",
            skills=["Financial Modeling", "Valuation", "Excel"],
        ),
        _live_job(
            "wf-fin",
            title="Investment Research Analyst",
            company="Wells Fargo",
            role_family="Investment Management",
            skills=["Valuation", "Excel"],
        ),
    ]
    db = InMemorySupabase(
        {
            "user_profiles": [{"id": "u-cold", "target_roles": [], "target_role_titles": []}],
            "cv_versions": [{"id": 1, "user_id": "u-cold", "kind": "baseline_upload", "body_text": "Valuation Excel " * 20}],
            "followed_companies": [],
            "user_piles": [],
            "user_skills": [
                {"user_id": "u-cold", "matched_level": 3, "skills": {"taxonomy_key": "valuation", "display_name": "Valuation"}},
                {"user_id": "u-cold", "matched_level": 3, "skills": {"taxonomy_key": "excel", "display_name": "Excel"}},
            ],
            "user_job_matches": [],
            "user_dismissed_job_cards": [],
            "jobs": jobs,
        },
        strict_filters=False,
    )
    repo = JobsRepository(db=db, admin_db=db)
    cards, judgment = published_list.assemble(repo, "u-cold")

    assert judgment["ranked_count"] == 0
    assert judgment["reading"] is False
    # Wells Fargo (2/2 = 100% CV skill coverage) & Barclays (2/3 CV skill coverage) rank
    # ahead of Java/AWS Accenture, and Accenture appears once despite 2 live openings.
    assert [c["job_id"] for c in cards[:2]] == ["wf-fin", "barc-fin"]
    assert sum(1 for c in cards if c["company_name"] == "Accenture") == 1


def test_profile_read_and_target_refresh_never_auto_enqueue_llm_match_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import background, onboarding_service

    enqueued_types: list[str] = []
    monkeypatch.setattr(forward_pass, "judge_unrated_yeses", lambda _uid: 0)
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda *_a, **_k: True)
    monkeypatch.setattr(
        background,
        "enqueue",
        lambda _lane, job_type, **_kw: enqueued_types.append(job_type),
    )

    profile = {
        "target_role_titles": ["Business Analyst"],
        "target_roles": ["Business Analysis"],
        "target_updated_at": "2026-12-10T00:00:00+00:00",
        "last_match_run_at": None,
    }
    forward_pass.on_profile_read("u1", profile)
    assert "initial_match" not in enqueued_types
    assert "list_reread" not in enqueued_types
    assert "feed_warm" not in enqueued_types

    # Confirming skills / saving direction builds the $0 deterministic pile instead of firing `initial_match`.
    db = InMemorySupabase(
        {
            "cv_versions": [{"id": 5, "user_id": "u1", "kind": "baseline_upload", "skills_confirmed_at": "2026-12-14T00:00:00Z"}],
            "user_profiles": [{"id": "u1", **profile}],
        },
        strict_filters=False,
    )
    monkeypatch.setattr(onboarding_service, "get_supabase_admin_batch", lambda: db)
    monkeypatch.setattr(
        onboarding_service,
        "ScoresRepository",
        lambda _db: type(
            "S",
            (),
            {
                "get_user_skill_level_map": lambda _s, _u: {"sql": 3},
                "mirror_score_exists": lambda _s, _u: True,
            },
        )(),
    )
    built_piles: list[str] = []

    async def _fake_ensure_pile(_repo: Any, uid: str, _prof: dict[str, Any]) -> Any:
        built_piles.append(uid)

    from app.services.matching import pile

    monkeypatch.setattr(pile, "ensure_for_worker", _fake_ensure_pile)
    enqueued_types.clear()
    asyncio.run(onboarding_service.refresh_target_result({"user_id": "u1", "score_fresh": True}, False))
    assert "initial_match" not in enqueued_types
    assert built_piles == ["u1"]


def test_deterministic_feed_bars_out_of_city_and_off_direction_followed_roles() -> None:
    """Out-of-city jobs (e.g. Hyderabad/Ahmedabad for Mumbai/Bengaluru) and completely
    off-direction followed roles (e.g. Legal Counsel) must never leak onto `/market`."""
    profile = {
        "target_roles": ["Business Strategy", "Brand Management"],
        "target_role_titles": ["Sales Strategy Manager", "Brand Manager"],
        "target_seniority": "mid",
        "years_experience": 4.2,
        "target_locations": ["Mumbai", "Bengaluru"],
        "target_location_countries": ["India"],
    }
    followed = [
        _live_job(
            "pg-brand-mum",
            title="Brand Manager",
            company="Procter & Gamble",
            role_family="Brand Management",
            skills=["Marketing"],
            city="Mumbai",
            min_years=2,
        ),
        _live_job(
            "pg-swe-hyd",
            title="Full Stack Developer Software Engineer",
            company="Procter & Gamble",
            role_family="Software Development",
            skills=["React"],
            city="Hyderabad",
            min_years=2,
        ),
        _live_job(
            "pg-legal-mum",
            title="Legal Counsel",
            company="Procter & Gamble",
            role_family="Corporate Law",
            skills=["Litigation"],
            city="Mumbai",
            min_years=3,
        ),
    ]
    rows = deterministic_feed.select_three_tier_rows(
        followed_jobs=followed,
        pile_jobs=[],
        mnc_jobs=[],
        profile=profile,
        user_skill_keys={"marketing", "strategy"},
        pile_rank_by_id={},
        exclude=RoleSet(),
        include_non_followed=True,
    )
    assert [r["job_id"] for r in rows] == ["pg-brand-mum"]
