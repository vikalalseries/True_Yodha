"""Proof test closing `unhandled_500:RuntimeError:app/security/auth_rate_limit.py:__call__`.

`POST /internal/listings/check` returns `202 Accepted` and runs the check round
in Starlette `BackgroundTasks`. When `claim_listings_to_check` timed out (57014)
under DB load, the uncaught exception inside the background task raised
`RuntimeError: Caught handled exception, but response already started` through
`AuthRateLimitMiddleware.__call__`.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import listing_rounds

NOTICE_CAUSE_KEY = "unhandled_500:RuntimeError:app/security/auth_rate_limit.py:__call__"


def test_internal_listings_check_absorbs_background_db_timeout_without_500(
    monkeypatch, caplog
) -> None:
    monkeypatch.setenv("MYRO_ANALYTICS_REFRESH_SECRET", "s3cret-value-123")
    monkeypatch.setattr(settings, "myro_env", "prod")

    def _boom(*_a, **_k):
        raise RuntimeError("canceling statement due to statement timeout")

    monkeypatch.setattr(listing_rounds, "run_round", _boom)

    with caplog.at_level("ERROR", logger="app.services.listing_rounds"):
        client = TestClient(app)
        response = client.post(
            "/internal/listings/check",
            headers={"X-Myro-Refresh-Secret": "s3cret-value-123"},
        )

    assert response.status_code == 202
    assert response.json() == {"accepted": True}
    assert "metric listing_rounds.failed exc=RuntimeError" in caplog.text
