"""Tests for the Provider Budget + rate-limit-aware LLMProvider.complete (ADR-0008)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from openai import APITimeoutError, BadRequestError, RateLimitError

from app.services import llm_budget
from app.services.llm_provider import LLMProvider, LLMProviderError


# ── fakes ───────────────────────────────────────────────────────────────────────

def _msg(content: str, *, model: str | None = None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        model=model,
    )


class _Completions:
    def __init__(self, behaviour):
        self._behaviour = behaviour
        self.calls = 0
        self.last_kwargs = None

    async def create(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        result = self._behaviour(self.calls)
        if isinstance(result, BaseException):
            raise result
        return result


class _Client:
    def __init__(self, behaviour):
        self.chat = SimpleNamespace(completions=_Completions(behaviour))


def _rate_limit(retry_after: str | None = None) -> RateLimitError:
    headers = {"retry-after": retry_after} if retry_after else {}
    req = httpx.Request("POST", "https://x/api")
    resp = httpx.Response(429, headers=headers, request=req)
    return RateLimitError("rate limited", response=resp, body=None)


def _bad_request() -> BadRequestError:
    req = httpx.Request("POST", "https://x/api")
    resp = httpx.Response(400, request=req)
    return BadRequestError("bad", response=resp, body=None)


# ── classification ────────────────────────────────────────────────────────────

def test_is_transient_classifies_rate_limit_and_timeout():
    assert llm_budget.is_transient(_rate_limit()) is True
    assert llm_budget.is_transient(APITimeoutError(request=httpx.Request("POST", "https://x"))) is True
    assert llm_budget.is_transient(_bad_request()) is False
    assert llm_budget.is_transient(ValueError("nope")) is False


def test_retry_after_seconds_parsed_from_header():
    assert llm_budget.retry_after_seconds(_rate_limit("12")) == 12.0
    assert llm_budget.retry_after_seconds(_rate_limit()) is None


def test_backoff_grows_and_respects_advice(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_retry_base_seconds", 1.0)
    monkeypatch.setattr(llm_budget.settings, "llm_retry_max_seconds", 20.0)
    assert llm_budget.backoff_delay(0) == 1.0
    assert llm_budget.backoff_delay(1) == 2.0
    assert llm_budget.backoff_delay(2) == 4.0
    # server advice wins when larger
    assert llm_budget.backoff_delay(0, advised=9.0) == 9.0
    # clamp to max
    assert llm_budget.backoff_delay(10) == 20.0


# ── budget concurrency cap ──────────────────────────────────────────────────────

def test_provider_slot_caps_concurrency(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_max_concurrency", 2)
    # force a fresh semaphore sized to 2
    llm_budget._semaphore = None

    state = {"in_flight": 0, "peak": 0}

    async def worker():
        async with llm_budget.provider_slot():
            state["in_flight"] += 1
            state["peak"] = max(state["peak"], state["in_flight"])
            await asyncio.sleep(0.02)
            state["in_flight"] -= 1

    async def run():
        await asyncio.gather(*[worker() for _ in range(10)])

    asyncio.run(run())
    assert state["peak"] <= 2


# ── global Redis budget seam ────────────────────────────────────────────────────

class _FakeBudgetRedis:
    """Emulates the leased-semaphore ZSET: member -> lease-expiry score."""

    def __init__(self) -> None:
        self.z: dict[str, float] = {}

    async def eval(self, _script, _numkeys, _key, now, expiry, limit, member):
        now_f = float(now)
        # ZREMRANGEBYSCORE -inf..now  → drop expired (score <= now)
        self.z = {m: s for m, s in self.z.items() if s > now_f}
        if len(self.z) < int(limit):
            self.z[member] = float(expiry)
            return 1
        return 0

    async def zrem(self, _key, member):
        self.z.pop(member, None)


def test_redis_provider_slot_caps_concurrency_globally(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "redis_url", "redis://fake:6379")
    monkeypatch.setattr(llm_budget.settings, "llm_max_concurrency", 3)
    fake = _FakeBudgetRedis()
    monkeypatch.setattr(llm_budget, "_get_async_redis", lambda: fake)
    monkeypatch.setattr(llm_budget, "_POLL_INTERVAL_SECONDS", 0.005)

    state = {"in_flight": 0, "peak": 0}

    async def worker():
        async with llm_budget.provider_slot():
            state["in_flight"] += 1
            state["peak"] = max(state["peak"], state["in_flight"])
            await asyncio.sleep(0.02)
            state["in_flight"] -= 1

    async def run():
        await asyncio.gather(*[worker() for _ in range(12)])

    asyncio.run(run())
    assert state["peak"] <= 3
    assert fake.z == {}  # all leases released


def test_redis_slot_released_frees_budget(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "redis_url", "redis://fake:6379")
    monkeypatch.setattr(llm_budget.settings, "llm_max_concurrency", 1)
    fake = _FakeBudgetRedis()
    monkeypatch.setattr(llm_budget, "_get_async_redis", lambda: fake)
    monkeypatch.setattr(llm_budget, "_POLL_INTERVAL_SECONDS", 0.005)

    async def run():
        async with llm_budget.provider_slot():
            assert len(fake.z) == 1
        assert len(fake.z) == 0  # released
        # second acquire succeeds because the first freed its slot
        async with llm_budget.provider_slot():
            assert len(fake.z) == 1

    asyncio.run(run())


# ── complete() retry behaviour ──────────────────────────────────────────────────

def test_complete_with_metadata_reports_actual_response_model():
    client = _Client(lambda _call_n: _msg("ok", model="provider/actual-model"))
    provider = LLMProvider([(client, "router/requested-model", None)])

    result = asyncio.run(
        provider.complete_with_metadata([{"role": "user", "content": "hi"}])
    )

    assert result.content == "ok"
    assert result.model == "provider/actual-model"
    assert result.elapsed_ms >= 0


def test_complete_redacts_direct_personal_data_before_provider_call():
    client = _Client(lambda _call_n: _msg("ok"))
    provider = LLMProvider([(client, "model-a", None)])
    raw = "Email student@example.com, phone +91 98765 43210, IP 203.0.113.42"

    asyncio.run(provider.complete([{"role": "user", "content": raw}]))

    sent = client.chat.completions.last_kwargs["messages"][0]["content"]
    assert "student@example.com" not in sent
    assert "98765 43210" not in sent
    assert "203.0.113.42" not in sent
    assert "REDACTED" in sent


def test_complete_retries_transient_then_succeeds(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_transient_retries", 2)
    monkeypatch.setattr(llm_budget.settings, "llm_retry_base_seconds", 0.0)
    monkeypatch.setattr(llm_budget.settings, "llm_retry_max_seconds", 0.0)

    def behaviour(call_n):
        return _rate_limit() if call_n == 1 else _msg("ok")

    client = _Client(behaviour)
    provider = LLMProvider([(client, "model-a", None)])
    out = asyncio.run(provider.complete([{"role": "user", "content": "hi"}]))
    assert out == "ok"
    assert client.chat.completions.calls == 2  # one retry, same provider


def test_complete_non_transient_falls_through_immediately(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_transient_retries", 2)

    a = _Client(lambda n: _bad_request())          # permanent → no retry, next
    b = _Client(lambda n: _msg("from-b"))
    provider = LLMProvider([(a, "model-a", None), (b, "model-b", None)])
    out = asyncio.run(provider.complete([{"role": "user", "content": "hi"}]))
    assert out == "from-b"
    assert a.chat.completions.calls == 1  # NOT retried — moved on at once


def test_a_reply_cut_off_at_max_tokens_is_not_an_answer(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_transient_retries", 2)

    cut = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"a": "hal'), finish_reason="length")],
        model=None,
    )
    a = _Client(lambda n: cut)                     # same model + budget cuts again → next
    b = _Client(lambda n: _msg('{"a": "whole"}'))
    provider = LLMProvider([(a, "model-a", None), (b, "model-b", None)])
    out = asyncio.run(provider.complete([{"role": "user", "content": "hi"}]))
    assert out == '{"a": "whole"}'
    assert a.chat.completions.calls == 1


def test_complete_raises_when_all_exhausted(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_transient_retries", 1)
    monkeypatch.setattr(llm_budget.settings, "llm_retry_base_seconds", 0.0)
    monkeypatch.setattr(llm_budget.settings, "llm_retry_max_seconds", 0.0)

    a = _Client(lambda n: _rate_limit())
    provider = LLMProvider([(a, "model-a", None)])
    with pytest.raises(LLMProviderError):
        asyncio.run(provider.complete([{"role": "user", "content": "hi"}]))
    assert a.chat.completions.calls == 2  # initial + 1 retry, then give up


def _daily_rate_limit() -> RateLimitError:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(429, headers={"retry-after": "247"}, request=req)
    return RateLimitError(
        "Rate limit reached on tokens per day (TPD): Limit 200000, Used 199691. Try again in 4m7s.",
        response=resp,
        body=None,
    )


def test_is_long_rate_limit_catches_daily_quota_and_long_retry_after():
    assert llm_budget.is_long_rate_limit(_daily_rate_limit()) is True
    assert llm_budget.is_long_rate_limit(_rate_limit("60")) is True
    assert llm_budget.is_long_rate_limit(_rate_limit("3")) is False
    assert llm_budget.is_long_rate_limit(_rate_limit()) is False


def test_complete_fails_fast_on_daily_tpd_rate_limit(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_transient_retries", 2)
    a = _Client(lambda _n: _daily_rate_limit())
    b = _Client(lambda _n: _msg("from-b"))
    provider = LLMProvider([(a, "groq-tpd", None), (b, "fallback", None)])
    out = asyncio.run(provider.complete([{"role": "user", "content": "hi"}]))
    assert out == "from-b"
    assert a.chat.completions.calls == 1  # zero wasted 20s retries on daily cap


def test_stream_complete_fails_fast_on_daily_tpd_rate_limit(monkeypatch):
    monkeypatch.setattr(llm_budget.settings, "llm_transient_retries", 2)
    a = _Client(lambda _n: _daily_rate_limit())
    provider = LLMProvider([(a, "groq-tpd", None)])

    async def consume():
        return [tok async for tok in provider.stream_complete([{"role": "user", "content": "hi"}])]

    with pytest.raises(LLMProviderError):
        asyncio.run(consume())
    assert a.chat.completions.calls == 1


def _insufficient_credits_402() -> Exception:
    from openai import APIStatusError

    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    resp = httpx.Response(402, request=req)
    return APIStatusError("Insufficient credits", response=resp, body={"error": {"code": 402}})


class _UrlClient(_Client):
    def __init__(self, base_url: str, behaviour):
        super().__init__(behaviour)
        self.base_url = base_url


def test_openrouter_402_trips_circuit_and_skips_remaining_or_tiers(monkeypatch):
    from app.services import embeddings, llm_spender

    monkeypatch.setattr(llm_budget.settings, "redis_url", "")
    llm_budget.reset_openrouter_circuit()
    monkeypatch.setattr(llm_spender, "openrouter_allowed", lambda: True)

    or_t1 = _UrlClient("https://openrouter.ai/api/v1", lambda _n: _insufficient_credits_402())
    or_t2 = _UrlClient("https://openrouter.ai/api/v1", lambda _n: _insufficient_credits_402())
    or_t3 = _UrlClient("https://openrouter.ai/api/v1", lambda _n: _insufficient_credits_402())
    groq = _UrlClient("https://api.groq.com/openai/v1", lambda _n: _msg("from-groq"))

    provider = LLMProvider([
        (or_t1, "or-1", {"models": ["or-1"]}),
        (or_t2, "or-2", {"models": ["or-2"]}),
        (or_t3, "or-3", {"models": ["or-3"]}),
        (groq, "groq-1", None),
    ])

    try:
        # First call hits OpenRouter tier 1, sees 402, trips circuit, and skips or_t2 & or_t3
        out1 = asyncio.run(provider.complete([{"role": "user", "content": "hi"}]))
        assert out1 == "from-groq"
        assert or_t1.chat.completions.calls == 1
        assert or_t2.chat.completions.calls == 0
        assert or_t3.chat.completions.calls == 0
        assert groq.chat.completions.calls == 1
        assert llm_budget.openrouter_circuit_open() is True

        # Second call while circuit is open does not touch OpenRouter at all
        out2 = asyncio.run(provider.complete([{"role": "user", "content": "again"}]))
        assert out2 == "from-groq"
        assert or_t1.chat.completions.calls == 1
        assert groq.chat.completions.calls == 2

        # Embeddings also short-circuit cleanly while OpenRouter is out of credits
        monkeypatch.setattr(embeddings.settings, "openrouter_api_key", "sk-or-test")
        monkeypatch.setattr(embeddings, "_client", None)
        with pytest.raises(embeddings.EmbeddingError, match="circuit|credits"):
            asyncio.run(embeddings.embed_texts(["career story"]))
    finally:
        llm_budget.reset_openrouter_circuit()

