"""
test_cv_parser.py
Unit tests for the CV → Lightcast extractor.
LLM + file I/O are mocked — tests run without network access or real PDFs.
"""

import pytest

from app.services import cv_parser
from app.services.cv_explicit_skills import extract_explicit_skills
from app.services.cv_parser import (
    _MAX_SKILLS,
    _SIGNAL_XP,
    _fuzzy_match,
    _is_plausible_professional_text,
    _parse_llm_json,
    _validate_structured,
    _validate_and_normalize,
    parse_cv,
    parse_cv_skills,
)
from app.services.llm_provider import LLMCompletion


class _StaticProvider:
    def __init__(self, response: str) -> None:
        self._response = response

    async def complete(
        self,
        _messages: list[dict],
        max_tokens: int = 4096,
        temperature: float | None = None,
    ) -> str:
        return self._response


class _ObservedProvider(_StaticProvider):
    def __init__(self, response: str) -> None:
        super().__init__(response)
        self.messages: list[dict] = []
        self.max_tokens = 0

    async def complete_with_metadata(
        self,
        messages: list[dict],
        max_tokens: int = 4096,
        temperature: float | None = None,
    ) -> LLMCompletion:
        self.messages = messages
        self.max_tokens = max_tokens
        return LLMCompletion(
            content=self._response,
            model="test/strong-model",
            elapsed_ms=37,
        )


# ── _parse_llm_json ────────────────────────────────────────────────────────────

class TestParseLlmJson:
    """`_parse_llm_json` now returns `(skills, structured)` — structured may be None for legacy responses."""

    def test_plain_array(self) -> None:
        skills, structured = _parse_llm_json('[{"taxonomy_key": "Python"}]')
        assert skills == [{"taxonomy_key": "Python"}]
        assert structured is None

    def test_object_with_skills_key(self) -> None:
        skills, structured = _parse_llm_json('{"skills": [{"name": "SQL"}]}')
        assert skills == [{"name": "SQL"}]
        assert structured is None

    def test_object_with_skills_and_structured(self) -> None:
        payload = (
            '{"skills": [{"taxonomy_key": "Python (Programming Language)", "signal_type": "impact"}], '
            '"structured": {"summary": "five years of Python", "experience": [], "education": [], '
            '"projects": [], "skills_line": null, "certs": []}}'
        )
        skills, structured = _parse_llm_json(payload)
        assert skills and skills[0]["taxonomy_key"] == "Python (Programming Language)"
        assert structured is not None
        assert structured["summary"] == "five years of Python"
        assert structured["experience"] == []

    def test_fenced_json(self) -> None:
        text = 'Here you go:\n```json\n{"skills": [{"name": "Go"}]}\n```'
        skills, structured = _parse_llm_json(text)
        assert skills == [{"name": "Go"}]
        assert structured is None

    def test_prose_with_trailing_json(self) -> None:
        text = 'I analysed the CV. [{"taxonomy_key": "Scala"}] hope that helps.'
        skills, structured = _parse_llm_json(text)
        assert skills == [{"taxonomy_key": "Scala"}]
        assert structured is None

    def test_empty_skills_list_returns_empty_list(self) -> None:
        skills, structured = _parse_llm_json('{"skills": []}')
        assert skills == []
        assert structured is None

    def test_invalid_json_returns_none(self) -> None:
        assert _parse_llm_json("not json at all") == (None, None)

    def test_empty_string_returns_none(self) -> None:
        assert _parse_llm_json("") == (None, None)


class TestValidateStructured:
    def test_ignores_any_model_supplied_contact(self) -> None:
        """The header is stripped before the prompt is built, so the model is
        never shown a contact block. Anything it returns here is invention — or,
        as shipped, the redaction placeholder itself, which was persisted and
        printed as a user's name on a downloaded CV."""
        structured = _validate_structured({
            "contact": {
                "name": "[REDACTED_CV_HEADER]",
                "email": "[REDACTED_EMAIL]",
            },
            "summary": None,
            "education": [],
            "experience": [],
            "projects": [],
            "skills_line": None,
            "certs": [],
        })

        assert structured is not None
        assert structured["contact"] == {
            "name": "", "title": "", "email": "", "phone": "", "location": "", "linkedin": "",
        }

    def test_attach_contact_reads_identity_from_the_raw_cv(self) -> None:
        raw = "Ada Lovelace\nEngineer\nada@example.com | +44 20 7946 0958\n\nEXPERIENCE\nAnalyst, Analytical Engine"
        structured = cv_parser.attach_contact(_validate_structured({"experience": []}), raw)

        assert structured is not None
        assert structured["contact"]["name"] == "Ada Lovelace"
        assert structured["contact"]["title"] == "Engineer"
        assert structured["contact"]["email"] == "ada@example.com"


