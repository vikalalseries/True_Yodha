"""What a returning user is behind on, brought forward the moment they arrive.

**Myro does not backfill.** When we ship a capability that needs data we were
not collecting before, the people who came earlier do not get a migration run at
them while they are not looking. They get it the first time they come back and
touch the surface it belongs to — once, for themselves.

That is not squeamishness about bulk jobs. It is what the numbers say. A
backfill spends a paid extraction on every dormant account at once, mints
thousands of rows against a loop no user has yet exercised, and lands a bug on
everyone simultaneously instead of on one person who is present to see it. The
same work, done as people return, costs the same per user, arrives with
evidence, and stops costing anything for users who never come back — which is
the correct amount to spend on someone who is not there.

**A sweep may finish work a user started. It may never start work they did not.**
That line is what separates `reservoir_ingest_sweep` — which re-enqueues an
ingest the user's own upload created — from a backfill wearing a cron's clothes.
Both run on a timer; only one of them invents work on behalf of the absent.

Shape of a pass, and every future one must keep it:

  claim first   a Redis one-per-window claim gates everything, so a polled or
                repeated read cannot turn one returning user into N jobs.
  cheap check   the "is this user behind?" test is an existence query, never a
                model and never a scan.
  enqueue only  the work itself happens on the Work Lane. A forward pass must
                never be paid for on the read path the user is waiting on.
  idempotent    the record that it ran is the work's own artefact — here, the
                inflow ledger — so a second pass is a no-op rather than a
                duplicate. No new column, no migration, no parallel bookkeeping
                to drift out of step.
  fail-soft     the user came to read their CV. A pass that cannot run must
                leave that read untouched and try again next time.

Adding a pass means adding to `PASSES` and calling it from the surface its
cohort actually reaches — a door on a path nobody walks is not a forward pass,
it is a dead end with a timer (see `reservoir_ingest_sweep`, where healing on a
single surface left three inflows dead for two months).
"""
from __future__ import annotations

import logging
from typing import Any

from app.services.background import debounce

logger = logging.getLogger("myro.forward_pass")

#: One claim per user per day. Long enough that a user clicking round their CV
#: costs one Redis op and nothing else; short enough that a pass which failed
#: gets another go tomorrow rather than never.
CLAIM_TTL_SECONDS = 24 * 60 * 60

#: A baseline shorter than this is a failed parse, not a career.
MIN_BANKABLE_CHARS = 200

#: Cooldown between structured-layout heal enqueues for the same baseline.
#: Short enough that a returning user gets another attempt after a transient
#: provider miss, long enough that a 2.5s poll loop never fans out N jobs.
STRUCTURED_HEAL_COOLDOWN_SECONDS = 5 * 60

#: Grace window for a fresh upload whose own `cv_structured_enrich` job is
#: already in flight on the fast lane — do not double-enqueue or open a Notice.
STRUCTURED_GRACE_SECONDS = 60


def _claim(name: str, user_id: str) -> bool:
    return debounce.claim(f"forward_pass:{name}:{user_id}", CLAIM_TTL_SECONDS)


