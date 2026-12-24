"""Human Check — user endpoints and the reviewer's (ARCHITECTURE_PAYMENTS.md §3 D).

User: list my checks, spend a held check on a job or on LinkedIn, buy a
LinkedIn check with 5,000 coins, or give the WhatsApp number the call is booked
on. Reviewer (the one `require_admin` guard): the open queue with stuck
payments, claim, deliver, close the call (every kind, §10.1), and retry a
stuck grant.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from supabase import Client
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.repositories.cv import CVRepository, CVVersionWriteSpec
from app.routers.cv.structured import CVStructuredResponse
from app.security.admin_auth import require_admin
from app.services import background, cv_compose, cv_skill_edit, human_check, linkedin_draft, settlement
from app.services.cv_workflow import CV_UPLOAD_BUCKET
from app.services.razorpay_gateway import Arrival

router = APIRouter(tags=["human-checks"])
logger = logging.getLogger(__name__)

STUCK_AFTER = timedelta(hours=1)

# What the owner of a check may see. The WhatsApp number and the reviewer's
# draft stay on the reviewer's side; the owner sees only whether a number is
# on file (`has_contact`).
_USER_FIELDS = (
    "id", "kind", "job_id", "status", "slot_starts_at", "due_at", "reviewer_name",
    "note", "reviewed_cv_version_id", "linkedin_url", "blocks", "pasted_at",
    "call_closed_at", "delivered_at", "created_at",
    "target_role", "brief", "delivered_file_name", "support_until", "landed_at",
    "revision_count",
)

_MAX_DELIVERED_FILE_BYTES = 10 * 1024 * 1024
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_DELIVERED_EXTS: dict[str, tuple[str, bytes]] = {
    ".pdf": ("application/pdf", b"%PDF"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", b"PK\x03\x04"),
}


class CheckOut(BaseModel):
    id: str
    kind: str | None = None
    job_id: str | None = None
    status: str
    slot_starts_at: str | None = None
    due_at: str | None = None
    reviewer_name: str | None = None
    note: str | None = None
    reviewed_cv_version_id: int | None = None
    linkedin_url: str | None = None
    blocks: dict[str, Any] | None = None
    pasted_at: str | None = None
    call_closed_at: str | None = None
    delivered_at: str | None = None
    created_at: str | None = None
    target_role: str | None = None
    brief: str | None = None
    delivered_file_name: str | None = None
    support_until: str | None = None
    landed_at: str | None = None
    revision_count: int = 0
    has_contact: bool = False
    has_delivered_file: bool = False


class CheckList(BaseModel):
    checks: list[CheckOut]


class AssignJobIn(BaseModel):
    job_id: str = Field(min_length=1, max_length=200)


class CVRewriteIn(BaseModel):
    target_role: str = Field(min_length=1, max_length=200)
    brief: str | None = Field(default=None, max_length=2000)
    whatsapp: str = Field(min_length=1, max_length=40)


class FollowupIn(BaseModel):
    brief: str = Field(min_length=1, max_length=2000)
    target_role: str | None = Field(default=None, max_length=200)
    whatsapp: str | None = Field(default=None, max_length=40)


class LinkedInIn(BaseModel):
    linkedin_url: str = Field(min_length=1, max_length=300)
    whatsapp: str = Field(min_length=1, max_length=40)


class ContactIn(BaseModel):
    whatsapp: str = Field(min_length=1, max_length=40)


class DeliverIn(BaseModel):
    note: str = Field(min_length=1, max_length=4000)
    reviewed_cv_version_id: int | None = None
    blocks: dict[str, Any] | None = None


class CloseCallIn(BaseModel):
    pasted: bool


class ReviewerCVSaveIn(BaseModel):
    cv_structured: CVStructuredResponse


def _store(db: Any = None) -> human_check.HumanCheckStore:
    """The service role by default: a check's state is the server's. A read of
    the caller's own checks passes their token client (DECISIONS OQ2)."""
    return human_check.SupabaseHumanCheckStore(db)


def _out(row: dict[str, Any]) -> CheckOut:
    data = {k: row.get(k) for k in _USER_FIELDS}
    data["revision_count"] = int(row.get("revision_count") or 0)
    has_contact = (
        bool(row["has_contact"])
        if "has_contact" in row and row["has_contact"] is not None
        else bool(row.get("contact_whatsapp"))
    )
    has_delivered_file = (
        bool(row["has_delivered_file"])
        if "has_delivered_file" in row and row["has_delivered_file"] is not None
        else bool(row.get("delivered_file_path"))
    )
    return CheckOut(
        **data,
        has_contact=has_contact,
        has_delivered_file=has_delivered_file,
    )