# ── _validate_and_normalize ────────────────────────────────────────────────────

class TestValidateAndNormalize:
    def test_drops_unknown_skills(self) -> None:
        result = _validate_and_normalize([
            {"taxonomy_key": "Completely Made Up Skill That Is Not Real", "signal_type": "project"},
        ])
        assert result == []

    def test_assigns_xp_from_signal_type(self) -> None:
        result = _validate_and_normalize([
            {"taxonomy_key": "Python (Programming Language)", "signal_type": "impact", "evidence": "x"},
        ])
        assert len(result) == 1
        assert result[0]["xp_awarded"] == _SIGNAL_XP["impact"]
        assert result[0]["signal_type"] == "impact"

    def test_coerces_unknown_signal_to_mention(self) -> None:
        result = _validate_and_normalize([
            {"taxonomy_key": "Python (Programming Language)", "signal_type": "made_up"},
        ])
        assert result[0]["signal_type"] == "mention"
        assert result[0]["xp_awarded"] == _SIGNAL_XP["mention"]

    def test_dedupes_keeping_highest_signal(self) -> None:
        result = _validate_and_normalize([
            {"taxonomy_key": "Python (Programming Language)", "signal_type": "mention"},
            {"taxonomy_key": "Python (Programming Language)", "signal_type": "leadership"},
            {"taxonomy_key": "Python (Programming Language)", "signal_type": "project"},
        ])
        assert len(result) == 1
        assert result[0]["signal_type"] == "leadership"

    def test_cap_max_skills(self) -> None:
        # Seed with more than _MAX_SKILLS real Lightcast names so dedup can't shrink the list
        from app.services.taxonomy_loader import get_all_skills
        names = [s.name for s in get_all_skills()[: _MAX_SKILLS + 10]]
        raw = [{"taxonomy_key": n, "signal_type": "mention"} for n in names]
        result = _validate_and_normalize(raw)
        assert len(result) <= _MAX_SKILLS

    def test_sorted_by_xp_desc(self) -> None:
        result = _validate_and_normalize([
            {"taxonomy_key": "Python (Programming Language)", "signal_type": "mention"},
            {"taxonomy_key": "SQL (Programming Language)",    "signal_type": "leadership"},
        ])
        assert result[0]["signal_type"] == "leadership"
        assert result[1]["signal_type"] == "mention"

    def test_missing_name_dropped(self) -> None:
        assert _validate_and_normalize([{"signal_type": "impact"}]) == []

    def test_non_dict_input_ignored(self) -> None:
        assert _validate_and_normalize(["not a dict", 42, None]) == []  # type: ignore[list-item]


# ── _fuzzy_match ───────────────────────────────────────────────────────────────

class TestFuzzyMatch:
    def test_near_exact_match(self) -> None:
        # "Python" should fuzzy-match "Python (Programming Language)" if threshold is low enough,
        # OR return None. Either way it should not raise.
        result = _fuzzy_match("Python (Programming Language")  # close but missing paren
        # Accept either None or the canonical name — behaviour is threshold-dependent
        assert result is None or "Python" in result

    def test_garbage_returns_none(self) -> None:
        assert _fuzzy_match("xqzzzqqq") is None

    def test_empty_returns_none(self) -> None:
        assert _fuzzy_match("") is None
        assert _fuzzy_match("   ") is None


# ── parse_cv end-to-end ────────────────────────────────────────────────────────

