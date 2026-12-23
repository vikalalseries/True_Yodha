"""The forward pass — how a returning user gets the platform we have now.

Myro does not backfill, so every one of these is about a user who came back:
what brings them forward, what must never fire twice, and what must never be
paid for on the read path they are waiting on.
"""
from __future__ import annotations

from typing import Any

import pytest

from app.services import career_reservoir, forward_pass
from tests.supabase_fake import InMemorySupabase


@pytest.fixture(autouse=True)
def _no_unrated_yes_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    """`on_profile_read` also queues unrated Yeses for the judge — its own file
    covers it (test_forward_pass_unrated_yes.py). Here it would reach a real DB."""
    from app.services import forward_pass as _fp

    monkeypatch.setattr(_fp, "judge_unrated_yeses", lambda _uid: 0)


BASELINE_TEXT = "Ten years of procurement work. " * 20


@pytest.fixture
def wired(monkeypatch):
    """A user with a real baseline and nothing banked, and a won claim."""
    banked: list[dict[str, Any]] = []
    db = InMemorySupabase(
        {
            "cv_dump_entries": [],
            "cv_versions": [{"id": 41, "body_text": BASELINE_TEXT}],
        },
        strict_filters=False,
    )
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: True)
    import app.database as database_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: db)
    monkeypatch.setattr(
        career_reservoir, "bank_uploaded_cv",
        lambda uid, text, vid, *, source: banked.append(
            {"user": uid, "text": text, "version": vid, "source": source}
        ) or "e1",
    )
    return db, banked


def test_a_returning_user_with_an_unbanked_cv_is_brought_forward(wired):
    db, banked = wired
    assert forward_pass.bank_existing_baseline("u1") is True
    assert banked[0]["user"] == "u1"
    assert banked[0]["version"] == 41
    # Its own source, so the ledger can answer "how many did we bring forward".
    assert banked[0]["source"] == career_reservoir.BASELINE_BANK_SOURCE


def test_a_user_who_already_banked_is_left_alone(monkeypatch, wired):
    db, banked = wired
    db.tables["cv_dump_entries"] = [{"id": "already"}]
    assert forward_pass.bank_existing_baseline("u1") is False
    assert banked == []


def test_a_hand_dumped_cv_counts_as_already_forward(monkeypatch, wired):
    """The inflow ledger IS the record the pass ran — every door leaves a row,
    so someone who dumped their CV themselves is not asked to do it twice."""
    db, _banked = wired
    forward_pass.bank_existing_baseline("u1")
    ledger_query = next(q.filter_map() for q in db.queries if q.table == "cv_dump_entries")
    assert "reservoir_dump" in ledger_query["source__in"]
    assert "onboarding_cv" in ledger_query["source__in"]


def test_the_claim_gates_everything_before_a_single_query(monkeypatch):
    """A polled or repeated read must not become N jobs — and must not become
    N database round trips either."""
    db = InMemorySupabase({"cv_dump_entries": [], "cv_versions": []}, strict_filters=False)
    import app.database as database_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: db)
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: False)
    assert forward_pass.bank_existing_baseline("u1") is False
    assert db.queries == []


def test_a_user_with_no_baseline_is_not_invented_one(monkeypatch, wired):
    db, banked = wired
    db.tables["cv_versions"] = []
    assert forward_pass.bank_existing_baseline("u1") is False
    assert banked == []


def test_a_failed_parse_is_not_a_career(monkeypatch, wired):
    db, banked = wired
    db.tables["cv_versions"] = [{"id": 41, "body_text": "Resume"}]
    assert forward_pass.bank_existing_baseline("u1") is False
    assert banked == []


def test_a_broken_pass_never_touches_the_read_it_rode_in_on(monkeypatch):
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: True)
    import app.database as database_mod

    def _boom():
        raise RuntimeError("postgrest is down")

    monkeypatch.setattr(database_mod, "get_supabase_admin", _boom)
    assert forward_pass.bank_existing_baseline("u1") is False
    forward_pass.on_cv_read("u1")  # must not raise


def test_one_bad_pass_does_not_stop_the_others(monkeypatch):
    ran: list[str] = []

    def _bad(_uid, **_kw):
        raise RuntimeError("nope")

    monkeypatch.setattr(
        forward_pass, "PASSES",
        (("bad", _bad), ("good", lambda uid, **_kw: ran.append(uid))),
    )
    forward_pass.on_cv_read("u1")
    assert ran == ["u1"]


