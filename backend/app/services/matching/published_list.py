"""The /market list is the career-ops judgment, not the overlap sieve.

A job is on the list when this person's judge scored it at the qualified line
(`fit_bar.QUALIFIED`, 7.0 of 10) and said Apply or Negotiate. Skips stay stored
and do not pad the page. Unscored jobs are the pending pile. The notice names
the larger cut: a thin aspiration pool, or the skills the skipped roles asked
for.
"""
from __future__ import annotations

from typing import Any

from app.services.job_projection import to_feed_card as _card
from app.services.matching import fit_bar, recommendations, role_card

WORTH = recommendations.WORTH
# A full list: what the drain reads until (List Reading, ADR-0027) and what
# decides which sentence the notice leads with. Never a pad and never a display
# cap — every card that clears is shown, and Read more raises the reading target.
# 15 since 2026-12-11 (Shivam: "10-15 really good jobs that they save and apply
# to is a win"), down from 40: past 15 the drain was paying to judge jobs a
# person does not get to, the way career-ops stops at the few worth applying to.
LIST_FULL = 15


def worth_showing(overall: Any, recommendation: Any = None) -> bool:
    return recommendations.worth_showing(overall, recommendation)


def order_by_score(
    rows: list[dict[str, Any]],
    *,
    vocabulary: frozenset[str] = frozenset(),
    passed_on: tuple[frozenset[str], ...] = (),
) -> list[dict[str, Any]]:
    return recommendations.rank_matches(rows, vocabulary=vocabulary, passed_on=passed_on)


def kept(
    profile: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    vocabulary: frozenset[str] = frozenset(),
    passed_on: tuple[frozenset[str], ...] = (),
) -> list[dict[str, Any]]:
    """The rows this list shows: worth showing by the verdict, admitted for
    this person's live targeting (`Admission`), ranked in unified aspirational
    order (`recommendations`), one per role in any city."""
    return recommendations.kept(profile, rows, vocabulary=vocabulary, passed_on=passed_on)


