"""career_reservoir — the Career Story Reservoir facade.

One deep module owning the dump → profile pipeline:

  ingest   an inflow entry (cv_dump_entries row: uploaded CV text, LinkedIn
           render, pasted notes) → story_extractor → reconciled roles +
           STAR stories + one canonical pointer each (cv_points, story-linked).
  profile  the comprehensive career profile view: roles → stories → pointers,
           with metrics/skills/narrative — the "Myro understands my CV" surface.

Policy (Shivam, 2026-07-11): bulk-dump extraction AUTO-ACCEPTS into the
reservoir; the user curates after (archive-not-delete). Whether a new story is
an achievement the reservoir already holds is decided in ONE place for every
inflow source — `story_identity`, which runs straight after each ingest.

Runs on the durable Work Lane (ADR-0008): `story_ingest` is idempotent on its
entry id (processed_at guard) — at-least-once delivery is safe. Provider/budget
failure raises TransientJobError so RQ retries; the entry stays pending and is
visible as such in the toggle's progress line.
"""
from __future__ import annotations

import json
import logging
import math
import uuid
from typing import Any

from app.services import story_extractor, story_questions
from app.services.background import LANE_FAST, TransientJobError, enqueue, handler

logger = logging.getLogger("myro.career_reservoir")

JOB_TYPE_INGEST = "story_ingest"
# The CV a user uploads at step 1 of the loop. Its own source label because the
# foreign-document guard must not run on it — see `_ingest_entry`.
ONBOARDING_CV_SOURCE = "onboarding_cv"
# The same document, reached a different way: a user who uploaded before the
# bridge existed, brought forward when they next open their CV (`forward_pass`).
BASELINE_BANK_SOURCE = "baseline_bank"
# Inflows that ARE the user's own uploaded CV, by construction. The
# foreign-document guard must not run on these — at upload time the baseline's
# `cv_structured` is still null, so the guard judges on the profile name alone
# and one token mismatch reads as `foreign`. A bulk dump can carry someone
# else's CV; the document we ourselves stored for this user cannot.
OWN_CV_SOURCES = frozenset({ONBOARDING_CV_SOURCE, BASELINE_BANK_SOURCE})


# ── pure helpers ─────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def _dates_match(a: str, b: str) -> bool:
    """Same-period signal: date labels with identical word tokens after stripping
    dash/en-dash punctuation ('July 2024 - April 2025' == 'July 2024 – April 2025')."""
    def tokens(label: str) -> list[str]:
        return [t for t in _norm(label).replace("–", " ").replace("-", " ").split() if t]

    ta, tb = tokens(a), tokens(b)
    return bool(ta) and ta == tb


def reconcile_role(extracted: dict[str, Any], existing: list[dict[str, Any]]) -> str | None:
    """Match an extracted role to an existing career_roles row (same company AND
    ~same title, or same company for single-word titles). A second, date-gated
    pass catches CROSS-SLOT extractions — one CV lists a team as the company,
    another as the title — merging only when the date labels are identical.
    None → mint a new role. Deliberately conservative: a wrong merge pollutes a
    container; a miss just creates a role the user can merge later."""
    company = _norm(extracted.get("company") or "")
    title = _norm(extracted.get("title") or "")
    date_label = extracted.get("date_label") or ""
    for row in existing:
        row_company = _norm(row.get("company") or "")
        row_title = _norm(row.get("title") or "")
        if company and row_company and (company in row_company or row_company in company):
            if title == row_title:
                return str(row["id"])
            title_words = set(title.split())
            row_words = set(row_title.split())
            if title_words and row_words:
                overlap = len(title_words & row_words) / min(len(title_words), len(row_words))
                if overlap >= 0.6:
                    return str(row["id"])
        elif not company and not row_company and title and title == row_title:
            return str(row["id"])
    # Cross-slot pass: same exact period AND the extracted company matches the
    # row's title (or vice versa) → the same role sliced differently upstream.
    for row in existing:
        if not _dates_match(date_label, row.get("date_label") or ""):
            continue
        row_company = _norm(row.get("company") or "")
        row_title = _norm(row.get("title") or "")
        if (company and row_title and (company in row_title or row_title in company)) or (
            title and row_company and (title in row_company or row_company in title)
        ):
            return str(row["id"])
    return None