def bank_existing_baseline(user_id: str, *, db: Any = None) -> bool:
    """Bank the CV a user uploaded before the upload bridge existed.

    `a191350a` made every NEW upload mint Career Stories. It did nothing for the
    394 users whose CV was already sitting in `cv_versions` — and only 40 of them
    have ever uploaded a second time, so waiting for a re-upload reaches one in
    ten. Their document is already here; the only thing missing was an occasion.
    Opening their CV is that occasion.

    Returns True when a bank was enqueued. False means nothing to do, someone
    else already claimed the window, or the attempt failed — all three are the
    same to the caller, which is a read that must not change because of this.
    """
    if not _claim("baseline_bank", user_id):
        return False
    try:
        from app.database import get_supabase_admin
        from app.services import career_reservoir

        # A signed-in read passes the caller's token client: these rows are
        # theirs (DECISIONS OQ2). A worker passes nothing and reads as itself.
        db = db if db is not None else get_supabase_admin()
        # Already banked? The inflow ledger IS the record that this pass ran —
        # every door into the reservoir leaves a row here, so a user who dumped
        # their CV by hand is correctly treated as already forward.
        banked = (
            db.table("cv_dump_entries")
            .select("id")
            .eq("user_id", user_id)
            .in_("source", ["onboarding_cv", "baseline_bank", "reservoir_dump"])
            .limit(1)
            .execute()
        )
        if banked.data:
            return False

        rows = (
            db.table("cv_versions")
            .select("id, body_text")
            .eq("user_id", user_id)
            .eq("kind", "baseline_upload")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        baseline = (rows.data or [None])[0]
        if not baseline:
            return False
        text = str(baseline.get("body_text") or "").strip()
        if len(text) < MIN_BANKABLE_CHARS:
            logger.info("metric forward_pass.baseline_too_thin user=%s chars=%d", user_id, len(text))
            return False

        entry_id = career_reservoir.bank_uploaded_cv(
            user_id, text, baseline.get("id"),
            source=career_reservoir.BASELINE_BANK_SOURCE,
        )
        if not entry_id:
            return False
        logger.info(
            "metric forward_pass.baseline_banked user=%s entry=%s chars=%d",
            user_id, entry_id, len(text),
        )
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=baseline_bank user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def drop_stray_cv_skills(user_id: str, *, db: Any = None) -> bool:
    """Employer-header and nameless-metric skills come off on the next CV visit.

    Extraction now refuses them. People who uploaded before that still carry
    them; opening the CV is the occasion. Claim + cheap check + enqueue — the
    delete and recompute never run on the read they came for.
    """
    if not _claim("stray_skills", user_id):
        return False
    try:
        from app.services.cv_stray_heal import enqueue_if_behind

        return enqueue_if_behind(user_id, db=db)
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=stray_skills user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def retag_file_billed_as_text(user_id: str, *, db: Any = None) -> bool:
    """A PDF billed as a paste is retagged the next time they open their CV.

    Claim + two existence reads + a cheap write. The historical ledger stays;
    only `cv_versions.source` and `entry_mode` come forward.
    """
    if not _claim("cv_source", user_id):
        return False
    try:
        from app.database import get_supabase_admin
        from app.repositories.cv import CVVersionsRepository
        from app.repositories.onboarding import OnboardingRepository
        from app.services.cv_entry_heal import heal_loaded

        admin = get_supabase_admin()
        reader = db if db is not None else admin
        # Read as the caller, write as the server: the retag is a correction
        # the server makes to its own record of how the CV arrived.
        return heal_loaded(
            admin,
            user_id,
            OnboardingRepository(reader).get_state(user_id),
            CVVersionsRepository(reader).latest_baseline(user_id),
        )
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=cv_source user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def read_years_from_banked_cv(user_id: str, *, db: Any = None) -> float | None:
    """Years of experience, read off the CV they already uploaded. Returns what it
    wrote, so the surface that called it can show that number in the same response.

    `years_experience` shipped on 2026-09-24; every account before it holds NULL,
    and retrieval then falls back to the band's implied span. For a mid-band
    person that is [2,5] where her actual [2.2,4.2] would be, and the Match
    Quality gate measured what that costs: 52% of the forty jobs shown failed the
    level rule, all of them at the top end — 5-8 year roles in a 3.2-year list.

    A heal, not a backfill, and the line is exact: she uploaded a CV and asked to
    be matched against it. Reading her years out of that same CV finishes work she
    started. It invents nothing, spends no model call — `seniority_from_cv` is
    date arithmetic — and never touches an account that is not present.

    It writes only when nobody has corrected the number: `years_experience_source
    = 'user'` outranks any parse, forever (CEO decision 2026-09-23).

    **It is NOT in `PASSES`, and that is the point.** Every other pass rides a CV
    read and enqueues; this one changes which jobs she is shown, so it has to run
    where she can SEE the number and correct it — the Direction journey's Level
    step, which is the only surface that renders years. A pass that silently
    reshaped her matches on a CV read would be enrichment she never got told about
    (`964f1587`), and the rule is explicit that a pass must show on the surface
    that fires it.

    It also breaks the "enqueue only" half of the pass shape deliberately, because
    the work is date arithmetic over a document already in memory plus one narrow
    update — no model call, no scan. The read it rides is a Direction payload that
    measured 2,461ms of family lookups; this is not what the user is waiting on,
    and deferring it would mean showing her a blank field and the right number one
    visit later.
    """
    if not _claim("cv_years", user_id):
        return None
    try:
        from app.database import get_supabase_admin
        from app.repositories.cv import CVVersionsRepository
        from app.repositories.users import UsersRepository
        from app.services import targeting_write
        from app.services.experience_years import seniority_from_cv

        admin = get_supabase_admin()
        reader = db if db is not None else admin
        users = UsersRepository(admin)
        profile = UsersRepository(reader).get_profile(user_id) or {}
        # Cheap check: two fields already in hand. Absent is not the same as
        # corrected — only a `user` source stops us.
        if profile.get("years_experience") is not None:
            return None
        if profile.get("years_experience_source") == "user":
            return None

        baseline = CVVersionsRepository(reader).latest_baseline(user_id)
        if not baseline:
            return None
        years = seniority_from_cv(baseline).get("years")
        if years is None:
            return None

        targeting_write.commit(users, user_id, {
            "years_experience": years,
            "years_experience_source": "cv",
        })
        logger.info(
            "metric forward_pass.cv_years_read user=%s years=%s", user_id, years,
        )
        return years
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=cv_years user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return None


#: Every pass the platform runs. One entry per capability that shipped after the
#: data it needs — the list is the answer to "what is a returning user behind on".
#: `cv_years` is deliberately absent — it runs from the Direction payload, the one
#: surface that shows the number it writes. See its docstring.
#: Copied list markers ("• ▪ Built…", CVs uploaded before 5ad8f6cc) are absent
#: too: nothing runs for them unasked. The CV page offers "Fix all" in its Fixes
#: queue and the person's own tap edits their own document
#: (frontend `lib/cv/list-markers.ts`).
#: Every pass the platform runs on a plain CV read.
#: `baseline_bank` moved off `/cv` onto `on_story_reservoir_needed` (Tailor Order,
#: Prep Room, and Stories Reservoir) so bounce CV uploaders and plain CV viewers
#: never fan out `story_ingest` + OpenRouter embeddings unasked.
def _baseline_age_seconds(created_at: Any) -> float | None:
    if not created_at:
        return None
    from datetime import datetime, timezone

    if isinstance(created_at, datetime):
        dt = created_at
    else:
        raw = str(created_at).strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - dt).total_seconds()


