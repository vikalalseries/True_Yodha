"""Close proof for `dead_man:listing_verifier` — 15-min verifier cron retired.

On 2026-12-13 Shivam retired the 15-minute `job-listing-verifier` Railway cron
service: the scraper (`source_missing`) already accounts for >90% of listing
closures, and over 11 days without the cron the on-demand user Intent Gate
(`app/services/job_liveness.py`) measured a 97.9% live rate (184 live / 4 closed).
`/health` and `closer.harvest_into` no longer probe or open this dead-man.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.notice import closer
from app.notice.board import NoticeBook
from app.services import (
    ingestion_health,
    listing_upkeep_health,
    notice_closer_health,
    snapshot_health,
)
from tests.supabase_fake import InMemorySupabase

NOTICE_CAUSE_KEY = "dead_man:listing_verifier"


def test_health_no_longer_probes_retired_verifier_cron(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ingestion_health, "check_ingestion", lambda *a, **k: ingestion_health.IngestionHealth("ok", 1.0)
    )
    monkeypatch.setattr(
        notice_closer_health, "check_closer", lambda *a, **k: notice_closer_health.CloserHealth("ok", 1.0)
    )
    monkeypatch.setattr(
        snapshot_health, "check_snapshots", lambda *a, **k: snapshot_health.SnapshotHealth("ok", {})
    )
    monkeypatch.setattr(listing_upkeep_health, "check_upkeep", lambda *a, **k: listing_upkeep_health.UpkeepHealth())

    with TestClient(app) as client:
        resp = client.get("/health")

    assert resp.status_code == 200
    assert "verifier" not in resp.json()


def test_closer_harvest_never_opens_retired_verifier_dead_man(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ingestion_health, "check_ingestion", lambda *a, **k: ingestion_health.IngestionHealth("ok", 1.0)
    )
    monkeypatch.setattr(
        snapshot_health, "check_snapshots", lambda *a, **k: snapshot_health.SnapshotHealth("ok", {})
    )
    monkeypatch.setattr(listing_upkeep_health, "check_upkeep", lambda *a, **k: listing_upkeep_health.UpkeepHealth())
    monkeypatch.setattr("app.services.skill_floor.count_awaiting_stage_a", lambda _db: 0)
    monkeypatch.setattr("app.services.label_disagreements.measure", lambda _db: {})
    monkeypatch.setattr("app.database.get_supabase_admin_batch", lambda: object())

    monkeypatch.setattr(closer, "get_supabase_admin", lambda: InMemorySupabase(tables={"cv_upload_jobs": []}))

    book = NoticeBook.testing()
    closer.harvest_into(book, "sha-retire")
    assert "dead_man:listing_verifier" not in {row.cause_key for row in book.snapshot()}