class TestParseCv:
    def test_literal_recall_ignores_generic_words_and_parenthetical_acronyms(self) -> None:
        text = (
            "Ready to work on a project or programming task. "
            "International candidate with digital counters and media experience."
        )

        keys = {item["taxonomy_key"] for item in extract_explicit_skills(text)}

        assert "Air Force Technical Order (TO)" not in keys
        assert "Operating Room (OR)" not in keys
        assert "Corosync (Project)" not in keys
        assert "Programming (Music)" not in keys
        assert "International (SEO Software)" not in keys
        assert "Counters (Digital)" not in keys

    @pytest.mark.asyncio
    async def test_skill_path_uses_compact_prompt_and_records_model_provenance(self) -> None:
        provider = _ObservedProvider(
            '[{"taxonomy_key":"Python (Programming Language)",'
            '"signal_type":"project","evidence":"Python project"}]'
        )

        out = await parse_cv_skills(
            "Python engineer who built several production services and APIs. " * 3,
            provider=provider,
        )

        prompt = "\n".join(str(message["content"]) for message in provider.messages)
        assert "structured" not in prompt.lower()
        assert provider.max_tokens <= 3072
        assert out["provenance"]["llm_model"] == "test/strong-model"
        assert out["provenance"]["llm_elapsed_ms"] == 37

    @pytest.mark.asyncio
    async def test_explicit_cv_skills_survive_incomplete_model_extraction(self) -> None:
        text = """CONTACT
HTML
CSS
JavaScript
MySQL
EXPERTISE SKILLS
English
LANGUAGE
Hindi
Marathi
Built a responsive website for a college project using browser technologies.
"""
        provider = _StaticProvider(
            '{"skills": ['
            '{"taxonomy_key": "JavaScript (Programming Language)", "signal_type": "project", "evidence": "JavaScript"},'
            '{"taxonomy_key": "English Language", "signal_type": "mention", "evidence": "English"}'
            ']}'
        )

        out = await parse_cv_skills(text, provider=provider)

        keys = {item["taxonomy_key"] for item in out["skills_detected"]}
        assert {
            "HyperText Markup Language (HTML)",
            "Cascading Style Sheets (CSS)",
            "JavaScript (Programming Language)",
            "MySQL",
        } <= keys
        assert out["provenance"]["deterministic_skill_count"] >= 4
        assert out["provenance"]["llm_skill_count"] == 2

    @pytest.mark.asyncio
    async def test_unsupported_file_type_raises(self) -> None:
        with pytest.raises(ValueError):
            await parse_cv(b"anything", "txt")

    @pytest.mark.asyncio
    async def test_end_to_end_with_mocked_llm(self, monkeypatch) -> None:
        fake_text = "Senior Data Engineer with 5 years of Python. " * 10
        monkeypatch.setattr(cv_parser, "_extract_text_pdf", lambda b: fake_text)

        async def fake_extract(cv_text: str, provider=None):
            skills = [
                {"taxonomy_key": "Python (Programming Language)", "signal_type": "impact", "evidence": "Reduced time 40% using Python"},
                {"taxonomy_key": "Not A Real Skill",              "signal_type": "mention"},
            ]
            return skills, None

        monkeypatch.setattr(cv_parser, "_llm_extract", fake_extract)
        out = await parse_cv(b"fake-pdf-bytes", "pdf")
        assert out["raw_text"] == fake_text
        assert len(out["skills_detected"]) == 1
        assert out["skills_detected"][0]["taxonomy_key"] == "Python (Programming Language)"
        assert out["cv_structured"] is None

    @pytest.mark.asyncio
    async def test_pdf_returns_provider_failed_false_on_short_text(self, monkeypatch) -> None:
        monkeypatch.setattr(cv_parser, "_extract_text_pdf", lambda b: "tiny")
        out = await parse_cv(b"fake-pdf-bytes", "pdf")
        assert out["skills_detected"] == []
        assert out["provider_failed"] is False

    @pytest.mark.asyncio
    async def test_llm_extract_returns_none_when_no_api_key(self, monkeypatch) -> None:
        from app.services import llm_provider
        monkeypatch.setattr(llm_provider.settings, "openrouter_api_key", "")
        monkeypatch.setattr(llm_provider.settings, "groq_api_key", "")
        monkeypatch.setattr(llm_provider.settings, "google_api_key", "")
        skills, structured = await cv_parser._llm_extract("some CV text")
        assert skills is None
        assert structured is None

    def test_cv_upload_provider_skips_free_or_tiers(self) -> None:
        from app.services.llm_provider import (
            FREE_OR_TIER_COUNT,
            OR_TIERS,
            get_cv_upload_provider,
        )
        from app.services import llm_provider
        # Ensure keys are present so the provider builds a non-empty list.
        original_key = llm_provider.settings.openrouter_api_key
        if not original_key:
            llm_provider.settings.openrouter_api_key = "sk-test"
        try:
            p = get_cv_upload_provider()
            paid_tier_count = len(OR_TIERS) - FREE_OR_TIER_COUNT
            # Provider entries from OR = one per paid tier (models= extra_body entries).
            or_entries = [entry for entry in p._providers if entry[2] and "models" in entry[2]]
            assert len(or_entries) == paid_tier_count, (
                f"Expected {paid_tier_count} paid OR tiers, got {len(or_entries)}"
            )
            # No free-tier model should appear in the upload provider.
            free_models = {m for tier in OR_TIERS[:FREE_OR_TIER_COUNT] for m in tier}
            for _, model, extra_body in p._providers:
                if extra_body and "models" in extra_body:
                    for m in extra_body["models"]:
                        assert m not in free_models, f"Free model {m!r} leaked into CV upload provider"
        finally:
            llm_provider.settings.openrouter_api_key = original_key

    def test_cv_upload_provider_prefers_paid_openrouter_before_direct_fallback(self) -> None:
        from app.services import llm_provider
        from app.services.llm_provider import (
            FREE_OR_TIER_COUNT,
            GEMINI_FALLBACK_MODEL,
            GROQ_FALLBACK_MODEL,
            OR_TIERS,
            get_cv_upload_provider,
        )

        original_groq = llm_provider.settings.groq_api_key
        original_google = llm_provider.settings.google_api_key
        original_openrouter = llm_provider.settings.openrouter_api_key
        llm_provider.settings.groq_api_key = "sk-groq-test"
        llm_provider.settings.google_api_key = "sk-google-test"
        llm_provider.settings.openrouter_api_key = "sk-openrouter-test"
        try:
            provider = get_cv_upload_provider()
            models = [entry[1] for entry in provider._providers]
            paid_tier_count = len(OR_TIERS) - FREE_OR_TIER_COUNT
            assert models[:paid_tier_count] == [
                tier[0] for tier in OR_TIERS[FREE_OR_TIER_COUNT:]
            ]
            assert models[paid_tier_count] == GROQ_FALLBACK_MODEL
            assert models[paid_tier_count + 1] == GEMINI_FALLBACK_MODEL
        finally:
            llm_provider.settings.groq_api_key = original_groq
            llm_provider.settings.google_api_key = original_google
            llm_provider.settings.openrouter_api_key = original_openrouter

    @pytest.mark.asyncio
    async def test_reparse_structured_only_reserves_proportional_max_tokens(self, monkeypatch) -> None:
        seen_budgets: list[int] = []

        class _FakeProvider:
            async def complete(self, messages, max_tokens: int = 2048, temperature=None):  # noqa: ANN001
                seen_budgets.append(max_tokens)
                return '{"summary": "Analyst", "education": [], "experience": [], "projects": [], "skills_line": null, "certs": []}'

        monkeypatch.setattr(cv_parser, "get_cv_extraction_provider", lambda: _FakeProvider())
        short_cv = "Financial Analyst intern at Barclays. " * 25  # ~950 chars
        dense_cv = "Senior Quantitative Strategist bullet item. " * 400  # >15,000 chars

        out_short = await cv_parser.reparse_structured_only(short_cv)
        out_dense = await cv_parser.reparse_structured_only(dense_cv)

        assert out_short.ok and out_dense.ok
        assert seen_budgets[0] <= 3500  # short CV never over-reserves 12,000 tokens
        assert seen_budgets[1] == cv_parser._STRUCTURED_MAX_OUTPUT_TOKENS  # dense CV still gets full 12,000 ceiling

    def test_cv_extraction_provider_excludes_judgment_unsafe_models(self) -> None:
        from app.services import llm_provider
        from app.services.llm_provider import get_cv_extraction_provider

        original_groq = llm_provider.settings.groq_api_key
        original_openrouter = llm_provider.settings.openrouter_api_key
        llm_provider.settings.groq_api_key = "sk-groq-test"
        llm_provider.settings.openrouter_api_key = "sk-openrouter-test"
        try:
            provider = get_cv_extraction_provider()
            routed = {
                routed_model
                for _, lead_model, extra_body in provider._providers
                for routed_model in ((extra_body or {}).get("models") or [lead_model])
            }
            assert routed
            assert routed.isdisjoint(llm_provider._JUDGMENT_UNSAFE_MODELS)
            assert all("flash-lite" not in model for model in routed)
        finally:
            llm_provider.settings.groq_api_key = original_groq
            llm_provider.settings.openrouter_api_key = original_openrouter

    @pytest.mark.asyncio
    async def test_llm_extract_returns_empty_list_when_provider_responds_with_no_skills(self, monkeypatch) -> None:
        async def _empty_provider(cv_text: str, provider=None):  # noqa: ANN001
            return [], None
        monkeypatch.setattr(cv_parser, "_llm_extract", _empty_provider)
        out = await cv_parser.parse_cv_text("I have ten years of experience in " + "software " * 20)
        assert out["skills_detected"] == []
        assert out["provider_failed"] is False
        assert out["cv_structured"] is None

    @pytest.mark.asyncio
    async def test_parse_cv_text_provider_failed_propagates(self, monkeypatch) -> None:
        async def _failing_extract(cv_text: str, provider=None):  # noqa: ANN001
            return None, None
        monkeypatch.setattr(cv_parser, "_llm_extract", _failing_extract)
        out = await cv_parser.parse_cv_text("I have ten years of experience in " + "software " * 20)
        assert out["provider_failed"] is True
        assert out["skills_detected"] == []
        assert out["cv_structured"] is None

    @pytest.mark.asyncio
    async def test_parse_cv_text_propagates_structured_payload(self, monkeypatch) -> None:
        structured_payload = {
            "summary": "ten years building distributed systems",
            "experience": [{"company": "Acme", "role": "Engineer", "dates": "2020-now", "bullets": ["Built things"]}],
            "education": [],
            "projects": [],
            "skills_line": "Python, SQL",
            "certs": [],
        }
        async def _ok_provider(cv_text: str, provider=None):  # noqa: ANN001
            return [{"taxonomy_key": "Python (Programming Language)", "signal_type": "impact"}], structured_payload
        monkeypatch.setattr(cv_parser, "_llm_extract", _ok_provider)
        out = await cv_parser.parse_cv_text("I have ten years of experience in " + "software " * 20)
        assert out["cv_structured"] == structured_payload


