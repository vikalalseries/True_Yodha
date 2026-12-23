"""The pre-flight order's invariants.

The one that matters most: **the ops payload is built from kept lines and
nothing else.** An unanswered guess is dropped at run time — never defaulted to
kept, never inferred from "well, Myro proposed it". Everything else here exists
because the surface promises it in writing on the review screen.
"""
from __future__ import annotations

from app.services.matching.targeting import MemoryFact, TargetingBrief
from app.services.preflight import lines as ops
from app.services.preflight import memory_import, payload
from tests.supabase_fake import InMemorySupabase

NOW = "2026-08-16T00:00:00+00:00"


def line(**kw) -> ops.OrderLine:
    base = dict(
        id=kw.pop("id", ops.new_id()),
        kind="wont_take",
        text="Large corporations",
        source="myro_inferred",
        origin="memory_import",
        status="unanswered",
    )
    base.update(kw)
    return ops.OrderLine(**base)


# ── the invariant ────────────────────────────────────────────────────────────


def test_ops_payload_carries_only_kept_lines():
    order = ops.Order(
        said="tech sales",
        lines=[
            line(kind="wont_take", text="Large corporations", status="kept"),
            line(kind="wont_take", text="Data scientist roles", status="dropped"),
            line(kind="wont_take", text="Consultative work", status="unanswered"),
            line(kind="lean", text="Senior IC tracks", status="unanswered"),
            line(kind="lean", text="Corporate functions", status="kept"),
            line(kind="goal", text="Staff engineer", status="unanswered"),
        ],
    )
    body = payload.project(order)
    assert body["deal_breakers"] == ["Large corporations"]
    assert body["lean"] == ["Corporate functions"]
    # An unanswered goal is not a goal — and it is not a CLEARED goal either.
    # This asserted `is None` until 2026-08-25, which is the destructive
    # behaviour itself: `None` reached `update_profile` and NULLed a stored
    # career_goal the user had never answered. Absent omits the key.
    assert "career_goal" not in body
    for value in ("Data scientist", "Consultative", "Senior IC", "Staff engineer"):
        assert value not in str(body)


def test_drop_unanswered_settles_everything_before_dispatch():
    order = ops.Order(lines=[line(status="unanswered"), line(status="kept"), line(status="dropped")])
    settled = ops.drop_unanswered(order)
    assert [x.status for x in settled.lines] == ["dropped", "kept", "dropped"]
    # Idempotent — a second pass moves nothing.
    assert ops.drop_unanswered(settled).to_dict() == settled.to_dict()


def test_an_empty_order_never_wipes_stored_targeting():
    # A user who opens the gate, says nothing and hits Run must not have their
    # role titles cleared by a PATCH carrying an empty list.
    body = payload.project(ops.Order())
    assert "target_role_titles" not in body
    # Vacuous against the old singular key after the 2026-08-28 rename — the
    # slot is `target_locations` now, and that is what must stay absent.
    assert "target_locations" not in body


def test_a_pay_floor_reaches_the_matcher_in_the_users_own_words():
    """This asserted `["Below ₹45L total comp"]` until 2026-08-28.

    `spec` is the PATCH body, so that prefix was persisted, re-seeded by
    `memory_import` as a `wont_take` line on the next open, and would have
    grown another "Below" on the run after that.

    Accepted trade, stated rather than hidden: the deal-breakers list reaches
    the brain as flat prose with no kind attached, so dropping the word costs
    one signal that this constraint is a floor. It is worth it — the screen
    still says PAY FLOOR on the plate, and a value that mutates every time it
    is read is a worse problem than a slightly thinner prompt line. If the
    prompt needs the word back it belongs at the prompt seam, not in storage.
    """
    order = ops.Order(lines=[line(kind="pay_floor", text="₹45L total comp", status="kept")])
    assert payload.project(order)["deal_breakers"] == ["₹45L total comp"]


def test_a_reseeded_pay_floor_collapses_instead_of_duplicating():
    """Why raw text fixes the round trip rather than just hiding a word.

    `pay_floor` and `wont_take` file to the SAME slot, so once both carry the
    user's own words they normalise to one dedupe key. The prod order that held
    both "less than 30 lakhs" and "Below less than 30 lakhs" heals on its next
    run.
    """
    order = ops.Order(lines=[
        line(kind="pay_floor", text="less than 30 lakhs", status="kept"),
        line(kind="wont_take", text="less than 30 lakhs", status="kept"),
    ])
    assert payload.project(order)["deal_breakers"] == ["less than 30 lakhs"]


