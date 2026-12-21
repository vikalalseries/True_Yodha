"""recommendations — the ONE Career-Ops recommendation selection and ranking seam.

Owns what makes a judged job genuinely worth recommending to this user, how
aspirational roles are ordered, and how the top Agent Picks slice is cut from
the exact same `user_job_matches` truth as `/market`.

Before this module, three places each answered "which jobs are best?":
- `published_list` ordered `/market` by `overall_score` alone (ignoring
  direction fit, v6 `role`/`growth` criteria, and passed-on directions);
- `agent_picks` wrote a separate frozen snapshot (`user_agent_job_picks`) only
  during `Match Run`, missing ~86% of evaluations from `feed_warm` / `on_demand`
  and leaving downgraded Grade D / Stretch rows pinned with stale 3rd-person
  comments;
- `MatchEval.verdict` gated `strong` on overlap + seniority without reading v6
  `fit_score`.

Now every surface reads the same live truth:
1. Hard eligibility: live + Admission (not closed/suspicious, city + years) +
   Verdict Currency (`!= foreign`) + Fit Bar (`QUALIFIED` 70+ and
   Apply/Negotiate) + Passed On (unless on the user's own direction).
2. Deduplication: one card per `(company_name, job_title, location_city)`,
   highest-ranked copy wins.
3. Aspirational order (shared by `/market` and Agent Picks):
   current verdicts before stale → aspirational direction (`on_direction` >
   `unknown` > `off_direction`, reading v6 `role` criterion first, else
   `direction_fit`) → Fit Bar score (v6 `fit_score` first, else v5
   `overall_score`) → v6 `growth` criterion → `overlap_score` → `job_id`.
4. Agent Picks is simply the top slice of that same ranked truth:
   - `LEAD` (80+) first, max 1 job per company, capped at `MAX_PICKS` (8);
   - thin band (`< MIN_PICKS = 3`) topped up ONLY from on-direction `QUALIFIED`
     (70–79) roles (`reach`), never off-direction or ungradable;
   - verdict-consistent (`verdict` is never `stretch`/`checking`, seniority is
     never `incompatible`) and ADR-0024 voice-clean (`reader_narrative` present);
   - `agent_comment` is blanked so a pick carries ONE story (`pick_reason` /
     `Why you fit`), never two competing essays.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.schemas.jobs import MatchEval
from app.services.concurrent_reads import run_concurrently
from app.services.job_projection import to_agent_pick_card
from app.services.listing_liveness import is_live
from app.services.matching import (
    admission,
    direction_fit,
    fit_bar,
    passed_on as passed_on_read,
    verdict_currency,
)

logger = logging.getLogger(__name__)

WORTH = frozenset({"Apply", "Negotiate"})
_APPLY_VERDICTS = WORTH

MAX_PICKS = 8
MIN_PICKS = 3

# v6 `role` criterion thresholds (judge_criteria.py):
#   100 = target role at level, 75 = same function credibly pitchable,
#    50 = adjacent (defer to direction_fit), 25 = pivot away, 0 = unrelated.
_V6_ROLE_ON_DIRECTION = 75
_V6_ROLE_OFF_DIRECTION = 25

_DIRECTION_RANK = {"on_direction": 2, "unknown": 1, "off_direction": 0}


@dataclass(frozen=True)
class SelectedPick:
    row: dict[str, Any]
    agent_rank: int
    tier: str
    direction: str
    rereading: bool
    narrative: str


def worth_showing(row_or_score: Any, recommendation: Any = None) -> bool:
    """Whether a judged match reaches the qualified bar (`fit_bar.QUALIFIED`,
    70/100) with a non-Skip recommendation.

    Accepts either a full match row mapping (preferred — reads v6 `fit_score`
    before v5 `overall_score`) or a legacy `(overall_score, recommendation)`
    pair.
    """
    if isinstance(row_or_score, Mapping):
        score_input: Any = row_or_score
        rec_raw = row_or_score.get("recommendation") if recommendation is None else recommendation
    else:
        score_input = row_or_score
        rec_raw = recommendation
    if not fit_bar.qualified(score_input):
        return False
    rec = str(rec_raw or "").strip()
    return not rec or rec in WORTH


def _job_skills(row: Mapping[str, Any]) -> Sequence[str] | None:
    job = row.get("jobs") or {}
    skills = job.get("main_skills") if isinstance(job, Mapping) else None
    return skills if isinstance(skills, (list, tuple)) else None


def aspirational_grade(
    row: Mapping[str, Any],
    vocabulary: frozenset[str] = frozenset(),
    *,
    eval_model: MatchEval | None = None,
) -> tuple[str, int]:
    """Grade how strongly a judged job aligns with the user's aspiration.

    Returns `(direction, growth_score)`:
    - `direction`: `"on_direction" | "unknown" | "off_direction"`.
      Uses v6's explicit `role` criterion when clearly on-target (`>= 75`) or
      off-target (`<= 25`); otherwise falls back to skill-based `direction_fit`
      against the user's target direction vocabulary.
    - `growth_score`: v6's `growth` criterion (0–100) when present, else `0`.
    """
    me = eval_model if eval_model is not None else MatchEval.model_validate(row)
    role_score = me.criterion_score("role")
    growth_score = me.criterion_score("growth") or 0

    if role_score is not None:
        if role_score >= _V6_ROLE_ON_DIRECTION:
            return "on_direction", growth_score
        if role_score <= _V6_ROLE_OFF_DIRECTION:
            return "off_direction", growth_score

    fit = direction_fit.grade(_job_skills(row), vocabulary)
    return fit.verdict, growth_score


def dedupe_roles(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one card per `(company_name, job_title, location_city)`, preserving
    incoming order so the highest-ranked copy wins."""
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        job = row.get("jobs") or {}
        key = tuple(
            " ".join(str(job.get(field) or "").casefold().split())
            for field in ("company_name", "job_title", "location_city")
        )
        if key[1]:
            if key in seen:
                continue
            seen.add(key)
        out.append(row)
    return out