# ── _is_plausible_professional_text ───────────────────────────────────────────

class TestIsPlausibleProfessionalText:
    def test_real_cv_text_passes(self) -> None:
        text = "Senior software engineer with five years of experience building distributed systems in Python and Go."
        assert _is_plausible_professional_text(text) is True

    def test_keyboard_smash_fails(self) -> None:
        text = "asfkdsjb mb dsbfkb mzb bmsdbcmb m b mbm bsdm"
        assert _is_plausible_professional_text(text) is False

    def test_too_short_fails(self) -> None:
        assert _is_plausible_professional_text("abc") is False

    def test_all_consonants_fails(self) -> None:
        assert _is_plausible_professional_text("bcdfghjklmnpqrstvwxyz" * 3) is False


class TestAnonAndAuthedParseAgreeOnLiteralSkills:
    """The free preview must not be worse at reading a CV than the paid path.

    `parse_cv_skills` (upload) reconciled deterministic literal recall with the
    model's answer; `parse_cv_text` (anon /public/score-cv, and the skill-edit
    recompute) trusted the model alone. So the SAME CV could yield fewer skills —
    or trip the "we couldn't pull skills from this CV" 422 — before signup and
    then succeed after it. That asymmetry sat on the widest step of the funnel.
    """

    CV = "Senior engineer with five years building distributed systems in Python and SQL at Acme."

    @pytest.mark.asyncio
    async def test_a_named_skill_survives_a_model_that_missed_it(self, monkeypatch) -> None:
        """Falsify by dropping the deterministic reconcile: the CV says Python,
        the model returns nothing, and the anon user is told we found no skills."""
        async def _model_missed_it(cv_text: str, provider=None):  # noqa: ANN001
            return [], None
        monkeypatch.setattr(cv_parser, "_llm_extract", _model_missed_it)

        out = await cv_parser.parse_cv_text(self.CV)

        keys = {s["taxonomy_key"] for s in out["skills_detected"]}
        assert "Python (Programming Language)" in keys
        assert "SQL (Programming Language)" in keys

    @pytest.mark.asyncio
    async def test_both_entry_points_read_the_same_cv_the_same_way(self, monkeypatch) -> None:
        """The invariant stated directly: whatever the model does, the literal
        floor is identical on both paths."""
        async def _nothing_text(cv_text: str, provider=None):  # noqa: ANN001
            return [], None
        async def _nothing_skills(cv_text: str, provider=None):  # noqa: ANN001
            return [], {}
        monkeypatch.setattr(cv_parser, "_llm_extract", _nothing_text)
        monkeypatch.setattr(cv_parser, "_llm_extract_skills", _nothing_skills)

        anon = await cv_parser.parse_cv_text(self.CV)
        authed = await cv_parser.parse_cv_skills(self.CV)

        assert {s["taxonomy_key"] for s in anon["skills_detected"]} == {
            s["taxonomy_key"] for s in authed["skills_detected"]
        }

    @pytest.mark.asyncio
    async def test_a_provider_outage_with_real_skills_in_hand_is_not_a_failure(self, monkeypatch) -> None:
        """`provider_failed` drives a 503 in the anon router. With deterministic
        skills recovered there IS an answer, so serving it beats an error page —
        the same rule `parse_cv_skills` already applied."""
        async def _outage(cv_text: str, provider=None):  # noqa: ANN001
            return None, None
        monkeypatch.setattr(cv_parser, "_llm_extract", _outage)

        out = await cv_parser.parse_cv_text(self.CV)

        assert out["skills_detected"], "literal recall should have caught Python and SQL"
        assert out["provider_failed"] is False

    @pytest.mark.asyncio
    async def test_a_total_outage_with_nothing_to_recover_still_reports_failure(self, monkeypatch) -> None:
        """The degraded path must not swallow a real outage into a silent empty
        result — a CV naming no taxonomy skill has nothing to fall back on."""
        async def _outage(cv_text: str, provider=None):  # noqa: ANN001
            return None, None
        monkeypatch.setattr(cv_parser, "_llm_extract", _outage)

        out = await cv_parser.parse_cv_text("I have ten years of experience in " + "software " * 20)

        assert out["skills_detected"] == []
        assert out["provider_failed"] is True



