"""CV Versions repository — single writer seam for the unified cv_versions table.

See CONTEXT.md for the domain vocabulary (CV Version, CV Lineage, Writer Seam).

Every endpoint that creates a CV Version (upload, save playground, polish, edit)
reduces to building a CVVersionWriteSpec and calling .create(spec). This is the
only place that writes to cv_versions.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import Depends, HTTPException, status
from supabase import Client

from app.deps import get_user_db
from app.security.personal_data import contains_redaction_token
from app.services.cv_role_guard import assert_matches_master
from app.services.cv_structured_shape import (
    CONTRACT_KEYS,
    StructuredWriteRejected,
    normalize_structured,
    prepare_structured_for_write,
)
from app.services.job_history import attach_jobs

logger = logging.getLogger("myro.cv_repo")


CVKind = Literal["baseline_upload", "deterministic", "polished", "edited"]


@dataclass
class CVVersionWriteSpec:
    """The single shape through which a CV Version enters the database.

    Invariants enforced by CVVersionsRepository.create:
      - kind ↔ job_id consistency (baseline_upload xor job_id IS NULL)
      - parent ownership (parent.user_id == user_id)
      - baseline-required-on-derivative (every non-baseline write has a baseline)
      - parent_version_id is required on non-baseline writes
    """
    kind:               CVKind
    job_id:             str | None
    parent_version_id:  int | None
    body_text:          str
    cv_structured:      dict[str, Any] = field(default_factory=dict)
    skills_detected:    list[dict[str, Any]] = field(default_factory=list)
    polished_text:      str | None = None
    hidden_items:       list[str] = field(default_factory=list)
    edited_items:       dict[str, str] = field(default_factory=dict)
    title:              str | None = None
    snapshot_hash:      str | None = None
    confidence_label:   str | None = None
    proof_count:        int = 0
    ai_polished:        bool = False
    ai_polish_used_at:  str | None = None
    footer_mark_hidden: bool = True
    section_order:      list[str] | None = None


def _in_company_thread(
    row: dict[str, Any],
    company_name: str | None,
    fallback_job_id: str | None,
) -> bool:
    """A baseline always belongs. A derivative belongs when it is the opened
    job, or when its live company is the thread's company."""
    if row.get("kind") == "baseline_upload" or not row.get("job_id"):
        return True
    if fallback_job_id and row.get("job_id") == fallback_job_id:
        return True
    if not company_name:
        return False
    return str((row.get("jobs") or {}).get("company_name") or "") == company_name