def _rank_key(
    row: Mapping[str, Any],
    *,
    direction: str,
    growth: int,
) -> tuple[int, int, float, int, float, str]:
    fit_num = fit_bar.fit(row) or 0
    raw_overall = float(row.get("overall_score") or 0.0)
    overlap = float(row.get("overlap_score") or 0.0)
    return (
        -_DIRECTION_RANK.get(direction, 1),
        -fit_num,
        -raw_overall,
        -growth,
        -overlap,
        str(row.get("job_id") or ""),
    )


def rank_matches(
    rows: Sequence[dict[str, Any]],
    *,
    vocabulary: frozenset[str] = frozenset(),
    passed_on: Sequence[frozenset[str]] = (),
) -> list[dict[str, Any]]:
    """Order judged match rows by aspirational alignment, then Fit Bar score,
    then v6 growth, then skill overlap — dropping directions the user rejected
    twice unless the job fits their chosen direction."""
    scored: list[tuple[tuple[int, int, float, int, float, str], dict[str, Any]]] = []
    dropped_passed_on = 0
    for row in rows:
        direction, growth = aspirational_grade(row, vocabulary)
        if direction != "on_direction" and passed_on and passed_on_read.is_passed_on(_job_skills(row), passed_on):
            dropped_passed_on += 1
            continue
        scored.append((_rank_key(row, direction=direction, growth=growth), row))
    if dropped_passed_on:
        logger.info("metric recommendations.passed_on_dropped jobs=%d", dropped_passed_on)
    scored.sort(key=lambda pair: pair[0])
    return [row for _key, row in scored]


def kept(
    profile: dict[str, Any],
    rows: Sequence[dict[str, Any]],
    *,
    vocabulary: frozenset[str] = frozenset(),
    passed_on: Sequence[frozenset[str]] = (),
) -> list[dict[str, Any]]:
    """The rows a recommendation surface may show: qualified by Fit Bar +
    Apply/Negotiate, admitted for this user's live location/years/legitimacy
    (`Admission`), ranked in aspirational order, and deduplicated per role."""
    qualified = [row for row in rows if worth_showing(row)]
    admitted_rows = admission.admitted(profile, qualified)
    ranked = rank_matches(admitted_rows, vocabulary=vocabulary, passed_on=passed_on)
    return dedupe_roles(ranked)


def _tier_for(row: Mapping[str, Any]) -> str:
    return "bullseye" if fit_bar.at_least(row, fit_bar.BULLSEYE) else "strong"


def _company_key(row: Mapping[str, Any]) -> str:
    job = row.get("jobs") or {}
    return " ".join(str(job.get("company_name") or "").casefold().split())