def test_a_forward_passed_cv_is_the_users_own_document():
    """The trap that would have silently eaten every one of them.

    The foreign-document guard judges on the profile name plus the baseline's
    contact block, and at bank time that baseline's `cv_structured` may be null
    — so one token mismatch reads as `foreign` and the CV is dropped in silence.
    A bulk dump can carry someone else's CV. A document we ourselves stored for
    this user cannot.
    """
    assert career_reservoir.BASELINE_BANK_SOURCE in career_reservoir.OWN_CV_SOURCES
    assert career_reservoir.ONBOARDING_CV_SOURCE in career_reservoir.OWN_CV_SOURCES
    assert "reservoir_dump" not in career_reservoir.OWN_CV_SOURCES


def test_every_registered_pass_is_callable_with_just_a_user_id():
    for name, run in forward_pass.PASSES:
        assert callable(run), name


def test_a_gap_answer_does_not_count_as_a_banked_cv(wired):
    """`e91eef0b` built a whole reservoir from three gap answers and no upload.

    Those stories are real, but their CV has still never been banked — so they
    ARE behind on the bridge and the pass must fire. The stories that arrive are
    deduped by `story_identity`, and `pick_keep` prefers the told row, so the
    answers they typed still beat the CV lines the bridge lifts.
    """
    db, banked = wired
    db.tables["cv_dump_entries"] = []
    forward_pass.bank_existing_baseline("u1")
    ledger_query = next(q.filter_map() for q in db.queries if q.table == "cv_dump_entries")
    assert "jd_gap_answer" not in ledger_query["source__in"]
    assert banked, "a gap-answer user is still owed their CV"


def test_a_bucket_primary_is_promoted_on_the_next_visit(monkeypatch) -> None:
    profile = {
        "target_role_titles": ["Scripting Languages", "Software Development"],
        "target_roles": ["Scripting Languages", "Software Development"],
    }
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda *_a, **_k: True)
    monkeypatch.setattr("app.database.get_supabase_admin", lambda: object())

    def _save(_db: Any, user_id: str, **kwargs: Any) -> None:
        assert user_id == "u1"
        saved.append(kwargs)

    monkeypatch.setattr("app.services.onboarding_service.save_target", _save)
    forward_pass.on_profile_read("u1", profile)

    assert saved == [{
        "role_titles": ["Scripting Languages", "Software Development"],
        "role_families": ["Scripting Languages", "Software Development"],
    }]
    assert profile["target_role_titles"][0] == "Software Development"
    assert profile["target_role_titles"][0] == "Software Development"
    assert profile["target_roles"][0] == "Software Development"


def test_a_real_primary_does_not_touch_the_write_path(monkeypatch) -> None:
    profile = {
        "target_role_titles": ["Software Development", "Scripting Languages"],
        "target_roles": ["Software Development", "Scripting Languages"],
    }
    monkeypatch.setattr(
        "app.services.onboarding_service.save_target",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("write path")),
    )
    forward_pass.on_profile_read("u1", profile)
    assert profile["target_role_titles"][0] == "Software Development"


def test_a_lone_bucket_is_left_alone(monkeypatch) -> None:
    profile = {"target_role_titles": ["Scripting Languages"]}
    monkeypatch.setattr(
        "app.services.onboarding_service.save_target",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("write path")),
    )
    forward_pass.on_profile_read("u1", profile)
    assert profile["target_role_titles"] == ["Scripting Languages"]


def _years_pass_env(monkeypatch, profile: dict[str, Any], baseline: dict[str, Any] | None):
    """Wire the cv_years pass to a profile and a banked CV, and record the write."""
    written: list[dict[str, Any]] = []
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: True)

    import app.database as database_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: object())

    import app.repositories.users as users_mod
    import app.repositories.cv as cv_mod
    import app.services.targeting_write as targeting_write

    monkeypatch.setattr(users_mod, "UsersRepository",
                        lambda _db: type("R", (), {"get_profile": lambda _s, _u: profile})())
    monkeypatch.setattr(cv_mod, "CVVersionsRepository",
                        lambda _db: type("C", (), {"latest_baseline": lambda _s, _u: baseline})())
    monkeypatch.setattr(targeting_write, "commit",
                        lambda _repo, _uid, patch: written.append(patch))
    return written


def _cv(*date_ranges: str) -> dict[str, Any]:
    return {"cv_structured": {
        "experience": [{"role": "Engineer", "dates": d} for d in date_ranges]}}