NOTICE_CAUSE_KEY = "work_lane:cv_structured_enrich:HTTPException"


class _EchoProvider:
    """Copies the first redaction token it was shown into the summary, the way
    a verbatim-copy prompt does."""

    def __init__(self, mangle: bool = False) -> None:
        self.mangle = mangle

    async def complete(self, messages, max_tokens=4096, temperature=None):  # noqa: ANN001
        import json
        import re

        token = re.search(r"\[REDACTED_[A-Z]+_\d+\]", messages[-1]["content"]).group(0)
        if self.mangle:
            token = token.replace("_1]", "]")
        return json.dumps({"summary": f"References on request: {token}"})


_ECHO_CV = (
    "EXPERIENCE\n"
    "Research Assistant, Lab of Things (2023-2024)\n"
    "Coordinated references; contact the lab at lab.office@univ.edu for letters.\n"
    "Built dashboards in Power BI for twelve departments across the campus.\n"
)


@pytest.mark.asyncio
async def test_the_structured_reparse_restores_what_it_redacted(monkeypatch) -> None:
    monkeypatch.setattr(cv_parser, "get_cv_extraction_provider", lambda: _EchoProvider())

    outcome = await cv_parser.reparse_structured_only(_ECHO_CV)

    assert outcome.kind == "ok"
    assert "lab.office@univ.edu" in str(outcome.value)
    assert "[REDACTED" not in str(outcome.value)


