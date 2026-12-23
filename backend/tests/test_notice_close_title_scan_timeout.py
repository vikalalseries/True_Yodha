"""Proof test closing `capacity_503:db.statement_timeout:app/services/matching/pile.py:scan_titles`.

High-cardinality single words ('business', 'product', 'analysis', 'marketing',
'strategy', etc.) emitted by the judge into `positive_stems` / `positive_phrases`
matched tens of thousands of titles in `public.title_scan` and blew Supabase
Micro's statement timeout (57014). Stripping broad single-word stems and
enforcing band-matched negatives keeps every `title_scan` fast and bounded.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.services.matching import title_filter

NOTICE_CAUSE_KEY = "capacity_503:db.statement_timeout:app/services/matching/pile.py:scan_titles"


class _FakeProvider:
    last_model = "fake-judge-70b"

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    async def complete(self, _messages: list[dict[str, str]], **_kw: Any) -> str:
        return json.dumps(self._payload)


def test_title_filter_strips_high_cardinality_single_word_bombs_that_timed_out_title_scan() -> None:
    profile = {
        "target_role_titles": ["Sales Strategy Manager", "Brand Marketing Manager"],
        "target_roles": ["Business Strategy", "Brand Management"],
        "target_seniority": "mid",
        "years_experience": 4.2,
    }
    provider = _FakeProvider(
        {
            "positive_phrases": ["Sales Strategy", "Brand Marketing", "business", "product"],
            "positive_stems": ["gtm", "business", "product", "analysis", "marketing", "strategy", "data"],
            "negative": ["Tax", "Audit"],
            "seniority_boost": ["Manager", "Principal", "Staff"],
        }
    )
    tf = asyncio.run(title_filter.draft_with_judge(profile, provider=provider))  # type: ignore[arg-type]
    pos_lower = {p.casefold() for p in tf.positive}
    assert pos_lower == {"sales strategy", "brand marketing", "gtm"}
    assert "intern" in {n.casefold() for n in tf.negative}
    assert "principal" not in {b.casefold() for b in tf.seniority_boost}
