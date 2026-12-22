"""Model lanes: one for every click, two for background work, one for images.

Shivam, 2026-12-23: the entire platform has one model floor for a button a
person presses. `get_click_provider` is that floor; background matching keeps
`get_judgment_provider`, bulk work keeps `get_llm_provider`.
"""
from __future__ import annotations

from app.services import llm_provider
from app.services.llm_provider import (
    GEMINI_FALLBACK_MODEL,
    GROQ_FALLBACK_MODEL,
    JUDGMENT_OR_TIERS,
    WRITER_OR_TIERS,
    _JUDGMENT_UNSAFE_MODELS,
    get_click_provider,
    get_judgment_provider,
    get_vision_provider,
)


def _with_all_keys(fn):
    orig = (
        llm_provider.settings.groq_api_key,
        llm_provider.settings.google_api_key,
        llm_provider.settings.openrouter_api_key,
    )
    llm_provider.settings.groq_api_key = "sk-groq-test"
    llm_provider.settings.google_api_key = "sk-google-test"
    llm_provider.settings.openrouter_api_key = "sk-or-test"
    try:
        return fn()
    finally:
        (
            llm_provider.settings.groq_api_key,
            llm_provider.settings.google_api_key,
            llm_provider.settings.openrouter_api_key,
        ) = orig


# ── Judgment lane — the model floor for feedback_no_cheap_models_judgment ────────

def _judgment_model_ids(provider) -> set[str]:
    """Every model id reachable on a provider's chain (OR fallback arrays + direct)."""
    ids: set[str] = set()
    for _client, model, extra_body in provider._providers:
        ids.add(model)
        for m in (extra_body or {}).get("models", []):
            ids.add(m)
    return ids


def test_judgment_provider_never_includes_a_small_model():
    """THE trust invariant: no ranking/eval/verdict call may ever hit a 4B model."""
    def check():
        ids = _judgment_model_ids(get_judgment_provider())
        leaked = ids & _JUDGMENT_UNSAFE_MODELS
        assert not leaked, f"Small model leaked onto the judgment lane: {leaked}"
        # Gemini flash-lite is too small to judge — must be absent (outage → fail, not guess).
        assert GEMINI_FALLBACK_MODEL not in ids
        assert "gemini-2.0-flash-lite" not in ids
        return True

    assert _with_all_keys(check)


def test_judgment_provider_leads_with_the_cheapest_strong_tier():
    """Strong tiers in cost order — a free strong tier first when one exists —
    and strong PAID backstops. Never a small model."""
    def check():
        provider = get_judgment_provider()
        or_entries = [e for e in provider._providers if e[2] and "models" in e[2]]
        assert or_entries[0][2]["models"] == JUDGMENT_OR_TIERS[0]
        ids = _judgment_model_ids(provider)
        # Strong paid backstop present.
        assert "openai/gpt-4o-mini" in ids
        assert "meta-llama/llama-3.3-70b-instruct" in ids
        # Groq llama-3.3-70b direct is the strong last-hop.
        assert GROQ_FALLBACK_MODEL in ids
        return True

    assert _with_all_keys(check)


def test_judgment_or_tiers_derived_by_exclusion_is_reorder_safe():
    """A small model slipped into any tier drops that WHOLE tier from judgment."""
    flat = {m for tier in JUDGMENT_OR_TIERS for m in tier}
    assert not (flat & _JUDGMENT_UNSAFE_MODELS)


# ── click lane: every AI call a person starts ───────────────────────────────

def test_a_click_never_reaches_a_small_model():
    """gemma-3-4b leading a click left CV layouts blank and turned bullets into
    fragments. No click may reach a small model or Gemini flash-lite."""
    def check():
        ids = _judgment_model_ids(get_click_provider())
        assert not (ids & _JUDGMENT_UNSAFE_MODELS), ids & _JUDGMENT_UNSAFE_MODELS
        assert GEMINI_FALLBACK_MODEL not in ids
        assert "gemini-2.0-flash-lite" not in ids
        return True

    assert _with_all_keys(check)


def test_a_click_leads_with_a_paid_strong_tier():
    """A person is watching the spinner: a free-tier 429 queue must not hold it."""
    def check():
        provider = get_click_provider()
        or_entries = [e for e in provider._providers if e[2] and "models" in e[2]]
        assert ":free" not in "".join(or_entries[0][2]["models"])
        ids = _judgment_model_ids(provider)
        assert "openai/gpt-4o-mini" in ids or "meta-llama/llama-3.3-70b-instruct" in ids
        assert GROQ_FALLBACK_MODEL in ids
        return True

    assert _with_all_keys(check)


def test_click_tiers_are_the_judgment_tiers_reordered():
    """No second model set to keep in sync: the small-model exclusion is inherited."""
    assert sorted(map(tuple, WRITER_OR_TIERS)) == sorted(map(tuple, JUDGMENT_OR_TIERS))
    assert not ({m for tier in WRITER_OR_TIERS for m in tier} & _JUDGMENT_UNSAFE_MODELS)
    assert JUDGMENT_OR_TIERS


def test_every_lane_reaches_groq_with_reasoning_low():
    """Groq's strong model reasons, and its reasoning counts against max_tokens:
    at the default effort the 1,000-token eval ended mid-JSON on 2026-10-14."""
    def check():
        for build in (get_click_provider, get_judgment_provider):
            groq = [e for e in build()._providers if e[1] == GROQ_FALLBACK_MODEL]
            assert groq, build.__name__
            assert all(e[2] == {"reasoning_effort": "low"} for e in groq), build.__name__

    _with_all_keys(check)


def test_strong_lanes_try_groq_before_expensive_kimi_last_resort():
    """$0 Groq 120B backs the cheap strong tier; 5.7x Kimi is the last hop only."""
    def check():
        for build in (get_judgment_provider, get_click_provider):
            lead_models = [entry[1] for entry in build()._providers]
            groq_idx = lead_models.index(GROQ_FALLBACK_MODEL)
            kimi_idx = next(i for i, m in enumerate(lead_models) if "kimi" in m)
            assert groq_idx < kimi_idx, (build.__name__, lead_models)
        return True

    assert _with_all_keys(check)


def test_vision_provider_uses_bounded_client_and_gemini_2_5():
    def check():
        provider = get_vision_provider()
        assert provider._providers[0][1] == GEMINI_FALLBACK_MODEL
        for client, _model, _extra in provider._providers:
            assert client.max_retries == 0
            assert client.timeout == llm_provider.settings.llm_request_timeout_seconds
        return True

    assert _with_all_keys(check)

