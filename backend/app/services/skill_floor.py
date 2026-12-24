"""The one writer of ``job_skills``, and the one queue that feeds it.

The invariant this enforces is the whole reason the module exists:

    No code path may create a job without skills.

Every caller that puts skills on a job goes through :func:`write_skill_floor` —
the extension import path and the queue drain.
One writer means one answer to "what skills does this job need", and one place
to change when that answer's shape changes.

On the read side: the work SET has one definition, in the Skill Floor Queue
(``skill_floor_queue``, CONTEXT.md); the work LIFECYCLE has one owner
(``enrichment_status``, the enrichment pipeline's — Stage A never writes it);
and Stage A owns exactly two queue columns of its own: a lease
(``claimed_at``) and a verdict (``attempted_at``, written only once the
batch's skills have landed). Two readers of one work set is fine; two
definitions of the set, or two writers of one lifecycle column, is what this
module was corrected for.
"""

from __future__ import annotations

import logging
from typing import Any, NamedTuple

from supabase import Client

from app.services import role_function
from app.services.skill_extraction import ExtractedSkill, extract_skills, merge_zones

logger = logging.getLogger(__name__)

# Taxonomy keys are ~40 chars; 100 keeps the PostgREST `.in_()` URL bounded.
# An `.in_()` that grows with the data 400s with an opaque `Bad Request`.
_SKILL_KEY_CHUNK = 100
_FLOOR_PAGE_SIZE = 100  # job_ids are short; 100 keeps the by-id `.in_()` URL small
# Rows per job_skills upsert at most: the body is JSON in a POST, so this
# bounds the request size, not a URL.
_UPSERT_CHUNK = 1000
# Jobs per job_skills upsert at most. A statement costs what its jobs cost:
# `trg_refresh_job_role_family_*` computes `role_family` + `main_skills` and
# updates both `skill_floor_queue` and `jobs` (17+ indexes) inside the same
# statement. 100 jobs crossed 8 s (57014, 52x to 2026-11-30); 25 still crossed
# 8 s 6x on 2026-12-24 under 2-replica drain contention during the #82 R3
# re-floor wave. 10 keeps each statement comfortably sub-second on Micro while
# remaining 10x fewer round trips than one-at-a-time.
_JOBS_PER_WRITE = 10


def _resolve_skills(db: Client, taxonomy_keys: list[str]) -> dict[str, dict[str, Any]]:
    """``taxonomy_key`` → its ``skills`` row (id + what the matcher reads) for the
    keys the taxonomy table knows.

    Unresolved keys are dropped rather than inserted: ``job_skills.skill_id`` is
    a foreign key, so a key with no row is not a partial write, it is a failed
    one that takes the whole batch with it. A preview drops the same keys, so it
    scores exactly the rows a save would write.
    """
    resolved: dict[str, dict[str, Any]] = {}
    unique = list(dict.fromkeys(key for key in taxonomy_keys if key))
    for i in range(0, len(unique), _SKILL_KEY_CHUNK):
        chunk = unique[i:i + _SKILL_KEY_CHUNK]
        rows = (
            db.table("skills")
            .select("id, taxonomy_key, practice_mode, skill_kind")
            .in_("taxonomy_key", chunk)
            .execute()
        ).data or []
        for row in rows:
            key = row.get("taxonomy_key")
            if key and row.get("id") is not None:
                resolved[str(key)] = row
    return resolved


def floor_rows(db: Client, skills: list[ExtractedSkill]) -> list[dict[str, Any]]:
    """The ``job_skills`` rows these skills would become, in the matcher's read
    shape (``job_skills`` JOIN ``skills``) — without writing them.

    The extension's preview scores these with ``job_matcher.overlap``, so the
    number it shows before a save is the number the job carries after it.
    """
    merged = merge_zones(skills)
    resolved = _resolve_skills(db, [skill.taxonomy_key for skill in merged])
    return [
        {
            "is_primary": skill.is_must_have,
            "required_level": skill.required_level,
            "skills": {
                "taxonomy_key": skill.taxonomy_key,
                "practice_mode": resolved[skill.taxonomy_key].get("practice_mode"),
                "skill_kind": resolved[skill.taxonomy_key].get("skill_kind"),
            },
        }
        for skill in merged
        if skill.taxonomy_key in resolved
    ]


STAGE_A = "stage_a"
USER_CONFIRMED = "user_confirmed"
# `jobs.industry` is NOT NULL with this as its default (20260624b).
UNKNOWN_INDUSTRY = "unknown"


def write_skill_floor(
    db: Client,
    job_id: str,
    skills: list[ExtractedSkill],
    *,
    evidence_source: str = STAGE_A,
) -> int:
    """Persist one job's skills. Returns rows written. Never deletes."""
    return write_skill_floors(db, {job_id: skills}, evidence_source=evidence_source)[job_id]