@pytest.mark.asyncio
async def test_a_mangled_token_is_a_permanent_outcome_not_a_retry(monkeypatch) -> None:
    """The save guard would refuse it on every retry. Say so once."""
    monkeypatch.setattr(cv_parser, "get_cv_extraction_provider", lambda: _EchoProvider(mangle=True))

    outcome = await cv_parser.reparse_structured_only(_ECHO_CV)

    assert outcome.kind == "malformed"


def test_a_docx_that_is_not_a_word_package_is_empty_text() -> None:
    """python-docx raises ValueError (PackageNotFoundError). That used to
    escape the upload as a 500. Empty text is the unreadable-file result."""
    assert cv_parser.extract_raw_text(b"not a word file", "docx") == ""
    assert cv_parser.extract_raw_text(b"PK\x03\x04not-a-real-package", "docx") == ""


def test_a_real_docx_still_yields_its_paragraphs() -> None:
    import io

    from docx import Document

    doc = Document()
    doc.add_paragraph("Built the billing service in Python.")
    buf = io.BytesIO()
    doc.save(buf)

    assert "billing service" in cv_parser.extract_raw_text(buf.getvalue(), "docx")


def test_an_unknown_file_type_is_still_refused() -> None:
    with pytest.raises(ValueError, match="Unsupported file_type"):
        cv_parser.extract_raw_text(b"x", "rtf")


