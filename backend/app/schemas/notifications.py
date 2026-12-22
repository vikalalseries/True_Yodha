from __future__ import annotations

from pydantic import BaseModel, Field


class BellItem(BaseModel):
    """One role inside a rolled-up entry (several closed roles are one entry)."""

    title: str
    action_url: str | None = None


class BellEntry(BaseModel):
    """One subject in the bell. `ids` are the stored rows behind it (empty for
    In progress, which is derived and never stored); marking it read marks them."""

    key: str
    kind: str
    title: str
    body: str | None = None
    action_url: str | None = None
    unread: bool = False
    ids: list[int] = Field(default_factory=list)
    state: str | None = None
    items: list[BellItem] = Field(default_factory=list)
    at: str = ""


class BellPrefs(BaseModel):
    new_matches: bool = True
    submit_reminders: bool = True


class BellPrefsUpdate(BaseModel):
    new_matches: bool | None = None
    submit_reminders: bool | None = None


class BellResponse(BaseModel):
    new: list[BellEntry]
    in_progress: list[BellEntry]
    unread_count: int = 0
    prefs: BellPrefs = Field(default_factory=BellPrefs)


class UnreadCountResponse(BaseModel):
    count: int = 0


class MarkReadRequest(BaseModel):
    ids: list[int] | None = None  # None = mark every unread notification read