# ── answering ────────────────────────────────────────────────────────────────


def test_yes_is_refused_on_a_line_myro_cannot_run():
    bad = line(kind="goal", text="No", unusable=True, source="user_said")
    order, entry = ops.keep(ops.Order(lines=[bad]), bad.id, now=NOW)
    assert entry is None
    assert order.find(bad.id).status == "unanswered"


def test_a_reword_counts_as_yes_and_is_user_reworded_forever():
    bad = line(kind="goal", text="No", unusable=True, source="user_said")
    order, _ = ops.reword(ops.Order(lines=[bad]), bad.id, "Staff engineer at a product company.", now=NOW)
    got = order.find(bad.id)
    assert got.status == "kept"
    assert got.source == "user_reworded"
    assert got.unusable is False
    assert got.original_text == "No"
    # Stored bare — the prose module adds the full stop back.
    assert got.text == "Staff engineer at a product company"
    # And a reworded line CAN then be kept, because the user just wrote it.
    assert ops.keep(order, bad.id, now=NOW)[1] is not None


def test_undo_restores_unanswered_rather_than_the_other_answer():
    guess = line(status="unanswered")
    order, entry = ops.drop(ops.Order(lines=[guess]), guess.id, now=NOW)
    assert order.find(guess.id).status == "dropped"
    restored = ops.undo(order, entry.id)
    assert restored.find(guess.id).status == "unanswered"
    assert restored.log == []


def test_undo_of_an_add_removes_the_line_outright():
    order, entry = ops.add(ops.Order(), kind="wont_take", text="Companies over 5,000 people")
    assert len(order.lines) == 1
    assert ops.undo(order, entry.id).lines == []


# ── importing ────────────────────────────────────────────────────────────────


def brief(profile=None, facts=()) -> TargetingBrief:
    return TargetingBrief(profile=profile or {}, facts=[MemoryFact(k, t) for k, t in facts])


def test_every_imported_guess_carries_a_source():
    guesses = memory_import.guesses_from(
        brief(facts=[("constraint", "No large corporations"), ("preference", "Prefers corporate functions")])
    )
    assert guesses
    for guess in guesses:
        assert guess.source
        assert guess.source_note, f"{guess.text} reached the screen with no attribution"


def test_a_stored_goal_is_not_re_asked():
    """An aspiration fact stays in memory and still reaches the brain; it is not
    turned into a question here."""
    guesses = memory_import.guesses_from(brief(facts=[("aspiration", "lead a platform team")]))
    assert all(g.kind not in ("goal", "strength") for g in guesses)


def test_a_soft_note_is_marked_soft_rather_than_filed_as_a_hard_no():
    guesses = memory_import.guesses_from(brief(facts=[("constraint", "Would rather avoid agency work")]))
    assert guesses[0].soft is True


def test_a_stored_wont_take_is_kept_not_re_asked():
    confirmed = memory_import.confirmed_from(brief(profile={"deal_breakers": ["No relocation"]}))
    assert [(c.status, c.text, c.source) for c in confirmed] == [("kept", "relocation", "user_said")]


def test_imported_ids_are_stable_across_reads():
    # A uuid minted per read would change between the GET that rendered a guess
    # and the PATCH that answers it, so every yes would 404.
    facts = [("constraint", "No large corporations")]
    first = memory_import.guesses_from(brief(facts=facts))
    second = memory_import.guesses_from(brief(facts=facts))
    assert [x.id for x in first] == [x.id for x in second]


def test_merge_keeps_the_users_answer_over_a_re_import():
    facts = [("constraint", "No large corporations")]
    imported = memory_import.guesses_from(brief(facts=facts))
    answered, _ = ops.keep(ops.Order(lines=imported), imported[0].id, now=NOW)
    merged = ops.merge_imports(answered, memory_import.guesses_from(brief(facts=facts)))
    assert len(merged.lines) == 1
    assert merged.lines[0].status == "kept"


def test_merge_stops_asking_about_a_note_the_user_deleted():
    imported = memory_import.guesses_from(brief(facts=[("constraint", "No large corporations")]))
    stored = ops.Order(lines=imported)
    assert ops.merge_imports(stored, []).lines == []
    # But an ANSWERED line is the user's now, and stays.
    answered, _ = ops.drop(stored, imported[0].id, now=NOW)
    assert len(ops.merge_imports(answered, []).lines) == 1


