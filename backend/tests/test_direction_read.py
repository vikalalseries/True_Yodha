"""Myro's read of a CV as a direction (onboarding Direction, 2026-12-23).

5 of the 6 people who uploaded, scored and never got a job had started the
five-step Direction wizard and left. The read proposes the whole direction for
one-tap confirmation; these tests hold what it may and may not propose.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.services import direction_read
from app.services.experience_years import seniority_from_cv
from app.services.llm_provider import LLMProviderError
from tests.supabase_fake import InMemorySupabase

USER = "user-1"

_BASELINE = {
    "id": 501,
    "user_id": USER,
    "kind": "baseline_upload",
    "created_at": "2026-12-20T10:00:00+00:00",
    "body_text": (
        "PRIYA SHARMA, Pune\nB.Com, Symbiosis (2023)\n"
        "Business Analyst Intern - Acme Retail (Jan 2024 - Present)\n"
        "- Built weekly sales dashboards in Power BI for twelve regional managers.\n"
    ),
    "cv_structured": {
        "experience": [{"title": "Business Analyst Intern", "company": "Acme Retail",
                        "dates": "Jan 2024 - Present", "bullets": ["Built dashboards"]}],
    },
}

_LABELS = [
    {"family": "Business Intelligence", "open_count": 412, "is_catch_all": False},
    {"family": "Financial Analysis", "open_count": 288, "is_catch_all": False},
    {"family": "General Business", "open_count": 9000, "is_catch_all": True},
    {"family": "Closed Family", "open_count": 0, "is_catch_all": False},
]


def _family_row(name: str) -> dict[str, Any]:
    return {"family": name, "label": name, "open_count": 412, "bands": ["business_product_operations"]}


def _db(*, baseline: dict[str, Any] | None = None, locations: list[dict[str, Any]] | None = None) -> InMemorySupabase:
    return InMemorySupabase(
        tables={
            "cv_versions": [baseline or _BASELINE],
            "role_family_labels": _LABELS,
        },
        rpcs={
            "list_role_families": lambda params: [_family_row(f) for f in (params.get("p_families") or [])],
            "list_role_family_locations": locations if locations is not None else [
                {"location": "Pune", "open_count": 31},
            ],
        },
        strict_filters=False,
    )


class _Model:
    def __init__(self, answer: dict[str, Any] | Exception) -> None:
        self.answer = answer
        self.calls = 0
        self.prompt = ""

    async def complete(self, messages, max_tokens=2048, temperature=None):  # noqa: ANN001
        self.calls += 1
        self.prompt = messages[-1]["content"]
        if isinstance(self.answer, Exception):
            raise self.answer
        return json.dumps(self.answer)


@pytest.fixture(autouse=True)
def _no_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(direction_read.settings, "redis_url", "")
    monkeypatch.setattr(direction_read, "_LOCAL", {})


def _read(db: InMemorySupabase, model: _Model) -> dict[str, Any] | None:
    return asyncio.run(direction_read.read(db, USER, provider=model))  # type: ignore[arg-type]


def test_the_read_proposes_real_open_families_the_cv_level_and_its_city() -> None:
    model = _Model({
        "families": ["Business Intelligence", "Astronaut", "financial analysis"],
        "city": "Pune",
        "reason": "Built Power BI dashboards for twelve regional managers at Acme Retail.",
    })

    read = _read(_db(), model)

    assert read is not None
    assert [row["family"] for row in read["families"]] == ["Business Intelligence", "Financial Analysis"]
    assert read["seniority"] == seniority_from_cv(_BASELINE)["value"]
    assert read["locations"] == ["Pune"]
    assert read["reason"].startswith("Built Power BI dashboards")
    # The whole live catalogue is offered, never a catch-all or a closed family.
    assert "Financial Analysis | 288" in model.prompt
    assert "General Business" not in model.prompt
    assert "Closed Family" not in model.prompt


def test_nothing_in_the_catalogue_means_no_read_and_the_wizard_opens() -> None:
    assert _read(_db(), _Model({"families": ["Astronaut"], "city": "", "reason": "x"})) is None


def test_a_model_outage_is_no_read_not_a_guess() -> None:
    assert _read(_db(), _Model(LLMProviderError("down"))) is None


def test_a_city_where_the_role_is_not_open_is_left_out() -> None:
    model = _Model({"families": ["Business Intelligence"], "city": "Nagpur", "reason": "x"})

    read = _read(_db(locations=[]), model)

    assert read is not None
    assert read["locations"] == []


def test_an_unknown_level_is_asked_never_invented() -> None:
    no_dates = {**_BASELINE, "cv_structured": {"experience": []}}
    model = _Model({"families": ["Business Intelligence"], "city": "", "reason": "x"})

    read = _read(_db(baseline=no_dates), model)

    assert read is not None
    assert seniority_from_cv(no_dates)["value"] is None
    assert read["seniority"] is None


def test_one_read_per_cv_version() -> None:
    model = _Model({"families": ["Business Intelligence"], "city": "Pune", "reason": "x"})
    db = _db()

    first = _read(db, model)
    second = _read(db, model)

    assert first == second
    assert model.calls == 1


def test_the_city_is_a_city_never_a_row_that_happens_to_contain_it() -> None:
    """The location column carries junk rows; "India" matched a company name."""
    model = _Model({"families": ["Business Intelligence"], "city": "India", "reason": "x"})

    read = _read(_db(locations=[{"location": "Gcc Service India Pvt. Ltd.", "open_count": 4}]), model)

    assert read is not None
    assert read["locations"] == []