def write_skill_floors(
    db: Client,
    floors: dict[str, list[ExtractedSkill]],
    *,
    evidence_source: str = STAGE_A,
) -> dict[str, int]:
    """Persist many jobs' skills in one resolve and one upsert. Returns rows
    written per job. Never deletes.

    One job at a time was two round trips per job — ~50 jobs a minute against
    this database, so a 14k-job scrape needed four hours and was killed at its
    two-hour timeout (2026-09-30). The rows are the same; only the trips change.

    Upsert, not replace: a caller with a thin result must never be able to
    remove a richer set someone else wrote. That is precisely how
    ``apply_job_enrichment`` destroyed skills before 20260806b — it deleted
    first and inserted an empty set second.

    ``evidence_source`` is not decoration. A deterministic floor row, a
    scraper row and a person's own row are otherwise identical, which would
    leave us unable to mark a match provisional to the user or to measure this
    extractor against anything that would supersede it.
    """
    merged = {job_id: merge_zones(skills) for job_id, skills in floors.items()}
    resolved = _resolve_skills(
        db, [skill.taxonomy_key for skills in merged.values() for skill in skills]
    )
    skill_ids = {key: int(row["id"]) for key, row in resolved.items()}
    rows_by_job: dict[str, list[dict[str, Any]]] = {
        job_id: [
            {
                "job_id": job_id,
                "skill_id": skill_ids[skill.taxonomy_key],
                "is_primary": skill.is_must_have,
                "required_level": skill.required_level,
                "evidence_source": evidence_source,
            }
            for skill in skills
            if skill.taxonomy_key in skill_ids
        ]
        for job_id, skills in merged.items()
    }
    for chunk in _whole_jobs(rows_by_job):
        db.table("job_skills").upsert(chunk, on_conflict="job_id,skill_id").execute()
    return {job_id: len(rows) for job_id, rows in rows_by_job.items()}


def _whole_jobs(rows_by_job: dict[str, list[dict[str, Any]]]) -> list[list[dict[str, Any]]]:
    """Upsert payloads of at most ``_JOBS_PER_WRITE`` jobs and ``_UPSERT_CHUNK``
    rows, never splitting a job: the role-family trigger floors each job in the
    statement that wrote its rows, so a split job would be floored twice."""
    chunks: list[list[dict[str, Any]]] = []
    chunk: list[dict[str, Any]] = []
    jobs = 0
    for rows in rows_by_job.values():
        if not rows:
            continue
        if chunk and (jobs == _JOBS_PER_WRITE or len(chunk) + len(rows) > _UPSERT_CHUNK):
            chunks.append(chunk)
            chunk, jobs = [], 0
        chunk.extend(rows)
        jobs += 1
    if chunk:
        chunks.append(chunk)
    return chunks


class FloorGap(NamedTuple):
    """How much of the corpus is invisible to the matcher, and why.

    ``awaiting_stage_a`` is the one to alarm on: no floor and never attempted
    means the pipeline is not running. ``total`` also counts jobs Stage A has
    tried and legitimately found no taxonomy skill in: not a fault, and not a
    backlog anything drains (most carry no description).
    """

    total: int
    recommendable: int
    awaiting_stage_a: int


def count_awaiting_stage_a(db: Client) -> int:
    """Jobs with no floor that Stage A has never tried: the stall, alone.

    The one number the dead-man reads (the web heartbeat and the daily closer).
    Its cost is the stall's size, not the backlog's: one partial index whose
    predicate is the claim's work set, read index-only — 6.5ms with Stage A
    caught up (2026-12-05).
    """
    return int(db.rpc("count_jobs_awaiting_stage_a", {}).execute().data or 0)


def count_missing_floor(db: Client) -> FloorGap:
    """The floor gap: the stall (never tried) and the jobs Stage A tried and
    found no skill in. Nothing drains the second set (see
    `skill_floor_heartbeat`).

    For the drain CLI's report, never for an alarm: ``total`` and
    ``recommendable`` count every job Stage A tried and found no skill in, and
    that set only grows until listings close (4,827 on 2026-10-03, 14,920 on
    2026-12-05; 9,355 of 13,970 live on 2026-12-11 had no description). Each number reads its own partial index, index-only, so the
    cost is the backlog's index plus whatever the visibility map has not
    caught up on: 1.3s warm on 2026-12-05. Read in one heap scan, it was 7.1s
    cold and hit the server's 8s statement_timeout (57014) on the closer's call
    that morning — the alarm went blind counting rows it never alarms on. A
    drain cannot afford it as its last step either: a 57014 there marked a
    finished drain as crashed (2026-10-01).
    """
    rows = db.rpc("count_jobs_missing_skill_floor", {}).execute().data or []
    row = rows[0] if isinstance(rows, list) and rows else (rows if isinstance(rows, dict) else {})
    return FloorGap(
        total=int(row.get("total") or 0),
        recommendable=int(row.get("recommendable") or 0),
        awaiting_stage_a=int(row.get("awaiting_stage_a") or 0),
    )