def test_import_dedupes_the_same_statement_across_kinds():
    guesses = memory_import.guesses_from(
        brief(
            facts=[
                ("work_mode", "Prefers onsite work"),
                ("preference", "Prefers onsite work"),
                ("preference", "Prefers corporate functions"),
            ]
        )
    )
    texts = {(g.kind, g.text) for g in guesses}
    assert ("wont_take", "Prefers onsite work") in texts
    assert ("lean", "Prefers onsite work") not in texts
    assert ("lean", "Prefers corporate functions") in texts


# ── profile-to-order reconciliation (one targeting truth) ───────────────────


def test_reconcile_replaces_kept_lines_and_preserves_role_family_and_tombstones():
    """When Mentor or Settings updates target_role_titles / target_locations /
    deal_breakers, an existing stored Order reconciles in place so MYRO SEARCH
    and user_profiles never disagree."""
    order = ops.Order(
        lines=[
            line(id="r1", kind="role", text="Supply Chain Manager", status="kept", role_family="Operations"),
            line(id="r2", kind="role", text="Account Management", status="kept", role_family="Sales"),
            line(id="l1", kind="location", text="Delhi", status="kept"),
            line(id="w1", kind="wont_take", text="Night shifts", status="dropped"),
            line(id="g1", kind="location", text="Mumbai", status="unanswered"),
            line(id="ln1", kind="lean", text="Consumer goods", status="kept"),
        ]
    )
    reconciled = ops.reconcile_from_profile_patch(
        order,
        {
            "target_role_titles": ["Supply Chain Manager", "Program Manager"],
            "target_locations": ["Mumbai", "Bengaluru"],
            "deal_breakers": ["No agency roles"],
        },
        now=NOW,
    )
    kept_roles = [x for x in reconciled.lines if x.kind == "role" and x.status == "kept"]
    assert [x.text for x in kept_roles] == ["Supply Chain Manager", "Program Manager"]
    assert kept_roles[0].role_family == "Operations"
    assert [x.text for x in reconciled.lines if x.kind == "location" and x.status == "kept"] == [
        "Mumbai", "Bengaluru",
    ]
    assert [x.text for x in reconciled.lines if x.kind == "wont_take" and x.status == "kept"] == [
        "agency roles",
    ]
    # Tombstones and untouched slots survive; duplicate unanswered guess dropped.
    assert any(x.id == "w1" and x.status == "dropped" for x in reconciled.lines)
    assert any(x.id == "ln1" and x.status == "kept" for x in reconciled.lines)
    assert not any(x.id == "g1" for x in reconciled.lines)


def test_sync_from_profile_patch_is_noop_without_existing_order_and_updates_when_present():
    repo = _write_path_repo()
    assert repo.sync_from_profile_patch("u1", {"target_locations": ["Mumbai"]}) is None
    assert repo._db.tables.get("preflight_orders", []) == []

    repo.mutate("u1", lambda o: replace_lines(o, [line(id="l1", kind="location", text="Delhi", status="kept")]))
    updated = repo.sync_from_profile_patch("u1", {"target_locations": ["Mumbai", "Bengaluru"]})
    assert updated is not None
    assert [x.text for x in updated.kept() if x.kind == "location"] == ["Mumbai", "Bengaluru"]


def test_a_lean_rewrite_is_two_round_trips_not_two_per_lean():
    """`replace_authored_leans` ran inside POST /preflight/run. Deleting and
    inserting one row at a time meant a user with 19 confirmed leans paid 38
    sequential requests inside the call that starts their search — the client
    timed out at 15s, the user pressed Run again, and was charged again."""
    from app.services import onboarding_service

    calls: list[str] = []

    class FakeRepo:
        def list_active(self, user_id, kinds=None):
            return [{"id": f"m{i}", "text": f"lean {i}", "source": "authored"} for i in range(19)]

        def delete_many(self, user_id, ids):
            calls.append(f"delete_many:{len(ids)}")

        def add_many(self, user_id, rows, **kw):
            calls.append(f"add_many:{len(rows)}")

        def delete(self, *a, **kw):  # pragma: no cover — must not be reached
            calls.append("delete")

        def add(self, *a, **kw):  # pragma: no cover — must not be reached
            calls.append("add")

    import app.repositories.user_memory as memory_module

    original = memory_module.UserMemoryRepository
    memory_module.UserMemoryRepository = lambda db: FakeRepo()  # type: ignore[assignment]
    try:
        onboarding_service.replace_authored_leans(object(), "u1", ["a", "b", "c"])
    finally:
        memory_module.UserMemoryRepository = original  # type: ignore[assignment]

    assert calls == ["delete_many:19", "add_many:3"]
    assert "delete" not in calls and "add" not in calls