# ── Layout-aware 2-column PDF & DOCX extraction ───────────────────────────────


def _build_pdf(draw_fn) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)  # A4
    draw_fn(page)
    data = doc.tobytes()
    doc.close()
    return data


def test_two_column_pdf_with_top_banner_does_not_interleave_columns() -> None:
    """Canva / Novoresume layout: full-width Name banner, left sidebar (Skills +
    Contact), right main column (Experience). Previously `sort=True` scrambled
    left sidebar lines right into the middle of experience bullets."""

    def draw(page) -> None:
        # Full-width top banner spanning across the gutter
        page.insert_text((40, 50), "PRIYA SHARMA  |  SUPPLY CHAIN & OPERATIONS LEADER  |  MUMBAI, INDIA", fontsize=14)
        # Left sidebar (x=40..190)
        left_lines = [
            "CONTACT",
            "priya.sharma@example.com",
            "+91 98201-55443",
            "linkedin.com/in/priya-sharma",
            "SKILLS",
            "Demand Planning & S&OP",
            "Inventory Optimization",
            "SQL, PowerBI, Advanced Excel",
            "EDUCATION",
            "MBA Operations, SPJIMR Mumbai",
        ]
        for idx, line in enumerate(left_lines):
            page.insert_text((40, 120 + idx * 24), line, fontsize=10)

        # Right main column (x=230..555) overlapping vertically with left sidebar
        right_lines = [
            "WORK EXPERIENCE",
            "Senior Supply Planning Manager, Consumer Goods Co",
            "Owned national demand forecasting across 180 SKUs and 22 depots.",
            "Cut stockouts by 31% and reduced dark-store replenishment lead time by 18%.",
            "Operations Program Manager, Quick Commerce Ltd",
            "Launched 14 Mumbai dark stores ahead of schedule with 98.4% OTIF fill rate.",
            "Built automated daily SLA tracking dashboards in SQL and PowerBI.",
        ]
        for idx, line in enumerate(right_lines):
            page.insert_text((230, 120 + idx * 24), line, fontsize=10)

    text = cv_parser.extract_raw_text(_build_pdf(draw), "pdf")
    # Every left-sidebar item must appear as one coherent block BEFORE right-column experience
    assert text.index("MBA Operations, SPJIMR Mumbai") < text.index("WORK EXPERIENCE")
    assert text.index("WORK EXPERIENCE") < text.index("Owned national demand forecasting")
    assert text.index("Owned national demand forecasting") < text.index("Launched 14 Mumbai dark stores")

    contact = cv_parser.parse_contact(text)
    assert contact["name"] == "PRIYA SHARMA"
    assert contact["email"] == "priya.sharma@example.com"
    assert contact["phone"] == "+91 98201-55443"
    assert contact["linkedin"] == "linkedin.com/in/priya-sharma"


