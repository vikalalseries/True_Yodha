"""The Pile reads every live title via `TitleFilter` + `public.title_scan` (#75).

Retired in T5: `targeting.keywords`, `live_list.pile_page`, and `public.live_pile`.
Preserves every invariant from #74/#75:
- fallback phrases come ONLY from the direction (never saved jobs, never CV)
- real-description bar stays `MIN_LISTING_JD_CHARS == 300`
- title-only jobs enter the Pile (and real descriptions break ties)
- one copy per company, role and place (`database/tests/one_role.sql`, #82)
- closed listings leave the scan via `public.listing_is_live(j)`
- placeholder verdict re-read trigger (`~title-only` / `~text-landed`) stays intact
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.services.listing_description import MIN_LISTING_JD_CHARS
from app.services.matching import pile, title_filter

INDEX_MIGRATION = (
    Path(__file__).parents[2]
    / "database/migrations/20261210160000_pile_reads_titles_from_the_scan_index.sql"
)
TITLE_ONLY_TRIGGER_MIGRATION = (
    Path(__file__).parents[2]
    / "database/migrations/20261211120000_pile_reads_title_only_jobs_once.sql"
)
TITLE_SCAN_MIGRATION = (
    Path(__file__).parents[2]
    / "database/migrations/20261213110000_title_scan_over_job_search_index.sql"
)


def _code(path: Path) -> str:
    text = path.read_text(encoding="utf-8").lower()
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("--"))


# ── Fallback phrases come strictly from the direction ────────────────────────


def test_fallback_uses_only_direction_titles_never_saved_jobs_or_cv() -> None:
    profile = {
        "target_role_titles": ["Program Manager", "program manager", "Technical Account Manager"],
        "target_roles": ["Project Management"],
        "cv_markdown": "Senior Accountant at Acme",
    }
    fb = title_filter.fallback_for(profile)
    assert fb.positive == ("Program Manager", "Technical Account Manager")


def test_a_person_who_named_no_title_falls_back_to_their_families() -> None:
    fb = title_filter.fallback_for({"target_roles": ["Banking Services"]})
    assert fb.positive == ("Banking Services",)


def test_nothing_to_look_for_scans_nothing() -> None:
    class _Db:
        def rpc(self, *_a: Any) -> Any:
            raise AssertionError("no scan without positive phrases")

    empty = title_filter.TitleFilter(positive=())
    assert pile.scan_titles(_Db(), empty) == []


# ── SQL contracts on job_search_index + title_scan ───────────────────────────


def test_a_description_is_what_the_judge_and_the_paste_call_one() -> None:
    assert MIN_LISTING_JD_CHARS == 300
    assert f"length(btrim(coalesce(j.job_description, ''))) >= {MIN_LISTING_JD_CHARS} as has_jd" in _code(TITLE_SCAN_MIGRATION)


def test_a_listing_closed_since_the_index_was_built_leaves_the_scan() -> None:
    code = _code(TITLE_SCAN_MIGRATION)
    assert "public.listing_is_live(j)" in code


def test_verdicts_read_without_a_description_are_read_again() -> None:
    """Old placeholder verdicts, and every verdict on a job whose text lands
    later, stop being current by the same bar."""
    code = _code(TITLE_ONLY_TRIGGER_MIGRATION)
    assert f"length(btrim(coalesce(j.job_description, ''))) < {MIN_LISTING_JD_CHARS}" in code
    assert f"length(btrim(coalesce(old.job_description, ''))) < {MIN_LISTING_JD_CHARS}" in code
    assert f"length(btrim(coalesce(new.job_description, ''))) >= {MIN_LISTING_JD_CHARS}" in code
    assert "set eval_context_hash = m.eval_context_hash || '~title-only'" in code
    assert "set eval_context_hash = m.eval_context_hash || '~text-landed'" in code
