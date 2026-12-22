"""Tailor with Mentor — weave service + interview + router (grill locks 2026-07-16)."""
import asyncio
import json
import logging

from app.services import cv_weave, cv_weave_cache, cv_weave_interview, jd_coverage
from app.services.xp_policy import JOB_PASS_COINS
from app.services.cv_weave_interview import StoryMaterial
from app.services.jd_coverage import CoverageItem


def _run(coro):
    return asyncio.run(coro)


CV = {
    "contact": {"name": "A"},
    "summary": "Old summary",
    "skills_line": "Sales, GTM",
    "experience": [
        {"role": "BD Manager", "company": "Capgemini", "dates": "2023–now", "bullets": [
            "Generated over $500K in sales of GCP, AWS, and Azure platforms to clients.",
            "Connected with clients at Capgemini to understand their cloud service needs",
        ]},
        {"role": "Analyst", "company": "JLL", "dates": "2021–2023", "bullets": [
            "Orchestrated migration of 50+ legacy datasets on Cloud.",
        ]},
    ],
    "education": [{"school": "X"}],
}


# ── source shape + fingerprint ─────────────────────────────────────────────────

def test_experience_blocks_indexed():
    blocks = cv_weave.experience_blocks(CV)
    assert [b["index"] for b in blocks] == [0, 1]
    assert blocks[0]["company"] == "Capgemini"
    assert len(blocks[0]["bullets"]) == 2


def test_weave_cache_bare_and_envelope():
    proposal = {"fingerprint": "abc", "roles": []}
    bare = cv_weave_cache.dump(proposal)
    assert cv_weave_cache.load(bare) == cv_weave_cache.WeaveCache(proposal=proposal)
    stamped = cv_weave_cache.dump(
        proposal, applied_version_id=99, accepted_roles=[0], decided_roles=[0, 1],
    )
    hit = cv_weave_cache.load(stamped)
    assert hit is not None
    assert hit.proposal == proposal and hit.applied_version_id == 99
    assert hit.accepted_roles == (0,) and hit.decided_roles == (0, 1)
    assert cv_weave_cache.load(None) is None
    assert cv_weave_cache.load("{") is None


def test_fingerprint_changes_with_bullets():
    fp1 = cv_weave.source_fingerprint(CV)
    changed = json.loads(json.dumps(CV))
    changed["experience"][0]["bullets"].append("New line")
    assert fp1 != cv_weave.source_fingerprint(changed)
    assert fp1 == cv_weave.source_fingerprint(json.loads(json.dumps(CV)))


# ── parse ──────────────────────────────────────────────────────────────────────

def _blocks():
    return cv_weave.experience_blocks(CV)


def test_parse_valid_proposal():
    raw = json.dumps({
        "summary": "Tailored summary",
        "skills_line": None,
        "roles": [{
            "role_index": 0, "why": "Speaks the JD language.",
            "bullets": [{"text": "Sold $500K of GCP, AWS, and Azure platforms to Capgemini clients, owning cloud-need discovery.",
                         "from": [0, 1], "story_ids": ["s1"], "used_answer": True}],
            "dropped": [],
        }],
    })
    parsed = cv_weave.parse_weave_response(raw, _blocks())
    assert parsed is not None
    assert parsed["summary"] == "Tailored summary"
    assert parsed["roles"][0]["bullets"][0]["from"] == [0, 1]


def test_parse_accounting_violation_drops_role():
    # Old bullet 1 neither referenced nor dropped → the role must fall away.
    raw = json.dumps({"roles": [{
        "role_index": 0, "why": "",
        "bullets": [{"text": "One line.", "from": [0], "story_ids": [], "used_answer": False}],
        "dropped": [],
    }]})
    assert cv_weave.parse_weave_response(raw, _blocks()) is None


def test_parse_bad_indices_and_fences():
    raw = "```json\n" + json.dumps({"roles": [{
        "role_index": 9, "bullets": [{"text": "x", "from": [0]}], "dropped": [],
    }], "summary": "Kept"}) + "\n```"
    parsed = cv_weave.parse_weave_response(raw, _blocks())
    assert parsed is not None and parsed["roles"] == [] and parsed["summary"] == "Kept"


def test_parse_garbage_is_none():
    assert cv_weave.parse_weave_response("not json", _blocks()) is None
    assert cv_weave.parse_weave_response('{"roles": []}', _blocks()) is None


# ── guards ─────────────────────────────────────────────────────────────────────

def _entry(text, frm, dropped):
    return {"bullets": [{"text": text, "from": frm, "story_ids": [], "used_answer": False}],
            "dropped": dropped, "why": ""}


