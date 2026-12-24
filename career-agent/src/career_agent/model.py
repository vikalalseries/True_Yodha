"""The model seam: messages in, a reply or tool calls out.

`LadderModel` walks its lanes until one answers. Direct identifiers are removed
here, on the way out, so no caller can send one by forgetting to.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

logger = logging.getLogger("career_agent.model")



@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Reply:
    text: str
    calls: list[ToolCall] = field(default_factory=list)
    #: The assistant message exactly as sent. Gemini signs its tool calls and
    #: refuses a conversation that comes back without the signature.
    message: dict[str, Any] = field(default_factory=dict)


class ModelDown(Exception):
    """No lane answered."""


class Model(Protocol):
    async def reply(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        as_json: bool = False,
        must_call: str | None = None,
    ) -> Reply: ...


@dataclass(frozen=True)
class Lane:
    base_url: str
    key: str
    model: str
    extra: dict[str, Any] = field(default_factory=dict)
    #: Live answers take 2 to 5 s. Past this the lane is stuck, and the person is still waiting.
    seconds: float = 12


_IDENTIFIERS = (
    re.compile(r"(?i)[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    re.compile(r"(?i)\b(?:https?://)?(?:[\w-]+\.)?linkedin\.com/[^\s<>()\"]+"),
    re.compile(r"(?<![\w-])(?:\+\d{1,3}[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?![\w-])"),
)


def without_identifiers(text: str) -> str:
    for pattern in _IDENTIFIERS:
        text = pattern.sub("[removed]", text)
    return text


def lanes(env: Mapping[str, str]) -> list[Lane]:
    """Production speaks only to OpenRouter, where real users' text already goes, with the
    models Myro's own click lane leads with. Everything else is for the QA account.

    Groq is left out on purpose: its free key allows 100 calls a day (read 2026-12-23) and
    production falls back to that same key.
    """
    found: list[Lane] = []
    if key := env.get("OPEN_ROUTER_BOT_KEY"):
        for model in ("openai/gpt-4o-mini", "meta-llama/llama-3.3-70b-instruct"):
            found.append(Lane("https://openrouter.ai/api/v1", key, model))
    if env.get("AGENT_ENV") != "production" and (key := env.get("GEMINI_API_KEY")):
        for model in ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"):
            found.append(
                Lane(
                    "https://generativelanguage.googleapis.com/v1beta/openai",
                    key,
                    model,
                    {"reasoning_effort": "low"},
                    seconds=25,  # the free tier took 14 s when busy (2026-12-23)
                )
            )
    return found


class LadderModel:
    def __init__(self, client: httpx.AsyncClient, ladder: list[Lane], *, max_tokens: int = 1400) -> None:
        self._client = client
        self._ladder = ladder
        self._max_tokens = max_tokens

    async def reply(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        as_json: bool = False,
        must_call: str | None = None,
    ) -> Reply:
        safe = [
            {**m, "content": without_identifiers(m["content"])} if isinstance(m.get("content"), str) else m
            for m in messages
        ]
        for lane in self._ladder:
            body: dict[str, Any] = {
                "model": lane.model,
                "messages": safe,
                "max_tokens": self._max_tokens,
                # Marks must not depend on the day; prose may breathe a little.
                "temperature": 0 if as_json else 0.3,
                **lane.extra,
            }
            if tools:
                body["tools"] = tools
            if must_call:
                body["tool_choice"] = {"type": "function", "function": {"name": must_call}}
            if as_json:
                body["response_format"] = {"type": "json_object"}
            try:
                response = await self._client.post(
                    f"{lane.base_url}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {lane.key}"},
                    timeout=lane.seconds,
                )
                response.raise_for_status()
                got = _read(response.json())
            except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
                logger.warning("lane %s failed: %s", lane.model, _why(exc))
                continue
            if got.text or got.calls:
                return got
            logger.warning("lane %s answered with nothing", lane.model)
        raise ModelDown("no model lane answered")


def _why(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{exc.response.status_code} {exc.response.text[:160]!r}"
    return type(exc).__name__


def _read(payload: dict[str, Any]) -> Reply:
    message = payload["choices"][0]["message"]
    calls = []
    for call in message.get("tool_calls") or []:
        try:
            args = json.loads(call["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        calls.append(ToolCall(call["id"], call["function"]["name"], args if isinstance(args, dict) else {}))
    kept = {"role": "assistant", "content": message.get("content") or ""}
    if message.get("tool_calls"):
        kept["tool_calls"] = message["tool_calls"]
    return Reply((message.get("content") or "").strip(), calls, kept)