def enrich_missing_structured(
    user_id: str,
    baseline: dict[str, Any] | None = None,
    *,
    db: Any = None,
) -> bool:
    """Rebuild `cv_structured` from `body_text` for a baseline that has none.

    A returning user whose baseline pre-dates structured parsing (or whose
    initial `cv_structured_enrich` job failed or wrote a contact-only shell)
    used to stall forever on `/cv?jobId=...` because nothing ever re-enqueued
    the layout write. When `baseline` is passed in from a read that already
    loaded it (`GET /cv/versions`), healthy users pay zero DB and zero Redis
    round trips.
    """
    try:
        from app.services.cv_structured_shape import has_content

        if baseline is not None and has_content(baseline.get("cv_structured")):
            return False

        if baseline is None:
            if not debounce.claim(
                f"forward_pass:cv_structured_check:{user_id}",
                STRUCTURED_HEAL_COOLDOWN_SECONDS,
            ):
                return False
            from app.database import get_supabase_admin
            from app.repositories.cv import CVVersionsRepository

            reader = db if db is not None else get_supabase_admin()
            baseline = CVVersionsRepository(reader).latest_baseline(user_id)
            if not baseline or has_content(baseline.get("cv_structured")):
                return False

        baseline_id = baseline.get("id")
        if baseline_id is None:
            return False

        from app.services.cv_parser import MIN_CV_TEXT_CHARS

        text = str(baseline.get("body_text") or "").strip()
        if len(text) < MIN_CV_TEXT_CHARS:
            return False

        age_s = _baseline_age_seconds(baseline.get("created_at"))
        if age_s is not None and age_s < STRUCTURED_GRACE_SECONDS:
            return False

        if not debounce.claim(
            f"forward_pass:cv_structured:{baseline_id}",
            STRUCTURED_HEAL_COOLDOWN_SECONDS,
        ):
            return False

        from app.notice.types import Sighting
        from app.notice.wiring import observe
        from app.services import background

        background.enqueue(
            background.LANE_FAST,
            "cv_structured_enrich",
            payload={
                "user_id": user_id,
                "raw_text": text,
                "baseline_version_id": int(baseline_id),
            },
            correlation_id=f"structured:{baseline_id}",
        )
        observe(Sighting.upload_guarantee(break_kind="cv_layout_missing"))
        logger.warning(
            "metric forward_pass.cv_structured_enqueued user=%s baseline=%s chars=%d",
            user_id,
            baseline_id,
            len(text),
        )
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=cv_structured user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


