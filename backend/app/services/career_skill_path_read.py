"""Assemble the one career-skill-path read model."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from supabase import Client

from app.repositories.skill_certificates import SkillCertificates
from app.services.career_skill_path_cards import (
    build_band,
    next_action,
    qualified_demand,
)
from app.services import finlatics_match
from app.services import direction
from app.services.career_target import current_snapshot
from app.services.direction import Missing
from app.services.concurrent_reads import run_concurrently
from app.services.github_learning_repos import project_learning_repos
from app.services.job_eligibility import adjacent_source_bands


def assemble(db: Client, user_id: str, *, own: Client) -> dict[str, Any]:
    """`db` reads the market and the skill catalogue; `own` is the caller's
    token client for their snapshot, CV, profile, skills and certificates
    (DECISIONS OQ2)."""
    snapshot = current_snapshot(own, user_id)
    if not snapshot:
        target_flow, missing = _target_flow(db, own, user_id)
        return {
            "needs_target": True,
            # What to ask: the whole Direction journey, or — for a role already
            # chosen — the level alone (CONTEXT → Targeting Brief).
            "missing": missing,
            "snapshot": None,
            "lower": None,
            "anchor": None,
            "higher": None,
            "next_action": next_action([], needs_target=True),
            "target_flow": target_flow,
            "learning_repos": [],
            "training": [],
        }
    family = str(snapshot.get("l2_role_family") or "")
    anchor_band = str(snapshot.get("seniority") or "")
    lower_band, higher_band = adjacent_source_bands(anchor_band)

    certs = _certs_by_key(SkillCertificates(own).for_user(user_id))

    snapshot_out = {
        "id": str(snapshot["id"]),
        "role_title": snapshot.get("role_title"),
        "career_area": snapshot.get("l1_career_area") or None,
        # The family IS the name now — Direction stores it as the role title and
        # every surface renders it. `role_family_label` carried the cluster's
        # modal job title beside it, and cost a read per assemble to fetch.
        "role_family": family,
        "seniority": anchor_band,
        "locations": list(snapshot.get("locations") or []),
        "cv_baseline_id": snapshot.get("cv_baseline_id"),
        "created_at": snapshot.get("created_at"),
    }
    bands = [
        (kind, band)
        for kind, band in (("anchor", anchor_band), ("lower", lower_band), ("higher", higher_band))
        if family and band
    ]
    maps, learning_repos = _band_maps(db, own, user_id, family, bands, certs)

    anchor_cards = (maps.get("anchor") or {}).get("cards") or []
    return {
        "needs_target": False,
        "missing": None,
        "snapshot": snapshot_out,
        "lower": maps.get("lower"),
        "anchor": maps.get("anchor"),
        "higher": maps.get("higher"),
        "next_action": next_action(anchor_cards, needs_target=False),
        "target_flow": None,
        "learning_repos": learning_repos,
        "training": _training(anchor_cards),
    }


def _training(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Finlatics programmes covering the anchor band's gaps — Prep with no rooms.

    Pure over cards already built, so the read shape does not move. A gap is a
    skill the band asks for that the CV does not show and practice has not
    reached; a card with no stated level needs any evidence at all.
    """
    gaps = [
        finlatics_match.TargetGap(
            taxonomy_key=str(card["taxonomy_key"]),
            display_name=str(card.get("display_name") or card["taxonomy_key"]),
            required_level=card.get("required_level"),
            skill_jobs=int(card["demand"]["skill_job_count"]),
            band_jobs=int(card["demand"]["band_job_count"]),
        )
        for card in cards
        if card.get("state") != "on_cv"
        and (card.get("current_level") or 0) < (card.get("required_level") or 1)
    ]
    return [
        {"program_id": match.program_id, "why": match.why, "matched": match.matched}
        for match in finlatics_match.for_target(gaps)
    ]