# ── how many questions a screen may ask ──────────────────────────────────────


def _brief(facts):
    from app.services.matching.targeting import MemoryFact, TargetingBrief

    return TargetingBrief(
        profile={}, facts=[MemoryFact(kind=k, text=t) for k, t in facts]
    )


def test_guesses_never_exceed_the_slot_that_would_hold_them():
    """One prod order held 53 lines and 37 rejections. `brief.facts` is uncapped
    — the 8-fact cap in `targeting` is the ranking prompt's — so a user with 66
    notes met about forty questions in slots that hold six. Proposing twenty
    into a six-slot budget guarantees fourteen rejections whatever they want."""
    from app.services.preflight import memory_import

    brief = _brief(
        [("constraint", f"no thing {i}") for i in range(20)]
        + [("preference", f"likes {i}") for i in range(15)]
    )
    guesses = memory_import.guesses_from(brief)
    assert sum(1 for g in guesses if g.kind == "wont_take") == 6
    assert sum(1 for g in guesses if g.kind == "lean") == 6


def test_the_cap_is_read_from_the_resolver_not_picked():
    """A number typed here would drift from the slot it is protecting."""
    from app.services.preflight import memory_import, spec

    brief = _brief([("constraint", f"no thing {i}") for i in range(30)])
    kept = sum(1 for g in memory_import.guesses_from(brief) if g.kind == "wont_take")
    assert kept == spec.SLOT_ARITY["deal_breakers"]


def test_a_note_said_more_than_once_wins_the_budget():
    """Repetition is the only evidence of strength this module has: the
    distiller filing the same note twice means the user said it twice."""
    from app.services.preflight import memory_import

    brief = _brief(
        [("constraint", f"filler {i}") for i in range(6)]
        + [("constraint", "no night shifts"), ("constraint", "no night shifts")]
    )
    texts = [g.text for g in memory_import.guesses_from(brief) if g.kind == "wont_take"]
    assert "night shifts" in texts


def test_capping_does_not_reshuffle_what_survives():
    """The ranking decides WHICH guesses survive, never where they sit — a
    screen that reorders itself between opens is one the user cannot learn."""
    from app.services.preflight import memory_import

    brief = _brief([("constraint", f"no thing {i}") for i in range(10)])
    texts = [g.text for g in memory_import.guesses_from(brief) if g.kind == "wont_take"]
    assert texts == sorted(texts, key=lambda t: int(t.split()[-1]))


# ── concurrent writes ────────────────────────────────────────────────────────


def _write_path_repo():
    """An OrderRepository over a fake row store.

    Nothing is stubbed. A write reads the STORED row and nothing else — no
    profile, no `user_memory`, no CV count — which is the whole point of
    `load_stored`, so a fake DB with one table is enough to exercise it.
    """
    from app.services.preflight import repository as repo_module

    return repo_module.OrderRepository(InMemorySupabase())  # type: ignore[arg-type]


def _order_row(repo) -> dict:
    [row] = repo._db.tables["preflight_orders"]
    return row


def _order_reads(repo) -> int:
    return sum(q.op == "select" for q in repo._db.queries)


def test_a_write_reads_the_stored_row_and_nothing_else():
    """Answering one line used to re-read the profile, re-scan `user_memory`,
    re-import every note and count CV versions before touching the order — five
    sequential round trips at a ~165ms floor each. That is the 1.5-4.1s per tap
    in the 2026-08-21 logs."""
    repo = _write_path_repo()
    repo.mutate("u1", lambda o: replace_lines(o, [line(id="a", text="A")]))
    reads = _order_reads(repo)
    repo.mutate("u1", lambda o: ops.keep(o, "a", now=NOW)[0])
    assert _order_reads(repo) - reads == 1, "one read per write, not five"