def test_guard_names_a_lost_number():
    old = ["Generated over $500K in sales of GCP, AWS, and Azure platforms to clients."]
    entry = _entry("Sold GCP, AWS, and Azure platforms to clients.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "") == "number_lost"


def test_guard_names_a_foreign_number():
    old = ["Connected with clients at Capgemini to understand cloud needs."]
    entry = _entry("Drove $2M in Capgemini client cloud deals.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "") == "foreign_number"


def test_guard_allows_number_from_answer_material():
    old = ["Connected with clients at Capgemini to understand cloud needs."]
    entry = _entry("Drove $2M in Capgemini client cloud deals.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "I closed $2M in deals") is None


def test_guard_names_lost_substance():
    old = ["Delivered pitches for Life Sciences, Energy, and Aerospace clients at Capgemini."]
    entry = _entry("Delivered pitches for key clients at Capgemini.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "") == "substance_lost"


def test_guard_allows_dropping_a_bullet():
    old = ["Generated $500K in GCP sales.", "Attended weekly standups."]
    entry = {"bullets": [{"text": "Generated $500K in GCP sales for enterprise clients.",
                          "from": [0], "story_ids": [], "used_answer": False}],
             "dropped": [1], "why": ""}
    assert cv_weave.role_guard_refusal(old, entry, "enterprise clients") is None


# ── proposal build + compose ───────────────────────────────────────────────────

def _coverage():
    return [
        CoverageItem(requirement="Sell multi-cloud platforms", status="covered", story_id="s1",
                     story_title="Cloud Platform Enablement Sales"),
        CoverageItem(requirement="Own India territory", status="gap"),
    ]


def test_build_proposal_guard_fail_falls_back_to_original():
    parsed = {
        "summary": None, "skills_line": None,
        "roles": [{
            "role_index": 0, "why": "w",
            # Loses the $500K → guard must reject; role falls back unchanged.
            "bullets": [{"text": "Sold cloud platforms to clients.", "from": [0, 1],
                         "story_ids": [], "used_answer": False}],
            "dropped": [],
        }],
    }
    proposal = cv_weave.build_proposal(CV, parsed, [], [], _coverage())
    assert proposal is not None
    assert proposal["roles"][0]["guarded"] is True
    assert proposal["roles"][0]["changed"] is False
    # The role fell back, and the opening still leads with the current seat.
    assert proposal["summary"] == "BD Manager at Capgemini. Old summary"


def test_a_refused_role_logs_the_rule_that_refused_it(caplog):
    """FD5 (2026-10-22): the metric named the role, not the rule, so nobody could
    say which law to look at before loosening the guard."""
    parsed = {
        "summary": None, "skills_line": None,
        "roles": [{
            "role_index": 0, "why": "w",
            "bullets": [{"text": "Sold cloud platforms to clients.", "from": [0, 1],
                         "story_ids": [], "used_answer": False}],
            "dropped": [],
        }],
    }
    with caplog.at_level(logging.WARNING):
        cv_weave.build_proposal(CV, parsed, [], [], _coverage())
    assert "metric cv_weave.role_guard_failed role_index=0 rule=number_lost" in caplog.text


def test_build_proposal_provenance_and_counts():
    parsed = {
        "summary": "New summary", "skills_line": None,
        "roles": [{
            "role_index": 0, "why": "Aligns to the ask.",
            "bullets": [{
                "text": "Generated over $500K selling GCP, AWS, and Azure platforms to Capgemini clients, owning cloud-need discovery.",
                "from": [0, 1], "story_ids": ["s9"], "used_answer": True,
            }],
            "dropped": [],
        }],
    }
    stories = [StoryMaterial(id="s9", title="Cloud Platform Enablement Sales", pointer="", result="", metric_values=[])]
    proposal = cv_weave.build_proposal(CV, parsed, stories, [{"text": "extra"}], _coverage())
    assert proposal is not None
    assert proposal["changed_roles"] == 1
    role0 = proposal["roles"][0]
    assert role0["changed"] and not role0["guarded"]
    b = role0["bullets"][0]
    assert len(b["from_lines"]) == 2
    assert b["story_titles"] == ["Cloud Platform Enablement Sales"]
    assert b["used_answer"] is True
    # role 1 untouched but present for the stepper
    assert proposal["roles"][1]["changed"] is False
    assert proposal["roles"][1]["bullets"][0]["text"].startswith("Orchestrated")
    assert proposal["asks_unproven"] == 1


def test_compose_weave_applies_only_accepted():
    proposal = {
        "summary": "New summary", "skills_line": "GTM, Cloud",
        "roles": [
            {"role_index": 0, "changed": True,
             "bullets": [{"text": "Merged line."}], "dropped_lines": []},
            {"role_index": 1, "changed": True,
             "bullets": [{"text": "Other line."}], "dropped_lines": []},
        ],
    }
    out = cv_weave.compose_weave(CV, proposal, {0}, accept_summary=True, accept_skills_line=False)
    assert out["experience"][0]["bullets"] == ["Merged line."]
    assert out["experience"][1]["bullets"] == CV["experience"][1]["bullets"]  # not accepted
    assert out["summary"] == "New summary"
    assert out["skills_line"] == "Sales, GTM"  # flag off
    assert CV["experience"][0]["bullets"][0].startswith("Generated")  # source untouched


def test_land_role_take_does_not_rewrite_a_sibling():
    # Google Docs: Take role 1 must not revert a reword already on role 0.
    draft = json.loads(json.dumps(CV))
    draft["experience"][0]["bullets"] = ["I reworded this after Take."]
    proposal = {
        "summary": None, "skills_line": None,
        "roles": [
            {"role_index": 0, "changed": True, "bullets": [{"text": "Mentor 0."}]},
            {"role_index": 1, "changed": True, "bullets": [{"text": "Mentor 1."}]},
        ],
    }
    out = cv_weave.land_role(draft, proposal, 1, action="take", master=CV)
    assert out["experience"][0]["bullets"] == ["I reworded this after Take."]
    assert out["experience"][1]["bullets"] == ["Mentor 1."]
    undone = cv_weave.land_role(out, proposal, 1, action="undo", master=CV)
    assert undone["experience"][1]["bullets"] == CV["experience"][1]["bullets"]
    assert undone["experience"][0]["bullets"] == ["I reworded this after Take."]


def test_land_role_original_pointer_puts_the_old_line_back():
    proposal = {
        "summary": None, "skills_line": None,
        "roles": [{
            "role_index": 0, "changed": True,
            "bullets": [
                {"text": "Mentor rewrite.", "from_lines": ["Generated $2M pipeline."]},
                {"text": "Keep this Mentor line.", "from_lines": ["Old other."]},
            ],
        }],
    }
    out = cv_weave.land_role(
        CV, proposal, 0, action="take", master=CV, original_indexes=[0],
    )
    assert out["experience"][0]["bullets"] == [
        "Generated $2M pipeline.",
        "Keep this Mentor line.",
    ]


def test_original_on_a_MERGED_line_restores_both_lines_not_one_glued_one():
    proposal = {
        "summary": None, "skills_line": None,
        "roles": [{
            "role_index": 0, "changed": True,
            "bullets": [{
                "text": "One line that merged two.",
                "from_lines": ["Grew pipeline 40%.", "Ran the EMEA desk."],
            }],
        }],
    }
    out = cv_weave.land_role(
        CV, proposal, 0, action="take", master=CV, original_indexes=[0],
    )
    assert out["experience"][0]["bullets"] == [
        "Grew pipeline 40%.",
        "Ran the EMEA desk.",
    ], "a merge un-merges — it must not land as a run-on"


def test_the_why_is_addressed_to_the_reader_not_written_in_their_voice():
    # The bullets are ghost-written first person; the rationale is Myro talking
    # TO them. One system prompt serves both, so the split is stated in it.
    assert '"you"' in cv_weave._TASK
    assert 'never \"I\" or \"my\" there' in cv_weave._TASK


def test_normalize_section_order_drops_unknown_and_fills_rest():
    from app.services.cv_section_order import normalize_section_order
    assert normalize_section_order(["certs", "bogus", "summary"])[0] == "certs"
    assert "experience" in normalize_section_order(["certs"])


# ── weave (LLM, stubbed) ───────────────────────────────────────────────────────

class _FakeProvider:
    def __init__(self, raw):
        self._raw = raw

    async def complete(self, messages, max_tokens=None):
        return self._raw


def test_weave_end_to_end_stubbed():
    raw = json.dumps({
        "summary": None, "skills_line": None,
        "roles": [{
            "role_index": 1, "why": "Cloud migration speaks to the JD.",
            "bullets": [{"text": "Orchestrated migration of 50+ legacy datasets to Cloud for enterprise clients.",
                         "from": [0], "story_ids": [], "used_answer": True}],
            "dropped": [],
        }],
    })
    proposal = _run(cv_weave.weave(
        job_title="Sales Specialist", company="Oracle", jd_text="JD text",
        coverage_items=_coverage(), cv_structured=CV, stories=[],
        answers=[{"requirement": "x", "text": "for enterprise clients"}],
        provider=_FakeProvider(raw),
    ))
    assert proposal is not None
    assert proposal["changed_roles"] == 1
    assert proposal["fingerprint"] == cv_weave.source_fingerprint(CV)


def test_weave_empty_cv_is_none():
    assert _run(cv_weave.weave(
        job_title="t", company="c", jd_text="jd", coverage_items=[],
        cv_structured={"experience": []}, stories=[], answers=[],
        provider=_FakeProvider("{}"),
    )) is None


# ── interview: follow-up rule ──────────────────────────────────────────────────

def test_follow_up_thin_answer():
    assert cv_weave_interview.follow_up_for("Yes I have sold GCP, Azure, AWS solutions.") is not None


def test_follow_up_passes_with_figures_or_length():
    assert cv_weave_interview.follow_up_for("Sold $500K of GCP to 12 clients") is None
    long = " ".join(["word"] * 30)
    assert cv_weave_interview.follow_up_for(long) is None


# ── interview: option mining (fake vectors + repo) ─────────────────────────────

def test_build_interview_mines_story_and_cv_options(monkeypatch):
    VEC = {
        "Own India territory": [1.0, 0.0, 0.0],
        # story s1 close to the requirement; CV bullet mid; second story far
        "story-s1": [0.9, 0.1, 0.0],
        "story-s2": [0.0, 1.0, 0.0],
        "Generated over $500K in sales of GCP, AWS, and Azure platforms to clients.": [0.7, 0.3, 0.0],
        "Connected with clients at Capgemini to understand their cloud service needs": [0.0, 0.2, 1.0],
        "Orchestrated migration of 50+ legacy datasets on Cloud.": [0.0, 0.1, 1.0],
    }

    async def _embed(texts):
        return [VEC.get(t, [0.0, 0.0, 1.0]) for t in texts]

    monkeypatch.setattr(cv_weave_interview.embeddings, "embed_texts", _embed)

    class _Repo:
        def __init__(self, _db=None):
            pass

        def story_embeddings(self, _u):
            return [{"id": "s1", "embedding": VEC["story-s1"]},
                    {"id": "s2", "embedding": VEC["story-s2"]}]

        def list_stories(self, _u):
            return [
                {"id": "s1", "title": "Cloud Platform Enablement Sales", "narrative": {"result": "Sold platforms"}},
                {"id": "s2", "title": "Unrelated", "narrative": {}},
            ]

        def story_pointers(self, _u, ids):
            return [{"story_id": "s1", "is_canonical": True, "text": "Sold GCP, AWS and Azure to clients."}]

    import app.database as database_mod
    import app.repositories.career_reservoir as reservoir_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: None)
    monkeypatch.setattr(reservoir_mod, "CareerReservoirRepository", _Repo)

    items = [CoverageItem(requirement="Own India territory", status="gap")]
    questions = _run(cv_weave_interview.build_interview("u1", items, CV))
    assert len(questions) == 1
    kinds = [o.kind for o in questions[0].options]
    assert "story" in kinds and "cv" in kinds
    story_opt = next(o for o in questions[0].options if o.kind == "story")
    assert story_opt.story_id == "s1"
    assert story_opt.detail == "Sold GCP, AWS and Azure to clients."  # canonical pointer join
    assert all(o.story_id != "s2" for o in questions[0].options)  # below OPTION_MIN


def test_build_interview_covered_asks_skipped():
    items = [CoverageItem(requirement="Sell platforms", status="covered", story_id="s1")]
    assert _run(cv_weave_interview.build_interview("u1", items, CV)) == []


# ── jd_coverage: CV-bullet leg + source round-trip ─────────────────────────────

def test_coverage_cv_bullet_pass_upgrades_gap(monkeypatch):
    VEC = {
        "Sell multi-cloud platforms": [1.0, 0.0],
        "Generated over $500K in sales of GCP, AWS, and Azure platforms to clients.": [0.95, 0.05],
    }

    async def _embed(texts):
        return [VEC.get(t, [0.0, 1.0]) for t in texts]

    import app.services.embeddings as embeddings_mod
    monkeypatch.setattr(embeddings_mod, "embed_texts", _embed)

    provider = _FakeProvider(
        '{"requirements": ["Experience with cloud platforms such as AWS, Azure, and GCP"]}'
    )

    async def _no_stories(user_id, query, k=1):
        return []

    async def _no_stories_many(user_id, queries, *, k=4, qvecs=None):
        return [[] for _ in queries]

    monkeypatch.setattr(jd_coverage.memory_recall, "recall_stories_many", _no_stories_many)
    result = _run(jd_coverage.assess(
        "u1", "A long enough job description prose here.", provider,
        cv_lines=jd_coverage.bullets_from_cv(CV),
    ))
    item = result.requirements[0]
    assert item.status == "covered"
    assert item.source == "cv"
    assert item.story_pointer.startswith("Generated over $500K")


def test_coverage_source_survives_payload_round_trip():
    result = jd_coverage.CoverageResult(
        requirements=[CoverageItem(requirement="R", status="covered", story_title="On your CV",
                                   story_pointer="line", similarity=0.8, source="cv")],
        covered=1, weak=0, gap=0,
    )
    hit = jd_coverage.payload_to_result(jd_coverage.result_to_payload(result))
    assert hit is not None
    assert hit[0].requirements[0].source == "cv"


def test_bullets_from_cv_flattens_experience_and_projects():
    cv = {"experience": [{"bullets": ["a", ""]}], "projects": [{"bullets": ["b"]}]}
    assert jd_coverage.bullets_from_cv(cv) == ["a", "b"]
    assert jd_coverage.bullets_from_cv(None) == []


# ── router ─────────────────────────────────────────────────────────────────────

class _JobsRepo:
    def __init__(self):
        self.deepenings: dict[str, str] = {}

    def get_jobs_by_ids(self, _ids):
        return [{"job_id": "j1", "job_title": "Sales Specialist", "company_name": "Oracle",
                 "job_description": "Own the full sales cycle for mid-market accounts: prospect, qualify, demo and close. " * 5}]

    def get_deepening(self, _u, _j, key):
        return self.deepenings.get(key)

    def upsert_deepening(self, _u, _j, key, text):
        self.deepenings[key] = text


class _CVRepo:
    def __init__(self):
        self.created = []
        self.draft = None

    def latest_baseline(self, _u):
        return {"id": 7, "cv_structured": json.loads(json.dumps(CV))}

    def create(self, _u, spec):
        self.created.append(spec)
        self.draft = {
            "id": 99, "kind": "deterministic", "job_id": spec.job_id,
            "cv_structured": spec.cv_structured, "hidden_items": [],
        }
        return self.draft

    def job_document(self, _u, _j):
        return self.draft

    def update_job_draft(self, version_id, _u, *, cv_structured, body_text, title=None, hidden_items=None, section_order=None):
        self.draft = {
            **(self.draft or {}),
            "id": version_id,
            "cv_structured": cv_structured,
            "body_text": body_text,
            "title": title,
            **({"hidden_items": hidden_items} if hidden_items is not None else {}),
            **({"section_order": section_order} if section_order is not None else {}),
        }
        return self.draft


def _client(monkeypatch, jobs_repo, cv_repo, charge_calls, profiles=None):
    from fastapi.testclient import TestClient

    from app.repositories.career_profile import CareerProfileRepository, get_career_profile_repository
    from tests.supabase_fake import InMemorySupabase

    profiles = profiles or CareerProfileRepository(InMemorySupabase())

    from app.deps import CurrentUser, get_current_user
    from app.main import app
    from app.repositories.career_reservoir import get_career_reservoir_repository
    from app.repositories.cv import get_token_cv_repository
    from app.repositories.jobs import get_token_jobs_repository
    from app.routers.cv import weave as weave_router
    from app.services import career_reservoir as reservoir_service

    async def _no_backfill(_repo, _u, limit=20):
        return 0

    from app.services import press

    class _Wallet:
        """Every weave opens the job's pass (DECISIONS ENG8): 1000 → 950 after the charge."""

        async def balance(self, _u):
            return 1000

        async def job_press_cost(self, _u, _job):
            return JOB_PASS_COINS

        async def settle_job_press(self, _u, job_id):
            charge_calls.append((JOB_PASS_COINS, "job_pass", job_id))
            return {"pass_id": len(charge_calls), "opened": True, "charged": JOB_PASS_COINS, "balance": 950}

    async def _balance(_u):
        return 950

    monkeypatch.setattr(reservoir_service, "backfill_missing_embeddings", _no_backfill)
    monkeypatch.setattr(press, "wallet", _Wallet())
    monkeypatch.setattr(weave_router.xp_service, "get_xp_balance", _balance)

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="u1", email="t@e.com", token="tok")
    app.dependency_overrides[get_token_jobs_repository] = lambda: jobs_repo
    app.dependency_overrides[get_token_cv_repository] = lambda: cv_repo
    app.dependency_overrides[get_career_reservoir_repository] = lambda: object()
    app.dependency_overrides[get_career_profile_repository] = lambda: profiles
    return TestClient(app)


def _seed_coverage(jobs_repo):
    jobs_repo.deepenings[jd_coverage.CACHE_PROMPT_KEY] = jd_coverage.result_to_payload(
        jd_coverage.CoverageResult(requirements=_coverage(), covered=1, weak=0, gap=1)
    )


#: A role the weave rewrote — what makes a weave cost its price (FD5).
_REWORKED_ROLE = {"role_index": 0, "role": "BD Manager", "company": "Capgemini", "changed": True,
                  "guarded": False, "edit_kind": "rewrite", "why": "", "bullets": [{"text": "Reworded."}],
                  "dropped_lines": []}


def _reworked_proposal(**overrides):
    return {"fingerprint": cv_weave.source_fingerprint(CV), "summary": "S", "skills_line": None,
            "roles": [_REWORKED_ROLE], "changed_roles": 1, "requirements_total": 2, "asks_unproven": 1,
            **overrides}


def test_router_weave_charges_on_delivery_and_caches(monkeypatch):
    from app.main import app

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)

    from app.routers.cv import weave as weave_router

    async def _weave(**kwargs):
        return _reworked_proposal()

    async def _material(_u, _reqs, cap=12):
        return []

    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    try:
        r = client.post("/cv/weave", json={"job_id": "j1"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["cached"] is False and body["new_coin_balance"] == 950 and body["cost"] == JOB_PASS_COINS
        assert charges == [(JOB_PASS_COINS, "job_pass", "j1")]
        assert cv_weave.CACHE_PROMPT_KEY in jobs_repo.deepenings
        got = client.get("/cv/weave/j1")
        assert got.status_code == 200 and got.json()["purchased"] is True and got.json()["applied"] is False
        # replay: cached, NO second charge
        r2 = client.post("/cv/weave", json={"job_id": "j1"})
        assert r2.json()["cached"] is True and len(charges) == 1
    finally:
        app.dependency_overrides.clear()


def test_router_weave_failure_charges_nothing(monkeypatch):
    from app.main import app

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)

    from app.routers.cv import weave as weave_router

    async def _weave(**kwargs):
        return None

    async def _material(_u, _reqs, cap=12):
        return []

    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    try:
        r = client.post("/cv/weave", json={"job_id": "j1"})
        assert r.status_code == 503
        # The authored copy reaches the screen — not the boundary's generic 5xx.
        assert r.json()["detail"].endswith("you were not charged.")
        assert charges == [] and cv_weave.CACHE_PROMPT_KEY not in jobs_repo.deepenings
    finally:
        app.dependency_overrides.clear()


def test_router_answer_probes_then_banks(monkeypatch):
    from app.main import app

    from app.repositories.cv_dump import get_cv_dump_repository
    from app.routers.cv import weave as weave_router

    banked = []

    class _DumpRepo:
        def add(self, _u, text, source, kind, payload):
            banked.append((text, source, payload))
            return {"id": "e1"}

    enqueued = []
    monkeypatch.setattr(weave_router.career_reservoir, "enqueue_ingest", lambda u, e: enqueued.append(e))

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    app.dependency_overrides[get_cv_dump_repository] = lambda: _DumpRepo()
    try:
        # thin answer → one probe, nothing banked
        r1 = client.post("/cv/weave/answer", json={
            "requirement": "Own India territory",
            "answer": "Yes I have sold GCP and Azure solutions.",
        })
        assert r1.status_code == 200
        assert r1.json()["follow_up"] and r1.json()["entry_id"] is None
        assert banked == []
        # final → banked + enqueued
        r2 = client.post("/cv/weave/answer", json={
            "requirement": "Own India territory",
            "answer": "Yes I have sold GCP and Azure solutions.",
            "final": True,
        })
        assert r2.json()["entry_id"] == "e1"
        assert enqueued == ["e1"]
        assert banked[0][2]["via"] == "weave"
    finally:
        app.dependency_overrides.clear()


def test_router_apply_fingerprint_gate(monkeypatch):
    from app.main import app

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    proposal = {
        "fingerprint": "deadbeefdeadbeef",  # stale
        "summary": None, "skills_line": None,
        "roles": [{"role_index": 0, "role": "BD Manager", "company": "Capgemini", "changed": True,
                   "guarded": False, "why": "", "bullets": [{"text": "Merged."}], "dropped_lines": []}],
        "changed_roles": 1, "requirements_total": 1, "asks_unproven": 0, "computed_at": "t",
    }
    jobs_repo.deepenings[cv_weave.CACHE_PROMPT_KEY] = json.dumps(proposal)
    try:
        r = client.post("/cv/weave/apply", json={"job_id": "j1", "accepted_roles": [0]})
        assert r.status_code == 409
        # fix the fingerprint → version written with job binding
        proposal["fingerprint"] = cv_weave.source_fingerprint(CV)
        jobs_repo.deepenings[cv_weave.CACHE_PROMPT_KEY] = json.dumps(proposal)
        r2 = client.post("/cv/weave/apply", json={"job_id": "j1", "accepted_roles": [0]})
        assert r2.status_code == 200 and r2.json()["version_id"] == 99
        spec = cv_repo.created[0]
        assert spec.kind == "deterministic" and spec.job_id == "j1" and spec.parent_version_id == 7
        assert spec.cv_structured["experience"][0]["bullets"] == ["Merged."]
        assert spec.cv_structured["experience"][1]["bullets"] == CV["experience"][1]["bullets"]
        got = client.get("/cv/weave/j1")
        assert got.status_code == 200 and got.json()["purchased"] is True and got.json()["applied"] is True
        assert got.json()["accepted_roles"] == [0]
        r3 = client.post("/cv/weave/apply", json={
            "job_id": "j1", "accepted_roles": [0, 1], "decided_roles": [0, 1],
            "role_index": 1, "action": "take",
        })
        assert r3.status_code == 200 and r3.json()["version_id"] == 99
        assert len(cv_repo.created) == 1
        assert cv_repo.draft["cv_structured"]["experience"][0]["bullets"] == ["Merged."]
    finally:
        app.dependency_overrides.clear()


# ── S3: answered-ask cache patch (no re-asking answered questions) ─────────────

def test_patch_requirement_answered_flips_gap_to_covered():
    raw = jd_coverage.result_to_payload(jd_coverage.CoverageResult(
        requirements=[
            CoverageItem(requirement="Own India territory", status="gap"),
            CoverageItem(requirement="Sell platforms", status="covered", story_id="s1"),
        ],
        covered=1, weak=0, gap=1,
    ))
    patched = jd_coverage.patch_requirement_answered(
        raw, "own india territory", "I own the India territory for 2 years", proven=True,
    )
    assert patched is not None
    hit = jd_coverage.payload_to_result(patched)
    assert hit is not None
    result, _ = hit
    row = next(r for r in result.requirements if r.requirement == "Own India territory")
    assert row.status == "covered"
    assert row.story_title == "Your answer"
    assert row.story_pointer.startswith("I own the India territory")
    assert (result.covered, result.gap) == (2, 0)


def test_patch_requirement_answered_none_on_miss_or_garbage():
    assert jd_coverage.patch_requirement_answered(None, "x", "y", proven=True) is None
    assert jd_coverage.patch_requirement_answered("not json", "x", "y", proven=True) is None
    raw = jd_coverage.result_to_payload(jd_coverage.CoverageResult(
        requirements=[CoverageItem(requirement="A", status="covered", story_id="s1")],
        covered=1, weak=0, gap=0,
    ))
    # already covered → nothing to patch
    assert jd_coverage.patch_requirement_answered(raw, "A", "answer", proven=True) is None
    # unknown requirement → leave cache alone
    assert jd_coverage.patch_requirement_answered(raw, "B", "answer", proven=True) is None


class _JudgeProvider:
    """The judgment lane for the answer route: one canned verdict, or a failure."""

    def __init__(self, raw: str | Exception) -> None:
        self._raw = raw
        self.calls = 0

    async def complete(self, messages, max_tokens=None, temperature=None):
        self.calls += 1
        if isinstance(self._raw, Exception):
            raise self._raw
        return self._raw


def _answer_a_gap(monkeypatch, judge: _JudgeProvider) -> tuple[str, bool]:
    """Bank an answer against a cached gap through the route; return the stored
    row's status and whether the room was marked stale."""
    from app.main import app

    from app.repositories.cv_dump import get_cv_dump_repository
    from app.routers.cv import weave as weave_router

    class _DumpRepo:
        def add(self, _u, text, source, kind, payload):
            return {"id": "e1"}

    monkeypatch.setattr(weave_router.career_reservoir, "enqueue_ingest", lambda u, e: None)
    monkeypatch.setattr(weave_router, "get_click_provider", lambda: judge)
    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    jobs_repo.deepenings[jd_coverage.CACHE_PROMPT_KEY] = jd_coverage.result_to_payload(
        jd_coverage.CoverageResult(
            requirements=[CoverageItem(requirement="Own India territory", status="gap")],
            covered=0, weak=0, gap=1,
        )
    )
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    app.dependency_overrides[get_cv_dump_repository] = lambda: _DumpRepo()
    try:
        r = client.post("/cv/weave/answer", json={
            "requirement": "Own India territory",
            "answer": "I own the India territory for 2 years across 12 cities.",
            "job_id": "j1",
        })
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 200 and r.json()["entry_id"] == "e1"
    stored = jobs_repo.deepenings[jd_coverage.CACHE_PROMPT_KEY]
    hit = jd_coverage.payload_to_result(stored)
    assert hit is not None
    return hit[0].requirements[0].status, jd_coverage.is_stale(stored)


def test_router_answer_the_judge_proves_flips_its_row(monkeypatch):
    judge = _JudgeProvider(json.dumps({"proven": {"1": [{"id": "1a", "shows": "India territory"}]}}))
    status, stale = _answer_a_gap(monkeypatch, judge)
    assert (status, stale) == ("covered", False)
    assert judge.calls == 1


def test_router_answer_a_failed_judge_leaves_the_gap_and_marks_the_room_stale(monkeypatch):
    """What CI saw with no provider key: the judge call fails. The row is not
    flipped on a ruling nobody made, and the room re-judges on its next open."""
    from app.services.llm_provider import LLMProviderError

    judge = _JudgeProvider(LLMProviderError("provider down"))
    status, stale = _answer_a_gap(monkeypatch, judge)
    assert (status, stale) == ("gap", True)
    assert judge.calls == 1


def test_the_job_room_names_what_the_weak_story_is_missing(monkeypatch):
    """One question, two places (#13 L3).

    A `weak` ask is weak because the story standing as its evidence was never
    properly told. The interview says which fact would close it — the same fact
    the Stories queue asks for, so answering either one improves the same story.
    """
    async def _embed(texts):
        return [[0.0, 0.0, 1.0] for _ in texts]

    monkeypatch.setattr(cv_weave_interview.embeddings, "embed_texts", _embed)

    pointer = (
        "Analyzed patient data using SQL, Excel, and Power BI to inform development "
        "of a physiotherapy device, translating findings into actionable insights"
    )

    class _Repo:
        def __init__(self, _db=None):
            pass

        def story_embeddings(self, _u):
            return []

        def list_stories(self, _u):
            return [{
                "id": "s1", "title": "Patient data analysis", "metrics": [],
                "narrative": {"situation": "s", "task": "t", "action": "a"},
            }]

        def story_pointers(self, _u, ids):
            return [{"story_id": "s1", "is_canonical": True, "text": pointer}]

    import app.database as database_mod
    import app.repositories.career_reservoir as reservoir_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: None)
    monkeypatch.setattr(reservoir_mod, "CareerReservoirRepository", _Repo)

    items = [CoverageItem(
        requirement="Clinical data analysis", status="weak",
        story_id="s1", story_title="Patient data analysis", story_pointer=pointer,
    )]
    questions = _run(cv_weave_interview.build_interview("u1", items, CV))
    lead = questions[0].options[0]
    assert lead.story_id == "s1"
    assert lead.asks == ["no number in this line"]


def test_a_whole_bullet_carries_no_ask_into_the_job_room(monkeypatch):
    async def _embed(texts):
        return [[0.0, 0.0, 1.0] for _ in texts]

    monkeypatch.setattr(cv_weave_interview.embeddings, "embed_texts", _embed)
    pointer = (
        "Cut invoice processing time by 43% across 12 markets by rebuilding the "
        "reconciliation pipeline from ingest through to the ledger"
    )

    class _Repo:
        def __init__(self, _db=None):
            pass

        def story_embeddings(self, _u):
            return []

        def list_stories(self, _u):
            return [{
                "id": "s1", "title": "Reconciliation rebuild",
                "metrics": [{"value": "43%", "what": "faster"}],
                "narrative": {"situation": "s", "task": "t", "action": "a", "result": "r"},
            }]

        def story_pointers(self, _u, ids):
            return [{"story_id": "s1", "is_canonical": True, "text": pointer}]

    import app.database as database_mod
    import app.repositories.career_reservoir as reservoir_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: None)
    monkeypatch.setattr(reservoir_mod, "CareerReservoirRepository", _Repo)

    items = [CoverageItem(
        requirement="Finance operations", status="weak",
        story_id="s1", story_title="Reconciliation rebuild", story_pointer=pointer,
    )]
    questions = _run(cv_weave_interview.build_interview("u1", items, CV))
    assert questions[0].options[0].asks == []