PASSES: tuple[tuple[str, Any], ...] = (
    ("stray_skills", drop_stray_cv_skills),
    ("cv_source", retag_file_billed_as_text),
    ("cv_structured", enrich_missing_structured),
)


def on_story_reservoir_needed(user_id: str, *, db: Any = None) -> bool:
    """Lazy seam for Career Story Reservoir banking: triggered the first time a
    seeker opens Tailor / JD Coverage, Prep Brief, or the Stories Reservoir."""
    return bank_existing_baseline(user_id, db=db)


# Cheap skip for the /users/me door. The write path reads is_catch_all; this is
# the seed from 20260909100000 plus the two prefixes that migration also marked.
# A hand-edited flag the seed misses waits for a re-save.
_SEEDED_BUCKETS = frozenset({
    "Business Operations", "Business Management", "Business Solutions",
    "Business Leadership", "Business Continuity", "Computer Science",
    "Administrative Support and Clerical Tasks",
    "Office and Productivity Equipment and Technology",
    "Scripting Languages", "Query Languages",
})


def _clean_names(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(value).strip() for value in raw if str(value).strip()]


def _looks_like_bucket(name: str) -> bool:
    return name.startswith(("General ", "Other ")) or name in _SEEDED_BUCKETS


def _needs_promote(names: list[str]) -> bool:
    return (
        len(names) >= 2
        and _looks_like_bucket(names[0])
        and any(not _looks_like_bucket(name) for name in names[1:])
    )


def finish_outstanding_match(user_id: str, profile: dict[str, Any]) -> bool:
    """Finish the Match Run a Direction save started and never landed.

    This is the line the doctrine at the top of this file draws, on its clearest
    case: the user chose a direction, Myro owed them a search for it, and the
    search did not happen. Finishing it starts nothing they did not — and it is
    the repair for the failure that made a growth marketer's list read
    `vetted` off ten rows the `/market` warmer wrote while her own run had
    reported `Job OK` and written nothing (audit 2026-09-19).

    Measured 2026-09-25: 331 profiles hold a direction newer than their last
    run, 4 of the 14 directions saved in the preceding week. They are reached
    one at a time, when they come back, never by a sweep.

    **The check costs nothing.** `/users/me` already holds the profile, and both
    timestamps are columns on it — Match Freshness is a pure comparison, so the
    shell on every authed page pays no read for the users who are current.

    **The claim is per direction change**, not per user per day: someone who
    saves a new direction after a failed one is owed a second run, and a claim
    keyed on the user alone would swallow it for 24 hours.

    `force_context_refresh=True` matters — without it the compute's own cache
    gate (`has this user matched, anything new since?`) can answer `cache_hit`,
    which stamps nothing, leaves the state `outstanding`, and brings the same
    user back here on every visit with no run ever running.
    """
    from app.services.matching import match_freshness

    if not match_freshness.is_outstanding(profile):
        return False
    changed = str(profile.get("target_updated_at") or "").strip()
    if not _claim(f"match_outstanding:{changed}", user_id):
        return False
    try:
        from app.services import background

        background.enqueue(
            background.LANE_FAST,
            "initial_match",
            payload={"user_id": user_id, "force_context_refresh": True},
            correlation_id=f"target-match:{user_id}",
        )
        logger.info("metric forward_pass.match_run_enqueued user=%s", user_id)
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=finish_outstanding_match user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