def test_a_concurrent_answer_is_replayed_not_clobbered():
    """Two answers in flight both read the same `lines` array; without the
    guard the second write erases the first. Silently — the response looks
    right, the row is wrong, and the run dispatches from the row."""
    repo = _write_path_repo()
    a = line(id="a", text="A")
    b = line(id="b", text="B")
    repo.mutate("u1", lambda o: replace_lines(o, [a, b]))

    # Simulate a stale writer: capture the order, let another write land, then
    # try to write from the stale copy.
    stale = repo.load_stored("u1")
    repo.mutate("u1", lambda o: ops.keep(o, "a", now=NOW)[0])
    assert repo._write("u1", stale, expected=stale.updated_at) is None, "stale write must be refused"

    # And the retrying path still lands, on top of the other answer.
    repo.mutate("u1", lambda o: ops.drop(o, "b", now=NOW)[0])
    final = repo.load_stored("u1")
    assert final.find("a").status == "kept", "the first answer survived"
    assert final.find("b").status == "dropped", "the second answer landed"


def replace_lines(order: ops.Order, lines: list) -> ops.Order:
    import dataclasses
    return dataclasses.replace(order, lines=lines)


def test_a_recent_run_is_reported_instead_of_charged_again():
    from datetime import datetime, timedelta, timezone

    repo = _write_path_repo()
    repo.mutate("u1", lambda o: o)
    assert repo.recent_run("u1", within_seconds=90) is None, "no run yet"

    repo.save("u1", repo.load_stored("u1"), ticket_id="tick-1")
    assert repo.recent_run("u1", within_seconds=90) == "tick-1"

    # Outside the window it is a genuine second search, not a double click.
    _order_row(repo)["last_run_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=600)
    ).isoformat()
    assert repo.recent_run("u1", within_seconds=90) is None


# ── the twin ─────────────────────────────────────────────────────────────────


def test_a_statement_already_on_the_order_is_not_re_imported_under_a_second_ref():
    """The prod defect behind `Won't take · 15 of 6`.

    A deal-breaker lives in `user_memory` as a distiller note AND, the moment a
    run projects it, in `user_profiles.deal_breakers`. The two imports hash
    different refs for one statement, so ref-only dedupe appended a twin on
    every read after the first run. On screen the twin rendered as a settled
    plate beside the conflict holding its original.
    """
    facts = [("constraint", "No large corporations")]
    guess = memory_import.guesses_from(brief(facts=facts))[0]
    answered, _ = ops.keep(ops.Order(lines=[guess]), guess.id, now=NOW)

    # Next read: the run has written the answer to the profile column, so the
    # same statement now arrives from BOTH stores under two different refs.
    reread = brief(profile={"deal_breakers": ["No large corporations"]}, facts=facts)
    candidates = memory_import.confirmed_from(reread) + memory_import.guesses_from(reread)
    assert len({c.ref for c in candidates}) == 2, "two stores, two refs — that is the setup"

    merged = ops.merge_imports(answered, candidates)
    # Stored bare: both importers strip the leading "No ".
    assert [x.text for x in merged.lines] == ["large corporations"]
    assert merged.lines[0].status == "kept", "the user's answer survives the re-import"

    # And it stays at one however many times the modal is opened.
    assert len(ops.merge_imports(merged, candidates).lines) == 1


def test_the_same_statement_in_two_slots_is_not_a_duplicate():
    """Cross-slot repeats are contradictions for the resolver to report — the
    importer must not silently swallow one half of the clash."""
    order = ops.Order(lines=[line(kind="wont_take", text="Large corporations", status="kept")])
    merged = ops.merge_imports(
        order, [line(kind="lean", text="Large corporations", status="unanswered")]
    )
    assert len(merged.lines) == 2
    assert payload.client_report(ops.keep(merged, merged.lines[1].id, now=NOW)[0])["conflicts"]


# ── the work ─────────────────────────────────────────────────────────────────


def test_stored_role_titles_arrive_as_kept_lines():
    """The slot that defines the search is imported like the two that narrow it.

    Without this every returning user opened the modal with "The work" empty —
    and the run still dispatched, on titles the modal had just declined to show.
    """
    confirmed = memory_import.confirmed_from(
        brief(profile={"target_role_titles": ["Enterprise Sales", "Account Executive"]})
    )
    roles = [c for c in confirmed if c.kind == "role"]
    assert [r.text for r in roles] == ["Enterprise Sales", "Account Executive"]
    assert all(r.status == "kept" and r.source == "user_said" for r in roles)
    # Titles only. `target_roles` is the matcher's derived read model; feeding it
    # back would put a cluster name on screen as a title the user never wrote.
    derived = memory_import.confirmed_from(brief(profile={"target_roles": ["General Sales Practices"]}))
    assert [c for c in derived if c.kind == "role"] == []