def _sanitize_filename(raw: str | None) -> tuple[str, str, bytes]:
    name = (raw or "rewritten-cv.pdf").strip()
    name = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    lower = name.lower()
    for ext, (mime, magic) in _ALLOWED_DELIVERED_EXTS.items():
        if lower.endswith(ext):
            stem = _SAFE_FILENAME_RE.sub("_", name[: -len(ext)]).strip("._-") or "rewritten-cv"
            return f"{stem[:96]}{ext}", mime, magic
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Upload a PDF or DOCX file.")


def _upload_delivered_file(storage_path: str, content: bytes, content_type: str) -> None:
    get_supabase_admin().storage.from_(CV_UPLOAD_BUCKET).upload(
        storage_path,
        content,
        {"content-type": content_type, "upsert": "true"},
    )


def _download_delivered_file(storage_path: str) -> bytes:
    data = get_supabase_admin().storage.from_(CV_UPLOAD_BUCKET).download(storage_path)
    if not data:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivered CV file not found.")
    return bytes(data)


def _media_type_for_name(file_name: str | None) -> str:
    if file_name and file_name.lower().endswith(".docx"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return "application/pdf"


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, human_check.CheckNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Check not found")
    if isinstance(exc, human_check.CheckConflict):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))


_CHECK_ERRORS = (human_check.CheckNotFound, human_check.CheckConflict, human_check.CheckInputInvalid)


def _reviewer_name() -> str:
    name = settings.human_check_reviewer_name.strip()
    if not name:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "HUMAN_CHECK_REVIEWER_NAME is not set")
    return name


# ── user ────────────────────────────────────────────────────────────────────