#: The corpus snapshot has held 300+ families since September (337 on
#: 2026-11-22, 324 on 2026-12-10). A set this small is a refresh that went
#: wrong, not a market that shrank, and no family is retired on it.
MIN_LIVE_FAMILIES = 100


def retire_dead_families(user_id: str, profile: dict[str, Any]) -> bool:
    """Take a family no live job carries out of the scope, on the visit they make.

    Every reader of the pile scopes on `target_roles`. A family that is not in
    the corpus recalls nothing, and nothing said so: one program manager's direction
    named "Program Management", a skill cluster no job has ever been filed
    under, and `/market` read 0/0 after their Search while Program Manager roles
    sat under Project Management (2026-12-09). The save path refuses such a
    family (`targeting_write._scope_direction`) only when the patch names it, so
    one saved before that check, or one that has since emptied, stayed.

    What leaves is the scope, through `commit`, the one direction write. The
    person's own titles stay; a title that is only the dead family's own name
    (the picker writes the family as the title) goes with it, unless it is the
    last. With no family left the snapshot is superseded, so Career Path and the
    `/market` gate ask for the role — the only answer Myro can honestly give.

    The match stamp is carried, not moved. The dead family added nothing to any
    pile, so the last run already covers what is left; a new stamp would read
    as an outstanding run and spend a Search nobody asked for.

    The check costs no query: the corpus set is memoised per process. Claimed
    per set of dead families, so a family that dies later is retired too.
    """
    families = _clean_names(profile.get("target_roles"))
    if not families:
        return False
    try:
        from app.database import get_supabase_admin
        from app.repositories import role_families
        from app.repositories.users import UsersRepository
        from app.services import targeting_write

        db = get_supabase_admin()
        live = role_families.live_family_names(db)
        if len(live) < MIN_LIVE_FAMILIES:
            return False
        dead = [family for family in families if family not in live]
        if not dead:
            return False
        if not _claim(f"dead_families:{'|'.join(sorted(dead))}", user_id):
            return False
        kept = [family for family in families if family in live]
        titles = _clean_names(profile.get("target_role_titles"))
        kept_titles = [title for title in titles if title not in dead] or titles
        patch: dict[str, Any] = (
            {"target_role_titles": kept_titles, "role_families": kept}
            if kept_titles != titles
            else {"target_roles": kept}
        )
        if "target_updated_at" in profile:
            patch["target_updated_at"] = profile["target_updated_at"]
        targeting_write.commit(UsersRepository(db), user_id, patch)
        profile["target_roles"] = kept
        if titles:
            profile["target_role_titles"] = kept_titles
        logger.warning(
            "metric forward_pass.dead_families_retired user=%s dead=%d kept=%d",
            user_id, len(dead), len(kept),
        )
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=dead_families user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def restore_scope_from_snapshot(user_id: str, profile: dict[str, Any]) -> bool:
    """Put back the matcher's scope from the direction we still remember.

    29 people hold a role title with an empty scope. The 2026-09-15 phantom
    repair put them there, correctly: their scope keys were raw typed titles
    that named no corpus family, so the matcher returned nothing. The repair
    dropped the junk; it could not supply the family it did not own.

    The snapshot did own it. `career_target_snapshots` is first-class and the
    profile is its projection (`targeting_write.commit`), so for anyone whose
    live snapshot still names a real family the answer was never lost — only
    the copy the matcher reads. Their Career Path page shows that family today
    while a search returns nothing, which is the disagreement this ends.

    A heal, not a backfill: it finishes work the user started — they chose this
    direction — and it fires on the visit they were already making. Written
    through `commit`, so the snapshot, the score and the match refresh exactly
    as a real Direction save does, and `_scope_direction` re-checks the family
    against the corpus on the way through. A family that has since left the
    corpus is dropped there rather than restored, which is the correct answer.
    """
    try:
        from app.database import get_supabase_admin
        from app.repositories.users import UsersRepository
        from app.services import targeting_write
        from app.services.career_target import current_snapshot

        titles = _clean_names(profile.get("target_role_titles"))
        if not titles or _clean_names(profile.get("target_roles")):
            return False  # nothing to show, or nothing missing
        db = get_supabase_admin()
        snapshot = current_snapshot(db, user_id)
        family = str((snapshot or {}).get("l2_role_family") or "").strip()
        if not family:
            return False  # genuinely target-less; the picker asks them instead
        if not _claim("scope_restore", user_id):
            return False
        targeting_write.commit(UsersRepository(db), user_id, {
            "target_role_titles": titles,
            "role_families": [family],
        })
        logger.info("metric forward_pass.scope_restored user=%s family=%s", user_id, family)
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=scope_restore user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def on_career_path_read(user_id: str, snapshot: dict[str, Any] | None) -> bool:
    """Retitle a Career Path snapshot the user never titled, on the visit that shows it.

    20260909120000 replaced corpus-label titles ("Custom Software Engineer",
    the family's modal job title) in PROFILES with the family name, and left
    the snapshots alone. Measured 2026-09-28: 38 people whose current snapshot
    disagrees with their profile on the title only, every one written on
    2026-09-07 or earlier. Career Path renders that title.

    The check is free — the page already holds the snapshot — and pure: a
    title that is not its own family. A user who typed their own title also
    passes it; for them the job is a no-op, because `record_career_target`
    writes nothing when the snapshot already agrees with the profile.
    """
    if not snapshot:
        return False
    title = str(snapshot.get("role_title") or "").strip()
    family = str(snapshot.get("role_family") or "").strip()
    if not title or title == family:
        return False
    if not _claim("career_snapshot", user_id):
        return False
    try:
        from app.services import background

        background.enqueue(
            background.LANE_FAST,
            "career_target_sync",
            payload={"user_id": user_id},
        )
        logger.info("metric forward_pass.career_snapshot_enqueued user=%s", user_id)
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=career_snapshot user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


