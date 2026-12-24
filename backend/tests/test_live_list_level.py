"""The Pile carries the person's year span to `public.title_scan` (#75 T2/T5),
and a caller without one sends no level."""

from __future__ import annotations

from typing import Any

from app.services.job_eligibility import person_year_span
from app.services.matching import pile
from app.services.matching.title_filter import TitleFilter


class _Rpc:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, name: str, params: dict[str, Any]) -> "_Rpc":
        self.calls.append((name, params))
        return self

    def execute(self) -> "_Rpc":
        return self

    @property
    def data(self) -> list[dict[str, Any]]:
        return [{"job_id": "j1", "company_name": "Acme", "title_score": 2.5, "hit_count": 1, "boosted": False, "has_jd": True}]


def test_a_year_span_becomes_the_top_and_the_centre() -> None:
    db = _Rpc()
    tf = TitleFilter(positive=("credit analyst",))
    hits = pile.scan_titles(db, tf, year_span=(-1.0, 1.0))

    assert [h.job_id for h in hits] == ["j1"]
    [(name, params)] = db.calls
    assert name == "title_scan_rows"
    assert (params["p_year_hi"], params["p_centre"]) == (1.0, 0.0)


def test_no_span_sends_no_level_parameters() -> None:
    db = _Rpc()
    tf = TitleFilter(positive=("credit analyst",))
    pile.scan_titles(db, tf)

    [(_name, params)] = db.calls
    assert "p_year_hi" not in params and "p_centre" not in params


def test_scan_for_profile_turns_a_profile_into_its_year_span() -> None:
    db = _Rpc()
    tf = TitleFilter(positive=("credit analyst",))
    profile = {"target_seniority": "intern", "years_experience": None}

    pile.scan_for_profile(db, tf, profile)

    lo, hi = person_year_span(profile)
    [(_name, params)] = db.calls
    assert (params["p_year_hi"], params["p_centre"]) == (hi, (lo + hi) / 2)