def _parse_vector(raw: Any) -> list[float] | None:
    """PostgREST returns pgvector columns as a '[0.1,0.2,...]' string."""
    if isinstance(raw, list):
        return [float(x) for x in raw]
    if isinstance(raw, str) and raw.startswith("["):
        try:
            return [float(x) for x in json.loads(raw)]
        except (json.JSONDecodeError, ValueError):
            return None
    return None


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def story_embed_text(story: dict[str, Any]) -> str:
    """The text a story is embedded on: title + pointer + result — the identity of
    the achievement, stable across rephrasings."""
    narrative = story.get("narrative") or {}
    return " | ".join(
        p for p in (
            story.get("title") or "",
            story.get("pointer") or "",
            narrative.get("result") or "",
        ) if p
    )


def pointer_section(story: dict[str, Any], role_kind: str | None) -> str:
    """cv_points.section for a story's pointer. Work-role stories are experience
    bullets; everything else (accolades, education, role-less) renders as a
    project-style bullet."""
    if role_kind in ("work", "volunteer") and story.get("kind") in ("project", "achievement"):
        return "exp_bullet"
    return "proj_bullet"


def build_profile_view(
    roles: list[dict[str, Any]],
    stories: list[dict[str, Any]],
    pointers: list[dict[str, Any]],
    pending_inflows: int = 0,
    awaiting_upgrade: set[str] | None = None,
) -> dict[str, Any]:
    """The comprehensive profile: roles (work first, newest first) → their stories
    (each with narrative/metrics/skills + canonical pointer & variant count) +
    role-less stories under 'highlights'. Competencies = frequency-ranked skills
    across active stories.

    The completion queue (#13 L3) is computed here rather than behind its own
    endpoint because everything it needs — every active story with its narrative
    and metrics, and every canonical pointer — has already been read for the
    profile itself. A queue that cost a second fan-out would be paying twice for
    one answer."""
    by_story: dict[str, list[dict[str, Any]]] = {}
    for p in pointers:
        by_story.setdefault(str(p.get("story_id")), []).append(p)

    def story_out(s: dict[str, Any]) -> dict[str, Any]:
        pts = sorted(
            by_story.get(str(s["id"]), []),
            key=lambda p: (not p.get("is_canonical", False), float(p.get("ordering") or 0)),
        )
        canonical = next((p for p in pts if p.get("is_canonical")), pts[0] if pts else None)
        return {
            "id": str(s["id"]),
            "kind": s.get("kind") or "project",
            "title": s.get("title") or "",
            "narrative": s.get("narrative") or {},
            "metrics": s.get("metrics") or [],
            "skills": s.get("skills") or [],
            "status": s.get("status") or "active",
            "pointer": (canonical or {}).get("text") or "",
            "variant_count": len(pts),
            # Every way this achievement has been written — the drawer picks
            # which one leads and drops a weak one (ADR-0023).
            "phrasings": [
                {"id": str(p.get("id") or ""), "text": p.get("text") or "",
                 "is_canonical": bool(p.get("is_canonical"))}
                for p in pts
            ],
        }

    active = [s for s in stories if (s.get("status") or "active") == "active"]
    by_role: dict[str, list[dict[str, Any]]] = {}
    homeless: list[dict[str, Any]] = []
    for s in active:
        rid = s.get("role_id")
        (by_role.setdefault(str(rid), []) if rid else homeless).append(s)

    kind_rank = {"work": 0, "leadership": 1, "volunteer": 2, "education": 3, "other": 4}
    roles_sorted = sorted(
        [r for r in roles if (r.get("status") or "active") == "active"],
        key=lambda r: (kind_rank.get(r.get("kind") or "work", 4), str(r.get("created_at") or "")),
    )
    roles_out = []
    for r in roles_sorted:
        role_stories = by_role.get(str(r["id"]), [])
        if not role_stories:
            continue
        roles_out.append({
            "id": str(r["id"]),
            "company": r.get("company") or "",
            "title": r.get("title") or "",
            "location": r.get("location") or "",
            "date_label": r.get("date_label") or "",
            "kind": r.get("kind") or "work",
            "stories": [story_out(s) for s in role_stories],
        })

    skill_freq: dict[str, int] = {}
    for s in active:
        for skill in s.get("skills") or []:
            skill_freq[skill] = skill_freq.get(skill, 0) + 1
    competencies = [k for k, _ in sorted(skill_freq.items(), key=lambda kv: (-kv[1], kv[0]))][:24]

    canonical_text: dict[str, str] = {}
    for sid, pts in by_story.items():
        lead = next((p for p in pts if p.get("is_canonical")), pts[0] if pts else None)
        canonical_text[sid] = (lead or {}).get("text") or ""
    role_label = {
        str(r["id"]): " · ".join(p for p in (r.get("title"), r.get("company")) if p)
        for r in roles
    }
    queue = story_questions.build_queue(
        active,
        canonical_text,
        {str(s["id"]): role_label.get(str(s.get("role_id") or ""), "") for s in active},
        awaiting=awaiting_upgrade,
    )

    return {
        "roles": roles_out,
        "highlights": [story_out(s) for s in homeless],
        "competencies": competencies,
        "story_count": len(active),
        "pending_inflows": pending_inflows,
        **queue,
    }


