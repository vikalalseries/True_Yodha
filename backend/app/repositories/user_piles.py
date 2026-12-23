"""Persistence for cached ordered Piles (`public.user_piles`, #75 T4).

One row per `(user_id, track_key)` where `track_key = coalesce(track_id, 0)`.
Workers write this row after running `title_scan` + `MeaningAdapter` +
reciprocal-rank fusion; `GET /jobs/feed` (`published_list.assemble`) reads it
in one PK lookup (~10 ms) with zero scans on the HTTP read path.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from supabase import Client

from app.database import server_writer


class UserPilesRepository:
    def __init__(self, db: Client) -> None:
        self._db = db

    def get(self, user_id: str, *, track_id: int | None = None) -> dict[str, Any] | None:
        track_key = int(track_id) if track_id is not None else 0
        rows = (
            self._db.table("user_piles")
            .select(
                "user_id, track_id, track_key, pile_id, "
                "followed_ids, rest_ids, followed_companies, built_at"
            )
            .eq("user_id", user_id)
            .eq("track_key", track_key)
            .limit(1)
            .execute()
        ).data or []
        return rows[0] if rows else None

    def upsert(
        self,
        user_id: str,
        *,
        pile_id: str,
        followed_ids: list[str],
        rest_ids: list[str],
        followed_companies: list[str],
        track_id: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "user_id": user_id,
            "track_id": track_id,
            "pile_id": pile_id,
            "followed_ids": list(followed_ids),
            "rest_ids": list(rest_ids),
            "followed_companies": list(followed_companies),
            "built_at": datetime.now(timezone.utc).isoformat(),
        }
        result = (
            server_writer(self._db).table("user_piles")
            .upsert(payload, on_conflict="user_id,track_key")
            .execute()
        )
        rows = result.data or []
        return rows[0] if rows else payload

    def delete(
        self,
        user_id: str,
        *,
        track_id: int | None = None,
        all_tracks: bool = False,
    ) -> None:
        query = server_writer(self._db).table("user_piles").delete().eq("user_id", user_id)
        if not all_tracks:
            track_key = int(track_id) if track_id is not None else 0
            query = query.eq("track_key", track_key)
        query.execute()
