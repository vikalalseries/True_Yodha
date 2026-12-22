"""A CV on /cv came back blank (Notices of 2026-12-19).

The layout every person sees and edits on /cv is their CV copied into JSON by
`reparse_structured_only`, at upload and again on the forward-pass heal. It ran
on the cheapest ladder, led by gemma-3-4b, and `LLMProvider` took any non-empty
reply as an answer, including one cut off at `max_tokens` mid-JSON. The parse
failed (`layout_unparseable`), nothing was saved, no stronger model was asked,
and the next visit found the layout missing again (`cv_layout_missing`).

The layout now runs on the strong CV extraction lane, and a reply that stopped
at the token cap is a failed attempt, so the next model gets the call.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.services import cv_parser, llm_provider
from app.services.llm_provider import LLMProvider

NOTICE_CAUSE_KEY = "upload_guarantee:cv_layout_missing"
NOTICE_CAUSE_KEY = "work_lane:cv_structured_enrich:layout_unparseable"

_CV = (
    "PRIYA SHARMA\n"
    "Business Analyst | Pune\n"
    "EXPERIENCE\n"
    "Business Analyst - Acme Retail (Jan 2024 - Present)\n"
    "- Built weekly sales dashboards in Power BI for twelve regional managers.\n"
)

_LAYOUT = {
    "summary": "",
    "experience": [{
        "title": "Business Analyst",
        "company": "Acme Retail",
        "dates": "Jan 2024 - Present",
        "bullets": ["Built weekly sales dashboards in Power BI for twelve regional managers."],
    }],
}


def _reply(content: str, finish_reason: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=content),
            finish_reason=finish_reason,
        )],
        model=None,
    )


class _Client:
    def __init__(self, reply: SimpleNamespace) -> None:
        self.calls = 0

        async def create(**_kwargs: Any) -> SimpleNamespace:
            self.calls += 1
            return reply

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def test_the_layout_never_runs_on_the_small_model_ladder(monkeypatch: pytest.MonkeyPatch) -> None:
    def _small_ladder() -> LLMProvider:
        raise AssertionError("the CV layout asked the free-first ladder (gemma-3-4b leads it)")

    whole = _Client(_reply(json.dumps(_LAYOUT), "stop"))
    monkeypatch.setattr(cv_parser, "get_llm_provider", _small_ladder)
    monkeypatch.setattr(
        cv_parser, "get_cv_extraction_provider",
        lambda: LLMProvider([(whole, "strong-model", None)]),
    )

    outcome = asyncio.run(cv_parser.reparse_structured_only(_CV))

    assert outcome.kind == "ok"
    assert outcome.value["experience"][0]["company"] == "Acme Retail"


def test_the_extraction_lane_holds_no_small_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_provider.settings, "groq_api_key", "sk-groq-test")
    monkeypatch.setattr(llm_provider.settings, "openrouter_api_key", "sk-openrouter-test")

    routed = {
        model
        for _, lead, extra in llm_provider.get_cv_extraction_provider()._providers
        for model in ((extra or {}).get("models") or [lead])
    }

    assert routed
    assert routed.isdisjoint(llm_provider._JUDGMENT_UNSAFE_MODELS)
    assert all("flash-lite" not in model for model in routed)


def test_a_layout_cut_off_at_the_token_cap_goes_to_the_next_model(monkeypatch: pytest.MonkeyPatch) -> None:
    whole_json = json.dumps(_LAYOUT)
    cut = _Client(_reply(whole_json[: len(whole_json) // 2], "length"))
    whole = _Client(_reply(whole_json, "stop"))
    monkeypatch.setattr(
        cv_parser, "get_cv_extraction_provider",
        lambda: LLMProvider([(cut, "model-a", None), (whole, "model-b", None)]),
    )

    outcome = asyncio.run(cv_parser.reparse_structured_only(_CV))

    assert outcome.kind == "ok"
    assert cut.calls == 1
    assert whole.calls == 1


def test_when_every_model_is_cut_off_the_layout_is_retried_not_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """A cut-off is the provider's failure, not the CV's: `unavailable` is retried
    by the work lane; `malformed` used to settle the layout as blank for good."""
    cut = _Client(_reply('{"experience": [{"title": "Business', "length"))
    monkeypatch.setattr(
        cv_parser, "get_cv_extraction_provider",
        lambda: LLMProvider([(cut, "model-a", None)]),
    )

    outcome = asyncio.run(cv_parser.reparse_structured_only(_CV))

    assert outcome.kind == "unavailable"