def test_years_are_read_off_the_cv_a_returning_user_already_uploaded(monkeypatch):
    """The gate measured what NULL years cost: a mid-band person got the band's
    [2,5] instead of her own [2.2,4.2], and 52% of the forty jobs shown failed
    the level rule at the top end. This finishes work her upload started."""
    written = _years_pass_env(monkeypatch, {}, _cv("Jan 2016 – Jul 2018"))

    # It returns the number so the Direction payload can show it in the SAME
    # response — a field that fills one visit later is not an update she got.
    assert forward_pass.read_years_from_banked_cv("u1") == 3
    assert written == [{"years_experience": 3, "years_experience_source": "cv"}]


def test_a_number_the_user_corrected_is_never_re_read(monkeypatch):
    """`user` outranks any parse, forever — CEO decision 2026-09-23. The pass
    must not undo a correction just because it runs later."""
    written = _years_pass_env(
        monkeypatch,
        {"years_experience": 4, "years_experience_source": "user"},
        _cv("Jan 2016 – Jul 2018"),
    )

    assert forward_pass.read_years_from_banked_cv("u1") is None
    assert written == []


def test_a_cv_with_no_readable_dates_leaves_the_field_absent(monkeypatch):
    """Absent means "we could not read it". Writing 0 would make every
    "2+ years" listing ineligible — a worse answer than no answer."""
    written = _years_pass_env(monkeypatch, {}, _cv("sometime last year"))

    assert forward_pass.read_years_from_banked_cv("u1") is None
    assert written == []


def test_the_years_pass_claims_before_it_reads(monkeypatch):
    """Claim first: a polled read must not turn one returning user into N writes."""
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda key, ttl: False)

    import app.database as database_mod
    monkeypatch.setattr(
        database_mod, "get_supabase_admin",
        lambda: pytest.fail("the pass read the database before claiming"),
    )
    assert forward_pass.read_years_from_banked_cv("u1") is None


def test_the_years_pass_is_not_on_the_cv_read_door():
    """Every other pass rides a CV read and enqueues. This one changes which jobs
    she is shown, so it runs where the number is RENDERED — the Direction payload's
    Level step. On a CV read it would reshape her matches with nothing on screen to
    say so, which is the silent enrichment `964f1587` ruled out."""
    assert "cv_years" not in dict(forward_pass.PASSES)


def test_story_reservoir_banks_lazily_on_tailor_or_prep_not_plain_cv_read(wired):
    """80%+ of CV uploaders never open Tailor or Prep. Plain `/cv` reads must not
    fan out `story_ingest` + OpenRouter embeddings; entering Tailor/Prep/Reservoir
    (`on_story_reservoir_needed`) banks the baseline once."""
    _db, banked = wired
    assert "baseline_bank" not in dict(forward_pass.PASSES)
    forward_pass.on_cv_read("u1")
    assert banked == []

    assert forward_pass.on_story_reservoir_needed("u1") is True
    assert len(banked) == 1
    assert banked[0]["user"] == "u1"
    assert banked[0]["source"] == career_reservoir.BASELINE_BANK_SOURCE


# ── The Career Path title that nobody chose ──────────────────────────────────
# 20260909120000 replaced corpus-label titles ("Custom Software Engineer") in
# PROFILES with the family name; snapshots kept the label. 38 people, all
# title-only drift, all snapshots from 2026-09-07 or earlier. Career Path renders
# the snapshot title.


def _snap(title: str, family: str = "Software Development") -> dict:
    return {"id": "s1", "role_title": title, "role_family": family}


def test_a_snapshot_titled_by_its_family_is_left_alone(monkeypatch):
    monkeypatch.setattr(forward_pass.debounce, "claim", lambda *_a: pytest.fail("no claim"))

    assert forward_pass.on_career_path_read("u1", _snap("Software Development")) is False
    assert forward_pass.on_career_path_read("u1", None) is False


def test_a_label_the_user_never_chose_is_brought_forward_once(monkeypatch):
    from app.services import background

    claims: set[str] = set()
    monkeypatch.setattr(
        forward_pass.debounce, "claim",
        lambda key, ttl: key not in claims and not claims.add(key),
    )
    enqueued: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        background, "enqueue", lambda lane, name, **kw: enqueued.append((name, kw["payload"])),
    )

    assert forward_pass.on_career_path_read("u1", _snap("Custom Software Engineer")) is True
    assert forward_pass.on_career_path_read("u1", _snap("Custom Software Engineer")) is False
    assert enqueued == [("career_target_sync", {"user_id": "u1"})]