def select_picks(
    stack: Sequence[dict[str, Any]],
    *,
    vocabulary: frozenset[str] = frozenset(),
    passed_on: Sequence[frozenset[str]] = (),
    standing_of: Callable[[Mapping[str, Any]], str] | None = None,
    max_picks: int = MAX_PICKS,
    min_picks: int = MIN_PICKS,
) -> list[SelectedPick]:
    """Pure pick selection over an admitted match stack.

    A row qualifies for Agent Picks only if:
    - its listing is live;
    - its verdict is not `foreign`;
    - it clears `worth_showing` (`QUALIFIED` 70+ and `Apply`/`Negotiate`);
    - its `MatchEval.verdict` is NOT `stretch`/`checking` and seniority is NOT
      `incompatible` (a pick can never contradict its own ring);
    - it carries a `reader_voice`-clean `reader_narrative` (no fabrication, no
      3rd-person evaluator prose);
    - it is not in a `passed_on` direction (unless on the user's own target).

    Ordering is identical to `/market`: current verdicts before stale, then
    aspirational direction, Fit Bar score, v6 growth, and skill overlap.
    `LEAD` (80+) rows fill first up to `max_picks` with max one pick per
    company; if fewer than `min_picks` clear `LEAD`, on-direction `QUALIFIED`
    (70–79) rows top up to `min_picks` as `reach`.
    """
    lead_candidates: list[tuple[tuple[int, int, int, float, int, float, str], dict[str, Any], str, bool, str]] = []
    reach_candidates: list[tuple[tuple[int, int, int, float, int, float, str], dict[str, Any], str, bool, str]] = []
    dropped_passed_on = 0

    for row in stack:
        job_id = str(row.get("job_id") or "")
        if not job_id:
            continue
        job = row.get("jobs") or {}
        if not is_live(job):
            continue
        standing = standing_of(row) if standing_of is not None else "current"
        if standing == "foreign":
            continue
        rec = str(row.get("recommendation") or "").strip()
        if rec not in _APPLY_VERDICTS:
            continue
        if not fit_bar.qualified(row):
            continue
        me = MatchEval.model_validate(row)
        if me.verdict in ("stretch", "checking") or me.seniority_compatibility == "incompatible":
            continue
        narrative = me.reader_narrative
        if not narrative:
            continue
        direction, growth = aspirational_grade(row, vocabulary, eval_model=me)
        if direction != "on_direction" and passed_on and passed_on_read.is_passed_on(_job_skills(row), passed_on):
            dropped_passed_on += 1
            continue

        is_stale = standing == "stale"
        sort_key = (1 if is_stale else 0, *_rank_key(row, direction=direction, growth=growth))
        entry = (sort_key, row, direction, is_stale, narrative)
        if fit_bar.lead(row):
            lead_candidates.append(entry)
        elif direction == "on_direction":
            reach_candidates.append(entry)

    if dropped_passed_on:
        logger.info("metric recommendations.picks_passed_on_dropped jobs=%d", dropped_passed_on)

    lead_candidates.sort(key=lambda item: item[0])
    reach_candidates.sort(key=lambda item: item[0])

    chosen: list[SelectedPick] = []
    seen_roles: set[tuple[str, str, str]] = set()
    seen_companies: set[str] = set()

    def _try_add(
        row: dict[str, Any],
        *,
        tier: str,
        direction: str,
        rereading: bool,
        narrative: str,
    ) -> bool:
        job = row.get("jobs") or {}
        role_key = tuple(
            " ".join(str(job.get(field) or "").casefold().split())
            for field in ("company_name", "job_title", "location_city")
        )
        if role_key[1] and role_key in seen_roles:
            return False
        comp = _company_key(row)
        if comp and comp in seen_companies:
            return False
        if role_key[1]:
            seen_roles.add(role_key)
        if comp:
            seen_companies.add(comp)
        chosen.append(
            SelectedPick(
                row=row,
                agent_rank=len(chosen) + 1,
                tier=tier,
                direction=direction,
                rereading=rereading,
                narrative=narrative,
            )
        )
        return True

    for _key, row, direction, is_stale, narrative in lead_candidates:
        if len(chosen) >= max_picks:
            break
        _try_add(row, tier=_tier_for(row), direction=direction, rereading=is_stale, narrative=narrative)

    if len(chosen) < min_picks:
        for _key, row, direction, is_stale, narrative in reach_candidates:
            if len(chosen) >= min_picks:
                break
            _try_add(row, tier="reach", direction=direction, rereading=is_stale, narrative=narrative)

    return chosen