def test_two_column_pdf_with_left_sidebar_and_right_name_leads_with_name() -> None:
    """Left narrow sidebar opens with CONTACT/SKILLS while right wide column
    opens with the candidate's larger-font Name and Experience."""

    def draw(page) -> None:
        left_lines = [
            "CONTACT",
            "rohan.mehta@example.com",
            "+91 9988776655",
            "SKILLS",
            "Supply Chain Analytics",
            "Procurement & Vendor Ops",
            "Tableau, Python, SQL",
        ]
        for idx, line in enumerate(left_lines):
            page.insert_text((36, 70 + idx * 24), line, fontsize=10)

        page.insert_text((225, 70), "ROHAN MEHTA", fontsize=20)
        page.insert_text((225, 96), "Operations & Strategy Manager", fontsize=11)
        right_lines = [
            "EXPERIENCE",
            "Manager - Logistics Planning, Retail Corp",
            "Optimized middle-mile fleet routing across 12 regional distribution hubs.",
            "Reduced freight cost per unit by 14% while improving next-day delivery SLA.",
            "Analyst - Supply Operations, Consulting Firm",
            "Designed inventory safety-stock model for FMCG client across 40 warehouses.",
        ]
        for idx, line in enumerate(right_lines):
            page.insert_text((225, 130 + idx * 24), line, fontsize=10)

    text = cv_parser.extract_raw_text(_build_pdf(draw), "pdf")
    # Right column (name-bearing) should come before the left sidebar so line 0 is the name
    assert text.splitlines()[0].strip() == "ROHAN MEHTA"
    assert text.index("Designed inventory safety-stock model") < text.index("CONTACT")

    contact = cv_parser.parse_contact(text)
    assert contact["name"] == "ROHAN MEHTA"
    assert contact["title"] == "Operations & Strategy Manager"
    assert contact["email"] == "rohan.mehta@example.com"
    assert contact["phone"] == "+91 9988776655"


def test_single_column_pdf_with_right_aligned_dates_stays_single_column() -> None:
    """Harvard / IIM 1-column CVs right-align dates next to company titles.
    Layout detection MUST NOT split those dates into a separate second column."""

    def draw(page) -> None:
        page.insert_text((40, 50), "ANANYA RAO", fontsize=16)
        page.insert_text((40, 72), "ananya.rao@example.com | +91 9811122233 | Mumbai, India", fontsize=10)
        page.insert_text((40, 110), "EXPERIENCE", fontsize=12)
        page.insert_text((40, 135), "Capgemini Technology Services - Manager", fontsize=10)
        page.insert_text((455, 135), "Jul 2024 - Present", fontsize=10)
        page.insert_text((40, 155), "Led end-to-end growth strategy across four cross-functional teams in Europe and India.", fontsize=10)
        page.insert_text((40, 185), "Larsen & Toubro Technology Services - Systems Engineer", fontsize=10)
        page.insert_text((455, 185), "Jun 2019 - Apr 2022", fontsize=10)
        page.insert_text((40, 205), "Delivered embedded automotive projects for three Fortune 500 OEM accounts.", fontsize=10)
        page.insert_text((40, 240), "EDUCATION", fontsize=12)
        page.insert_text((40, 265), "Indian Institute of Management Kozhikode - MBA", fontsize=10)
        page.insert_text((455, 265), "2022 - 2024", fontsize=10)

    text = cv_parser.extract_raw_text(_build_pdf(draw), "pdf")
    # Dates must remain next to their corresponding role/degree, not moved to the end
    assert text.index("Capgemini Technology Services") < text.index("Jul 2024 - Present") < text.index("Larsen & Toubro")
    assert text.index("Larsen & Toubro") < text.index("Jun 2019 - Apr 2022") < text.index("EDUCATION")


def test_docx_extracts_header_footer_and_two_column_layout_table() -> None:
    """Word CVs often keep contact info in document headers/footers and lay out
    the body in a 2-column borderless table."""
    import io

    from docx import Document

    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "MEERA NAIR"
    doc.sections[0].footer.paragraphs[0].text = "Email: meera.nair@example.com | Phone: +91 9845012345"

    table = doc.add_table(rows=1, cols=2)
    left_cell = table.cell(0, 0)
    left_cell.text = "SKILLS\nDemand Planning\nInventory Control\nSQL & PowerBI"
    right_cell = table.cell(0, 1)
    right_cell.text = (
        "EXPERIENCE\n"
        "Supply Chain Lead, FMCG Co\n"
        "Improved forecast accuracy by 19% across 6 regions.\n"
        "Reduced warehousing cost by 12%."
    )

    buf = io.BytesIO()
    doc.save(buf)

    text = cv_parser.extract_raw_text(buf.getvalue(), "docx")
    assert "MEERA NAIR" in text
    assert "meera.nair@example.com" in text
    assert text.index("SQL & PowerBI") < text.index("EXPERIENCE")

    contact = cv_parser.parse_contact(text)
    assert contact["name"] == "MEERA NAIR"
    assert contact["email"] == "meera.nair@example.com"
    assert contact["phone"] == "+91 9845012345"