@router.get("/human-checks", response_model=CheckList)
async def list_my_checks(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> CheckList:
    # Their own checks, through their token (DECISIONS OQ2). Every change of a
    # check's state below stays on the service role: the server owns it.
    rows = await run_in_threadpool(_store(db).for_user, principal.id)
    return CheckList(checks=[_out(r) for r in rows])


@router.post("/human-checks/{check_id}/job", response_model=CheckOut)
async def use_check_on_job(
    check_id: str, body: AssignJobIn, principal: Principal = Depends(get_principal)
) -> CheckOut:
    try:
        row = await run_in_threadpool(human_check.assign_job, _store(), principal.id, check_id, body.job_id)
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


@router.post("/human-checks/{check_id}/linkedin", response_model=CheckOut)
async def use_check_on_linkedin(
    check_id: str, body: LinkedInIn, principal: Principal = Depends(get_principal)
) -> CheckOut:
    try:
        row = await run_in_threadpool(
            lambda: human_check.assign_linkedin(
                _store(), principal.id, check_id, linkedin_url=body.linkedin_url, whatsapp=body.whatsapp
            )
        )
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


@router.post("/human-checks/{check_id}/cv-rewrite", response_model=CheckOut)
async def use_check_on_cv_rewrite(
    check_id: str, body: CVRewriteIn, principal: Principal = Depends(get_principal)
) -> CheckOut:
    """Start a full Master CV rewrite + 3-month continuous CV support pass."""
    try:
        row = await run_in_threadpool(
            lambda: human_check.assign_cv_rewrite(
                _store(),
                principal.id,
                check_id,
                target_role=body.target_role,
                brief=body.brief,
                whatsapp=body.whatsapp,
            )
        )
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


@router.post("/human-checks/{check_id}/followup", response_model=CheckOut)
async def request_cv_followup(
    check_id: str, body: FollowupIn, principal: Principal = Depends(get_principal)
) -> CheckOut:
    """Re-queue a delivered CV check for an update within the 3-month quarter."""
    try:
        row = await run_in_threadpool(
            lambda: human_check.request_followup(
                _store(),
                principal.id,
                check_id,
                brief=body.brief,
                target_role=body.target_role,
                whatsapp=body.whatsapp,
            )
        )
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


@router.post("/human-checks/{check_id}/landed", response_model=CheckOut)
async def mark_job_landed(
    check_id: str, principal: Principal = Depends(get_principal)
) -> CheckOut:
    """Buyer marks that they landed a job, closing out the 3-month CV support loop."""
    try:
        row = await run_in_threadpool(human_check.mark_landed, _store(), principal.id, check_id)
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


@router.get("/human-checks/{check_id}/file")
async def download_my_delivered_cv(
    check_id: str,
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> Response:
    """Download the reviewer-uploaded PDF/DOCX for a delivered CV check."""
    row = await run_in_threadpool(_store(db).user_file_by_id, check_id)
    if row is None or str(row.get("user_id")) != principal.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Check not found")
    storage_path = row.get("delivered_file_path")
    if not storage_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No uploaded CV file on this check.")
    file_name = str(row.get("delivered_file_name") or "rewritten-cv.pdf")
    data = await run_in_threadpool(_download_delivered_file, str(storage_path))
    return Response(
        content=data,
        media_type=_media_type_for_name(file_name),
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@router.post("/human-checks/{check_id}/contact", response_model=CheckOut)
async def give_call_number(
    check_id: str, body: ContactIn, principal: Principal = Depends(get_principal)
) -> CheckOut:
    """The WhatsApp number the reviewer books the 30-minute call on (ENG5)."""
    try:
        row = await run_in_threadpool(human_check.set_contact, _store(), principal.id, check_id, body.whatsapp)
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


@router.post("/human-checks/linkedin", response_model=CheckOut, status_code=status.HTTP_201_CREATED)
async def buy_linkedin_check_with_coins(body: LinkedInIn, principal: Principal = Depends(get_principal)) -> CheckOut:
    """5,000 coins. Out of coins answers with the shortfall (InsufficientXPError);
    the client then offers the Apply Pack."""
    try:
        row = await human_check.open_linkedin_with_coins(
            _store(), principal.id, linkedin_url=body.linkedin_url, whatsapp=body.whatsapp
        )
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return _out(row)


# ── reviewer ────────────────────────────────────────────────────────────────


def _stuck_payments(now: datetime) -> list[dict[str, Any]]:
    res = (
        get_supabase_admin()
        .table("billing_payments")
        .select("id, user_id, product, amount_paise, verified_at")
        .eq("grant_pending", True)
        .lt("verified_at", (now - STUCK_AFTER).isoformat())
        .order("verified_at")
        .limit(50)
        .execute()
    )
    return list(res.data or [])


def _with_buyer_email(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = sorted({str(r["user_id"]) for r in rows})
    if not ids:
        return rows
    res = get_supabase_admin().table("user_profiles").select("id, email").in_("id", ids).execute()
    email_of = {str(p["id"]): p.get("email") for p in (res.data or [])}
    return [{**r, "buyer_email": email_of.get(str(r["user_id"]))} for r in rows]


def _with_filing(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A search call (the ₹599 pack, §10.3) is read against the buyer's filing
    intake: the role, the cities and the career pages Myro files on."""
    ids = sorted({str(r["user_id"]) for r in rows if r.get("kind") == "search"})
    if not ids:
        return rows
    res = (
        get_supabase_admin()
        .table("filing_intakes")
        .select("user_id, target_role, cities, portals, consented_at")
        .in_("user_id", ids)
        .execute()
    )
    intake_of = {str(i["user_id"]): i for i in (res.data or [])}
    return [
        {**r, "filing": intake_of.get(str(r["user_id"]))} if r.get("kind") == "search" else r
        for r in rows
    ]


def _for_desk(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _with_filing(_with_buyer_email(rows))


@router.get("/admin/human-checks", dependencies=[Depends(require_admin)])
async def reviewer_queue() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    store = _store()
    queue = await run_in_threadpool(store.open_queue)
    calls = await run_in_threadpool(store.calls_to_close)
    return {
        "checks": await run_in_threadpool(_for_desk, queue),
        "calls": await run_in_threadpool(_for_desk, calls),
        "stuck_payments": await run_in_threadpool(_stuck_payments, now),
    }


@router.post("/admin/human-checks/{check_id}/claim", dependencies=[Depends(require_admin)])
async def reviewer_claim(check_id: str) -> dict[str, Any]:
    """Claim a queued check. A LinkedIn check gets its first draft here, written
    from the user's CV — on the reviewer's tap, never on the payment path."""
    store = _store()
    try:
        row = await run_in_threadpool(human_check.claim, store, check_id, _reviewer_name())
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    if row.get("kind") == "linkedin" and not row.get("draft"):
        draft = await linkedin_draft.draft(str(row["user_id"]))
        if draft is not None:
            row = await run_in_threadpool(human_check.store_draft, store, check_id, draft) or row
        logger.info("metric human_check.linkedin_drafted drafted=%s", draft is not None)
    return row


@router.get("/admin/human-checks/{check_id}/document", dependencies=[Depends(require_admin)])
async def reviewer_document(check_id: str) -> dict[str, Any]:
    """The CV document a CV check reads (either a job's tailored CV or the
    user's Main CV baseline), plus any reviewer-uploaded finished file."""
    row = await run_in_threadpool(_store().by_id, check_id)
    if row is None or row.get("kind") not in ("cv_job", "cv_rewrite"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No CV check with that id")
    repo = CVRepository(get_supabase_admin())
    user_id = str(row["user_id"])
    doc: dict[str, Any] | None = None
    source: str | None = None
    if row.get("kind") == "cv_job" and row.get("job_id"):
        doc = await run_in_threadpool(repo.job_document, user_id, str(row["job_id"]))
        if doc is not None:
            source = "job"
    if doc is None:
        doc = await run_in_threadpool(repo.latest_baseline, user_id)
        if doc is not None:
            source = "baseline"
    if doc is None:
        return {
            "version_id": None,
            "body_text": None,
            "cv_structured": None,
            "source": None,
            "delivered_file_name": row.get("delivered_file_name"),
            "has_delivered_file": bool(row.get("delivered_file_path")),
        }
    return {
        "version_id": doc.get("id"),
        "body_text": doc.get("polished_text") or doc.get("body_text"),
        "cv_structured": doc.get("cv_structured"),
        "source": source,
        "delivered_file_name": row.get("delivered_file_name"),
        "has_delivered_file": bool(row.get("delivered_file_path")),
    }


def _save_reviewer_cv(row: dict[str, Any], structured: dict[str, Any], reviewer_name: str) -> dict[str, Any]:
    """Save the reviewer's rewritten structured CV inside Myro through the
    single CVRepository writer seam."""
    repo = CVRepository(get_supabase_admin())
    user_id = str(row["user_id"])
    kind = row.get("kind")
    if kind == "cv_job" and row.get("job_id"):
        job_id = str(row["job_id"])
        existing_job = repo.job_document(user_id, job_id)
        if existing_job is not None:
            new_body = cv_skill_edit.render_baseline_text(
                structured, previous_body_text=existing_job.get("body_text") or "",
            )
            snapshot_hash = cv_compose.item_id("reviewer_job_edit", repo.next_user_version_number(user_id), new_body)
            return repo.create(
                user_id,
                CVVersionWriteSpec(
                    kind="edited",
                    job_id=job_id,
                    parent_version_id=int(existing_job["id"]),
                    body_text=new_body,
                    cv_structured=structured,
                    polished_text=new_body,
                    title=f"Reviewed by {reviewer_name}",
                    snapshot_hash=snapshot_hash,
                    confidence_label="reviewer-written",
                ),
            )

    previous = repo.latest_baseline(user_id)
    new_body = cv_skill_edit.render_baseline_text(
        structured, previous_body_text=(previous or {}).get("body_text") or "",
    )
    snapshot_hash = cv_compose.item_id("reviewer_master_edit", repo.next_user_version_number(user_id), new_body)
    if previous is not None:
        saved = repo.update_master(
            user_id,
            body_text=new_body,
            cv_structured=structured,
            snapshot_hash=snapshot_hash,
        )
    else:
        saved = repo.create(
            user_id,
            CVVersionWriteSpec(
                kind="baseline_upload",
                job_id=None,
                parent_version_id=None,
                body_text=new_body,
                cv_structured=structured,
                title=f"Master CV · written by {reviewer_name}",
                snapshot_hash=snapshot_hash,
                confidence_label="reviewer-written",
            ),
        )
    baseline_id = int(saved["id"])
    background.enqueue(
        background.LANE_BULK,
        "skill_retag",
        payload={"user_id": user_id, "baseline_id": baseline_id, "new_body_text": new_body},
        correlation_id=str(baseline_id),
    )
    return saved


@router.put("/admin/human-checks/{check_id}/cv", dependencies=[Depends(require_admin)])
async def reviewer_save_cv(check_id: str, body: ReviewerCVSaveIn) -> dict[str, Any]:
    """Edit/write the user's CV directly inside Myro from the reviewer desk."""
    row = await run_in_threadpool(_store().by_id, check_id)
    if row is None or row.get("kind") not in ("cv_job", "cv_rewrite"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No CV check with that id")
    if row.get("status") != "in_review":
        raise HTTPException(status.HTTP_409_CONFLICT, "Claim the check before saving a rewritten CV.")
    reviewer = _reviewer_name()
    saved = await run_in_threadpool(_save_reviewer_cv, row, body.cv_structured.model_dump(), reviewer)
    return {
        "version_id": int(saved["id"]),
        "body_text": saved.get("polished_text") or saved.get("body_text"),
        "cv_structured": saved.get("cv_structured"),
    }


@router.post("/admin/human-checks/{check_id}/file", dependencies=[Depends(require_admin)])
async def reviewer_upload_file(check_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload a finished rewritten CV (PDF or DOCX) written outside Myro."""
    store = _store()
    row = await run_in_threadpool(store.by_id, check_id)
    if row is None or row.get("kind") not in ("cv_job", "cv_rewrite"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No CV check with that id")
    if row.get("status") != "in_review":
        raise HTTPException(status.HTTP_409_CONFLICT, "Claim the check before uploading a CV file.")

    safe_name, content_type, magic = _sanitize_filename(file.filename)
    content = await file.read(_MAX_DELIVERED_FILE_BYTES + 1)
    if not content:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Uploaded file is empty.")
    if len(content) > _MAX_DELIVERED_FILE_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "File must be 10 MB or smaller.")
    if not content.startswith(magic):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "File contents do not match PDF or DOCX.")

    storage_path = f"{row['user_id']}/human-checks/{check_id}/{safe_name}"
    await run_in_threadpool(_upload_delivered_file, storage_path, content, content_type)
    try:
        updated = await run_in_threadpool(
            lambda: human_check.attach_delivered_file(
                store, check_id, storage_path=storage_path, file_name=safe_name
            )
        )
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc
    return {
        "delivered_file_name": updated.get("delivered_file_name"),
        "has_delivered_file": True,
    }


@router.get("/admin/human-checks/{check_id}/file", dependencies=[Depends(require_admin)])
async def reviewer_download_file(check_id: str) -> Response:
    """Preview/download the finished CV file attached to a check."""
    row = await run_in_threadpool(_store().by_id, check_id)
    if row is None or not row.get("delivered_file_path"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No uploaded CV file on this check.")
    file_name = str(row.get("delivered_file_name") or "rewritten-cv.pdf")
    data = await run_in_threadpool(_download_delivered_file, str(row["delivered_file_path"]))
    return Response(
        content=data,
        media_type=_media_type_for_name(file_name),
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


def _assert_reviewed_version(row: dict[str, Any], version_id: int) -> None:
    """A CV check records a CV version owned by THIS user (and for cv_job,
    either this job's CV or their Master CV baseline)."""
    version = CVRepository(get_supabase_admin()).find(version_id, str(row["user_id"]))
    if version is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That CV version does not belong to this user.")
    if row.get("kind") == "cv_job":
        v_job = str(version.get("job_id") or "")
        if v_job and v_job != str(row.get("job_id") or ""):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That version is not this job's CV.")


@router.post("/admin/human-checks/{check_id}/deliver", dependencies=[Depends(require_admin)])
async def reviewer_deliver(check_id: str, body: DeliverIn) -> dict[str, Any]:
    store = _store()
    row = await run_in_threadpool(store.by_id, check_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Check not found")
    if row.get("kind") in ("cv_job", "cv_rewrite") and body.reviewed_cv_version_id is not None:
        await run_in_threadpool(_assert_reviewed_version, row, body.reviewed_cv_version_id)
    try:
        return await run_in_threadpool(
            lambda: human_check.deliver(
                store,
                check_id,
                note=body.note,
                reviewer_name=_reviewer_name(),
                reviewed_cv_version_id=body.reviewed_cv_version_id,
                blocks=body.blocks,
            )
        )
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc


@router.post("/admin/human-checks/{check_id}/close-call", dependencies=[Depends(require_admin)])
async def reviewer_close_call(check_id: str, body: CloseCallIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(lambda: human_check.close_call(_store(), check_id, pasted=body.pasted))
    except _CHECK_ERRORS as exc:
        raise _http(exc) from exc


@router.post("/admin/payments/{payment_row_id}/settle", dependencies=[Depends(require_admin)])
async def reviewer_retry_grant(payment_row_id: str) -> dict[str, Any]:
    """Run Settlement again for a payment whose grant never finished."""
    res = (
        get_supabase_admin()
        .table("billing_payments")
        .select("razorpay_order_id, razorpay_payment_id, grant_pending")
        .eq("id", payment_row_id)
        .maybe_single()
        .execute()
    )
    row = (res.data if res else None) or None
    if row is None or not row.get("razorpay_payment_id"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No paid order with that id")
    arrival = Arrival(
        order_id=str(row["razorpay_order_id"]), payment_id=str(row["razorpay_payment_id"]), source="retry"
    )
    result = await settlement.settle(arrival, store=settlement.SupabaseSettlementStore(), grants=settlement.default_grants())
    return {"outcome": result.outcome}