# ── the CV-wide lines: guarded, and never a passenger (ADR-0016) ──────────────

def test_extras_guard_rejects_a_figure_the_user_never_stated():
    own = "Generated over $500K in sales. Orchestrated migration of 50+ legacy datasets."
    assert cv_weave.extras_guard_ok("GTM leader who sold $500K across cloud platforms.", own)
    assert cv_weave.extras_guard_ok("GTM leader with no numbers at all.", own)
    assert cv_weave.extras_guard_ok(None, own)
    assert not cv_weave.extras_guard_ok("GTM leader with 12 years and $9M closed.", own)


def test_build_proposal_drops_a_summary_that_mints_a_number():
    parsed = {
        "summary": "Ten years and $9M in closed revenue.",
        "skills_line": "Sales, GTM, Pricing",
        "roles": [{
            "role_index": 1, "why": "w",
            "bullets": [{"text": "Orchestrated migration of 50+ legacy datasets on Cloud.",
                         "from": [0], "story_ids": [], "used_answer": False}],
            "dropped": [],
        }],
    }
    out = cv_weave.build_proposal(CV, parsed, [], [], [])
    assert out is not None
    assert out["summary"] is None, "a minted figure must not reach the card"
    assert out["skills_line"] == "Sales, GTM, Pricing", "a clean extra survives"