def test_the_projected_spec_carries_the_roles_on_screen():
    order = ops.Order(
        lines=[
            line(kind="role", text="Enterprise Sales", status="kept", origin="preflight", source="user_said"),
            line(kind="wont_take", text="Large corporations", status="kept"),
        ]
    )
    assert payload.project(order)["target_role_titles"] == ["Enterprise Sales"]


def _stub_brief(monkeypatch, facts):
    """Point the repository's targeting read at a fixed brief. Restored by
    pytest, so a leaked global cannot decide another test's imports."""
    from app.services.preflight import repository as repo_module

    fixed = brief(facts=facts)
    monkeypatch.setattr(repo_module.targeting, "for_preflight", lambda db, uid: fixed)
    monkeypatch.setattr(
        repo_module, "UsersRepository",
        lambda db: type("U", (), {"has_baseline_cv": lambda self, uid: True})(),
    )


def test_the_open_materialises_its_guesses_so_a_write_can_find_them(monkeypatch):
    """The guarantee the whole write path now rests on.

    A guess exists only in the MERGED order, so while writes re-imported on
    every call they could find it. Now they read the stored row — which means
    the open has to have written the guess down before the client is handed its
    id, or every yes 404s.
    """
    repo = _write_path_repo()
    _stub_brief(monkeypatch, [("constraint", "No large corporations")])

    guess = repo.load_bundle("u1").order.lines[0]
    assert guess.status == "unanswered"

    # The write reads the stored row alone and still finds it.
    stored = repo.load_stored("u1")
    assert stored.find(guess.id) is not None, "the guess was never written down"

    answered = repo.mutate("u1", lambda o: ops.keep(o, guess.id, now=NOW)[0])
    assert answered.find(guess.id).status == "kept"


def test_a_second_open_learns_nothing_and_writes_nothing(monkeypatch):
    """`merge_imports` is idempotent, so materialising costs one write on the
    open that actually learns something and nothing on every open after."""
    repo = _write_path_repo()
    _stub_brief(monkeypatch, [("constraint", "No large corporations")])

    repo.load_bundle("u1")
    stamped = _order_row(repo)["updated_at"]
    repo.load_bundle("u1")
    assert _order_row(repo)["updated_at"] == stamped, "a second open rewrote the row"


# ── seeding the order from the stored profile ────────────────────────────────


def test_every_stored_location_is_seeded_not_just_the_scalar():
    """The kept lines ARE what Run writes back.

    Seeding one city for a user who stored three did not merely under-report
    the search — opening the modal and pressing Run wrote the narrower list
    over the wider one. A delete disguised as a read.
    """
    confirmed = memory_import.confirmed_from(
        brief(profile={
            "target_location": "Mumbai",
            "target_locations": ["Mumbai", "Bengaluru", "Pune"],
        })
    )
    cities = [x.text for x in confirmed if x.kind == "location"]
    assert cities == ["Mumbai", "Bengaluru", "Pune"]


def test_the_legacy_scalar_alone_seeds_no_location():
    """`target_location` is a synced copy, never a source (CONTEXT → Targeting Brief)."""
    confirmed = memory_import.confirmed_from(brief(profile={"target_location": "Mumbai."}))
    assert [x.text for x in confirmed if x.kind == "location"] == []


def test_a_repeated_city_is_seeded_once():
    confirmed = memory_import.confirmed_from(
        brief(profile={"target_locations": ["Mumbai", "mumbai", "Bengaluru"]})
    )
    assert [x.text for x in confirmed if x.kind == "location"] == ["Mumbai", "Bengaluru"]


def test_seeded_location_ids_are_derived_from_the_city():
    """Per the order's invariant: an imported line's id comes from its source.

    A uuid minted per read changes between the GET that renders the line and
    the PATCH that answers it, so every yes 404s.
    """
    first = memory_import.confirmed_from(brief(profile={"target_locations": ["Mumbai", "Pune"]}))
    again = memory_import.confirmed_from(brief(profile={"target_locations": ["Mumbai", "Pune"]}))
    assert [x.id for x in first] == [x.id for x in again]
    assert len({x.id for x in first}) == len(first)
