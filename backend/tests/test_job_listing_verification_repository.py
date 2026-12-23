"""What a check tells Myro about a listing.

`record_listing_evidence` decides what each kind means, and is tested on a real
database (`database/tests/listing_evidence.sql`). Here: that every verdict is
sent as the right kind, and that a check which learned nothing sends nothing.
"""
from datetime import datetime, timezone

import pytest

from app.repositories.job_listing_verification import ListingVerificationRepository
from app.services.job_listing_verifier import VerificationResult
from tests.supabase_fake import InMemorySupabase

NOW = datetime(2026, 7, 11, 9, 30, tzinfo=timezone.utc)


def _told(result: str, strength: str = "strong", provider: str = "greenhouse", status: int | None = 200):
    sent: list[dict] = []
    db = InMemorySupabase(rpcs={"record_listing_evidence": lambda params: sent.append(params) or {}})
    ListingVerificationRepository(db, now=lambda: NOW).record(
        VerificationResult("job-1", result, strength, provider, status, "https://x.example/1", {"title_match": True})
    )
    return sent


@pytest.mark.parametrize(("result", "strength", "kind", "reason"), [
    ("seen_live", "strong", "checked_open", "greenhouse_verifier_live"),
    ("closed", "strong", "checked_closed", "greenhouse_verifier_closed"),
    ("closed", "weak", "checked_closed", "greenhouse_verifier_unconfirmed_closed"),
    ("redirected", "medium", "check_doubtful", "greenhouse_verifier_redirected"),
    ("wrong_role", "medium", "check_doubtful", "greenhouse_verifier_wrong_role"),
    ("blocked", "weak", "check_unanswered", "greenhouse_verifier_unreachable"),
    ("timeout", "weak", "check_unanswered", "greenhouse_verifier_unreachable"),
])
def test_each_verdict_is_sent_as_the_evidence_it_is(result, strength, kind, reason) -> None:
    (sent,) = _told(result, strength)

    assert sent["p_kind"] == kind
    assert sent["p_reason"] == reason
    assert sent["p_job_ids"] == ["job-1"]
    assert sent["p_observed_at"] == NOW.isoformat()
    assert sent["p_detail"]["strength"] == strength and sent["p_detail"]["result"] == result
    assert sent["p_detail"]["title_match"] is True


@pytest.mark.parametrize("inert", ["error", "unroutable", "source_failure"])
def test_a_check_that_learned_nothing_says_nothing(inert: str) -> None:
    """`page_loaded_without_role_evidence` is our parser, not their listing. It
    was once the last observation of half the active corpus: doubting on it would
    hide thousands of open jobs, and counting it would renew stale claims."""
    assert _told(inert, "weak", "workday") == []


def test_with_retry_recovers_from_transient_edge_500(monkeypatch) -> None:
    from app.repositories import job_listing_verification as mod
    from postgrest.exceptions import APIError

    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise APIError({"message": "JSON could not be generated", "code": 500})
        return "ok"

    assert mod._with_retry(flaky, attempts=3, base_delay=0) == "ok"
    assert calls["n"] == 3


def test_with_retry_reraises_client_error(monkeypatch) -> None:
    from app.repositories import job_listing_verification as mod
    from postgrest.exceptions import APIError

    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def bad_column():
        calls["n"] += 1
        raise APIError({"message": "column does not exist", "code": "42703"})

    try:
        mod._with_retry(bad_column, attempts=3, base_delay=0)
        raise AssertionError("should have re-raised")
    except APIError:
        pass
    assert calls["n"] == 1  # no retries on a genuine 4xx-class bug