def test_land_role_never_touches_the_cv_wide_lines():
    proposal = {
        "summary": "Mentor's summary.", "skills_line": "Mentor, Skills",
        "roles": [{"role_index": 0, "changed": True, "bullets": [{"text": "Mentor 0."}]}],
    }
    out = cv_weave.land_role(CV, proposal, 0, action="take", master=CV)
    assert out["summary"] == "Old summary"
    assert out["skills_line"] == "Sales, GTM"


def test_land_extras_is_the_only_door_and_honours_each_answer():
    proposal = {"summary": "Mentor's summary.", "skills_line": "Mentor, Skills", "roles": []}
    taken = cv_weave.land_extras(
        CV, proposal, action="take", master=CV,
        accept_summary=True, accept_skills_line=True,
    )
    assert taken["summary"] == "Mentor's summary."
    assert taken["skills_line"] == "Mentor, Skills"
    kept = cv_weave.land_extras(CV, proposal, action="take", master=CV)
    assert kept["summary"] == "Old summary"
    assert kept["skills_line"] == "Sales, GTM"
    # Undo puts the MASTER's own top-of-CV lines back, the way a role's does.
    undone = cv_weave.land_extras(taken, proposal, action="undo", master=CV)
    assert undone["summary"] == "Old summary"
    assert undone["skills_line"] == "Sales, GTM"


def test_cache_round_trips_the_extras_decision():
    raw = cv_weave_cache.dump(
        {"fingerprint": "abc"}, applied_version_id=7,
        accepted_roles=[0], decided_roles=[0],
        extras_decided=True, extras_accepted=False,
    )
    back = cv_weave_cache.load(raw)
    assert back is not None
    assert back.extras_decided is True
    assert back.extras_accepted is False


def test_a_bare_proposal_has_no_extras_decision_yet():
    back = cv_weave_cache.load(cv_weave_cache.dump({"fingerprint": "abc"}))
    assert back is not None
    assert back.extras_decided is False


# ── `changed` answers ONE question: is there something to decide ─────────────

def test_edit_kind_separates_a_no_op_from_a_trim_from_a_rewrite():
    old = ["Alpha line.", "Beta line.", "Gamma line."]
    assert cv_weave.edit_kind(old, old, []) == "none"
    assert cv_weave.edit_kind(old, ["Alpha line.", "Beta line."], [2]) == "trim"
    assert cv_weave.edit_kind(old, ["Alpha line, reworded.", "Beta line."], [2]) == "rewrite"
    # Reordering alone is still only a trim's shape — no wording moved.
    assert cv_weave.edit_kind(old, ["Gamma line.", "Alpha line."], [1]) == "trim"


def _parsed_for_role_zero(bullets, dropped):
    return {
        "summary": None, "skills_line": None,
        "roles": [{
            "role_index": 0, "why": "Puffery about a rework that did not happen.",
            "bullets": [{"text": t, "from": [i], "story_ids": [], "used_answer": False}
                        for i, t in enumerate(bullets)],
            "dropped": dropped,
        }],
    }


def test_a_role_handed_back_untouched_gets_no_card():
    same = list(CV["experience"][0]["bullets"])
    out = cv_weave.build_proposal(CV, _parsed_for_role_zero(same, []), [], [], [])
    assert out is None, "nothing to decide anywhere — not a deliverable proposal"


def test_a_pure_deletion_is_a_trim_and_loses_the_rework_rationale():
    kept = [CV["experience"][0]["bullets"][0]]
    out = cv_weave.build_proposal(CV, _parsed_for_role_zero(kept, [1]), [], [], [])
    assert out is not None
    role = out["roles"][0]
    assert role["changed"] is True, "dropping a line IS a decision"
    assert role["edit_kind"] == "trim"
    assert role["why"] == "", "a trim must not carry a rewrite's rationale"
    assert role["dropped_lines"] == [CV["experience"][0]["bullets"][1]]


def test_a_real_rewrite_keeps_its_rationale():
    out = cv_weave.build_proposal(
        CV,
        _parsed_for_role_zero(["Generated over $500K selling GCP, AWS and Azure to clients."], [1]),
        [], [], [],
    )
    assert out is not None
    role = out["roles"][0]
    assert role["edit_kind"] == "rewrite"
    assert role["why"].startswith("Puffery")
    assert out["changed_roles"] == 1


def test_the_interview_is_a_door_not_a_toll():
    """At most MAX_QUESTIONS, weak asks first — 13 questions before a single
    tailored line is a wall in front of the step the funnel needs."""
    from app.services import cv_weave_interview as cwi

    items = [CoverageItem(requirement=f"gap {i}", status="gap") for i in range(11)]
    items.insert(4, CoverageItem(requirement="thin one", status="weak", story_id="s1"))
    items.insert(9, CoverageItem(requirement="thin two", status="weak", story_id="s2"))
    items.append(CoverageItem(requirement="proven", status="covered"))

    questions = _run(cwi.build_interview("u1", items, CV))
    assert len(questions) == cwi.MAX_QUESTIONS == 5
    assert [q.requirement for q in questions][:2] == ["thin one", "thin two"], (
        "a weak ask needs one sentence; a gap needs the whole story told"
    )
    assert all(q.status != "covered" for q in questions)
    # The unasked requirements are not lost — they still reach the weave.
    assert len(items) == 14


def test_the_only_proving_line_is_kept():
    """The panel ruled this bullet the only proof; a trim may not drop it."""
    cv = json.loads(json.dumps(CV))
    proof = "Built data pipelines and warehouses for finance teams."
    cv["experience"][0]["bullets"] = ["Owned the India territory for two years.", proof]
    parsed = {
        "summary": None,
        "skills_line": None,
        "roles": [{
            "role_index": 0,
            "why": "Tighter.",
            "bullets": [{
                "text": "Owned the India territory for two years.",
                "from": [0], "story_ids": [], "used_answer": False,
            }],
            "dropped": [1],
        }],
    }
    items = [CoverageItem(
        requirement="Oversee creation of data pipelines and warehouses", status="covered",
        source="cv", story_pointer=proof, proof_lines=[proof],
    )]
    out = cv_weave.build_proposal(cv, parsed, [], [], items)
    assert out is not None
    texts = [bullet["text"] for bullet in out["roles"][0]["bullets"]]
    assert proof in texts
    assert out["roles"][0]["dropped_lines"] == []