# ── ingest orchestration (Work Lane handler) ─────────────────────────────────

def bank_uploaded_cv(
    user_id: str,
    raw_text: str,
    baseline_version_id: int | None,
    *,
    source: str = ONBOARDING_CV_SOURCE,
) -> str | None:
    """Step 1 of the loop finally reaches the reservoir.

    An uploaded CV is the richest document a user ever hands Myro, and until now
    the upload path kept a `cv_versions` baseline and a skill list from it and
    threw the rest away — so the reservoir was written only by a gap answer at
    step 3 or step 6, which asks the user to re-type work that was already in
    this file. 3 of 817 users had a reservoir.

    Returns the inflow entry id, or None when nothing was banked. Best-effort by
    contract: the baseline is already persisted and the user is already done, so
    a reservoir failure here must never surface as a failed upload.
    """
    from app.repositories.cv_dump import CvDumpRepository

    text = (raw_text or "").strip()
    if not text:
        return None
    try:
        from app.database import get_supabase_admin

        row = CvDumpRepository(get_supabase_admin()).add(
            user_id, text, source=source, kind="file",
            payload={"baseline_version_id": baseline_version_id},
        )
        entry_id = str(row.get("id") or "")
        if not entry_id:
            logger.warning("metric reservoir.cv_bank_no_id user=%s", user_id)
            return None
        enqueue_ingest(user_id, entry_id)
        logger.info(
            "metric reservoir.cv_banked user=%s entry=%s chars=%d source=%s",
            user_id, entry_id, len(text), source,
        )
        return entry_id
    except Exception as exc:  # noqa: BLE001 — an upload must not fail on the reservoir
        logger.warning(
            "metric reservoir.cv_bank_failed user=%s reason=%s", user_id, exc.__class__.__name__,
        )
        return None


def enqueue_ingest(user_id: str, entry_id: str) -> None:
    enqueue(
        LANE_FAST,
        JOB_TYPE_INGEST,
        payload={"user_id": user_id, "entry_id": entry_id},
        correlation_id=entry_id,
    )


_REQUEUE_AFTER_SECONDS = 15 * 60
_last_requeue: dict[str, float] = {}  # per-process debounce; profile polls every 4s


def retry_stale_ingests(repo: Any, user_id: str) -> int:
    """Re-enqueue THIS user's pending inflows whose ingest job died (worker
    redeploy, exhausted retries, flushed queue) — enqueue is idempotent on the
    entry id and the handler no-ops on processed_at, so a duplicate delivery is
    safe. Called from the profile read, so a stuck 'Reading N dumps' heals while
    the user is watching it instead of pulsing forever.

    This is the FAST path, not the guarantee. It only ever heals a user who is
    looking at the Stories tab, and a gap answer is given inside a job room — so
    `reservoir_ingest_sweep` runs the same heal on a clock, for everyone. Do not
    delete that one on the grounds that this exists; three answers sat pending
    for two months while this function ran over them.
    """
    import time
    from datetime import datetime, timezone

    now = time.time()
    requeued = 0
    for entry in repo.pending_entries(user_id):
        raw = entry.get("created_at")
        try:
            created = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            age = now - created.timestamp() if created.tzinfo else now - created.replace(tzinfo=timezone.utc).timestamp()
        except (ValueError, TypeError):
            age = _REQUEUE_AFTER_SECONDS  # unparseable timestamp → eligible
        if age < _REQUEUE_AFTER_SECONDS:
            continue
        entry_id = str(entry.get("id") or "")
        if not entry_id or now - _last_requeue.get(entry_id, 0.0) < _REQUEUE_AFTER_SECONDS:
            continue
        _last_requeue[entry_id] = now
        enqueue_ingest(user_id, entry_id)
        requeued += 1
    if requeued:
        logger.info("career_reservoir.requeued_stale user=%s entries=%d", user_id, requeued)
    return requeued