def current_and_stale(
    profile: dict[str, Any],
    rows: list[dict[str, Any]],
    currency: Any,
    *,
    vocabulary: frozenset[str] = frozenset(),
    passed_on: tuple[frozenset[str], ...] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The cards this list shows from current verdicts, then the ones it shows
    while they are re-read. A role with a current card has no stale one: another
    city's old verdict is not a second card, and is not worth reading again."""
    def of(standing: str) -> list[dict[str, Any]]:
        return kept(
            profile, [row for row in rows if currency.of(row) == standing],
            vocabulary=vocabulary, passed_on=passed_on,
        )

    current = of("current")
    return current, role_card.one_per_role(current + of("stale"))[len(current):]


def due_a_reread(repo: Any, user_id: str, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """The stale cards on this person's list right now, best first: what the
    Return door looks for and the drain reads first."""
    from app.services.matching import verdict_currency

    rows = repo.get_shown_verdict_keys(user_id, floor=fit_bar.stored(fit_bar.QUALIFIED))
    return current_and_stale(profile, rows, verdict_currency.for_profile(profile))[1]


def cleared_current(repo: Any, user_id: str, profile: dict[str, Any]) -> int:
    """How many cards the list shows from verdicts current for `profile` — the
    count List Reading stops at. Stale cards do not count: they are re-read."""
    from app.services.matching import verdict_currency

    currency = verdict_currency.for_profile(profile)
    current = [
        row for row in (repo.get_user_match_stack(user_id) or [])
        if row.get("overall_score") is not None and currency.of(row) == "current"
    ]
    return len(kept(profile, current))


def larger_cut(pool: int, cleared: int) -> str | None:
    """Which shortage removed more jobs. None when the list is not short."""
    if cleared >= LIST_FULL:
        return None
    skipped = max(0, pool - cleared)
    aspiration_gap = max(0, LIST_FULL - pool)
    if skipped > aspiration_gap and skipped > 0:
        return "skills"
    if pool < LIST_FULL:
        return "aspirations"
    return None


def skill_lines(skipped: list[dict[str, Any]], *, limit: int = 5) -> list[str]:
    seen: list[str] = []
    for row in skipped:
        for concern in row.get("concerns") or []:
            text = str(concern).strip()
            if text and text not in seen:
                seen.append(text)
            if len(seen) >= limit:
                return seen
    return seen


def cause_line(cause: str, skills: list[str]) -> str:
    if cause == "skills" and skills:
        named = _join(skills)
        return (
            f"These roles want {named}. "
            "Closing that gap is what adds jobs you can apply to."
        )
    if cause == "skills":
        return "The roles in your aspirations want experience your CV does not show yet. Closing that gap is what adds jobs you can apply to."
    return "Your aspirations match a thin part of the market. Adding a direction is what brings more roles in."


def notice(
    *,
    reading: bool,
    cause: str | None,
    skills: list[str],
    cv_replaced: bool,
    out_of_coins: bool = False,
) -> str | None:
    """The one sentence, once the read has something to say.

    While jobs are still being opened the count lives on `read` / `pending` /
    `cleared` and the client draws it beside the loom. A sentence here used to
    say "Read 0 of the 1000 most recently checked…", which named an unfinished
    window as a finished judgment.
    """
    parts: list[str] = []
    if cv_replaced:
        parts.append("These matches are for the CV you replaced. Reading the one you saved.")
    if out_of_coins:
        parts.append("Paused — you're out of Myro Coins. Add coins to keep reading new roles.")
    if not reading and cause and not cv_replaced and not out_of_coins:
        parts.append(cause_line(cause, skills))
    text = " ".join(parts).strip()
    return text or None


def _join(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def compute_match_skill_demand(
    matches: list[dict[str, Any]],
    user_has_skills: set[str],
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Top skills demanded across matches, and whether the user has each (spec #80 W3).

    Counts how many matched jobs require each skill (deduplicated per job).
    Top 8 sorted by jobs count descending, with skill name tie-break.
    """
    skill_counts: dict[str, int] = {}
    display_names: dict[str, str] = {}
    for row in matches:
        job = row.get("jobs") or {}
        job_skills = (
            job.get("main_skills")
            or row.get("main_skills")
            or row.get("skills")
            or []
        )
        seen_in_job: set[str] = set()
        for s in job_skills:
            if isinstance(s, str) and s.strip():
                clean = s.strip()
                canonical = clean.lower()
                if canonical not in seen_in_job:
                    seen_in_job.add(canonical)
                    skill_counts[canonical] = skill_counts.get(canonical, 0) + 1
                    if canonical not in display_names:
                        display_names[canonical] = clean

    sorted_skills = sorted(
        skill_counts.items(),
        key=lambda item: (-item[1], display_names[item[0]]),
    )
    return [
        {
            "skill": display_names[canonical],
            "jobs": count,
            "have": canonical in user_has_skills,
        }
        for canonical, count in sorted_skills[:limit]
    ]


def assemble(repo: Any, user_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Cards worth showing, plus the honest account of the pile still open.

    Current verdicts first, then stale ones (same CV, same direction, judged
    under rules or facts that have since moved) marked `rereading` until the
    drain re-reads them. A returning person sees the list they were judged
    for, not nothing (Verdict Currency, #55 S1).
    """
    from app.services import deal_breakers, direction
    from app.services.concurrent_reads import run_concurrently
    from app.services.matching import judgment_meter, pile, targeting, verdict_currency

    def _read_profile() -> tuple[dict[str, Any], set[str]]:
        brief = (
            targeting.for_currency(repo, user_id)
            if hasattr(repo, "get_list_columns")
            else targeting.for_ranking(repo, user_id)
        )
        prof = brief.ranking_profile()
        latest = (
            repo.get_latest_baseline_id(user_id)
            if hasattr(repo, "get_latest_baseline_id") else None
        )
        prof["baseline_version_id"] = latest
        skill_keys = (
            set(repo.user_skill_keys(user_id))
            if hasattr(repo, "user_skill_keys")
            else set()
        )
        return prof, skill_keys

    def _read_pile_and_passed() -> tuple[Any, list[str] | None]:
        cached = repo.get_cached_pile(user_id) if hasattr(repo, "get_cached_pile") else None
        # `get_list_columns` carries `passed_on_directions` on the same PK read;
        # only issue a separate query for test fakes that omit `get_list_columns`.
        passed = (
            None
            if hasattr(repo, "get_list_columns")
            else (repo.passed_on_directions(user_id) if hasattr(repo, "passed_on_directions") else [])
        )
        return cached, passed

    # Three-section fan-out (<= READ_CONTRACT_MAX_SECTIONS) collapses targeting,
    # baseline, cached pile, passed-on, and match-stack reads into one wave.
    reads = run_concurrently(
        {
            "stack": lambda: repo.get_user_match_stack(user_id) or [],
            "profile": _read_profile,
            "pile_and_passed": _read_pile_and_passed,
        },
        label="jobs.feed.assemble",
    )
    profile, profile_skill_keys = reads["profile"]
    cached_row, fallback_passed = reads["pile_and_passed"]
    if fallback_passed is not None:
        passed_names = fallback_passed
    elif "passed_on_directions" in profile:
        passed_names = [str(f) for f in (profile.get("passed_on_directions") or [])]
    elif hasattr(repo, "passed_on_directions"):
        passed_names = repo.passed_on_directions(user_id)
    else:
        passed_names = []
    currency = verdict_currency.for_profile(profile)
    aim = direction.of(profile)
    pile_ready = True
    followed_loaded = False
    if hasattr(repo, "get_cached_pile"):
        # HTTP read path reads ONLY the cached Pile (one PK lookup, zero scans).
        if cached_row:
            the_pile: Any = pile.CachedPile.from_row(cached_row)
            followed_loaded = bool(the_pile.companies)
        else:
            pile_ready = not aim.is_set
            followed_names = (
                frozenset(repo.get_followed_company_names(user_id))
                if hasattr(repo, "get_followed_company_names")
                else frozenset()
            )
            followed_loaded = True
            the_pile = pile.Pile(followed=[], rest=[], companies=followed_names)
    else:
        the_pile = pile.Pile(followed=[], rest=[], companies=frozenset())
    pool = the_pile.ids

    stack = [
        row for row in reads["stack"]
        if fit_bar.fit(row) is not None
    ]
    target_families = list(profile.get("target_roles") or [])
    vocabulary, passed_vocabs = recommendations.load_direction_context(repo, target_families, passed_names)

    current = [row for row in stack if currency.of(row) == "current"]
    stale = [row for row in stack if currency.of(row) == "stale"]
    current_kept, rereading = current_and_stale(
        profile, stack, currency, vocabulary=vocabulary, passed_on=passed_vocabs
    )

    judged = {str(row.get("job_id")) for row in current}
    read = sum(1 for job_id in pool if job_id in judged)
    pending = max(0, len(pool) - read)
    followed_unread = sum(1 for job_id in the_pile.followed if job_id not in judged)
    # User-Pulled List Reading (ADR-0027 amended): `/market` never auto-starts an
    # LLM drain on mount or scroll. `reading` is True ONLY when a search or
    # explicit `read_more` drain is actually in flight for this user (or mid-run
    # while early `<3.5` Skip verdicts stream in on a replaced CV, #363).
    from app.services.background import debounce
    from app.services.job_refresh._dispatch import user_has_live_refresh

    has_unjudged_pile = (not pile_ready) or bool(rereading) or followed_unread > 0 or pending > 0
    in_flight_claim = user_has_live_refresh(user_id) or debounce.is_claimed(f"feed_warm:{user_id}")
    mid_run_early_skips = bool(current) and not current_kept and pending > 0
    actively_reading = in_flight_claim or mid_run_early_skips

    cv_replaced = False
    source = current
    shown = current_kept
    # Keep the prior CV's same-direction list on screen until at least one
    # worth-showing (>=3.5) card lands for the new CV, or until reading the new
    # CV finishes empty — never flashing an empty list when the first few new
    # verdicts are Skips, and never showing cards from a different direction (#363).
    if not current_kept and not rereading and (not current or actively_reading):
        previous = [
            row for row in stack
            if verdict_currency.same_direction_replaced_cv(profile, row)
        ]
        prev_kept = kept(profile, previous, vocabulary=vocabulary, passed_on=passed_vocabs)
        if prev_kept:
            source = previous
            shown = prev_kept
            cv_replaced = True

    # A stale verdict never outranks a current one, whatever it scored.
    visible = shown + rereading
    skipped = [
        row for row in source + stale
        if not worth_showing(row)
    ]
    out_of_coins = has_unjudged_pile and not judgment_meter.can_judge(user_id)
    reading = actively_reading and not out_of_coins
    can_read_more = (pending > 0 and out_of_coins) or (
        (not reading) and bool(visible) and has_unjudged_pile and not out_of_coins
    )
    pile_exhausted = pile_ready and aim.is_set and pending == 0 and not rereading and followed_unread == 0
    cause = (
        None
        if reading or cv_replaced or out_of_coins or not visible
        else larger_cut(len(pool), len(visible))
    )
    skills = skill_lines(skipped) if cause == "skills" else []
    text = notice(
        reading=reading,
        cause=cause,
        skills=skills,
        cv_replaced=cv_replaced,
        out_of_coins=out_of_coins,
    )
    floor = deal_breakers.read(profile).pay_floor_lpa
    followed_companies = the_pile.companies
    if not followed_loaded and not followed_companies and hasattr(repo, "get_followed_company_names"):
        followed_companies = frozenset(repo.get_followed_company_names(user_id))
        followed_loaded = True
    vetted_cards = [
        _card(
            row,
            floor,
            followed=followed_companies,
            on_direction=(recommendations.aspirational_grade(row, vocabulary)[0] == "on_direction"),
        )
        for row in shown
    ] + [
        _card(
            row,
            floor,
            rereading=True,
            followed=followed_companies,
            on_direction=(recommendations.aspirational_grade(row, vocabulary)[0] == "on_direction"),
        )
        for row in rereading
    ]
    ranked_count = len(vetted_cards)

    discovery_rows: list[dict[str, Any]] = []
    discovery_cards: list[dict[str, Any]] = []
    needs_followed_discovery = followed_unread > 0 or (not pile_ready and bool(followed_companies))
    if hasattr(repo, "discover_deterministic_feed") and (ranked_count == 0 or needs_followed_discovery):
        discovery_rows = repo.discover_deterministic_feed(
            user_id,
            profile,
            the_pile,
            # A role already judged for them, whatever the verdict, is not new.
            exclude=role_card.RoleSet.of(role_card.job_of(row) for row in stack),
            include_non_followed=(ranked_count == 0),
            user_skills=profile_skill_keys,
            followed_names_loaded=followed_loaded,
        )
        discovery_cards = [_card(row, floor, followed=followed_companies) for row in discovery_rows]

    cards = vetted_cards + discovery_cards
    demand_rows = visible + discovery_rows
    user_has_skills = {
        str(s).strip().lower()
        for s in profile_skill_keys
        if str(s).strip()
    }
    for row in (*stack, *discovery_rows):
        for s in row.get("matched_skills") or []:
            clean = str(s).strip().lower()
            if clean:
                user_has_skills.add(clean)

    skill_demand = compute_match_skill_demand(demand_rows, user_has_skills, limit=8)

    return cards, {
        "reading": reading,
        "can_read_more": can_read_more,
        "out_of_coins": out_of_coins,
        "pile_exhausted": pile_exhausted,
        "read": read,
        "pending": pending,
        "cleared": ranked_count,
        "ranked_count": ranked_count,
        "notice": text,
        "cause": cause,
        "skills": skills,
        "cv_replaced": cv_replaced,
        "skill_demand": skill_demand,
    }