def test_a_proving_line_rewritten_into_a_new_one_is_not_kept_twice():
    """U4, 2026-10-22: the model wrote a new bullet FROM the only proving line
    and also listed that line as dropped; the keep rule put the original back
    beside its rewrite, and the CV carried the bullet twice."""
    cv = json.loads(json.dumps(CV))
    proof = "Built funnel analytics for an early-stage startup, presenting roadmap proposals to the CEO."
    cv["experience"][0]["bullets"] = ["Owned the India territory for two years.", proof]
    rewrite = "Built funnel analytics for an early-stage startup; presented roadmap proposals to the CEO."
    parsed = {
        "summary": None,
        "skills_line": None,
        "roles": [{
            "role_index": 0,
            "why": "Tighter.",
            "bullets": [
                {"text": "Owned the India territory for two years.", "from": [0], "story_ids": [], "used_answer": False},
                {"text": rewrite, "from": [1], "story_ids": [], "used_answer": False},
            ],
            "dropped": [1],
        }],
    }
    items = [CoverageItem(
        requirement="Build funnel analytics", status="covered",
        source="cv", story_pointer=proof, proof_lines=[proof],
    )]
    out = cv_weave.build_proposal(cv, parsed, [], [], items)
    assert out is not None
    texts = [bullet["text"] for bullet in out["roles"][0]["bullets"]]
    assert texts == ["Owned the India territory for two years.", rewrite]


def test_a_line_with_a_second_proof_on_the_paper_may_be_dropped():
    keep, drop = "Ran SQL on the billing warehouse.", "Wrote SQL for the finance close."
    blocks = [{"index": 0, "bullets": [keep, drop]}]
    assert cv_weave.sole_proof_texts(blocks, [[keep, drop]]) == set()
    assert cv_weave.sole_proof_texts(blocks, [[drop, "a line no longer on the paper"]]) == {drop}


def test_a_why_naming_a_gap_tool_is_dropped_and_other_whys_stand():
    cv = json.loads(json.dumps(CV))
    cv["experience"][0]["bullets"] = ["Owned the India territory for two years."]

    def _proposal(why):
        parsed = {
            "summary": None,
            "skills_line": None,
            "roles": [{
                "role_index": 0,
                "why": why,
                "bullets": [{
                    "text": "Owned the India territory, for two years.",
                    "from": [0], "story_ids": [], "used_answer": False,
                }],
                "dropped": [],
            }],
        }
        items = [CoverageItem(
            requirement="Build reports with tools such as Alteryx, Power BI, or Tableau",
            status="gap",
        )]
        return cv_weave.build_proposal(cv, parsed, [], [], items)

    assert _proposal("You now show Tableau reporting.")["roles"][0]["why"] == ""
    assert _proposal("Leads with the quota.")["roles"][0]["why"] == "Leads with the quota."


def test_a_tool_that_proves_a_motion_leads_the_skills_line():
    cv = json.loads(json.dumps(CV))
    cv["summary"] = "BD Manager, Capgemini."
    cv["skills_line"] = "Excel, Tableau, PowerPoint"
    parsed = {"summary": None, "skills_line": None, "roles": []}
    items = [CoverageItem(
        requirement="tools such as Alteryx, Power BI, and Tableau", status="gap",
    )]
    out = cv_weave.build_proposal(cv, parsed, [], [], items)
    assert out is not None
    assert out["skills_line"] == "Tableau, Excel, PowerPoint"
    assert out["summary"] is None


# ── interview options take proof from the panel ─────────────────────────────

def test_an_option_is_proof_only_where_the_panel_ruled_it():
    from app.services.cv_weave_interview import InterviewOption, InterviewQuestion, _label_options

    weak = CoverageItem(requirement="Own quota", status="weak", story_id="s1")
    gap = CoverageItem(requirement="Run weekly business reviews", status="gap")
    questions = [
        InterviewQuestion(requirement=weak.requirement, status="weak", options=[
            InterviewOption(kind="cv", label="Owned the regional quota"),
            InterviewOption(kind="story", label="Quota story", story_id="s1"),
        ]),
        InterviewQuestion(requirement=gap.requirement, status="gap", options=[
            InterviewOption(kind="cv", label="Ran the weekly ops review"),
        ]),
    ]
    out = _label_options(questions, [weak, gap])
    assert [(o.label, o.proven) for o in out[0].options] == [
        ("Quota story", True), ("Owned the regional quota", False),
    ]
    assert out[1].options[0].proven is False, "nearby is offered, never counted"


# ── the summary leads with the seat, as a sentence ──────────────────────────

def _seat_cv(summary):
    cv = json.loads(json.dumps(CV))
    cv["experience"][0]["role"] = "GTM Business Development Manager"
    cv["experience"][0]["company"] = "Capgemini, Insights & Data (GCC Growth)"
    cv["experience"][0]["bullets"] = ["▪ Own the full B2B sales cycle across India GCC accounts."]
    cv["summary"] = summary
    return cv


def _summary_for(cv):
    parsed = {"summary": None, "skills_line": None, "roles": []}
    items = [CoverageItem(requirement="Own the sales cycle", status="covered")]
    out = cv_weave.build_proposal(cv, parsed, [], [], items)
    return None if out is None else out["summary"]


def test_a_summary_that_names_the_employer_is_left_alone():
    """The QA run, 2026-10-19: the stored company is "Capgemini, Insights & Data
    (GCC Growth)" and the summary says "at Capgemini". Matching the whole company
    string missed it and replaced the person's summary."""
    cv = _seat_cv("Six years in B2B SaaS; delivered €500K+ GTM revenue at Capgemini.")
    assert _summary_for(cv) is None


def test_a_summary_that_names_the_role_is_not_led_by_it_again():
    """FD6, the U4 phone run of 2026-10-22: the summary named the role without the
    company, so the seat was prepended and the role printed twice — "GTM Business
    Development Manager at Capgemini… Currently serving as GTM Business
    Development Manager, …"."""
    cv = _seat_cv("Currently serving as GTM Business Development Manager, leading B2B sales.")
    assert _summary_for(cv) is None


def test_a_summary_that_misses_the_seat_is_led_by_it_as_a_sentence():
    summary = _summary_for(_seat_cv("Six years across B2B SaaS and proptech."))
    assert summary == (
        "GTM Business Development Manager at Capgemini, Insights & Data (GCC Growth). "
        "Six years across B2B SaaS and proptech."
    )


def test_the_seat_is_never_a_label_plus_a_raw_bullet():
    summary = _summary_for(_seat_cv(""))
    assert summary == "GTM Business Development Manager at Capgemini, Insights & Data (GCC Growth)."
    assert "▪" not in summary and "Own the full" not in summary


def test_seat_lead_needs_a_role():
    cv = _seat_cv("")
    cv["experience"][0]["role"] = ""
    assert cv_weave.seat_lead(cv, "") is None


# ── the loop's Mentor steps are stated by the server (FD2, 2026-10-20) ──────

def _capture_steps(monkeypatch):
    from app.routers.cv import weave as weave_router

    steps: list[tuple[str, str, str | None]] = []
    monkeypatch.setattr(
        weave_router.core_loop, "record_step",
        lambda u, j, step, surface: steps.append((j, step, surface)) or True,
    )
    return steps


def test_a_paid_weave_records_weave_ran_and_a_replay_does_not(monkeypatch):
    from app.main import app
    from app.routers.cv import weave as weave_router

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    steps = _capture_steps(monkeypatch)

    async def _weave(**kwargs):
        return {"fingerprint": cv_weave.source_fingerprint(CV), "summary": "S", "skills_line": None,
                "roles": [], "changed_roles": 1, "requirements_total": 2, "asks_unproven": 1}

    async def _material(_u, _reqs, cap=12):
        return []

    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    try:
        assert client.post("/cv/weave", json={"job_id": "j1"}).status_code == 200
        assert client.post("/cv/weave", json={"job_id": "j1"}).json()["cached"] is True
        assert steps == [("j1", "weave_ran", "mentor")]
    finally:
        app.dependency_overrides.clear()


def _two_card_proposal():
    return {
        "fingerprint": cv_weave.source_fingerprint(CV),
        "summary": "BD Manager at Capgemini. Old summary", "skills_line": None,
        "roles": [{"role_index": 0, "role": "BD Manager", "company": "Capgemini", "changed": True,
                   "guarded": False, "why": "", "bullets": [{"text": "Merged."}], "dropped_lines": []}],
        "changed_roles": 1, "requirements_total": 1, "asks_unproven": 0, "computed_at": "t",
    }


def test_take_all_decides_every_card_and_records_review_done_once(monkeypatch):
    from app.main import app

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    steps = _capture_steps(monkeypatch)
    jobs_repo.deepenings[cv_weave.CACHE_PROMPT_KEY] = json.dumps(_two_card_proposal())
    take_all = {"job_id": "j1", "accepted_roles": [0], "decided_roles": [0], "accept_summary": True}
    try:
        assert client.post("/cv/weave/apply", json=take_all).status_code == 200
        got = client.get("/cv/weave/j1").json()
        assert got["decided_roles"] == [0]
        assert got["extras_decided"] is True, "the next visit must not reopen the review"
        assert cv_repo.created[0].cv_structured["summary"] == "BD Manager at Capgemini. Old summary"
        assert steps == [("j1", "review_done", "take_all")]
        assert client.post("/cv/weave/apply", json=take_all).status_code == 200
        assert len(steps) == 1, "a finished review is not finished twice"
    finally:
        app.dependency_overrides.clear()


def test_the_stepper_records_review_done_on_the_card_that_finishes_it(monkeypatch):
    from app.main import app

    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    steps = _capture_steps(monkeypatch)
    jobs_repo.deepenings[cv_weave.CACHE_PROMPT_KEY] = json.dumps(_two_card_proposal())
    try:
        client.post("/cv/weave/apply", json={
            "job_id": "j1", "accepted_roles": [], "decided_roles": [],
            "action": "extras", "accept_summary": True,
        })
        assert steps == []
        client.post("/cv/weave/apply", json={
            "job_id": "j1", "accepted_roles": [0], "decided_roles": [0],
            "role_index": 0, "action": "take",
        })
        assert steps == [("j1", "review_done", "stepper")]
    finally:
        app.dependency_overrides.clear()


# ── one run per (user, job) at a time (FD4, U4 phone run 2026-10-22) ──────────

def _held_weave(monkeypatch):
    """A weave that stays in flight until the test lets it finish."""
    from app.routers.cv import weave as weave_router

    entered, finish = asyncio.Event(), asyncio.Event()

    async def _weave(**kwargs):
        entered.set()
        await finish.wait()
        return _reworked_proposal()

    async def _material(_u, _reqs, cap=12):
        return []

    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    return entered, finish