# ── role-dedup sweep (#38, lazy Stories-visit trigger) ───────────────────────

JOB_TYPE_ROLE_DEDUP = "role_dedup"
_last_dedup_enqueue: dict[str, float] = {}  # per-process debounce, like _last_requeue


def maybe_enqueue_role_dedup(user_id: str, roles: list[dict[str, Any]]) -> bool:
    """The retro/heal path: when a fragmented inventory (> SWEEP_MIN_ROLES active
    roles) is about to be LOOKED AT (Stories-tab profile read), enqueue one sweep.
    Decided pairs make the sweep near-free once converged; dormant users never
    trigger it (no cron — compute only where someone will see the result)."""
    import time

    from app.services.role_dedup import SWEEP_MIN_ROLES

    active = sum(1 for r in roles if (r.get("status") or "active") == "active")
    if active <= SWEEP_MIN_ROLES:
        return False
    now = time.time()
    if now - _last_dedup_enqueue.get(user_id, 0.0) < _REQUEUE_AFTER_SECONDS:
        return False
    _last_dedup_enqueue[user_id] = now
    enqueue(
        LANE_FAST,
        JOB_TYPE_ROLE_DEDUP,
        payload={"user_id": user_id},
        correlation_id=f"role_dedup:{user_id}",
    )
    return True


@handler(JOB_TYPE_ROLE_DEDUP)
async def _role_dedup_job(payload: dict[str, Any], allow_retry: bool) -> None:  # noqa: ARG001
    user_id = str(payload.get("user_id") or "")
    if not user_id:
        return
    from app.services import role_dedup

    try:
        await role_dedup.run_role_dedup(user_id)
    except Exception as exc:  # noqa: BLE001 — sweep is best-effort by design
        logger.info("role_dedup: sweep failed user=%s (%s)", user_id, exc.__class__.__name__)


async def backfill_missing_embeddings(repo: Any, user_id: str, limit: int = 20) -> int:
    """Self-heal the ingest path's best-effort embedding: stories stored without a
    vector are invisible to memory_recall and jd_coverage (a banked gap answer
    reads "Missing" forever — prod-verified 2026-07-16), cannot be RANKED by
    career_projection, and are never nominated for story_identity — so an
    unembedded story is also permanently un-deduped.

    Called from the weave interview (the surface about to recall) AND from
    `reservoir_ingest_sweep`, because a heal that only runs on a visit is not a
    guarantee: this docstring used to name two callers and only the weave one
    existed. Any failure returns 0 and the caller proceeds on whatever IS
    embedded."""
    from app.services.embeddings import embed_texts, to_pgvector

    try:
        rows = repo.stories_missing_embedding(user_id, limit)
        if not rows:
            return 0
        pointers = repo.story_pointers(user_id, [str(r["id"]) for r in rows])
        canonical: dict[str, str] = {}
        for p in pointers:
            sid = str(p.get("story_id"))
            if p.get("is_canonical") and sid not in canonical:
                canonical[sid] = p.get("text") or ""
        texts = [
            story_embed_text({**r, "pointer": canonical.get(str(r["id"]), "")})
            for r in rows
        ]
        vectors = list(await embed_texts(texts))
        healed = 0
        for row, vec in zip(rows, vectors):
            if vec:
                repo.set_story_embedding(user_id, str(row["id"]), to_pgvector(vec))
                healed += 1
        if healed:
            logger.info("metric reservoir.embed_backfilled user=%s stories=%d", user_id, healed)
        return healed
    except Exception as exc:  # noqa: BLE001 — self-heal must never take a surface down
        logger.info("career_reservoir: embed backfill failed (%s)", exc.__class__.__name__)
        return 0


def gap_answer_body(text: str, requirement: str | None) -> str:
    """The person's words, without the requirement the frame prefixed."""
    body = (text or "").strip()
    req = " ".join(str(requirement or "").split()).strip()
    if req:
        prefix = f"Career experience — {req}:"
        if body.lower().startswith(prefix.lower()):
            return body[len(prefix):].strip()
    marker = "Career experience:"
    if body.lower().startswith(marker.lower()):
        return body[len(marker):].strip()
    return body