def _band_maps(
    db: Client,
    own: Client,
    user_id: str,
    family: str,
    bands: list[tuple[str, str]],
    certs: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """Every band's map on a fixed read budget, whatever the band count.

    This used to be one `_band_map` per band, five SEQUENTIAL reads inside each:
    fifteen round trips for three bands, and the same skill fetched up to three
    times because adjacent bands share most of their demand. Measured at
    p50 5,882ms / max 7,895ms in the saturation alerts within a day of shipping.

    The bands differ only by seniority, so the reads collapse: one concurrent
    market wave, then the skill lookup and the repository links together (both
    keyed by that same union of demand), then one concurrent wave of the two
    user-state reads over that shared id set. Depth stays five round trips,
    width three — the read contract (ARCHITECTURE_READ_PATH.md §2).
    """
    if not bands:
        return {}, []
    markets = run_concurrently(
        {kind: _market_reader(db, family, band) for kind, band in bands},
        label="career.skill_path.market",
    )
    band_counts = {
        kind: int(rows[0]["band_job_count"]) if rows else 0 for kind, rows in markets.items()
    }
    keys = sorted({
        str(row["taxonomy_key"])
        for kind, rows in markets.items()
        for row in qualified_demand(rows, band_counts[kind])
        if row.get("taxonomy_key")
    })
    if keys:
        looked_up = run_concurrently(
            {
                "skills": lambda: _skills_by_key(db, keys),
                "repos": lambda: _learning_repos(db, keys),
            },
            label="career.skill_path.taxonomy",
        )
        skills = looked_up["skills"]
        learning_repos = looked_up["repos"]
    else:
        skills = {}
        learning_repos = []
    skill_ids = sorted({int(s["id"]) for s in skills.values() if s.get("id")})
    state = run_concurrently(
        {
            "user_rows": lambda: _user_skills(own, user_id, skill_ids),
            "assessed": lambda: _assessed(own, user_id, skill_ids),
        },
        label="career.skill_path.skills",
    )
    return {
        kind: build_band(
            kind=kind,
            seniority=band,
            market=markets[kind],
            skills=skills,
            user_rows=state["user_rows"],
            assessed=state["assessed"],
            certs=certs,
        )
        for kind, band in bands
    }, learning_repos


def _market_reader(db: Client, family: str, band: str) -> Callable[[], list[dict[str, Any]]]:
    # Bound as arguments, not closed over the loop variable: a late-binding
    # lambda would read the same band three times and look like a cache hit.
    def read() -> list[dict[str, Any]]:
        rows = (
            db.rpc(
                "role_family_demand",
                {"p_families": [family], "p_seniority": band},
            ).execute().data
            or []
        )
        # The snapshot answers in counts; these are the names `build_band` and
        # `qualified_demand` already read. 2,833ms of live scan became 9ms.
        return [
            {
                "taxonomy_key": row.get("taxonomy_key"),
                "band_job_count": int(row.get("job_count") or 0),
                "skill_job_count": int(row.get("jobs_with_skill") or 0),
                "primary_job_count": int(row.get("jobs_must_have") or 0),
                "has_side_skill": int(row.get("jobs_with_skill") or 0)
                > int(row.get("jobs_must_have") or 0),
            }
            for row in rows
        ]

    return read


def _target_flow(db: Client, own: Client, user_id: str) -> tuple[dict[str, Any] | None, Missing | None]:
    from app.repositories.cv import CVVersionsRepository
    from app.repositories.users import UsersRepository
    from app.services import onboarding_service

    # Both reads are independent inputs to the payload, and both were waited on
    # in turn at ~310ms each on the /market gate path.
    reads = run_concurrently(
        {
            "baseline": lambda: CVVersionsRepository(own).latest_baseline(user_id),
            "profile": lambda: UsersRepository(own).get_profile(user_id),
        },
        label="career.target_flow",
    )
    profile = reads["profile"] or {}
    missing = direction.of(profile).missing
    baseline = reads["baseline"]
    if not baseline:
        return None, missing
    return onboarding_service._awaiting_target_payload(db, user_id, profile, baseline, own=own), missing

def _certs_by_key(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("taxonomy_key") or "")
        if key and key not in out:
            out[key] = row
    return out


def _learning_repos(db: Client, keys: list[str]) -> list[dict[str, str]]:
    if not keys:
        return []
    rows = (
        db.table("github_learning_repos")
        .select("owner, name, html_url, roadmap_slug, use_case, taxonomy_key")
        .in_("taxonomy_key", keys)
        .execute()
    ).data or []
    return project_learning_repos(rows, keys)


def _skills_by_key(db: Client, keys: list[str]) -> dict[str, dict[str, Any]]:
    if not keys:
        return {}
    rows = (
        db.table("skills")
        .select("id, taxonomy_key, display_name, practice_mode, skill_kind")
        .in_("taxonomy_key", keys)
        .execute()
    ).data or []
    return {str(row["taxonomy_key"]): row for row in rows}


def _user_skills(db: Client, user_id: str, skill_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not skill_ids:
        return {}
    rows = (
        db.table("user_skills")
        .select("skill_id, matched_level, evidence_text")
        .eq("user_id", user_id)
        .in_("skill_id", skill_ids)
        .execute()
    ).data or []
    return {int(row["skill_id"]): row for row in rows if row.get("skill_id") is not None}


def _assessed(db: Client, user_id: str, skill_ids: list[int]) -> dict[int, int]:
    if not skill_ids:
        return {}
    rows = (
        db.table("skill_assessed_level")
        .select("skill_id, assessed_level")
        .eq("user_id", user_id)
        .in_("skill_id", skill_ids)
        .execute()
    ).data or []
    return {int(row["skill_id"]): int(row.get("assessed_level") or 0) for row in rows}