def test_the_sync_writes_only_a_canonical_direction(monkeypatch, snapshot_writes):
    """A pass never supersedes: restore_scope_from_snapshot needs the family a
    stale snapshot still holds for the people whose profile lost it."""
    import asyncio

    from app.services import career_target

    profiles = {
        "canonical": {"target_role_titles": ["Software Development"],
                      "target_roles": ["Software Development"], "target_seniority": "mid"},
        "scope_lost": {"target_role_titles": ["Software Development"], "target_roles": [],
                       "target_seniority": "mid"},
    }

    class _Users:
        def __init__(self, _db) -> None:  # noqa: ANN001
            pass

        def get_profile(self, user_id: str) -> dict:
            return profiles[user_id]

    monkeypatch.setattr(career_target, "UsersRepository", _Users)

    asyncio.run(career_target._career_target_sync({"user_id": "scope_lost"}, True))
    assert snapshot_writes.calls == []

    asyncio.run(career_target._career_target_sync({"user_id": "canonical"}, True))
    assert [params["p_role_title"] for _, params in snapshot_writes.calls] == ["Software Development"]


# ── Spec #78 R-CV5: 5-point Forward-Pass Enhancement Contract ────────────────


@pytest.mark.parametrize("pass_name,run", list(forward_pass.PASSES))
def test_every_cv_forward_pass_claims_before_touching_database(
    monkeypatch: pytest.MonkeyPatch, pass_name: str, run: Any,
) -> None:
    """A polled CV read must never fan out DB queries once the cooldown claim is held."""
    import app.database as database_mod

    monkeypatch.setattr(forward_pass.debounce, "claim", lambda _key, _ttl: False)
    monkeypatch.setattr(
        database_mod,
        "get_supabase_admin",
        lambda: pytest.fail(f"pass {pass_name!r} queried Supabase before winning debounce.claim"),
    )
    assert run("u1") is False


@pytest.mark.parametrize("pass_name,run", list(forward_pass.PASSES))
def test_every_cv_forward_pass_fails_soft_and_logs_structured_metric(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    pass_name: str,
    run: Any,
) -> None:
    """No forward pass may break the user-facing read it rides, nor fail in silence."""
    import logging
    import app.database as database_mod

    monkeypatch.setattr(forward_pass.debounce, "claim", lambda _key, _ttl: True)

    def _boom() -> Any:
        raise RuntimeError("postgrest outage")

    monkeypatch.setattr(database_mod, "get_supabase_admin", _boom)
    with caplog.at_level(logging.WARNING):
        assert run("u1") is False
    assert any(
        f"metric forward_pass.failed pass={pass_name}" in rec.getMessage()
        for rec in caplog.records
    ), f"pass {pass_name!r} swallowed an exception without logging metric forward_pass.failed"


def test_healthy_legacy_7key_baseline_pays_zero_redis_and_zero_db_ops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pre-`achievements` 7-key baseline normalized on read already has content
    and must cost 0 Redis claims and 0 Supabase queries on `GET /cv/versions`."""
    import app.database as database_mod
    from app.services.cv_structured_shape import normalize_structured

    legacy_7key = normalize_structured({
        "contact": {"name": "Ada"},
        "summary": "Distributed systems engineer with 6 years experience.",
        "education": [],
        "experience": [],
        "projects": [],
        "skills_line": None,
        "certs": [],
    })
    monkeypatch.setattr(
        forward_pass.debounce, "claim",
        lambda *_a: pytest.fail("healthy baseline must not touch Redis"),
    )
    monkeypatch.setattr(
        database_mod, "get_supabase_admin",
        lambda: pytest.fail("healthy baseline must not touch Supabase"),
    )
    assert forward_pass.enrich_missing_structured("u1", baseline={"id": 9, "cv_structured": legacy_7key}) is False


def test_cv_forward_pass_routes_and_notice_fingerprints_stay_registered() -> None:
    """Every CV read driving `forward_pass` stays registered under `_FORWARD` in
    `AI_PRICES`, and both CV break kinds produce valid Notice sightings."""
    from app.notice.fingerprint import cause_key_for
    from app.notice.types import Sighting
    from app.services.xp_policy import AI_PRICES

    forward_routes = set(AI_PRICES["forward_pass_reads"].routes)
    assert {"GET /cv/versions", "GET /cv/structured"} <= forward_routes
    assert AI_PRICES["forward_pass_reads"].exempt is not None

    for kind in ("cv_layout_missing", "cv_interface_stalled"):
        assert cause_key_for(Sighting.upload_guarantee(break_kind=kind)) == f"upload_guarantee:{kind}"