def load_direction_context(
    repo: Any,
    target_families: Sequence[str],
    passed_on_families: Sequence[str] = (),
) -> tuple[frozenset[str], tuple[frozenset[str], ...]]:
    """Load both the user's target direction vocabulary and any passed-on
    direction vocabularies in ONE indexed lookup against `role_family_labels`.

    Fail-soft: returns `(frozenset(), ())` when no families are set or the
    repository carries no DB client (unit test fakes).
    """
    clean_targets = [str(f).strip() for f in (target_families or []) if str(f).strip()]
    clean_passed = [str(f).strip() for f in (passed_on_families or []) if str(f).strip()]
    all_names = sorted(set(clean_targets) | set(clean_passed))
    if not all_names or getattr(repo, "client", None) is None:
        return frozenset(), ()

    from app.repositories.role_families import RoleFamiliesRepository

    try:
        core_by_family = RoleFamiliesRepository(repo.client).core_skills(all_names)
    except Exception as exc:  # noqa: BLE001 — documented degradation
        logger.warning("metric recommendations.direction_context_failed error=%s", exc)
        return frozenset(), ()

    target_vocab = direction_fit.vocabulary(core_by_family, clean_targets) if clean_targets else frozenset()
    passed_vocabs = passed_on_read.vocabularies_for_families(core_by_family, clean_passed)
    return target_vocab, passed_vocabs


def _excluded_job_ids(repo: Any, user_id: str) -> set[str]:
    dismissed = set(repo.get_dismissed_job_card_ids(user_id)) if hasattr(repo, "get_dismissed_job_card_ids") else set()
    saved = set(repo.get_saved_job_ids(user_id)) if hasattr(repo, "get_saved_job_ids") else set()
    return dismissed | saved


def live_agent_picks(repo: Any, user_id: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Derive the user's Agent Picks LIVE from `user_job_matches`.

    No `user_agent_job_picks` snapshot table is read or written. Every pick is
    guaranteed to reflect the latest Career-Ops verdict, Admission rules,
    Verdict Currency, Fit Bar, Passed On directions, and ADR-0024 reader voice.
    """
    from app.services import deal_breakers

    def _read_profile_and_meta() -> tuple[dict[str, Any], list[str], frozenset[str]]:
        profile = verdict_currency.list_profile(repo, user_id)
        passed_names = repo.passed_on_directions(user_id) if hasattr(repo, "passed_on_directions") else []
        followed = (
            frozenset(repo.get_followed_company_names(user_id))
            if hasattr(repo, "get_followed_company_names")
            else frozenset()
        )
        return profile, passed_names, followed

    reads = run_concurrently(
        {
            "stack": lambda: repo.get_user_match_stack(user_id, dismissed=set()),
            "excluded": lambda: _excluded_job_ids(repo, user_id),
            "meta": _read_profile_and_meta,
        },
        label="jobs.agent_picks",
    )
    raw_stack: list[dict[str, Any]] = reads["stack"] or []
    excluded: set[str] = reads["excluded"]
    profile, passed_names, followed = reads["meta"]

    currency = verdict_currency.for_profile(profile)
    target_families = list(profile.get("target_roles") or [])
    vocabulary, passed_vocabs = load_direction_context(repo, target_families, passed_names)

    visible_stack = [
        row for row in raw_stack
        if str(row.get("job_id") or "") not in excluded
        and currency.of(row) != "foreign"
    ]
    admitted_stack = admission.admitted(profile, visible_stack)

    selected = select_picks(
        admitted_stack,
        vocabulary=vocabulary,
        passed_on=passed_vocabs,
        standing_of=currency.of,
    )
    floor = deal_breakers.read(profile).pay_floor_lpa
    cards = [
        to_agent_pick_card(
            pick.row,
            rank=pick.agent_rank,
            tier=pick.tier,
            direction=pick.direction,
            floor=floor,
            rereading=pick.rereading,
            followed=followed,
        )
        for pick in selected
    ]
    return cards, passed_names