def test_a_second_weave_while_the_first_works_never_runs_or_charges(monkeypatch):
    """The client gave up at 60s while the server took 74.5s; a Retry in that
    gap started a second run and a second charge. One person paid eleven times
    in 42 seconds (2026-10-21). The first run holds the claim; the second is
    told it is still working, and the GET says so."""
    import httpx

    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "redis_url", "")
    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    _client(monkeypatch, jobs_repo, cv_repo, charges)
    entered, finish = _held_weave(monkeypatch)

    async def _scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            first = asyncio.create_task(client.post("/cv/weave", json={"job_id": "j1"}))
            await asyncio.wait_for(entered.wait(), 5)

            # Bounded: without the claim the second run would sit in the held
            # weave beside the first instead of being refused.
            second = await asyncio.wait_for(client.post("/cv/weave", json={"job_id": "j1"}), 5)
            retry_refresh = await asyncio.wait_for(
                client.post("/cv/weave", json={"job_id": "j1", "refresh": True}), 5,
            )
            during = (await client.get("/cv/weave/j1")).json()

            finish.set()
            done = await asyncio.wait_for(first, 5)
            after = (await client.get("/cv/weave/j1")).json()
            replay = await client.post("/cv/weave", json={"job_id": "j1"})
            return second, retry_refresh, during, done, after, replay

    try:
        second, retry_refresh, during, done, after, replay = _run(_scenario())
        for refused in (second, retry_refresh):
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["code"] == "run_in_flight"
        assert during == {**during, "purchased": False, "weaving": True}
        assert done.status_code == 200 and done.json()["cached"] is False
        assert after["purchased"] is True and after["weaving"] is False
        assert replay.json()["cached"] is True
        assert len(charges) == 1, charges
    finally:
        app.dependency_overrides.clear()


def test_a_refresh_against_the_paper_it_was_written_for_replays_free(monkeypatch):
    """A refresh asked twice: the first finished and released a moment before
    the second claimed. The second reads the first's proposal under the claim
    instead of paying for the same draft again."""
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "redis_url", "")
    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    proposal = {"fingerprint": cv_weave.source_fingerprint(CV), "summary": "S", "skills_line": None,
                "roles": [], "changed_roles": 1, "requirements_total": 2, "asks_unproven": 1}
    jobs_repo.deepenings[cv_weave.CACHE_PROMPT_KEY] = cv_weave_cache.dump(proposal)
    try:
        r = client.post("/cv/weave", json={"job_id": "j1", "refresh": True})
        assert r.status_code == 200 and r.json()["cached"] is True
        assert charges == []
    finally:
        app.dependency_overrides.clear()


def test_a_weave_that_outruns_its_bound_charges_nothing_and_frees_the_claim(monkeypatch):
    """The work is bounded below the claim's lifetime, so a slow provider
    ladder cannot finish after its claim expired and race a successor."""
    from app.config import settings
    from app.main import app
    from app.services import paid_run

    monkeypatch.setattr(settings, "redis_url", "")
    monkeypatch.setattr(paid_run, "RUN_SECONDS", 0.05)
    assert paid_run.CLAIM_SECONDS > 240
    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    _held_weave(monkeypatch)  # never told to finish
    try:
        r = client.post("/cv/weave", json={"job_id": "j1"})
        assert r.status_code == 503
        assert r.json()["detail"].endswith("you were not charged.")
        assert charges == []
        assert client.get("/cv/weave/j1").json()["weaving"] is False
    finally:
        app.dependency_overrides.clear()


# ── a weave costs its price only when it reworks a role (FD5, 2026-10-22) ─────

def test_reworks_experience_reads_each_roles_edit_kind():
    def roles(*kinds):
        return {"roles": [{**_REWORKED_ROLE, "edit_kind": k} for k in kinds]}

    assert cv_weave.reworks_experience(roles("rewrite")) is True
    assert cv_weave.reworks_experience(roles("none", "trim")) is True
    assert cv_weave.reworks_experience(roles("none", "none")) is False
    assert cv_weave.reworks_experience({"roles": []}) is False


def test_a_weave_that_reworks_no_role_is_free(monkeypatch):
    """One person paid 50 for a draft whose only change was the summary line
    (2026-10-19). A draft that reworks no role is delivered, cached and free."""
    from app.config import settings
    from app.main import app
    from app.routers.cv import weave as weave_router

    monkeypatch.setattr(settings, "redis_url", "")
    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    untouched = {**_REWORKED_ROLE, "changed": False, "edit_kind": "none"}

    async def _weave(**kwargs):
        return _reworked_proposal(roles=[untouched], changed_roles=0)

    async def _material(_u, _reqs, cap=12):
        return []

    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    try:
        r = client.post("/cv/weave", json={"job_id": "j1"})
        assert r.status_code == 200, r.text
        assert r.json()["cost"] == 0 and r.json()["new_coin_balance"] == 950
        assert charges == []
        assert cv_weave.CACHE_PROMPT_KEY in jobs_repo.deepenings
    finally:
        app.dependency_overrides.clear()


def test_build_interview_recommends_complementary_story_and_cv_mix(monkeypatch):
    """When both a relevant story and a relevant CV bullet fit an unproven ask,
    both are marked recommended so Mentor weaves the combined strongest pitch."""
    VEC = {
        "Orchestrate cross-functional virtual teams": [1.0, 0.0, 0.0],
        "story-s1": [0.85, 0.15, 0.0],
        "Generated over $500K in sales of GCP, AWS, and Azure platforms to clients.": [0.75, 0.25, 0.0],
        "Connected with clients at Capgemini to understand their cloud service needs": [0.1, 0.9, 0.0],
        "Orchestrated migration of 50+ legacy datasets on Cloud.": [0.1, 0.1, 0.9],
    }

    async def _embed(texts):
        return [VEC.get(t, [0.0, 0.0, 1.0]) for t in texts]

    monkeypatch.setattr(cv_weave_interview.embeddings, "embed_texts", _embed)

    class _Repo:
        def __init__(self, _db=None):
            pass

        def story_embeddings(self, _u):
            return [{"id": "s1", "embedding": VEC["story-s1"]}]

        def list_stories(self, _u):
            return [{"id": "s1", "title": "Agentic AI Bots", "narrative": {"result": "Co-designed bots"}}]

        def story_pointers(self, _u, _ids):
            return []

    import app.database as database_mod
    import app.repositories.career_reservoir as reservoir_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: None)
    monkeypatch.setattr(reservoir_mod, "CareerReservoirRepository", _Repo)

    items = [CoverageItem(requirement="Orchestrate cross-functional virtual teams", status="gap")]
    questions = _run(cv_weave_interview.build_interview("u1", items, CV))
    assert len(questions) == 1
    recs = [o for o in questions[0].options if o.recommended]
    assert {o.kind for o in recs} == {"story", "cv"}


def test_build_interview_mines_and_recommends_two_strong_cv_lines_when_no_story(monkeypatch):
    """Without a matching story, Mentor mines up to two strong CV lines so the
    recommended mix fuses the best existing CV evidence."""
    VEC = {
        "Drive multi-cloud client adoption": [1.0, 0.0, 0.0],
        "Generated over $500K in sales of GCP, AWS, and Azure platforms to clients.": [0.92, 0.08, 0.0],
        "Connected with clients at Capgemini to understand their cloud service needs": [0.80, 0.20, 0.0],
        "Orchestrated migration of 50+ legacy datasets on Cloud.": [0.1, 0.9, 0.0],
    }

    async def _embed(texts):
        return [VEC.get(t, [0.0, 0.0, 1.0]) for t in texts]

    monkeypatch.setattr(cv_weave_interview.embeddings, "embed_texts", _embed)

    class _Repo:
        def __init__(self, _db=None):
            pass

        def story_embeddings(self, _u):
            return []

        def list_stories(self, _u):
            return []

        def story_pointers(self, _u, _ids):
            return []

    import app.database as database_mod
    import app.repositories.career_reservoir as reservoir_mod
    monkeypatch.setattr(database_mod, "get_supabase_admin", lambda: None)
    monkeypatch.setattr(reservoir_mod, "CareerReservoirRepository", _Repo)

    items = [CoverageItem(requirement="Drive multi-cloud client adoption", status="gap")]
    questions = _run(cv_weave_interview.build_interview("u1", items, CV))
    assert len(questions) == 1
    assert len(questions[0].options) == 2
    assert all(o.kind == "cv" and o.recommended for o in questions[0].options)


def test_weave_prompt_answers_the_hiring_managers_doubt_and_never_mirrors_the_ad():
    """2026-12-18: "mirror the JD's vocabulary" made the weave wear the ad's
    phrases as claims. The pitch now answers the one doubt a hiring manager has,
    leads with its proof, and keeps the guards."""
    assert '"doubt"' in cv_weave._TASK and '"pitch"' in cv_weave._TASK
    assert "FIRST line is the strongest honest proof against the doubt" in cv_weave._TASK
    assert "mirror" not in cv_weave._TASK
    assert "CARRY-THROUGH (unbreakable)" in cv_weave._TASK
    assert "ACCOUNTING (unbreakable)" in cv_weave._TASK