def claim_jobs_for_floor(
    db: Client,
    *,
    owner: str | None = None,
    limit: int = _FLOOR_PAGE_SIZE,
) -> list[dict[str, Any]]:
    """Lease the next jobs needing a floor.

    ONE definition of the work set — the Skill Floor Queue's unattempted,
    unfloored rows (``floored`` kept by the trigger that maintains
    ``role_family``) — read with FOR UPDATE SKIP LOCKED so a row is served to
    exactly one worker. Leasing writes the queue, never ``jobs`` (2026-12-09). The claim stamps Stage A's
    OWN lease and nothing else: ``enrichment_status`` belongs to the enrichment
    pipeline, and a pre-processor borrowing it is two owners of one column.

    A lease, not a verdict. The claim used to stamp the attempt itself, so a drain killed mid-batch left its jobs "attempted" with no skills
    — out of the work set for good (96 and 37 of them on 2026-09-30). A lease
    with no verdict is served again after 15 minutes, or at once to its own
    ``owner`` — the drain's own RQ job id, which RQ's retry of it carries —
    and :func:`settle_floor_claims` writes the verdict once the skills are down.

    It deliberately does not derive work from an anti-join over job_skills.
    That was a second, disagreeing answer to the same question, and it fought
    the transport besides — PostgREST truncates every response at 1,000 rows
    without erroring, so a partial work list looked exactly like a finished one.
    """
    return list(
        db.rpc("claim_skill_floor_lease", {"p_limit": limit, "p_owner": owner}).execute().data
        or []
    )


def settle_floor_claims(db: Client, job_ids: list[str], role_functions: list[str | None]) -> None:
    """Record Stage A's verdict on leased jobs whose floor write has landed,
    stamping both `jobs.role_function` and its canonical `jobs.career_band`
    (`career_band_for_role_function`) in one atomic SQL write (#60)."""
    db.rpc(
        "settle_skill_floor_claims", {"p_job_ids": job_ids, "p_role_functions": role_functions}
    ).execute()


def drain_skill_floor_queue(
    db: Client,
    *,
    owner: str | None = None,
    limit: int | None = None,
) -> dict[str, int]:
    """Floor every queued job. Returns counts so a caller can assert movement.

    A job whose text yields nothing is counted separately — that is a real
    answer about the posting, not a failure to hide. So is a job that arrives
    with no industry: its role alone gates its skills (#60), and the scraper
    owns the fix, so the count is logged where it will be seen.
    """
    seen = written = empty = no_industry = 0

    def _counts() -> dict[str, int]:
        if no_industry:
            logger.warning("metric skill_floor.no_industry jobs=%d of=%d", no_industry, seen)
        return {"jobs_seen": seen, "jobs_written": written, "jobs_empty": empty, "jobs_no_industry": no_industry}

    while True:
        batch = claim_jobs_for_floor(db, owner=owner)
        if not batch:
            return _counts()
        # The job's industry and its title's role decide which skill domains
        # it may carry (#60); the lease returns the industry with the text.
        floors = {
            str(job["job_id"]): extract_skills(
                str(job.get("job_title") or ""),
                str(job.get("job_description") or ""),
                industry=job.get("industry"),
            )
            for job in batch
        }
        rows = write_skill_floors(db, floors)
        # The verdict follows the write. Killed before this line, the lease
        # simply expires and the batch is served again.
        settle_floor_claims(
            db,
            [str(job["job_id"]) for job in batch],
            [role_function.for_title(str(job.get("job_title") or "")) for job in batch],
        )
        seen += len(floors)
        no_industry += sum(1 for job in batch if (job.get("industry") or UNKNOWN_INDUSTRY) == UNKNOWN_INDUSTRY)
        written += sum(1 for count in rows.values() if count)
        # Stage A found nothing in the rest. That is Stage A's answer, not the
        # corpus's: these are short summary blurbs naming no skill literally.
        # The job is settled, not terminated; the pile reaches it by its title.
        empty += sum(1 for count in rows.values() if not count)
        logger.info("metric skill_floor.drain_progress seen=%d written=%d empty=%d", seen, written, empty)
        if limit is not None and seen >= limit:
            logger.info("metric skill_floor.drain_stopped_at_limit limit=%d", limit)
            return _counts()