#: How often the list door looks again at a person who is here. Short, because a
#: Main CV edit strands their list on the next page they open; the look itself
#: runs on the Work Lane and decides, without a model call, whether one is owed.
LIST_LOOK_SECONDS = 15 * 60


def reread_list(user_id: str) -> bool:
    """A returning person's job list is read again under today's rules (#55 S3).

    The list they were judged for shows stale cards marked re-reading (Verdict
    Currency, S1), but before this nothing re-read them unless they opened /market
    — and a Main CV edit, which writes a new CV and never asked for a match, left
    the list on the replaced CV for good. `list_reread` decides which, if either,
    is owed; it finishes the search behind the list they already have and runs
    only because they came back. Reach: every person who opens any authed page
    (14 returning last week).

    Claim + enqueue only. No direction test here: the same look files Apply clicks
    that never became a save (S5), and two of the five people holding one have no
    direction. The worker answers `no_direction` for the list without a model call.
    """
    if not debounce.claim(f"forward_pass:list_look:{user_id}", LIST_LOOK_SECONDS):
        return False
    try:
        from app.services import background

        background.enqueue(
            background.LANE_FAST,
            "list_reread",
            payload={"user_id": user_id},
            correlation_id=f"list-look:{user_id}",
        )
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=reread_list user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def judge_unrated_yeses(user_id: str) -> int:
    """A Yes the judge never rated is rated when its owner next arrives.

    The north star counts a Yes on a job the judge rated at least 3.5 (DECISIONS
    APPLY1). Measured 2026-10-27: 4 of the 7 real Yeses had never been rated —
    sent before a save or a first Yes queued the judge — so they could never
    count, and an absent rating is not a verdict. Finishing it starts nothing
    the person did not: they said they sent it.

    Claim + three narrow reads + enqueue. `application_yes.unrated_yes_job_ids`
    leaves out a settled Model Outcome and a deleted listing, so nothing is asked
    twice for nothing; the judge itself runs on the Work Lane. Returns how many
    were queued.
    """
    if not _claim("unrated_yes", user_id):
        return 0
    try:
        from app.database import get_supabase_admin
        from app.services import application_yes
        from app.services.matching import on_demand

        job_ids = application_yes.unrated_yes_job_ids(get_supabase_admin(), user_id)
        for job_id in job_ids:
            on_demand.enqueue_job_eval(user_id, job_id)
        if job_ids:
            logger.info(
                "metric forward_pass.unrated_yes_queued user=%s n=%d", user_id, len(job_ids),
            )
        return len(job_ids)
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=unrated_yes user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return 0


