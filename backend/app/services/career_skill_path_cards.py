"""Skill-path card classification — demand thresholds and skill states."""
from __future__ import annotations

from typing import Any, Literal

from app.services.job_matcher import is_levelled_skill
from app.services.scoring.demand_rule import target_level
from app.services.skill_state import Evidence, level_of

SkillState = Literal["on_cv", "practised", "not_evidenced"]
DemandKind = Literal["core", "neighbor"]

CORE_SHARE = 0.20
NEIGHBOR_SHARE = 0.05
NEIGHBOR_MIN_ROLES = 5


def demand_kind(skill_job_count: int, band_job_count: int) -> DemandKind | None:
    """Core ≥20% of the band; neighbour ≥5% and ≥5 roles. Else omit."""
    if band_job_count <= 0 or skill_job_count <= 0:
        return None
    share = skill_job_count / band_job_count
    if share >= CORE_SHARE:
        return "core"
    if share >= NEIGHBOR_SHARE and skill_job_count >= NEIGHBOR_MIN_ROLES:
        return "neighbor"
    return None


def required_level(
    primary_job_count: int,
    band_job_count: int,
    has_side: bool,
) -> int | None:
    """One rule, shared with the score's aspiration read — see `demand_rule`."""
    return target_level(
        jobs_must_have=primary_job_count,
        job_count=band_job_count,
        present=has_side or primary_job_count > 0,
    )


#: The card's wire label for `level_of`'s Evidence. Career Path once decided
#: this itself — on the CV only with a quoted line, and then the CV level even
#: when practice proved higher — and disagreed with Role Standing for 16 people
#: (2026-10-27). The rule is `skill_state.level_of`; this is only its name here.
_CARD_STATE: dict[Evidence, SkillState] = {
    "on_cv": "on_cv",
    "proven": "practised",
    "none": "not_evidenced",
}


def next_action(cards: list[dict[str, Any]], *, needs_target: bool) -> dict[str, Any] | None:
    if needs_target:
        return {"kind": "choose_target", "label": "Choose your direction"}
    for card in cards:
        if card.get("certificate_status") == "issued":
            return {
                "kind": "add_certificate_to_cv",
                "label": "Add to CV",
                "taxonomy_key": card.get("taxonomy_key"),
                "verification_id": card.get("verification_id"),
            }
    for card in cards:
        if card.get("drillable") and card.get("state") != "on_cv":
            return {
                "kind": "practice",
                "label": "Practise",
                "taxonomy_key": card.get("taxonomy_key"),
                "skill_id": card.get("skill_id"),
                "level": int(card.get("next_practice_level") or 1),
            }
    return None


def build_band(
    *,
    kind: str,
    seniority: str,
    market: list[dict[str, Any]],
    skills: dict[str, dict[str, Any]],
    user_rows: dict[int, dict[str, Any]],
    assessed: dict[int, int],
    certs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Turn one band's market rows plus the shared user state into cards.

    Pure: every read this needs has already happened. That is the point — the
    read shape of /career-skill-path lives in one place (career_skill_path_read)
    and the card rules live here, so neither can grow a hidden round trip.
    """
    band_job_count = int(market[0]["band_job_count"]) if market else 0
    if band_job_count <= 0:
        return {"kind": kind, "seniority": seniority, "job_count": None, "cards": []}

    cards: list[dict[str, Any]] = []
    for row in qualified_demand(market, band_job_count):
        key = str(row["taxonomy_key"])
        skill = skills.get(key) or {}
        sid = int(skill["id"]) if skill.get("id") else None
        cv_row = user_rows.get(sid) if sid else None
        assessed_level = assessed.get(sid, 0) if sid else 0
        level, evidence = level_of((cv_row or {}).get("matched_level"), assessed_level)
        state = _CARD_STATE[evidence]
        current = level or None
        req = required_level(
            int(row.get("primary_job_count") or 0),
            band_job_count,
            bool(row.get("has_side_skill")),
        )
        cert = certs.get(key)
        cert_status = "none"
        verification_id = None
        if cert:
            cert_status = "on_cv" if cert.get("cv_promoted_at") else "issued"
            verification_id = cert.get("verification_id")
        # A drill is written on the first press, so a levelled skill always has
        # one to offer; whether the questions exist yet is not the card's news.
        drillable = bool(sid) and is_levelled_skill(skill)
        next_level = min((assessed_level or 0) + 1, 5) if drillable else None
        cards.append({
            "skill_id": sid,
            "taxonomy_key": key,
            "display_name": skill.get("display_name") or key,
            "state": state,
            "current_level": current,
            "required_level": req,
            "evidence_pointer": ((cv_row or {}).get("evidence_text") or "")[:180] or None
            if state == "on_cv" else None,
            "demand": {
                "kind": row["_kind"],
                "skill_job_count": row["_count"],
                "band_job_count": band_job_count,
            },
            "drillable": drillable,
            "certificate_status": cert_status,
            "verification_id": verification_id,
            "next_practice_level": next_level,
        })
    cards.sort(key=lambda c: (0 if c["demand"]["kind"] == "core" else 1, -(c["demand"]["skill_job_count"])))
    return {
        "kind": kind,
        "seniority": seniority,
        "job_count": band_job_count,
        "cards": cards,
    }


def qualified_demand(market: list[dict[str, Any]], band_job_count: int) -> list[dict[str, Any]]:
    """Market rows that clear the demand threshold, stamped with their kind."""
    qualified: list[dict[str, Any]] = []
    for row in market:
        count = int(row.get("skill_job_count") or 0)
        kind_name = demand_kind(count, band_job_count)
        if not kind_name:
            continue
        qualified.append({**row, "_kind": kind_name, "_count": count})
    return qualified