def test_weave_includes_selected_projects_and_skips_deselected_subsections():
    """Selected projects are woven with full honesty guards alongside selected
    experience roles, while deselected roles/projects/summary stay untouched."""
    cv_with_projects = {
        **json.loads(json.dumps(CV)),
        "projects": [
            {"name": "Campus Bot", "dates": "2020", "bullets": ["Built a Slack bot for 20 students."]},
            {"name": "Enterprise AI GTM Engine", "dates": "2024", "bullets": [
                "Designed outbound AI sales playbook generating 14 enterprise demos.",
                "Tracked CRM notes weekly.",
            ]},
        ],
    }
    scope = cv_weave.WeaveScope(
        selected_roles=(0,),
        selected_projects=(1,),
        include_summary=False,
        include_skills_line=True,
    )
    captured_prompts: list[str] = []

    class _Provider:
        async def complete(self, messages, max_tokens=2400):
            captured_prompts.append(messages[-1]["content"])
            return json.dumps({
                "summary": "Should be ignored because include_summary is False",
                "skills_line": "GTM, Sales",
                "roles": [
                    {
                        "role_index": 0,
                        "why": "Leads with multi-cloud sales.",
                        "bullets": [{
                            "text": "Drove $500K in enterprise GCP, AWS, and Azure platform sales across Capgemini client discovery.",
                            "from": [0, 1], "story_ids": [], "used_answer": False,
                        }],
                        "dropped": [],
                    },
                    {
                        "role_index": 3,
                        "why": "Highlights outbound AI sales pipeline.",
                        "bullets": [{
                            "text": "Built outbound AI GTM sales playbook generating 14 enterprise demos.",
                            "from": [0], "story_ids": [], "used_answer": False,
                        }],
                        "dropped": [1],
                    },
                ],
            })

    proposal = _run(cv_weave.weave(
        job_title="GTM Manager",
        company="Meesho",
        jd_text="Own enterprise AI GTM sales.",
        coverage_items=_coverage(),
        cv_structured=cv_with_projects,
        stories=[],
        answers=[],
        scope=scope,
        provider=_Provider(),
    ))
    assert proposal is not None
    assert len(captured_prompts) == 1
    assert "Capgemini" in captured_prompts[0]
    assert "Enterprise AI GTM Engine" in captured_prompts[0]
    assert "JLL" not in captured_prompts[0]
    assert "Campus Bot" not in captured_prompts[0]
    assert proposal["summary"] is None
    assert proposal["skills_line"] == "GTM, Sales"

    changed = [r for r in proposal["roles"] if r["changed"]]
    assert [(r["role_index"], r["section"], r["section_index"]) for r in changed] == [
        (0, "experience", 0),
        (3, "projects", 1),
    ]

    composed = cv_weave.compose_weave(
        cv_with_projects, proposal, {0, 3},
        accept_summary=False, accept_skills_line=True,
    )
    assert composed["experience"][0]["bullets"] == [
        "Drove $500K in enterprise GCP, AWS, and Azure platform sales across Capgemini client discovery."
    ]
    assert composed["experience"][1]["bullets"] == cv_with_projects["experience"][1]["bullets"]
    assert composed["projects"][0]["bullets"] == ["Built a Slack bot for 20 students."]
    assert composed["projects"][1]["bullets"] == [
        "Built outbound AI GTM sales playbook generating 14 enterprise demos."
    ]


def test_land_role_supports_inline_edited_bullets_and_rescued_dropped_lines():
    """Users can tweak a proposed bullet inline and rescue a 'Left out' line
    right inside WeaveReview without losing provenance or undo."""
    cv_with_projects = {
        **json.loads(json.dumps(CV)),
        "projects": [
            {"name": "AI Playbook", "dates": "2024", "bullets": [
                "Built outbound playbook for 14 accounts.",
                "Maintained internal wiki.",
            ]},
        ],
    }
    parsed = {
        "summary": None,
        "skills_line": None,
        "roles": [{
            "role_index": 2,
            "why": "Focuses on outbound accounts.",
            "bullets": [{
                "text": "Owned outbound AI playbook across 14 enterprise accounts.",
                "from": [0], "story_ids": [], "used_answer": False,
            }],
            "dropped": [1],
        }],
    }
    proposal = cv_weave.build_proposal(cv_with_projects, parsed, [], [], _coverage())
    assert proposal is not None

    landed = cv_weave.land_role(
        cv_with_projects,
        proposal,
        2,
        action="take",
        master=cv_with_projects,
        edited_bullets={0: "Spearheaded outbound AI GTM playbook across 14 enterprise accounts."},
        kept_dropped=[0],
    )
    assert landed["projects"][0]["bullets"] == [
        "Spearheaded outbound AI GTM playbook across 14 enterprise accounts.",
        "Maintained internal wiki.",
    ]

    undone = cv_weave.land_role(
        landed, proposal, 2, action="undo", master=cv_with_projects,
    )
    assert undone["projects"][0]["bullets"] == cv_with_projects["projects"][0]["bullets"]


def test_router_scoped_weave_and_apply_persists_hidden_items_and_inline_edits(monkeypatch):
    """HTTP contract: POST /cv/weave forwards showcase scope (re-running when
    scope changes), and POST /cv/weave/apply persists hidden_items, inline
    edited bullets, and rescued dropped lines on the job draft."""
    from app.config import settings
    from app.main import app
    from app.routers.cv import weave as weave_router

    monkeypatch.setattr(settings, "redis_url", "")
    jobs_repo, cv_repo, charges = _JobsRepo(), _CVRepo(), []
    _seed_coverage(jobs_repo)
    client = _client(monkeypatch, jobs_repo, cv_repo, charges)
    seen_scopes = []

    async def _weave(**kwargs):
        scope = kwargs.get("scope")
        seen_scopes.append(scope)
        role0 = {
            **_REWORKED_ROLE,
            "section": "experience",
            "section_index": 0,
            "dropped_lines": ["Connected with clients at Capgemini to understand their cloud service needs"],
        }
        prop = _reworked_proposal(roles=[role0], changed_roles=1)
        prop["scope_key"] = cv_weave.scope_fingerprint(scope)
        if scope and not scope.include_summary:
            prop["summary"] = None
        return prop

    async def _material(_u, _reqs, cap=12):
        return []

    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    try:
        r1 = client.post("/cv/weave", json={
            "job_id": "j1",
            "selected_roles": [0],
            "selected_projects": [],
            "include_summary": False,
            "include_skills_line": True,
        })
        assert r1.status_code == 200, r1.text
        assert r1.json()["proposal"]["summary"] is None
        assert len(seen_scopes) == 1
        assert seen_scopes[0] == cv_weave.WeaveScope(
            selected_roles=(0,), selected_projects=(), include_summary=False, include_skills_line=True,
        )

        # Changing showcase scope invalidates the old scope_key and weaves fresh.
        r2 = client.post("/cv/weave", json={
            "job_id": "j1",
            "selected_roles": [0, 1],
            "selected_projects": [],
            "include_summary": True,
            "include_skills_line": True,
        })
        assert r2.status_code == 200, r2.text
        assert r2.json()["cached"] is False
        assert len(seen_scopes) == 2

        apply_res = client.post("/cv/weave/apply", json={
            "job_id": "j1",
            "accepted_roles": [0],
            "decided_roles": [0],
            "role_index": 0,
            "action": "take",
            "edited_bullets": {"0": "Closed $500K in enterprise GCP, AWS, and Azure cloud deals."},
            "kept_dropped": [0],
            "hidden_items": ["exp_bullet:100:deadbeef"],
        })
        assert apply_res.status_code == 200, apply_res.text
        saved = cv_repo.created[-1]
        assert saved.hidden_items == ["exp_bullet:100:deadbeef"]
        assert saved.cv_structured["experience"][0]["bullets"] == [
            "Closed $500K in enterprise GCP, AWS, and Azure cloud deals.",
            "Connected with clients at Capgemini to understand their cloud service needs",
        ]
    finally:
        app.dependency_overrides.clear()



# ── 2026-12-18: replayed on a real CV — variants, invented names, repair turn ──

CAPGEMINI_LINES = [
    "Owned the India GTM plan for South Central Europe GCC clients, driving €500K+ revenue, with Microsoft, Snowflake, and Qlik.",
    "Expanded Data & AI capacity by ~200 resources and $2M+ multi-year proposals, including a cross-BU pitch for an Energy MNC.",
]
CV_REAL = {
    "contact": {"name": "S"},
    "summary": "Old summary",
    "skills_line": "Sales",
    "experience": [
        {"role": "GTM Business Development Manager", "company": "Capgemini", "dates": "2025–now",
         "bullets": list(CAPGEMINI_LINES)},
        {"role": "Management Consulting Intern", "company": "Accenture Strategy", "dates": "2023",
         "bullets": ["Developed the GTM strategy for EV charging and MaaS platforms for a South Korean client."]},
    ],
    "education": [{"school": "IIM Lucknow", "degree": "MBA"}],
}


def _role(ri, texts, frm):
    return {"role_index": ri, "why": "w",
            "bullets": [{"text": t, "from": f, "story_ids": [], "used_answer": False} for t, f in zip(texts, frm)],
            "dropped": []}


def test_a_rewrite_in_typographic_variants_is_not_refused():
    entry = _entry(
        "Expanded Data & AI capacity by ~200 resources and $2M+ multi‑year proposals, "
        "including a cross‑BU pitch for an Energy MNC.", [0], [])
    assert cv_weave.role_guard_refusal([CAPGEMINI_LINES[1]], entry, "") is None