def ensure_title_filter(user_id: str, profile: dict[str, Any]) -> bool:
    """Draft a Title Filter for a returning direction that has none (#75 T1).

    Never backfilled: runs only when the person arrives on `/users/me`.
    Zero DB reads on the request path — claims once per (user, direction_hash)
    in Redis and enqueues `draft_title_filter` on the fast Work Lane, where the
    worker checks idempotently whether a current or user-edited row already
    exists.
    """
    from app.services import direction
    from app.services.matching import title_filter

    if not direction.of(profile).is_set:
        return False
    dhash = title_filter.direction_hash(profile)
    if not _claim(f"title_filter:{dhash}", user_id):
        return False
    try:
        return title_filter.enqueue_draft(user_id, dir_hash=dhash)
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=title_filter user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def on_profile_read(user_id: str, profile: dict[str, Any]) -> None:
    """What `/users/me` — the shell on every authed page — can put right without
    auto-starting multi-job LLM searches.

    User-pulled search rule (ADR-0027 amended): `/users/me` never auto-enqueues
    `initial_match` or `list_reread` LLM evaluations; seekers browse the $0
    deterministic feed first and pull 'Run Myro Search' explicitly. A Yes the
    judge never rated is still queued so the North Star application counter holds,
    dead families and catch-all primaries are healed, and the 1-shot Title Filter
    for the deterministic Pile is drafted once per direction hash.
    """
    judge_unrated_yeses(user_id)
    if retire_dead_families(user_id, profile):
        return
    if _promote_catch_all_primary(user_id, profile):
        return
    if restore_scope_from_snapshot(user_id, profile):
        return
    from app.services.matching import match_freshness

    if match_freshness.state(profile) == "running":
        return
    ensure_title_filter(user_id, profile)


def _promote_catch_all_primary(user_id: str, profile: dict[str, Any]) -> bool:
    """A catch-all cannot stay the main role. Fix it on the visit they already make.

    The 23 people in this state walk `/users/me`. The cheap check is string-only,
    so everyone else pays nothing. The write itself goes through `save_target`,
    so score and match refresh the same way a Direction save does. Nothing is
    edited by hand. Returns whether it wrote.
    """
    titles = _clean_names(profile.get("target_role_titles"))
    families = _clean_names(profile.get("target_roles"))
    if not titles or not (_needs_promote(titles) or _needs_promote(families)):
        return False
    if not _claim("promote_primary", user_id):
        return False
    try:
        from app.database import get_supabase_admin
        from app.services.onboarding_service import save_target
        from app.services.targeting_write import demote_catch_all_primary

        kwargs: dict[str, Any] = {"role_titles": titles}
        if families:
            kwargs["role_families"] = families
        save_target(get_supabase_admin(), user_id, **kwargs)
        catch = {name for name in [*titles, *families] if _looks_like_bucket(name)}
        promoted_titles = demote_catch_all_primary(titles, catch)
        profile["target_role_titles"] = promoted_titles
        if families:
            profile["target_roles"] = demote_catch_all_primary(families, catch)
        logger.info("metric forward_pass.primary_promoted user=%s", user_id)
        return True
    except Exception as exc:  # noqa: BLE001 — a read must never fail on a forward pass
        logger.warning(
            "metric forward_pass.failed pass=promote_primary user=%s reason=%s",
            user_id, exc.__class__.__name__,
        )
        return False


def on_cv_read(user_id: str, *, db: Any = None) -> None:
    """The user opened their CV. Bring them up to whatever we have since built.

    Called from the CV reads a returning CV-holder actually lands on. Every pass
    is claim-gated and fail-soft, so this is a cheap no-op for a user who is
    already current — which, after a pass has run once, is everyone.
    """
    for name, run in PASSES:
        try:
            run(user_id, db=db)
        except Exception as exc:  # noqa: BLE001 — one bad pass must not stop the rest
            logger.warning(
                "metric forward_pass.raised pass=%s user=%s reason=%s",
                name, user_id, exc.__class__.__name__,
            )
