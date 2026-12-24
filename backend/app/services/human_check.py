"""Human Check — the promise the packs sell (ARCHITECTURE_PAYMENTS.md §3 D, §10, ENG3, ENG5).

A named reviewer returns one check within 24 hours, then the two talk on a
30-minute call booked on WhatsApp. Two kinds:

- `cv_job` — the user's tailored CV read against one job, walked through on
  the call.
- `linkedin` — the user's LinkedIn profile rewritten for them to paste on the
  call. Myro never fetches the profile and never logs in as the user; the
  reviewer opens the public `/in/` URL in their own browser.

The number exists only to book that call: the owner gives it (`set_contact`, or
with the LinkedIn intake) and closing the call clears it.

A ₹199 payment opens one check, keyed by `billing_payment_id`. A ₹599 payment
opens that same first check plus two more keyed by (`pack_payment_id`,
`pack_slot`) — slot 2 held for the LinkedIn rewrite, slot 3 the `search` call:
the role, the career pages Myro files on, and how the person uses AI in the
search (§10.3, ENG5). A `search` check is delivered with a note alone.

Lifecycle: unassigned → queued → in_review → delivered. A check bought without
a job or a profile is `unassigned` until the user uses it. The 24-hour clock
starts when the check is queued into a free slot; with every slot taken it
starts when the earliest open check falls due, and the buyer is told that time
before paying. A late check is delivered late, not refunded.

Every transition is a compare-and-set on `status`, so two taps never move a
check twice.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from app.config import settings
from app.database import get_supabase_admin
from app.services import email_service, xp_service
from app.services.reach_target import parse_linkedin_profile_url

logger = logging.getLogger(__name__)

MAX_OPEN_CHECKS = 5
CHECK_HOURS = 24
CV_SUPPORT_DAYS = 90
LINKEDIN_CHECK_COINS = 5000
_OPEN = ("queued", "in_review")

# LinkedIn's own field limits.
HEADLINE_MAX = 220
ABOUT_MAX = 2600
EXPERIENCE_TEXT_MAX = 2000
SKILLS_MAX = 5


class CheckNotFound(LookupError):
    pass


class CheckConflict(RuntimeError):
    """The check is not in the state this transition needs."""


class CheckInputInvalid(ValueError):
    pass


class HumanCheckStore(Protocol):
    def by_id(self, check_id: str) -> dict[str, Any] | None: ...
    def user_file_by_id(self, check_id: str) -> dict[str, Any] | None: ...
    def by_payment(self, billing_payment_id: str) -> dict[str, Any] | None: ...
    def by_pack(self, pack_payment_id: str, pack_slot: int) -> dict[str, Any] | None: ...
    def for_payment(self, payment_id: str) -> list[dict[str, Any]]:
        """Every check one payment opened: its first check and its pack checks."""
        ...
    def insert(self, row: dict[str, Any]) -> dict[str, Any] | None:
        """None when the payment (or the pack's slot) already has a check."""
        ...
    def update_if(self, check_id: str, expect_status: str, patch: dict[str, Any]) -> dict[str, Any] | None: ...
    def delete(self, check_id: str) -> None: ...
    def open_due_ats(self) -> list[datetime]: ...
    def for_user(self, user_id: str) -> list[dict[str, Any]]: ...
    def open_queue(self) -> list[dict[str, Any]]: ...
    def calls_to_close(self) -> list[dict[str, Any]]:
        """Delivered checks, any kind, whose call is still open."""
        ...


def _parse(value: Any) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


# Exact columns granted to `authenticated` (20261122140000, 20261220150000,
# 20261224230000). `contact_whatsapp` and `draft` stay revoked, so a token-client
# read must never run `select("*")`.
USER_READ_COLUMNS = (
    "id,user_id,billing_payment_id,kind,job_id,status,slot_starts_at,due_at,"
    "reviewer_name,note,reviewed_cv_version_id,linkedin_url,blocks,pasted_at,"
    "call_closed_at,delivered_at,created_at,target_role,brief,delivered_file_name,"
    "support_until,landed_at,revision_count,has_contact,has_delivered_file"
)
USER_FILE_COLUMNS = "id,user_id,delivered_file_path,delivered_file_name"


class SupabaseHumanCheckStore:
    def __init__(self, admin: Any | None = None) -> None:
        self._admin = admin or get_supabase_admin()

    def _t(self) -> Any:
        return self._admin.table("human_checks")

    def by_id(self, check_id: str) -> dict[str, Any] | None:
        res = self._t().select("*").eq("id", check_id).maybe_single().execute()
        return (res.data if res else None) or None

    def user_file_by_id(self, check_id: str) -> dict[str, Any] | None:
        res = self._t().select(USER_FILE_COLUMNS).eq("id", check_id).maybe_single().execute()
        return (res.data if res else None) or None

    def by_payment(self, billing_payment_id: str) -> dict[str, Any] | None:
        res = self._t().select("*").eq("billing_payment_id", billing_payment_id).maybe_single().execute()
        return (res.data if res else None) or None

    def by_pack(self, pack_payment_id: str, pack_slot: int) -> dict[str, Any] | None:
        res = (
            self._t().select("*").eq("pack_payment_id", pack_payment_id).eq("pack_slot", pack_slot)
            .maybe_single().execute()
        )
        return (res.data if res else None) or None

    def for_payment(self, payment_id: str) -> list[dict[str, Any]]:
        res = (
            self._t().select("*")
            .or_(f"billing_payment_id.eq.{payment_id},pack_payment_id.eq.{payment_id}")
            .execute()
        )
        return list(res.data or [])

    def insert(self, row: dict[str, Any]) -> dict[str, Any] | None:
        if row.get("billing_payment_id"):
            res = self._t().upsert(row, on_conflict="billing_payment_id", ignore_duplicates=True).execute()
        elif row.get("pack_payment_id"):
            res = self._t().upsert(row, on_conflict="pack_payment_id,pack_slot", ignore_duplicates=True).execute()
        else:
            res = self._t().insert(row).execute()
        return res.data[0] if res.data else None

    def update_if(self, check_id: str, expect_status: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        res = self._t().update(patch).eq("id", check_id).eq("status", expect_status).execute()
        return res.data[0] if res.data else None

    def delete(self, check_id: str) -> None:
        self._t().delete().eq("id", check_id).execute()

    def open_due_ats(self) -> list[datetime]:
        res = self._t().select("due_at").in_("status", list(_OPEN)).execute()
        return [_parse(r["due_at"]) for r in (res.data or []) if r.get("due_at")]

    def for_user(self, user_id: str) -> list[dict[str, Any]]:
        res = (
            self._t()
            .select(USER_READ_COLUMNS)
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(20)
            .execute()
        )
        return list(res.data or [])

    def open_queue(self) -> list[dict[str, Any]]:
        res = self._t().select("*").in_("status", list(_OPEN)).order("due_at").limit(50).execute()
        return list(res.data or [])

    def calls_to_close(self) -> list[dict[str, Any]]:
        res = (
            self._t()
            .select("*")
            .eq("status", "delivered")
            .is_("call_closed_at", "null")
            .order("delivered_at")
            .limit(50)
            .execute()
        )
        return list(res.data or [])


# ── the clock ───────────────────────────────────────────────────────────────


def slot_start(open_due: list[datetime], now: datetime) -> datetime:
    """When a check queued now gets a reviewer: now while a slot is free, else
    when the open check that frees the next slot falls due."""
    if len(open_due) < MAX_OPEN_CHECKS:
        return now
    return max(now, sorted(open_due)[len(open_due) - MAX_OPEN_CHECKS])


@dataclass(frozen=True)
class Availability:
    checks_full: bool
    ready_by: datetime  # when a check bought now would be returned
    # Of MAX_OPEN_CHECKS, how many hold no check. Counted, not clocked: a late
    # check is still on the reviewer's desk, so it holds its slot even after
    # `slot_start` has stopped waiting for it.
    slots_open: int


def availability(store: HumanCheckStore, now: datetime | None = None) -> Availability:
    now = now or datetime.now(timezone.utc)
    open_due = store.open_due_ats()
    start = slot_start(open_due, now)
    return Availability(
        checks_full=start > now,
        ready_by=start + timedelta(hours=CHECK_HOURS),
        slots_open=max(0, MAX_OPEN_CHECKS - len(open_due)),
    )


def _clock(store: HumanCheckStore, now: datetime) -> dict[str, str]:
    start = slot_start(store.open_due_ats(), now)
    return {
        "slot_starts_at": start.isoformat(),
        "due_at": (start + timedelta(hours=CHECK_HOURS)).isoformat(),
    }


# ── intake ──────────────────────────────────────────────────────────────────


_WA_STRIP = re.compile(r"[\s\-().]")


def normalize_whatsapp(raw: str) -> str:
    """A WhatsApp number as +<country><number>. A bare 10-digit Indian mobile
    gets +91. Used only to book the call."""
    digits = _WA_STRIP.sub("", raw or "")
    if re.fullmatch(r"[6-9]\d{9}", digits):
        return f"+91{digits}"
    if re.fullmatch(r"0[6-9]\d{9}", digits):
        return f"+91{digits[1:]}"
    if re.fullmatch(r"\+\d{8,15}", digits):
        return digits
    raise CheckInputInvalid("Add a WhatsApp number we can reach you on.")


def _linkedin_intake(linkedin_url: str, whatsapp: str) -> dict[str, str]:
    url = parse_linkedin_profile_url(linkedin_url or "")
    if url is None:
        raise CheckInputInvalid("Paste your LinkedIn profile URL (linkedin.com/in/…).")
    return {"linkedin_url": url, "contact_whatsapp": normalize_whatsapp(whatsapp)}


def _text(value: Any, limit: int, field: str) -> str:
    if not isinstance(value, str):
        raise CheckInputInvalid(f"{field} must be text.")
    text = value.strip()
    if len(text) > limit:
        raise CheckInputInvalid(f"{field} is over LinkedIn's {limit} characters.")
    return text


def _lines(value: Any, field: str, *, limit: int = 300) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise CheckInputInvalid(f"{field} must be a list.")
    return [t for t in (_text(v, limit, field) for v in value) if t]


def validate_blocks(raw: Any) -> dict[str, Any]:
    """The signed LinkedIn blocks the user will paste, in LinkedIn's limits."""
    if not isinstance(raw, dict):
        raise CheckInputInvalid("Blocks must be an object.")
    headline = _text(raw.get("headline", ""), HEADLINE_MAX, "Headline")
    about = _text(raw.get("about", ""), ABOUT_MAX, "About")
    if not headline or not about:
        raise CheckInputInvalid("A LinkedIn rewrite needs a headline and an About.")
    experience_raw = raw.get("experience") or []
    if not isinstance(experience_raw, list):
        raise CheckInputInvalid("Experience must be a list.")
    experience = []
    for entry in experience_raw:
        if not isinstance(entry, dict):
            raise CheckInputInvalid("Each experience entry must be an object.")
        experience.append(
            {
                "company": _text(entry.get("company", ""), 200, "Company"),
                "title": _text(entry.get("title", ""), 200, "Title"),
                "dates": _text(entry.get("dates", ""), 80, "Dates"),
                "text": _text(entry.get("text", ""), EXPERIENCE_TEXT_MAX, "Experience"),
            }
        )
    skills = _lines(raw.get("skills"), "Skills", limit=80)
    if len(skills) > SKILLS_MAX:
        raise CheckInputInvalid(f"Pick at most {SKILLS_MAX} skills to pin.")
    return {
        "headline": headline,
        "about": about,
        "experience": experience,
        "education": _lines(raw.get("education"), "Education"),
        "skills": skills,
        "featured": _text(raw.get("featured", ""), 300, "Featured"),
        "delete": _lines(raw.get("delete"), "Delete list"),
    }


# ── transitions ─────────────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _own(store: HumanCheckStore, user_id: str, check_id: str) -> dict[str, Any]:
    row = store.by_id(check_id)
    if row is None or str(row.get("user_id")) != user_id:
        raise CheckNotFound(check_id)
    return row


def open_check(store: HumanCheckStore, user_id: str, *, billing_payment_id: str, job_id: str | None) -> dict[str, Any]:
    """The Apply Pack's grant. Idempotent on `billing_payment_id`.

    Carries 3 months (1 quarter) of continuous CV support (`support_until`) until
    the buyer lands a job.
    """
    existing = store.by_payment(billing_payment_id)
    if existing:
        return existing
    now = _now()
    row: dict[str, Any] = {
        "user_id": user_id,
        "billing_payment_id": billing_payment_id,
        "status": "unassigned",
        "support_until": (now + timedelta(days=CV_SUPPORT_DAYS)).isoformat(),
    }
    if job_id:
        row.update(status="queued", kind="cv_job", job_id=job_id, **_clock(store, now))
    created = store.insert(row)
    if created is None:  # another arrival opened it first
        found = store.by_payment(billing_payment_id)
        if found is None:
            raise CheckConflict("check for this payment vanished")
        return found
    if created["status"] == "queued":
        notify_reviewer(created)
    return created


PACK_SLOTS = (2, 3)


def open_pack_check(store: HumanCheckStore, user_id: str, *, pack_payment_id: str, pack_slot: int) -> dict[str, Any]:
    """The ₹599 pack's extra checks. Idempotent on (`pack_payment_id`, `pack_slot`).
    Slot 2 waits for the LinkedIn intake; slot 3 is the search call, queued at once."""
    if pack_slot not in PACK_SLOTS:
        raise ValueError(f"pack_slot must be one of {PACK_SLOTS}")
    existing = store.by_pack(pack_payment_id, pack_slot)
    if existing:
        return existing
    row: dict[str, Any] = {
        "user_id": user_id,
        "pack_payment_id": pack_payment_id,
        "pack_slot": pack_slot,
        "status": "unassigned",
    }
    if pack_slot == 3:
        row.update(status="queued", kind="search", **_clock(store, _now()))
    created = store.insert(row)
    if created is None:  # another arrival opened it first
        found = store.by_pack(pack_payment_id, pack_slot)
        if found is None:
            raise CheckConflict("pack check for this payment vanished")
        return found
    if created["status"] == "queued":
        notify_reviewer(created)
    return created


def _payment_of(row: dict[str, Any]) -> str | None:
    return row.get("billing_payment_id") or row.get("pack_payment_id")


def assign_job(store: HumanCheckStore, user_id: str, check_id: str, job_id: str) -> dict[str, Any]:
    row = _own(store, user_id, check_id)
    if row["status"] != "unassigned":
        raise CheckConflict("This check is already in use.")
    patch = {"status": "queued", "kind": "cv_job", "job_id": job_id, **_clock(store, _now())}
    moved = store.update_if(check_id, "unassigned", patch)
    if moved is None:
        raise CheckConflict("This check is already in use.")
    notify_reviewer(moved)
    return moved


def assign_linkedin(
    store: HumanCheckStore, user_id: str, check_id: str, *, linkedin_url: str, whatsapp: str
) -> dict[str, Any]:
    intake = _linkedin_intake(linkedin_url, whatsapp)
    row = _own(store, user_id, check_id)
    if row["status"] != "unassigned":
        raise CheckConflict("This check is already in use.")
    patch = {"status": "queued", "kind": "linkedin", **intake, **_clock(store, _now())}
    moved = store.update_if(check_id, "unassigned", patch)
    if moved is None:
        raise CheckConflict("This check is already in use.")
    notify_reviewer(moved)
    return moved


def assign_cv_rewrite(
    store: HumanCheckStore,
    user_id: str,
    check_id: str,
    *,
    target_role: str,
    brief: str | None,
    whatsapp: str,
) -> dict[str, Any]:
    """Spend a held check on a full Master CV rewrite + 3-month continuous CV
    support (LinkedIn Services / general CV writing intake — no job_id needed)."""
    role = _text(target_role, 200, "Target role")
    if not role:
        raise CheckInputInvalid("Tell us the role you are targeting.")
    notes = _text(brief or "", 2000, "Brief") or None
    number = normalize_whatsapp(whatsapp)
    row = _own(store, user_id, check_id)
    if row["status"] != "unassigned":
        raise CheckConflict("This check is already in use.")
    now = _now()
    support_until = row.get("support_until") or (now + timedelta(days=CV_SUPPORT_DAYS)).isoformat()
    patch: dict[str, Any] = {
        "status": "queued",
        "kind": "cv_rewrite",
        "target_role": role,
        "brief": notes,
        "contact_whatsapp": number,
        "support_until": support_until,
        **_clock(store, now),
    }
    moved = store.update_if(check_id, "unassigned", patch)
    if moved is None:
        raise CheckConflict("This check is already in use.")
    notify_reviewer(moved)
    return moved


def request_followup(
    store: HumanCheckStore,
    user_id: str,
    check_id: str,
    *,
    brief: str,
    target_role: str | None = None,
    whatsapp: str | None = None,
) -> dict[str, Any]:
    """Request another CV update pass during the 3-month (1 quarter) continuous
    CV support window until a job is landed."""
    notes = _text(brief, 2000, "Update request")
    if not notes:
        raise CheckInputInvalid("Tell your reviewer what to update on your CV.")
    role = _text(target_role, 200, "Target role") if target_role is not None else None
    number = normalize_whatsapp(whatsapp) if whatsapp and whatsapp.strip() else None

    row = _own(store, user_id, check_id)
    if row.get("kind") not in ("cv_rewrite", "cv_job"):
        raise CheckConflict("Continuous CV updates apply to CV checks only.")
    if row["status"] != "delivered":
        raise CheckConflict("Your current CV pass is already in the reviewer queue.")
    if row.get("landed_at"):
        raise CheckConflict("You already marked your job search landed.")

    now = _now()
    raw_until = row.get("support_until")
    if raw_until:
        until = _parse(raw_until)
    elif row.get("created_at"):
        until = _parse(row["created_at"]) + timedelta(days=CV_SUPPORT_DAYS)
    else:
        until = now + timedelta(days=CV_SUPPORT_DAYS)
    if until < now:
        raise CheckConflict("Your 3-month CV support window has ended. Get a new Apply Pack to continue.")

    patch: dict[str, Any] = {
        "status": "queued",
        "brief": notes,
        "support_until": until.isoformat(),
        **_clock(store, now),
    }
    if role:
        patch["target_role"] = role
    if number:
        patch["contact_whatsapp"] = number
    moved = store.update_if(check_id, "delivered", patch)
    if moved is None:
        raise CheckConflict("The check moved on. Try again.")
    notify_reviewer(moved)
    return moved


def mark_landed(store: HumanCheckStore, user_id: str, check_id: str) -> dict[str, Any]:
    """Close out the 3-month continuous CV support loop when the buyer lands a job."""
    row = _own(store, user_id, check_id)
    if row["status"] == "unassigned":
        raise CheckConflict("This check has not been started yet.")
    if row.get("landed_at"):
        return row
    patch: dict[str, Any] = {"landed_at": _now().isoformat()}
    if row.get("call_closed_at"):
        patch["contact_whatsapp"] = None
    moved = store.update_if(check_id, str(row["status"]), patch)
    if moved is None:
        raise CheckConflict("The check moved on. Try again.")
    return moved


def attach_delivered_file(
    store: HumanCheckStore, check_id: str, *, storage_path: str, file_name: str
) -> dict[str, Any]:
    """Attach a reviewer-uploaded finished PDF/DOCX to an in-review CV check."""
    row = store.by_id(check_id)
    if row is None:
        raise CheckNotFound(check_id)
    if row.get("kind") not in ("cv_job", "cv_rewrite"):
        raise CheckConflict("Only a CV check takes a delivered file.")
    moved = store.update_if(
        check_id,
        "in_review",
        {"delivered_file_path": storage_path, "delivered_file_name": file_name},
    )
    if moved is None:
        raise CheckConflict("Claim the check before uploading a finished CV file.")
    return moved


async def open_linkedin_with_coins(
    store: HumanCheckStore, user_id: str, *, linkedin_url: str, whatsapp: str
) -> dict[str, Any]:
    """5,000 coins buys one LinkedIn check. The row is inserted first so the
    charge can name it; a charge that does not complete removes the row, so a
    check never exists that nobody paid for."""
    intake = _linkedin_intake(linkedin_url, whatsapp)
    row = store.insert(
        {"user_id": user_id, "status": "queued", "kind": "linkedin", **intake, **_clock(store, _now())}
    )
    if row is None:
        raise CheckConflict("Could not open the check.")
    try:
        await xp_service.charge_or_raise(
            user_id, LINKEDIN_CHECK_COINS, "linkedin_check", floor=0, ref_table="human_checks", ref_id=str(row["id"])
        )
    except BaseException:
        store.delete(str(row["id"]))
        raise
    notify_reviewer(row)
    return row


def set_contact(store: HumanCheckStore, user_id: str, check_id: str, whatsapp: str) -> dict[str, Any]:
    """The owner gives the number the call is booked on. Any time before the
    call closes: a check bought for a job opens queued with no number. The
    other checks the same payment opened (the ₹599 pack's three calls) take
    the number too when they have none, so it is asked once."""
    number = normalize_whatsapp(whatsapp)
    row = _own(store, user_id, check_id)
    if row.get("call_closed_at"):
        raise CheckConflict("This call has already happened.")
    moved = store.update_if(check_id, str(row["status"]), {"contact_whatsapp": number})
    if moved is None:
        raise CheckConflict("The check moved on. Try again.")
    payment = _payment_of(row)
    if payment:
        for sibling in store.for_payment(payment):
            if sibling["id"] == check_id or sibling.get("contact_whatsapp") or sibling.get("call_closed_at"):
                continue
            store.update_if(str(sibling["id"]), str(sibling["status"]), {"contact_whatsapp": number})
    return moved


def claim(store: HumanCheckStore, check_id: str, reviewer_name: str) -> dict[str, Any]:
    moved = store.update_if(check_id, "queued", {"status": "in_review", "reviewer_name": reviewer_name})
    if moved is None:
        raise CheckConflict("Only a queued check can be claimed.")
    return moved


def store_draft(store: HumanCheckStore, check_id: str, draft: dict[str, Any]) -> dict[str, Any] | None:
    return store.update_if(check_id, "in_review", {"draft": draft})


def deliver(
    store: HumanCheckStore,
    check_id: str,
    *,
    note: str,
    reviewer_name: str,
    reviewed_cv_version_id: int | None = None,
    delivered_file_path: str | None = None,
    delivered_file_name: str | None = None,
    blocks: Any = None,
) -> dict[str, Any]:
    row = store.by_id(check_id)
    if row is None:
        raise CheckNotFound(check_id)
    if row["status"] != "in_review":
        raise CheckConflict("Only a check in review can be delivered.")
    note = (note or "").strip()
    if not note:
        raise CheckInputInvalid("A delivered check needs a note.")
    patch: dict[str, Any] = {
        "status": "delivered",
        "note": note,
        "reviewer_name": reviewer_name,
        "delivered_at": _now().isoformat(),
        "revision_count": int(row.get("revision_count") or 0) + 1,
    }
    if row["kind"] in ("cv_job", "cv_rewrite"):
        eff_file_path = delivered_file_path or row.get("delivered_file_path")
        eff_file_name = delivered_file_name or row.get("delivered_file_name")
        eff_version_id = reviewed_cv_version_id
        if eff_version_id is None and not eff_file_path:
            raise CheckInputInvalid("Save a rewritten CV in Myro or upload a finished PDF/DOCX before delivering.")
        if eff_version_id is not None:
            patch["reviewed_cv_version_id"] = eff_version_id
        if eff_file_path:
            patch["delivered_file_path"] = eff_file_path
            if eff_file_name:
                patch["delivered_file_name"] = eff_file_name
    elif row["kind"] == "linkedin":
        patch["blocks"] = validate_blocks(blocks)
    # A search check is the call itself: the note is the plan.
    moved = store.update_if(check_id, "in_review", patch)
    if moved is None:
        raise CheckConflict("Only a check in review can be delivered.")
    notify_user(moved)
    return moved


def close_call(store: HumanCheckStore, check_id: str, *, pasted: bool) -> dict[str, Any]:
    """The reviewer closes the call, either kind. Clears the WhatsApp number
    either way: it existed only to book this call. `pasted` is recorded only
    for a LinkedIn check, where the call is the paste."""
    row = store.by_id(check_id)
    if row is None:
        raise CheckNotFound(check_id)
    if row["status"] != "delivered" or row.get("call_closed_at"):
        raise CheckConflict("Only a delivered check with an open call can be closed.")
    now = _now().isoformat()
    patch: dict[str, Any] = {"call_closed_at": now, "contact_whatsapp": None}
    linkedin = row.get("kind") == "linkedin"
    if linkedin and pasted:
        patch["pasted_at"] = now
    moved = store.update_if(check_id, "delivered", patch)
    if moved is None:
        raise CheckConflict("Only a delivered check can be closed.")
    logger.info("metric human_check.call_closed kind=%s pasted=%s", row.get("kind"), linkedin and pasted)
    return moved


# ── notifications ───────────────────────────────────────────────────────────


def _desk_link(check_id: str) -> str:
    return f"{settings.public_app_url()}/admin/checks?id={check_id}"


_KIND_LABEL = {
    "cv_job": "CV check",
    "cv_rewrite": "CV rewrite",
    "linkedin": "LinkedIn rewrite",
    "search": "Search call",
}


def notify_reviewer(row: dict[str, Any]) -> None:
    to = settings.human_check_reviewer_email.strip()
    if not to:
        logger.warning("metric human_check.reviewer_unset check=%s", row.get("id"))
        return
    kind = _KIND_LABEL.get(str(row.get("kind")), "CV check")
    extra_lines: list[str] = []
    if row.get("target_role"):
        extra_lines.append(f"Target role: {row['target_role']}")
    if row.get("brief"):
        extra_lines.append(f"Notes: {str(row['brief'])[:300]}")
    extra = ("\n" + "\n".join(extra_lines) + "\n") if extra_lines else "\n"
    sent = email_service.send_email(
        to=to,
        subject=f"Human check · {kind} · due {row.get('due_at')}",
        text=(
            f"A {kind} is queued.\n"
            f"{extra}\n"
            f"Due: {row.get('due_at')}\n"
            f"Open it: {_desk_link(str(row.get('id')))}\n"
        ),
    )
    if not sent:
        logger.warning("metric human_check.reviewer_email_failed check=%s", row.get("id"))


def _user_email(user_id: str) -> str | None:
    res = get_supabase_admin().table("user_profiles").select("email").eq("id", user_id).maybe_single().execute()
    data = (res.data if res else None) or {}
    return data.get("email") or None


def notify_user(row: dict[str, Any]) -> None:
    kind = row.get("kind")
    if kind == "linkedin":
        title, action_url = "Your LinkedIn is ready", "/cv?view=cv"
    elif kind == "search":
        title, action_url = "Your search plan is ready", "/filing"
    elif kind == "cv_rewrite":
        title, action_url = f"Your rewritten CV is ready · {row.get('reviewer_name')}", "/cv?view=cv#cv-support"
    else:
        title, action_url = f"Checked by {row.get('reviewer_name')}", f"/cv?view=cv&job={row.get('job_id')}"
    get_supabase_admin().table("user_notifications").insert(
        {
            "user_id": row["user_id"],
            "kind": "human_check",
            "title": title,
            "body": row.get("note"),
            "job_id": row.get("job_id") if kind == "cv_job" else None,
            "source_id": str(row["id"]),
            "action_url": action_url,
        }
    ).execute()
    email = _user_email(str(row["user_id"]))
    if not email:
        return
    sent = email_service.send_email(
        to=email,
        subject=title,
        text=f"{row.get('note')}\n\n— {row.get('reviewer_name')}\n\n{settings.public_app_url()}{action_url}\n",
    )
    if not sent:
        logger.warning("metric human_check.user_email_failed check=%s", row.get("id"))
