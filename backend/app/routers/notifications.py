from fastapi import APIRouter, Depends, status
from supabase import Client

from app.database import get_supabase_admin
from app.deps import CurrentUser, get_current_user, get_user_db
from app.repositories.bell_store import SupabaseBellStore
from app.repositories.jobs import JobsRepository, get_token_jobs_repository
from app.repositories.notifications import (
    NotificationsRepository,
    get_notifications_repository,
)
from app.schemas.notifications import (
    BellPrefs,
    BellPrefsUpdate,
    BellResponse,
    MarkReadRequest,
    UnreadCountResponse,
)
from app.services import bell

router = APIRouter(prefix="/notifications", tags=["notifications"])


def get_bell_store(
    db: Client = Depends(get_user_db),
    jobs_repo: JobsRepository = Depends(get_token_jobs_repository),
) -> SupabaseBellStore:
    return SupabaseBellStore(db, get_supabase_admin(), jobs_repo=jobs_repo)


def get_badge_store(db: Client = Depends(get_user_db)) -> SupabaseBellStore:
    """The badge poll's store: stored rows only, no Prep ladder, no re-derive."""
    return SupabaseBellStore(db, get_supabase_admin(), reconcile=False)


@router.get("/unread-count", response_model=UnreadCountResponse)
def get_unread_count(
    user: CurrentUser = Depends(get_current_user),
    store: SupabaseBellStore = Depends(get_badge_store),
) -> UnreadCountResponse:
    """The badge: unread entries in New, by the same rule the bell lists them.
    Declared before "" so the path is unambiguous."""
    return UnreadCountResponse(count=bell.unread(store, user.id))


@router.get("", response_model=BellResponse)
def get_bell(
    user: CurrentUser = Depends(get_current_user),
    store: SupabaseBellStore = Depends(get_bell_store),
) -> BellResponse:
    """New (what changed, rolled up per subject) and In progress (what they started)."""
    return BellResponse(**bell.read(store, user.id))


@router.get("/prefs", response_model=BellPrefs)
def get_prefs(
    user: CurrentUser = Depends(get_current_user),
    store: SupabaseBellStore = Depends(get_badge_store),
) -> BellPrefs:
    prefs = store.prefs(user.id)
    return BellPrefs(new_matches=prefs.new_matches, submit_reminders=prefs.submit_reminders)


@router.put("/prefs", response_model=BellPrefs)
def put_prefs(
    body: BellPrefsUpdate,
    user: CurrentUser = Depends(get_current_user),
    store: SupabaseBellStore = Depends(get_badge_store),
) -> BellPrefs:
    """Settings › Notifications. Returns what the server holds after the write."""
    store.save_prefs(user.id, body.model_dump(exclude_none=True))
    prefs = store.prefs(user.id)
    return BellPrefs(new_matches=prefs.new_matches, submit_reminders=prefs.submit_reminders)


@router.post("/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(
    body: MarkReadRequest,
    user: CurrentUser = Depends(get_current_user),
    repo: NotificationsRepository = Depends(get_notifications_repository),
) -> None:
    """Mark the given notifications read, or all unread when `ids` is omitted."""
    repo.mark_read(user.id, body.ids)
