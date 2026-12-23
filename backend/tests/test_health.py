from fastapi.testclient import TestClient

from app.main import app
from app.services import (
    ingestion_health,
    listing_upkeep_health,
    notice_closer_health,
    snapshot_health,
)


def test_health_check(monkeypatch) -> None:
    # Patched so a live ingestion or snapshot outage does not fail unit tests.
    ingestion_health.reset_cache()
    monkeypatch.setattr(
        ingestion_health,
        "check_ingestion",
        lambda *a, **k: ingestion_health.IngestionHealth("ok", 1.5),
    )
    monkeypatch.setattr(
        listing_upkeep_health,
        "check_upkeep",
        lambda *a, **k: listing_upkeep_health.UpkeepHealth({"listing_checks": "ok"}),
    )
    notice_closer_health.reset_cache()
    monkeypatch.setattr(
        notice_closer_health,
        "check_closer",
        lambda *a, **k: notice_closer_health.CloserHealth("ok", 2.0),
    )
    snapshot_health.reset_cache()
    monkeypatch.setattr(
        snapshot_health,
        "check_snapshots",
        lambda *a, **k: snapshot_health.SnapshotHealth(
            "stalled", {"job_search": "ok", "role_families": "stalled"}
        ),
    )

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "ingestion": "ok",
        "ingestion_stale_hours": 1.5,
        "listing_upkeep": {"listing_checks": "ok"},
        "notice_closer": "ok",
        "notice_closer_stale_hours": 2.0,
        "snapshots": "stalled",
        "snapshots_stalled": ["role_families"],
    }


def test_stalled_ingestion_does_not_make_the_api_unhealthy(monkeypatch) -> None:
    """A quiet belt degrades corpus freshness — it must never fail the platform
    health probe and trigger a restart or rollback of a perfectly healthy API."""
    ingestion_health.reset_cache()
    monkeypatch.setattr(
        ingestion_health,
        "check_ingestion",
        lambda *a, **k: ingestion_health.IngestionHealth("stalled", 200.0),
    )
    monkeypatch.setattr(
        listing_upkeep_health,
        "check_upkeep",
        lambda *a, **k: listing_upkeep_health.UpkeepHealth({"listing_checks": "ok"}),
    )
    notice_closer_health.reset_cache()
    monkeypatch.setattr(
        notice_closer_health,
        "check_closer",
        lambda *a, **k: notice_closer_health.CloserHealth("ok", 2.0),
    )
    snapshot_health.reset_cache()
    monkeypatch.setattr(
        snapshot_health,
        "check_snapshots",
        lambda *a, **k: snapshot_health.SnapshotHealth("ok", {}),
    )

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["ingestion"] == "stalled"