class CVVersionsRepository:
    """Token-scoped repository for cv_versions + adjacent CV-side reads.

    All cv_versions writes go through create(). Reads are split per call site.
    """

    def __init__(self, db: Client) -> None:
        self._db = db

    @property
    def client(self) -> Client:
        return self._db

    # ── cv_versions: reads ────────────────────────────────────────────────────

    def has_tailored(self, user_id: str) -> bool:
        """Has this user tailored a CV? `_validate_kind_job_id` guarantees every
        non-baseline kind carries a job, so any such row is one tailored for a job.
        """
        rows = (
            self._db.table("cv_versions")
            .select("id")
            .eq("user_id", user_id)
            .neq("kind", "baseline_upload")
            .limit(1)
            .execute()
            .data
            or []
        )
        return bool(rows)

    def has_baseline(self, user_id: str) -> bool:
        """Has this user uploaded a CV? One cheap row, no payload."""
        rows = (
            self._db.table("cv_versions")
            .select("id")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .limit(1)
            .execute()
            .data
            or []
        )
        return bool(rows)

    def list_all(self, user_id: str) -> list[dict[str, Any]]:
        """Every CV Version row for the user (baselines + every derivative).

        Used by surfaces that need the full ledger (no jobId on the CV page).
        Ordered by user_version_number DESC (newest first).
        """
        result = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .order("user_version_number", desc=True)
            .execute()
        )
        rows = [self._normalized(r) for r in (result.data or [])]
        return attach_jobs(rows, self._db, "job_title, company_name")

    def list_thread_for_job(self, user_id: str, job_id: str) -> list[dict[str, Any]]:
        """Baselines + the Company CV Thread for `job_id`'s company.

        Convenience wrapper for surfaces that have a job_id but not a company_name —
        resolves the company first, then delegates to list_thread.
        """
        company_name = self._company_name_for_job(job_id)
        return self.list_thread(user_id, company_name, fallback_job_id=job_id)

    def list_thread(
        self,
        user_id: str,
        company_name: str | None,
        *,
        fallback_job_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Baselines + the Company CV Thread for `company_name`.

        When `company_name` is None (or the company has no jobs the caller can read),
        we fall back to scoping by `fallback_job_id` alone — covers manually-imported
        jobs whose company_name has been stripped or whose `jobs` row isn't visible.

        Ordered by user_version_number DESC (newest first).

        The thread used to be "every job id at this company, then the versions
        whose job_id is in that list". Infosys external ids
        (`INFSYS-EXTERNAL-247996`, 2026-10-05) made that `in_` a URL PostgREST
        answered with a non-JSON "Bad Request", and GET /cv/versions 500'd
        eight times in twenty seconds. A person has a handful of versions;
        the company has thousands of jobs. Read the person's rows and keep
        the company.
        """
        baselines = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .execute()
        ).data or []
        variants = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .neq("kind", "baseline_upload")
            .execute()
        ).data or []
        rows = attach_jobs(
            [self._normalized(r) for r in (*baselines, *variants)],
            self._db, "job_title, company_name",
        )
        kept = [row for row in rows if _in_company_thread(row, company_name, fallback_job_id)]
        return sorted(
            kept,
            key=lambda row: int(row.get("user_version_number") or 0),
            reverse=True,
        )

    def latest_for_thread(
        self,
        user_id: str,
        company_name: str | None,
        *,
        fallback_job_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Canonical CV at a company — highest user_version_number, kind-agnostic.

        Excludes baselines. Returns None if the thread is empty.
        See CONTEXT.md ("Company CV Thread") for the rule.

        Same rule as list_thread: the person's versions, not every job id at
        the company. One `in_` of a thousand Infosys ids 500'd the read.
        """
        if company_name:
            return self.latest_for_thread_batch(user_id, [company_name]).get(company_name)
        if not fallback_job_id:
            return None
        result = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .eq("job_id", fallback_job_id)
            .neq("kind", "baseline_upload")
            .order("user_version_number", desc=True)
            .limit(1)
            .execute()
        )
        row = (result.data or [None])[0]
        if not row:
            return None
        row = self._normalized(row)
        attach_jobs([row], self._db, "job_title, company_name")
        return row

    def job_document(self, user_id: str, job_id: str) -> dict[str, Any] | None:
        """THE document for this job (ADR-0025) — one document per job.

        The newest row carrying this ``job_id``, of ANY kind. Newest revision is
        the document, the way a shared doc works: whatever last wrote to this
        job's paper IS this job's paper, and every writer seeds from it.

        It used to filter ``kind='deterministic'`` and was named for the weave's
        own draft. That made a polished or edited tailored CV invisible: the next
        Keep/Take patched the pre-polish row and the polish was orphaned. A
        master CV has no ``job_id``, so a baseline can never surface here.

        No ``attach_jobs`` hydration: callers that need the job row already hold
        it, and every Keep/Take paid for that second query on a click the user
        is waiting on.
        """
        result = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .eq("job_id", job_id)
            .order("user_version_number", desc=True)
            .limit(1)
            .execute()
        )
        row = (result.data or [None])[0]
        return self._normalized(row) if row else None

    def structured_for_jobs(
        self, user_id: str, job_ids: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Newest cv_structured per job. One read, chunked for the URL cap."""
        ids = [job_id for job_id in dict.fromkeys(job_ids) if job_id]
        best: dict[str, tuple[int, dict[str, Any]]] = {}
        for start in range(0, len(ids), 40):
            chunk = ids[start:start + 40]
            result = (
                self._db.table("cv_versions")
                .select("job_id, user_version_number, cv_structured")
                .eq("user_id", user_id)
                .in_("job_id", chunk)
                .execute()
            )
            for row in result.data or []:
                job_id = str(row.get("job_id") or "")
                structured = row.get("cv_structured")
                if not job_id or not isinstance(structured, dict):
                    continue
                try:
                    version = int(row.get("user_version_number") or 0)
                except (TypeError, ValueError):
                    version = 0
                previous = best.get(job_id)
                if previous is None or version >= previous[0]:
                    best[job_id] = (version, structured)
        return {job_id: structured for job_id, (_version, structured) in best.items()}

    def latest_for_thread_batch(
        self,
        user_id: str,
        company_names: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Batched variant of latest_for_thread — one query for N companies.

        Used by the tracker to attach a `cv_badge` to each application row without
        an N+1 fetch. Returns a {company_name: row} map; companies with no thread
        are absent from the map.
        """
        unique = sorted({c for c in company_names if c})
        if not unique:
            return {}

        rows = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .neq("kind", "baseline_upload")
            .order("user_version_number", desc=True)
            .execute()
        ).data or []
        rows = [self._normalized(r) for r in rows]
        attach_jobs(rows, self._db, "job_title, company_name")

        latest_per_company: dict[str, dict[str, Any]] = {}
        for row in rows:
            company = (row.get("jobs") or {}).get("company_name")
            if company not in unique or company in latest_per_company:
                continue
            latest_per_company[company] = row
        return latest_per_company

    def latest_for_jobs(
        self, user_id: str, job_ids: list[str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """{job_id: latest tailored cv_versions row} — JOB-level, not company.

        Tailored means the CV says something the Main CV it came from does not.
        A row alone is not that: until 2026-11-17 opening the tailor page wrote
        one, and on 2026-12-25 47 of real people's 64 job CVs were still exact
        copies of their Main CV. Each showed "Tailored" and hid the Tailor button.

        The Collection Record's `tailored` stage asks "is there a CV for THIS
        job". `latest_for_thread_batch` answers a different question — "is there
        a CV for this COMPANY" (the Company CV Thread) — and the tracker was
        using it as if the two were the same. 64% of prod application rows share
        a user+company with another row, and 23 of them across 4 users rendered
        "Tailored ✓" for a CV written for a different job, hiding the Tailor
        button on work the user had never done.

        `job_ids` scopes the read to those jobs (the extension's page lookup asks
        about one posting, not the whole history).
        """
        if job_ids is not None and not job_ids:
            return {}
        query = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .neq("kind", "baseline_upload")
        )
        query = query.in_("job_id", job_ids) if job_ids is not None else query.not_.is_("job_id", "null")
        rows = (query.order("user_version_number", desc=True).execute()).data or []
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            job_id = str(row.get("job_id") or "")
            if not job_id or job_id in latest:
                continue
            latest[job_id] = self._normalized(row)
        copies = self._untouched_copies(user_id, list(latest.values()))
        return {job_id: row for job_id, row in latest.items() if row["id"] not in copies}

    def _untouched_copies(self, user_id: str, rows: list[dict[str, Any]]) -> set[Any]:
        """Ids of job CVs that are still the Main CV they were copied from, word
        for word and with nothing hidden, edited or moved. A row whose Main CV
        cannot be read is not called a copy."""
        plain = [
            row for row in rows
            if row.get("baseline_version_id")
            and row.get("cv_structured")
            and not any(row.get(key) for key in ("hidden_items", "edited_items", "polished_text", "section_order"))
        ]
        if not plain:
            return set()
        mains = (
            self._db.table("cv_versions")
            .select("id, cv_structured")
            .eq("user_id", user_id)
            .in_("id", sorted({row["baseline_version_id"] for row in plain}))
            .execute()
        ).data or []
        # Both sides tidied the same way, or two equal CVs read as different.
        said = {main["id"]: self._normalized(main).get("cv_structured") for main in mains}
        return {row["id"] for row in plain if said.get(row["baseline_version_id"]) == row["cv_structured"]}

    def _company_name_for_job(self, job_id: str) -> str | None:
        target = (
            self._db.table("jobs")
            .select("company_name")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        )
        return (target.data or [{}])[0].get("company_name")

    def latest_baseline(self, user_id: str) -> dict[str, Any] | None:
        result = (
            self._db.table("cv_versions")
            .select("*")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return self._normalized(result.data[0]) if result.data else None

    @staticmethod
    def _normalized(row: dict[str, Any]) -> dict[str, Any]:
        """Hand out `cv_structured` in the full contract shape, always.

        The write seams below refuse a partial payload, but they are not the only
        way a row is written: the incident that motivated this was an offline
        repair script talking to the table directly, and migrations and admin
        updates can do the same. A guarantee that only holds for callers who went
        through the repository is not a guarantee — so the shape is settled here,
        on the way out, where every reader is downstream of it.

        `{}` stays `{}`. Absent is a real state (the read path rebuilds it from
        `body_text`); inventing a hollow CV would hide that. Readers asking "does
        this user have a usable CV?" want `cv_structured_shape.has_content`, not
        truthiness — normalization makes every present payload truthy.
        """
        if not row:
            return row
        stored = row.get("cv_structured")
        if not stored:
            return row
        normalized = normalize_structured(stored)
        if normalized is None or normalized == stored:
            return row
        if stored.keys() != CONTRACT_KEYS:
            logger.warning(
                "metric cv.structured_shape_normalized version_id=%s stored_keys=%d",
                row.get("id"), len(stored),
            )
        return {**row, "cv_structured": normalized}

    # ── Experience Reservoir (v2) — cv_points ─────────────────────────────────

    def append_phrasing(
        self,
        user_id: str,
        old_text: str,
        new_text: str,
        source: str = "restructure",
        *,
        canonical: bool = True,
    ) -> bool:
        """Dual-write (v2): when a rewrite is accepted onto the master, mirror it into
        the reservoir as a NEW canonical phrasing of the existing point, demoting the
        prior canonical to an alternate (nothing lost — that is the whole reservoir
        idea). Best-effort: no-op when the phrasing is unchanged or the point isn't in
        the reservoir (un-backfilled user → the inventory is live-derived from the
        master, which already holds new_text). Returns True if it appended.

        ``canonical=False`` is the job-draft mirror: the user reworded this line for
        ONE job, so the master's wording must not move. The new text still enters the
        reservoir — as an alternate phrasing — because a reword often carries real new
        material the user just remembered, and the inventory is where that survives.

        The point is found by its TEXT, and the new phrasing inherits the anchor the
        found row already carries. Callers used to pass an anchor too, and both of
        them built a POSITIONAL one (``experience:3``) that had to match exactly or
        the write silently did nothing. Only the frozen 2026-06 backfill is anchored
        that way; the live reservoir writes ``story:{id}``. The result was measurable:
        `source="tailor"` had written ZERO rows in the life of the feature, and
        `source="restructure"` stopped at 28 rows on 2026-07-12, the day the last
        positional row was current. A caller that must guess a key to be heard will
        eventually guess wrong and never be told."""
        new_text = (new_text or "").strip()
        if not new_text or new_text == (old_text or "").strip():
            return False
        found = (
            self._db.table("cv_points")
            .select("id, point_key, section, ordering, role_anchor")
            .eq("user_id", user_id)
            .eq("text", old_text)
            .eq("is_canonical", True)
            .eq("status", "active")
            .limit(1)
            .execute()
        )
        if not found.data:
            return False
        row = found.data[0]
        self._db.table("cv_points").insert({
            "user_id": user_id,
            "point_key": row["point_key"],
            # The found point's own anchor, whatever shape it is — never one the
            # caller guessed.
            "role_anchor": row.get("role_anchor"),
            "section": row["section"],
            "text": new_text,
            "source": source,
            "is_canonical": canonical,
            "ordering": row.get("ordering") or 0,
            "status": "active",
        }).execute()
        if canonical:
            self._db.table("cv_points").update({"is_canonical": False}).eq("id", row["id"]).execute()
        return True

    def find(self, version_id: int, user_id: str) -> dict[str, Any] | None:
        """Token-scoped find — RLS also protects, but we filter user_id defensively."""
        result = (
            self._db.table("cv_versions")
            .select("*")
            .eq("id", version_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        return self._normalized(result.data[0]) if result.data else None

    def find_by_content_hash(
        self, user_id: str, content_hash: str
    ) -> dict[str, Any] | None:
        """Look up a prior baseline by content hash (used by upload short-circuit)."""
        result = (
            self._db.table("cv_versions")
            .select("id, body_text, cv_structured, skills_detected, skills_confirmed_at")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .eq("snapshot_hash", content_hash)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return self._normalized(result.data[0]) if result.data else None

    def next_user_version_number(self, user_id: str) -> int:
        result = (
            self._db.table("cv_versions")
            .select("user_version_number")
            .eq("user_id", user_id)
            .order("user_version_number", desc=True)
            .limit(1)
            .execute()
        )
        if not result.data:
            return 1
        return int(result.data[0].get("user_version_number") or 0) + 1

    def set_footer_mark(
        self, version_id: int, user_id: str, hidden: bool
    ) -> dict[str, Any]:
        """Toggle the Myro footer mark on a single CV Version (certified ⇄ not).

        user_id filter is defensive — RLS also scopes. Raises 404 if the version
        is not the caller's.
        """
        result = (
            self._db.table("cv_versions")
            .update({"footer_mark_hidden": hidden})
            .eq("id", version_id)
            .eq("user_id", user_id)
            .execute()
        )
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="CV version not found.",
            )
        return result.data[0]

    def update_structured(self, version_id: int, cv_structured: dict[str, Any]) -> None:
        """Lazy backfill — fills cv_structured on a baseline row that was migrated
        from legacy data without one. Repository-level setter, not a general update.
        """
        self._reject_redaction_tokens(cv_structured)
        cv_structured = self._prepare_structured(
            cv_structured, seam="cv_versions.update_structured", allow_empty=False,
        )
        self._db.table("cv_versions").update(
            {"cv_structured": cv_structured}
        ).eq("id", version_id).execute()

    def _with_taxonomy_keys(self, skill_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The evidence rule names a skill. The confirm payload only has ids."""
        missing = [
            int(row["skill_id"])
            for row in skill_rows
            if row.get("skill_id") is not None and not str(row.get("taxonomy_key") or "").strip()
        ]
        if not missing:
            return skill_rows
        found = (
            self._db.table("skills")
            .select("id, taxonomy_key")
            .in_("id", missing)
            .execute()
        )
        by_id = {
            int(row["id"]): str(row.get("taxonomy_key") or "")
            for row in (found.data or [])
            if row.get("id") is not None
        }
        return [
            {
                **row,
                "taxonomy_key": str(row.get("taxonomy_key") or "") or by_id.get(int(row["skill_id"]), ""),
            }
            if row.get("skill_id") is not None
            else row
            for row in skill_rows
        ]

    def confirm_skills(
        self,
        user_id: str,
        baseline_version_id: int,
        skill_rows: list[dict[str, Any]],
        overrides: list[dict[str, Any]],
        baseline_body_text: str,
    ) -> str:
        """Atomically publish one baseline's reviewed skills as user truth.

        ``confirm_cv_skills`` inserts whatever rows it is given. The evidence
        rule runs here, before that insert, so the SQL writer cannot publish
        a receipt that does not name its skill. The caller already holds the
        baseline it is confirming, so its text is passed in, not read again.
        """
        from app.services.cv_skill_evidence import rows_for_user_skills_write

        skill_rows = rows_for_user_skills_write(
            self._with_taxonomy_keys(skill_rows),
            baseline_body_text,
        )
        result = self._db.rpc(
            "confirm_cv_skills",
            {
                "p_user_id": user_id,
                "p_baseline_version_id": baseline_version_id,
                "p_skill_rows": skill_rows,
                "p_overrides": overrides,
            },
        ).execute()
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not confirm CV skills.",
            )
        return str(result.data)

    def get_skill_override(
        self, user_id: str, baseline_version_id: int, skill_id: int
    ) -> dict[str, Any] | None:
        result = (
            self._db.table("cv_skill_overrides")
            .select("action, evidence_text, source_location")
            .eq("user_id", user_id)
            .eq("baseline_version_id", baseline_version_id)
            .eq("skill_id", skill_id)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return rows[0] if rows else None

    def list_skill_exclusions(self, user_id: str) -> list[dict[str, Any]]:
        """Every skill this user ruled out, on any baseline, with its catalog entry."""
        result = (
            self._db.table("cv_skill_overrides")
            .select(
                "baseline_version_id, evidence_text, source_location, "
                "skills(taxonomy_key, display_name, description)"
            )
            .eq("user_id", user_id)
            .eq("action", "exclude")
            .execute()
        )
        return result.data or []

    def baseline_skill_signals(self, user_id: str) -> dict[str, Any] | None:
        """The latest baseline's id and skill signals, without its document."""
        result = (
            self._db.table("cv_versions")
            .select("id, skills_detected")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return result.data[0] if result.data else None

    def upsert_skill_override(
        self,
        user_id: str,
        baseline_version_id: int,
        skill_id: int,
        action: str,
        evidence_text: str,
        source_location: dict[str, Any] | None = None,
    ) -> None:
        """Record one standing skill correction against a baseline.

        Kept as its own row rather than folded into ``confirm_skills`` because a
        correction made months later must not replay the whole publication — that
        path DELETEs and reinserts every cv-sourced skill.
        """
        self._db.table("cv_skill_overrides").upsert(
            {
                "user_id": user_id,
                "baseline_version_id": baseline_version_id,
                "skill_id": skill_id,
                "action": action,
                "evidence_text": evidence_text,
                "source_location": source_location or {},
            },
            on_conflict="user_id,baseline_version_id,skill_id",
        ).execute()

    def delete_skill_override(
        self, user_id: str, baseline_version_id: int, skill_id: int
    ) -> None:
        self._db.table("cv_skill_overrides").delete().eq("user_id", user_id).eq(
            "baseline_version_id", baseline_version_id
        ).eq("skill_id", skill_id).execute()

    def update_hidden_items(
        self,
        version_id: int,
        user_id: str,
        hidden_items: list[str],
        body_text: str,
        *,
        section_order: list[str] | None = None,
    ) -> dict[str, Any]:
        """Auto-save the playground projection in place on a job's deterministic
        working draft. Scoped to kind="deterministic" so submitted / edited /
        polished snapshots stay immutable (CVJT1). 404 if it isn't the caller's
        editable draft. user_id filter is defensive — RLS also scopes.
        """
        payload: dict[str, Any] = {"hidden_items": hidden_items, "body_text": body_text}
        if section_order is not None:
            payload["section_order"] = section_order
        result = (
            self._db.table("cv_versions")
            .update(payload)
            .eq("id", version_id)
            .eq("user_id", user_id)
            .eq("kind", "deterministic")
            .execute()
        )
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Editable CV draft not found.",
            )
        return result.data[0]

    def update_job_draft(
        self,
        version_id: int,
        user_id: str,
        *,
        cv_structured: dict[str, Any],
        body_text: str,
        title: str | None = None,
        hidden_items: list[str] | None = None,
        section_order: list[str] | None = None,
    ) -> dict[str, Any]:
        """Patch this job's document in place — a write to a job's paper is a
        Google Docs save, not a new version row (ADR-0025).

        Scoped by ``job_id is not null`` rather than by kind: the document is
        whatever kind last wrote to it, and a polished tailored CV must stay
        patchable. A master CV has no ``job_id`` and so can never be reached.
        """
        self._reject_redaction_tokens(cv_structured, body_text)
        cv_structured = self._prepare_structured(
            cv_structured, seam="cv_versions.update_job_draft", allow_empty=False,
        )
        self._reject_fabricated_roles(user_id, cv_structured, version_id=version_id)
        payload: dict[str, Any] = {"cv_structured": cv_structured, "body_text": body_text}
        if title is not None:
            payload["title"] = title
        if hidden_items is not None:
            payload["hidden_items"] = hidden_items
        if section_order is not None:
            payload["section_order"] = section_order
        result = (
            self._db.table("cv_versions")
            .update(payload)
            .eq("id", version_id)
            .eq("user_id", user_id)
            .not_.is_("job_id", "null")
            .execute()
        )
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Editable CV draft not found.",
            )
        return result.data[0]

    def set_master_hidden_items(
        self, user_id: str, hidden_items: list[str]
    ) -> dict[str, Any]:
        """Set the living master's shape (which bullets it shows) — the Delta-4
        promote path: the CV a user just applied with becomes their living master
        (project_living_cv_delta4). Only hidden_items changes; the master's
        immutable body_text / cv_structured content is untouched (a hidden bullet
        is kept-but-hidden, so it's reversible and never globally deleted).

        Scoped to the latest baseline_upload so no history row is rewritten. 404
        if the user has no baseline yet.
        """
        master = self.latest_baseline(user_id)
        if master is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Upload a baseline CV first.",
            )
        result = (
            self._db.table("cv_versions")
            .update({"hidden_items": hidden_items})
            .eq("id", int(master["id"]))
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .execute()
        )
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not update your Main CV.",
            )
        return result.data[0]

    # ── living-master autosave (PR-3) ─────────────────────────────────────────
    # "Master" ≡ latest_baseline. Autosave MUTATES it in place instead of
    # appending a new baseline_upload row (the pile the living-master grill
    # called the bug), snapshotting the prior content into cv_master_revisions
    # first so nothing is ever lost. Migration 20260603_cv_master_revisions.

    def _next_master_revision_number(self, master_version_id: int) -> int:
        result = (
            self._db.table("cv_master_revisions")
            .select("revision_number")
            .eq("master_version_id", master_version_id)
            .order("revision_number", desc=True)
            .limit(1)
            .execute()
        )
        if not result.data:
            return 1
        return int(result.data[0].get("revision_number") or 0) + 1

    def list_master_revisions(self, user_id: str, limit: int = 60) -> list[dict[str, Any]]:
        master = self.latest_baseline(user_id)
        if master is None:
            return []
        result = (
            self._db.table("cv_master_revisions")
            .select("id, master_version_id, revision_number, body_text, cv_structured, snapshot_hash, created_at")
            .eq("user_id", user_id)
            .eq("master_version_id", master["id"])
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return result.data or []

    def find_master_revision(self, revision_id: int, user_id: str) -> dict[str, Any] | None:
        result = (
            self._db.table("cv_master_revisions")
            .select("id, master_version_id, revision_number, body_text, cv_structured, snapshot_hash, created_at")
            .eq("id", revision_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        return self._normalized(result.data[0]) if result.data else None

    def update_master(
        self,
        user_id: str,
        *,
        body_text: str,
        cv_structured: dict[str, Any],
        snapshot_hash: str | None = None,
        hidden_items: list[str] | None = None,
    ) -> dict[str, Any]:
        """Non-destructive autosave of the user's Main CV (master ≡ latest_baseline).

        1. Snapshot the CURRENT master content into cv_master_revisions.
        2. Mutate the master row in place; reset recompute_finished_at so the
           score-ring shimmer reflects the pending async re-tag (SE4/SE17).

        Returns the updated master row. Raises 404 if no baseline exists yet.
        """
        self._reject_redaction_tokens(cv_structured, body_text)
        cv_structured = self._prepare_structured(
            cv_structured, seam="cv_versions.update_master", allow_empty=False,
        )

        master = self.latest_baseline(user_id)
        if master is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Upload a baseline CV first.",
            )
        master_id = int(master["id"])

        # 1. Preserve the prior state before overwriting (append-only history).
        self._db.table("cv_master_revisions").insert({
            "user_id":           user_id,
            "master_version_id": master_id,
            "revision_number":   self._next_master_revision_number(master_id),
            "body_text":         master.get("body_text") or "",
            "cv_structured":     master.get("cv_structured") or {},
            "snapshot_hash":     master.get("snapshot_hash"),
        }).execute()

        # 2. Mutate the master. user_id filter is defensive (RLS also scopes).
        patch: dict[str, Any] = {
            "body_text":             body_text,
            "cv_structured":         cv_structured,
            "snapshot_hash":         snapshot_hash,
            "confidence_label":      "user-edited",
            "recompute_finished_at": None,
        }
        # Restore also carries the applied shape (Delta-4); a plain autosave leaves
        # hidden_items untouched.
        if hidden_items is not None:
            patch["hidden_items"] = hidden_items
        result = (
            self._db.table("cv_versions")
            .update(patch)
            .eq("id", master_id)
            .eq("user_id", user_id)
            .execute()
        )
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not save your CV.",
            )
        return result.data[0]

    # ── cv_versions: the writer seam ──────────────────────────────────────────

    def create(self, user_id: str, spec: CVVersionWriteSpec) -> dict[str, Any]:
        """The single seam through which CV Versions enter the database.

        Computes user_version_number, propagates baseline_version_id from parent,
        and enforces every invariant defined on CVVersionWriteSpec.
        """
        self._validate_kind_job_id(spec)
        self._reject_redaction_tokens(spec.cv_structured, spec.body_text, spec.polished_text)
        # A new upload stores its text first; its layout is a later write. Every
        # other row (a tailored copy, a polish, an edit) must carry a CV.
        structured = self._prepare_structured(
            spec.cv_structured, seam="cv_versions.create",
            allow_empty=spec.kind == "baseline_upload",
        )

        parent_row: dict[str, Any] | None = None
        baseline_version_id: int | None = None

        if spec.kind == "baseline_upload":
            # Baselines have no parent; their baseline_version_id stays NULL.
            if spec.parent_version_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="baseline_upload versions cannot have a parent.",
                )
        else:
            if spec.parent_version_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Derivative versions require a parent_version_id.",
                )
            parent_row = self.find(spec.parent_version_id, user_id)
            if not parent_row:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Parent version not found.",
                )
            # Propagate baseline anchor: parent's anchor if it has one (parent is itself a
            # derivative), otherwise parent.id (parent IS the baseline).
            baseline_version_id = parent_row.get("baseline_version_id") or parent_row["id"]
            if baseline_version_id is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot create a derivative against an orphan parent (no baseline anchor).",
                )
            if spec.job_id:
                self._reject_fabricated_roles(
                    user_id, structured,
                    baseline_version_id=int(baseline_version_id),
                    parent_row=parent_row,
                )

        next_n = self.next_user_version_number(user_id)
        payload: dict[str, Any] = {
            "user_id":             user_id,
            "job_id":              spec.job_id,
            "kind":                spec.kind,
            "user_version_number": next_n,
            "parent_version_id":   spec.parent_version_id,
            "baseline_version_id": baseline_version_id,
            "title":               spec.title,
            "cv_structured":       structured,
            "skills_detected":     spec.skills_detected,
            "body_text":           spec.body_text,
            "polished_text":       spec.polished_text,
            "hidden_items":        spec.hidden_items,
            "edited_items":        spec.edited_items,
            "snapshot_hash":       spec.snapshot_hash,
            "confidence_label":    spec.confidence_label,
            "proof_count":         spec.proof_count,
            "ai_polished":         spec.ai_polished,
            "ai_polish_used_at":   spec.ai_polish_used_at,
            "footer_mark_hidden":  spec.footer_mark_hidden,
        }
        if spec.section_order is not None:
            payload["section_order"] = spec.section_order
        result = self._db.table("cv_versions").insert(payload).execute()
        if not result.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not persist CV version.",
            )
        return result.data[0]

    @staticmethod
    def _reject_redaction_tokens(*values: Any) -> None:
        """A `[REDACTED_*]` marker is what an AI provider sees, never what Myro
        stores. One reaching this seam means a prompt's output was written back
        as if it were the user's own content — the defect that printed
        `[REDACTED_CV_HEADER]` where a user's name belongs, on a CV they sent to
        employers. Fail loudly here rather than ship the artifact.
        """
        if any(contains_redaction_token(value) for value in values):
            logger.error("metric cv.redaction_token_blocked seam=cv_versions.create")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not save your CV.",
            )

    @staticmethod
    def _prepare_structured(cv_structured: Any, *, seam: str, allow_empty: bool) -> dict[str, Any]:
        """A stored `cv_structured` is absent or a complete CV. Never half, never empty.

        The rule lives in `cv_structured_shape.prepare_structured_for_write`;
        this maps its refusals onto the request.

        - `partial` is a writer bug. That is how `{"contact": {...}}` rows
          reached production: a repair script filled one key on rows whose
          payload was NULL. It stays a 500.
        - `empty_content` is a write that would replace a CV with nothing — a
          job document seeded from a baseline whose layout never arrived (12 such
          rows on prod, 2026-12-19), or an edit that cleared every section. The
          person can act on it, so it is a 409 that says what to do.

        The read side of the same rule is pinned in
        `tests/test_cv_structured_read_never_fails.py`.
        """
        try:
            return prepare_structured_for_write(cv_structured, allow_empty=allow_empty)
        except StructuredWriteRejected as rejected:
            if rejected.reason == "empty_content":
                logger.warning("metric cv.empty_structured_blocked seam=%s", seam)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Your CV is still being formatted. Try again in a moment, or upload it again.",
                ) from rejected
            logger.error(
                "metric cv.partial_structured_blocked seam=%s missing=%s",
                seam, ",".join(rejected.missing),
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not save your CV.",
            ) from rejected

    def _reject_fabricated_roles(
        self,
        user_id: str,
        cv_structured: dict[str, Any],
        *,
        version_id: int | None = None,
        baseline_version_id: int | None = None,
        parent_row: dict[str, Any] | None = None,
    ) -> None:
        """A job document's employers and titles come from the master, dates included."""
        if baseline_version_id is None and version_id is not None:
            existing = self.find(version_id, user_id)
            if not existing or not existing.get("job_id"):
                return
            anchor = existing.get("baseline_version_id")
            baseline_version_id = int(anchor) if anchor else None
            parent_row = None
        master = parent_row if (
            parent_row is not None
            and baseline_version_id is not None
            and int(parent_row.get("id") or 0) == int(baseline_version_id)
        ) else None
        if master is None and baseline_version_id is not None:
            master = self.find(baseline_version_id, user_id)
        if master is None:
            master = self.latest_baseline(user_id)
        assert_matches_master((master or {}).get("cv_structured") or {}, cv_structured)

    @staticmethod
    def _validate_kind_job_id(spec: CVVersionWriteSpec) -> None:
        if spec.kind == "baseline_upload":
            if spec.job_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="baseline_upload versions must have job_id = null.",
                )
        else:
            if not spec.job_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{spec.kind} versions require a job_id.",
                )

    # ── evidence summary reads (unchanged) ────────────────────────────────────

    def count_user_skills(self, user_id: str) -> int:
        result = (
            self._db.table("user_skills")
            .select("id")
            .eq("user_id", user_id)
            .execute()
        )
        return len(result.data or [])

    def get_current_score(self, user_id: str) -> float | None:
        result = (
            self._db.table("mirror_scores")
            .select("total_score")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
        if result and result.data:
            return result.data.get("total_score")
        return None


# Backwards-compatible alias — callers across the codebase still type-hint
# CVRepository. New code should use CVVersionsRepository directly.
CVRepository = CVVersionsRepository


def get_token_cv_repository(db: Client = Depends(get_user_db)) -> CVVersionsRepository:
    return CVVersionsRepository(db)