def test_a_tool_moved_into_a_role_that_never_named_it_is_refused():
    old = CV_REAL["experience"][1]["bullets"]
    entry = _entry("Developed the GTM strategy for EV charging and MaaS platforms for a South Korean "
                   "client, positioning Azure-based data services as the core enabler.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "") == "name_added"


def test_a_woven_line_lands_without_its_filler_tail_or_odd_hyphens():
    raw = json.dumps({"summary": None, "skills_line": None, "roles": [_role(1, [
        "Developed the GTM strategy for EV charging and MaaS platforms for a South Korean client, "
        "showcasing strategic advisory.",
    ], [[0]])]})
    parsed = cv_weave.parse_weave_response(raw, cv_weave.experience_blocks(CV_REAL))
    assert parsed["roles"][0]["bullets"][0]["text"] == (
        "Developed the GTM strategy for EV charging and MaaS platforms for a South Korean client."
    )


def test_a_hyphen_style_change_alone_is_not_an_edit():
    old = ["Built consulting‑grade maturity frameworks."]
    assert cv_weave.edit_kind(old, ["Built consulting-grade maturity frameworks."], []) == "none"


def test_filler_already_on_the_paper_may_be_cut():
    old = ["Cut spend ~30% through Azure pipeline optimisation, strengthening Data Management."]
    entry = _entry("Cut spend ~30% through Azure pipeline optimisation for 50 clients.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "50 clients") is None


def test_requirements_are_marked_in_words_the_summary_cannot_borrow():
    digest = cv_weave._requirements_digest(_coverage())
    assert "PROVEN" not in digest and "(proven)" in digest and "(not proven)" in digest


def test_a_summary_carrying_a_requirement_mark_is_not_shown():
    parsed = {"summary": "GTM manager. PROVEN expertise in Azure revenue growth.", "skills_line": None, "roles": []}
    proposal = cv_weave.build_proposal(CV_REAL, parsed, [], [], [])
    assert proposal is None or not proposal["summary"] or "PROVEN" not in proposal["summary"]


def test_a_summary_naming_what_the_cv_never_states_is_not_shown():
    parsed = {"summary": "GTM manager selling to Digital Native accounts.", "skills_line": "Sales, GTM", "roles": []}
    proposal = cv_weave.build_proposal(CV_REAL, parsed, [], [], [])
    assert proposal["summary"] is None


def test_a_summary_may_name_what_the_education_states():
    parsed = {"summary": "IIM Lucknow MBA selling Data & AI with Microsoft and Snowflake.",
              "skills_line": None, "roles": []}
    proposal = cv_weave.build_proposal(CV_REAL, parsed, [], [], [])
    assert proposal["summary"] == "IIM Lucknow MBA selling Data & AI with Microsoft and Snowflake."


class _ScriptedProvider:
    def __init__(self, *raws):
        self.raws, self.calls = list(raws), []

    async def complete(self, messages, max_tokens=None):
        self.calls.append(messages)
        return self.raws.pop(0)


def _weave(provider):
    return _run(cv_weave.weave(
        job_title="Azure Specialist", company="Microsoft", jd_text="Sell Azure.",
        coverage_items=[], cv_structured=CV_REAL, stories=[], answers=[], provider=provider,
    ))


def test_a_refused_role_gets_one_turn_naming_what_it_dropped():
    merged_badly = json.dumps({"summary": None, "skills_line": None, "roles": [_role(0, [
        "Owned the India GTM plan driving €500K+ revenue with Microsoft; added ~200 resources and $2M+ "
        "multi-year proposals for an Energy MNC.",
    ], [[0, 1]])]})
    fixed = json.dumps({"summary": None, "skills_line": None, "roles": [_role(0, [
        "Owned the India GTM plan for South Central Europe GCC clients, driving €500K+ revenue with Microsoft, "
        "Snowflake and Qlik.",
        "Grew Data & AI capacity by ~200 resources with $2M+ multi-year proposals, including a cross-BU pitch "
        "for an Energy MNC.",
    ], [[0], [1]])]})
    provider = _ScriptedProvider(merged_badly, fixed)
    proposal = _weave(provider)
    assert len(provider.calls) == 2
    note = provider.calls[1][-1]["content"]
    assert "ROLE 0" in note and "Snowflake" in note and "Qlik" in note
    role0 = proposal["roles"][0]
    assert role0["guarded"] is False and role0["edit_kind"] == "rewrite"


def test_a_repair_that_still_breaks_the_law_falls_back_to_the_original():
    bad = json.dumps({"summary": None, "skills_line": None, "roles": [_role(0, [
        "Owned the India GTM plan with Microsoft and Azure; ~200 resources, €500K+, $2M+ proposals.",
    ], [[0, 1]])]})
    provider = _ScriptedProvider(bad, bad)
    proposal = _weave(provider)
    assert len(provider.calls) == 2
    assert proposal is None or proposal["roles"][0]["guarded"] is True


def test_no_repair_turn_when_every_role_passes():
    good = json.dumps({"summary": None, "skills_line": None, "roles": [_role(1, [
        "Built the GTM strategy for EV charging and MaaS platforms for a South Korean client.",
    ], [[0]])]})
    provider = _ScriptedProvider(good)
    proposal = _weave(provider)
    assert len(provider.calls) == 1
    assert proposal["roles"][1]["edit_kind"] == "rewrite"


def test_a_skills_line_naming_a_method_the_cv_never_states_is_not_shown():
    parsed = {"summary": None, "skills_line": "Enterprise GTM, MEDDPICC qualification, Azure/GCP, Stakeholder mapping",
              "roles": []}
    assert cv_weave.build_proposal(CV_REAL, parsed, [], [], []) is None


def test_a_skills_line_of_what_the_cv_states_is_shown():
    parsed = {"summary": None, "skills_line": "Enterprise GTM, Data & AI, Microsoft/Snowflake co-sell, Stakeholder mapping",
              "roles": []}
    proposal = cv_weave.build_proposal(CV_REAL, parsed, [], [], [])
    assert proposal["skills_line"] == "Enterprise GTM, Data & AI, Microsoft/Snowflake co-sell, Stakeholder mapping"


# ── claims its owner settled (cv_claims, 2026-12-18) ──────────────────────────

def _signed_claims(company="Capgemini"):
    from app.services import cv_claims
    q = next(q for q in cv_claims.detect({"experience": [{"company": company, "bullets": [CAPGEMINI_LINES[1]]}]}))
    return cv_claims.record({}, q, "signed_drove")


def test_a_rewrite_may_not_upgrade_a_proposal_its_owner_never_called_signed():
    entry = _entry("Expanded Data & AI capacity by ~200 resources and signed $2M+ multi-year contracts, "
                   "including a cross-BU pitch for an Energy MNC.", [0], [])
    assert cv_weave.role_guard_refusal([CAPGEMINI_LINES[1]], entry, "") == "claim_upgraded"


def test_a_confirmed_signature_lets_the_rewrite_say_so_at_that_employer_only():
    from app.services import cv_claims
    entry = _entry("Expanded Data & AI capacity by ~200 resources and signed $2M+ multi-year contracts, "
                   "including a cross-BU pitch for an Energy MNC.", [0], [])
    claims = _signed_claims()
    here = cv_claims.allowed_words(claims, "Capgemini")
    elsewhere = cv_claims.allowed_words(claims, "JLL")
    assert cv_weave.role_guard_refusal([CAPGEMINI_LINES[1]], entry, "", "", here) is None
    assert cv_weave.role_guard_refusal([CAPGEMINI_LINES[1]], entry, "", "", elsewhere) == "claim_upgraded"


def test_the_weave_is_told_what_its_owner_confirmed():
    good = json.dumps({"summary": None, "skills_line": None, "roles": [_role(1, [
        "Built the GTM strategy for EV charging and MaaS platforms for a South Korean client.",
    ], [[0]])]})
    provider = _ScriptedProvider(good)
    _run(cv_weave.weave(
        job_title="Azure Specialist", company="Microsoft", jd_text="Sell Azure.", coverage_items=[],
        cv_structured=CV_REAL, stories=[], answers=[], provider=provider, claims=_signed_claims(),
    ))
    prompt = provider.calls[0][-1]["content"]
    assert "What the candidate confirmed about their own claims" in prompt
    assert "$2M+ was signed and they drove it" in prompt


class _ClaimsCVRepo(_CVRepo):
    def latest_baseline(self, _u):
        return {"id": 7, "cv_structured": json.loads(json.dumps(CV_REAL))}


def _interview_client(monkeypatch, cv_repo, profiles):
    from app.routers.cv import weave as weave_router

    async def _rows(*_a, **_k):
        return []

    async def _no_questions(*_a, **_k):
        return []

    monkeypatch.setattr(weave_router, "_coverage_rows", _rows)
    monkeypatch.setattr(weave_router.cv_weave_interview, "build_interview", _no_questions)
    return _client(monkeypatch, _JobsRepo(), cv_repo, [], profiles)


def test_router_asks_a_claim_once_and_keeps_the_answer(monkeypatch):
    from app.main import app
    from app.repositories.career_profile import CareerProfileRepository
    from tests.supabase_fake import InMemorySupabase

    profiles = CareerProfileRepository(InMemorySupabase())
    client = _interview_client(monkeypatch, _ClaimsCVRepo(), profiles)
    try:
        first = client.post("/cv/weave/interview", json={"job_id": "j1"}).json()
        assert [(c["kind"], c["subject"]) for c in first["claims"]] == [("deal", "$2M+")]
        key = first["claims"][0]["key"]

        assert client.post("/cv/weave/claim", json={"key": key, "answer": "nonsense"}).status_code == 422
        assert client.post("/cv/weave/claim", json={"key": "gone", "answer": "proposal"}).status_code == 404
        saved = client.post("/cv/weave/claim", json={"key": key, "answer": "signed_drove"})
        assert saved.status_code == 200

        stored, _ = profiles.get("u1")
        assert stored["claims"][key]["answer"] == "signed_drove"
        again = client.post("/cv/weave/interview", json={"job_id": "j1"}).json()
        assert again["claims"] == []
    finally:
        app.dependency_overrides.clear()


def test_router_weave_reads_the_settled_claims(monkeypatch):
    from app.main import app
    from app.repositories.career_profile import CareerProfileRepository
    from app.routers.cv import weave as weave_router
    from tests.supabase_fake import InMemorySupabase

    profiles = CareerProfileRepository(InMemorySupabase())
    profiles.write("u1", {"claims": _signed_claims()})
    jobs_repo = _JobsRepo()
    _seed_coverage(jobs_repo)
    seen: dict = {}

    async def _weave(**kwargs):
        seen.update(kwargs)
        return _reworked_proposal()

    async def _material(_u, _reqs, cap=12):
        return []

    client = _client(monkeypatch, jobs_repo, _CVRepo(), [], profiles)
    monkeypatch.setattr(weave_router.cv_weave, "weave", _weave)
    monkeypatch.setattr(weave_router.cv_weave_interview, "gather_story_material", _material)
    try:
        assert client.post("/cv/weave", json={"job_id": "j1"}).status_code == 200
        assert seen["claims"] == _signed_claims() or set(seen["claims"]) == set(_signed_claims())
    finally:
        app.dependency_overrides.clear()


# ── the hiring manager's doubt (step 3, 2026-12-18) ───────────────────────────

_AD = "Own the middle mile from a qualified conversation to a close-ready opportunity. Sell Azure."


def test_a_role_wearing_the_ads_phrase_is_refused_and_told_which():
    old = [CAPGEMINI_LINES[1]]
    entry = _entry(CAPGEMINI_LINES[1].rstrip(".") + ", moving each to a close-ready opportunity.", [0], [])
    assert cv_weave.role_guard_refusal(old, entry, "", "", "", _AD) == "jd_echo"
    note, refused = cv_weave.repair_note(
        {"roles": [{"role_index": 0, **entry}]}, cv_weave.experience_blocks(CV_REAL), "", None, _AD,
    )
    assert refused == [0] and '"close ready opportunity"' in note


def test_the_doubt_and_the_pitch_reach_the_review():
    raw = json.dumps({
        "doubt": "Wants 7 years carrying a quota; the CV shows about 1.5.",
        "pitch": "The person who co-sells Data & AI with Microsoft, Snowflake and Qlik.",
        "summary": None, "skills_line": None,
        "roles": [_role(1, ["Built the GTM strategy for EV charging and MaaS platforms for a South Korean client."], [[0]])],
    })
    proposal = _weave(_ScriptedProvider(raw))
    assert proposal["doubt"] == "Wants 7 years carrying a quota; the CV shows about 1.5."
    assert proposal["pitch"] == "The person who co-sells Data & AI with Microsoft, Snowflake and Qlik."


def test_a_pitch_the_cv_cannot_back_is_dropped_with_its_doubt():
    raw = json.dumps({
        "doubt": "No Digital Native accounts.",
        "pitch": "The person who sold Azure to Digital Native founders.",
        "summary": None, "skills_line": None,
        "roles": [_role(1, ["Built the GTM strategy for EV charging and MaaS platforms for a South Korean client."], [[0]])],
    })
    proposal = _weave(_ScriptedProvider(raw))
    assert proposal["pitch"] == "" and proposal["doubt"] == ""


def test_a_summary_wearing_the_ad_is_not_shown():
    ad = "Own the middle mile from a qualified conversation to a close-ready opportunity."
    parsed = {"summary": "GTM manager at Capgemini who takes deals to a close-ready opportunity.",
              "skills_line": "Sales, GTM", "roles": []}
    proposal = cv_weave.build_proposal(CV_REAL, parsed, [], [], [], jd_text=ad)
    assert proposal["summary"] is None