def clamp_gap_answer_pointers(source: str, extraction: dict[str, Any]) -> None:
    """Drop a pointer the answer does not already contain. The story can still land."""
    from app.services.jd_reflection import pointer_inside_source

    for story in extraction.get("stories") or []:
        pointer = str(story.get("pointer") or "")
        if pointer and not pointer_inside_source(source, pointer):
            story["pointer"] = ""


@handler(JOB_TYPE_INGEST)
async def _ingest_entry(payload: dict[str, Any], allow_retry: bool) -> None:
    from app.database import get_supabase_admin
    from app.repositories.career_reservoir import CareerReservoirRepository
    from app.services.llm_provider import get_click_provider

    user_id = str(payload.get("user_id") or "")
    entry_id = str(payload.get("entry_id") or "")
    if not user_id or not entry_id:
        return

    repo = CareerReservoirRepository(get_supabase_admin())
    entry = repo.get_entry(user_id, entry_id)
    if not entry or entry.get("processed_at"):
        return  # unknown or already done — idempotent on at-least-once delivery

    # Foreign-document guard: a bulk dump can contain other people's CVs.
    # Deterministic + fail-open (see reservoir_identity) — skip only on a
    # confident owner mismatch, and record WHY so the skip is never silent.
    from app.services import reservoir_identity

    # ...except for the CV the user uploaded themselves. The guard reads names
    # from `user_profiles.full_name` plus the latest baseline's contact block —
    # and at upload time that baseline's `cv_structured` is still null, because
    # enrichment is a later job. So the guard would judge an uploaded CV on the
    # profile name alone, and one token mismatch plus any email in the document
    # (so: every document) reads as "foreign" and silently discards it. 352 of
    # the 397 upload users have a profile name, i.e. an active guard with nothing
    # to match against. A bulk dump can carry someone else's CV; an upload
    # through the user's own account cannot.
    if entry.get("source") not in OWN_CV_SOURCES and reservoir_identity.classify_entry(entry, user_id) == "foreign":
        repo.mark_skipped(user_id, entry_id, entry.get("payload"), "foreign_owner")
        logger.warning(
            "metric reservoir.foreign_doc_skipped user=%s entry=%s file=%s",
            user_id, entry_id, (entry.get("payload") or {}).get("filename"),
        )
        return

    provider = get_click_provider()
    extraction = await story_extractor.extract(entry.get("text") or "", provider)
    if extraction is None:
        if allow_retry:
            raise TransientJobError("provider/budget unavailable")
        return  # in-process path: stays pending, visible in the status line

    if entry.get("source") == "jd_gap_answer":
        # The frame prefixes the requirement. The pointer may only use the
        # words the person wrote, so a paraphrase cannot become a new motion.
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        clamp_gap_answer_pointers(
            gap_answer_body(entry.get("text") or "", payload.get("requirement")),
            extraction,
        )

    story_ids = await _persist_extraction(repo, user_id, entry_id, extraction)
    repo.mark_processed(user_id, entry_id, story_ids)

    # A banked gap answer improves the story the user was SHOWN as evidence for
    # that requirement — it is not a new achievement. Folding it deterministically
    # here is the difference between "one story, now told properly" and a sibling
    # the judge may or may not notice later. `pick_keep` prefers the told row, so
    # the answer becomes the story and the CV line stays as an alternative
    # phrasing beneath it.
    upgrades = str((entry.get("payload") or {}).get("upgrades_story_id") or "")
    if upgrades and story_ids:
        from app.repositories.story_identity import StoryIdentityRepository
        from app.services import story_identity as _identity

        identity_repo = StoryIdentityRepository(get_supabase_admin())
        merged = sum(
            1 for sid in story_ids
            if _identity.merge_known_same(identity_repo, user_id, str(sid), upgrades)
        )
        logger.info(
            "metric reservoir.answer_upgraded user=%s target=%s new=%d merged=%d",
            user_id, upgrades, len(story_ids), merged,
        )
    logger.info(
        "career_reservoir.ingested user=%s entry=%s stories=%d", user_id, entry_id, len(story_ids),
    )

    # Post-ingest role-dedup (#38): a dump can land the same job under a new
    # label — judge the fresh pairs NOW so fragmentation never accumulates.
    # Decided pairs are skipped, so this is near-free when nothing changed.
    # Best-effort: dedup garnishes the reservoir, never fails the ingest.
    try:
        from app.services import role_dedup

        await role_dedup.run_role_dedup(user_id)
    except Exception as exc:  # noqa: BLE001 — ingest must never fail on dedup
        logger.info("role_dedup: post-ingest pass failed (%s)", exc.__class__.__name__)


    # Post-ingest identity: the new stories meet the reservoir now, so a
    # duplicate never waits for a visit to be folded. Decided pairs are skipped,
    # so this is near-free when nothing changed. Best-effort: identity tidies
    # the reservoir, it never fails an ingest.
    try:
        from app.repositories.story_identity import StoryIdentityRepository
        from app.services import story_identity

        await story_identity.run(StoryIdentityRepository(get_supabase_admin()), user_id)
    except Exception as exc:  # noqa: BLE001 — ingest must never fail on identity
        logger.info("story_identity: post-ingest pass failed (%s)", exc.__class__.__name__)


async def _persist_extraction(
    repo: Any, user_id: str, entry_id: str, extraction: dict[str, list[dict[str, Any]]],
) -> list[str]:
    """Reconcile roles, then persist every extracted story with its canonical
    pointer and embedding. Identity is NOT decided here: the story_identity
    sweep that runs straight after ingest folds any story the reservoir already
    holds — one rule for every inflow source. Embedding failure never blocks a
    write (the story lands without a vector; the sweep can still meet it by
    title)."""
    from app.services.embeddings import embed_texts

    existing_roles = repo.list_roles(user_id)
    role_ids: list[str | None] = []
    role_kinds: list[str] = []
    for extracted_role in extraction.get("roles") or []:
        matched = reconcile_role(extracted_role, existing_roles)
        if matched is None:
            row = repo.add_role(user_id, extracted_role)
            matched = str(row.get("id") or "") or None
            if matched:
                existing_roles.append(row)
        role_ids.append(matched)
        role_kinds.append(extracted_role.get("kind") or "work")

    stories = extraction.get("stories") or []
    if not stories:
        return []

    vectors: list[list[float] | None] = [None] * len(stories)
    try:
        vectors = list(await embed_texts([story_embed_text(s) for s in stories]))  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 — embedding is best-effort, never blocks ingest
        logger.info("career_reservoir: embed failed (%s) — storing without vectors", exc.__class__.__name__)

    def role_of(story: dict[str, Any]) -> tuple[str | None, str | None]:
        ri = story.get("role_index")
        if isinstance(ri, int) and 0 <= ri < len(role_ids):
            return role_ids[ri], role_kinds[ri]
        return None, None

    created: list[str] = []
    for i, story in enumerate(stories):
        vec = vectors[i] if i < len(vectors) else None
        _create_story(repo, user_id, entry_id, story, role_of(story), vec, created)
    return created


def _create_story(
    repo: Any, user_id: str, entry_id: str, story: dict[str, Any],
    role: tuple[str | None, str | None], vec: list[float] | None, created: list[str],
) -> None:
    from app.services.embeddings import to_pgvector

    role_id, role_kind = role
    row = repo.add_story(user_id, {
        "role_id": role_id,
        "kind": story.get("kind"),
        "title": story.get("title"),
        "narrative": story.get("narrative"),
        "metrics": story.get("metrics"),
        "skills": story.get("skills"),
        "source": "ingest",
        "inflow_ids": [entry_id],
    })
    story_id = str(row.get("id") or "")
    if not story_id:
        return
    created.append(story_id)
    if vec:
        try:
            repo.set_story_embedding(user_id, story_id, to_pgvector(vec))
        except Exception:  # noqa: BLE001
            logger.info("career_reservoir: embedding write failed story=%s", story_id)

    pointer = (story.get("pointer") or "").strip()
    if pointer:
        try:
            repo.add_story_pointer(
                user_id, story_id,
                point_key=str(uuid.uuid4()),
                section=pointer_section(story, role_kind),
                text=pointer,
                ordering=float(len(created)),
            )
        except Exception:  # noqa: BLE001 — a pointer miss leaves a curatable story
            logger.info("career_reservoir: pointer write failed story=%s", story_id)
