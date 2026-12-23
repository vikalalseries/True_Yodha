"""Contact parsing + outbound redaction.

Regression suite for the defect that printed `[REDACTED_CV_HEADER]` where a
user's name belongs, on CVs they downloaded and sent to employers.

Two invariants, both falsified by the pre-fix code:
  1. Redaction never destroys CV content (it deleted whole experience rows).
  2. A redaction marker never becomes a value (it became the printed name).
"""

from __future__ import annotations

import pytest

from app.security.personal_data import (
    contains_redaction_token,
    redact_personal_data_text,
    restore_redactions,
    sanitize_cv_text_for_ai,
)
from app.services.cv_contact import header_lines, looks_like_phone, parse_contact

ONE_LINE_HEADER = """Ashwani Maurya | ashwani@x.com | +91 7376104167
EXPERIENCE
Video Editor, Make My Social Media (2023-2024)
Edited 20+ advertisement videos for Instagram."""

MULTI_LINE_HEADER = """ASHWANI MAURYA
Video Editor
Bengaluru, India
ashwani.maurya@gmail.com | +91 73761 04167
linkedin.com/in/ashwani-maurya

EXPERIENCE
Multimedia Head, Wayanad House, IIT Madras
Edited 15+ videos, designed 30+ posters. Repo https://github.com/ash/reel"""


# ── Invariant 1: redaction must not eat CV content ────────────────────────────

def test_one_line_header_keeps_the_experience_section():
    """The pre-fix rule blanked the first three non-empty lines. On this CV that
    deleted the EXPERIENCE heading and the entire first role — the model never
    saw the employer."""
    sent = sanitize_cv_text_for_ai(ONE_LINE_HEADER)
    assert "EXPERIENCE" in sent
    assert "Make My Social Media" in sent
    assert "Edited 20+ advertisement videos" in sent


def test_header_identifiers_never_leave():
    sent = sanitize_cv_text_for_ai(MULTI_LINE_HEADER)
    assert "ashwani.maurya@gmail.com" not in sent
    assert "73761" not in sent
    assert "ASHWANI MAURYA" not in sent


def test_professional_header_context_survives():
    """Title and location are professional signal, not direct identifiers."""
    sent = sanitize_cv_text_for_ai(MULTI_LINE_HEADER)
    assert "Video Editor" in sent
    assert "Bengaluru, India" in sent


def test_project_urls_in_bullets_survive():
    """A GitHub link inside a bullet is the user's own portfolio, and its loss is
    visible in the CV they download."""
    assert "github.com/ash/reel" in sanitize_cv_text_for_ai(MULTI_LINE_HEADER)


@pytest.mark.parametrize("text", [
    "Internship 10-12-2023 to 04-06-2024",
    "Handled 250 500 1200 tickets across three quarters",
    "Scaled from 10 000 to 250 000 monthly active users",
    "Improved NPS 32 to 61 across 2 400 responses",
])
def test_dates_and_metrics_are_not_mistaken_for_phone_numbers(text):
    assert redact_personal_data_text(text) == text


@pytest.mark.parametrize("phone", ["+91 7376104167", "+91 73761 04167", "(020) 7946 0958"])
def test_real_phone_numbers_are_redacted(phone):
    assert "[REDACTED_PHONE]" in redact_personal_data_text(f"Call me on {phone} anytime")


def test_looks_like_phone_rejects_dates():
    assert not looks_like_phone("10-12-2023")
    assert looks_like_phone("+91 7376104167")


# ── Invariant 2: a marker is never a value ────────────────────────────────────

def test_contact_is_read_from_the_raw_cv_not_the_redacted_text():
    contact = parse_contact(ONE_LINE_HEADER)
    assert contact["name"] == "Ashwani Maurya"
    assert contact["email"] == "ashwani@x.com"
    assert "REDACTED" not in str(contact)


def test_multi_line_contact_fields():
    contact = parse_contact(MULTI_LINE_HEADER)
    assert contact["name"] == "ASHWANI MAURYA"
    assert contact["title"] == "Video Editor"
    assert contact["location"] == "Bengaluru, India"
    assert contact["linkedin"] == "linkedin.com/in/ashwani-maurya"


def test_unicode_names_are_read_not_dropped():
    cv = "José Álvarez\nMadrid, Spain\njose@mail.es\n\nEDUCATION\nBSc Computer Science"
    assert parse_contact(cv)["name"] == "José Álvarez"


def test_letter_spaced_name_is_rejoined():
    """PDF extraction reproduces tracked-out display type one char per token.
    Found in production: this parsed as 12 words, was rejected as a name, and the
    scan fell through to a tagline fragment."""
    cv = (
        "S H R U T I  P A T H A K\n"
        "Market Development & Strategy | Growth · Partnerships\n"
        "New Delhi, India · +91 7337439589 · shruti@x.com\n\n"
        "EXPERIENCE\nAnalyst, Acme"
    )
    assert parse_contact(cv)["name"] == "SHRUTI PATHAK"


def test_a_tagline_is_never_mistaken_for_a_name():
    """A header whose first line is a positioning statement has no name. Empty is
    the correct answer; "Growth" — a fragment of that tagline — is not."""
    cv = "Market Development & Strategy | Growth · Partnerships\nd@x.com\n\nEXPERIENCE\nAnalyst, Acme"
    assert parse_contact(cv)["name"] == ""


def test_missing_name_returns_empty_not_a_guess():
    """Empty is what lets the caller fall back to the profile name. A truthy
    placeholder defeats every fallback in the chain (ADR-0016: no fabrication)."""
    cv = "EXPERIENCE\nEngineer, Acme\nBuilt things."
    assert parse_contact(cv)["name"] == ""


def test_header_detection_is_bounded_not_positional():
    assert header_lines(ONE_LINE_HEADER) == ["Ashwani Maurya | ashwani@x.com | +91 7376104167"]
    assert len(header_lines(MULTI_LINE_HEADER)) == 5


@pytest.mark.parametrize("payload", [
    "[REDACTED_CV_HEADER]",
    {"contact": {"name": "[REDACTED_CV_HEADER]"}},
    {"experience": [{"bullets": ["Reached out on [REDACTED_EMAIL]"]}]},
    ["fine", "[REDACTED_ID]"],
])
def test_redaction_tokens_are_detected_anywhere_in_a_payload(payload):
    assert contains_redaction_token(payload)


def test_clean_payloads_pass_the_gate():
    assert not contains_redaction_token(
        {"contact": {"name": "Ashwani Maurya"}, "experience": [{"bullets": ["Edited 20+ videos"]}]}
    )



# ── A parse that copies bullets verbatim gets its identifiers back locally ────
# 2026-09-24: the structured re-parse echoed `[REDACTED_EMAIL]` from a bullet,
# the save guard refused it, and the job retried the same input four times.


def test_a_ledger_numbers_tokens_and_puts_the_originals_back():
    ledger: dict[str, str] = {}
    text = "Write to a@x.com or a@x.com; the lab is b@y.io"

    out = redact_personal_data_text(text, ledger=ledger)

    assert "a@x.com" not in out and "b@y.io" not in out
    assert out.count("[REDACTED_EMAIL_1]") == 2
    assert "[REDACTED_EMAIL_2]" in out
    # A numbered token is still a token at every write boundary.
    assert contains_redaction_token(out)
    assert restore_redactions({"bullets": [out]}, ledger) == {"bullets": [text]}


def test_without_a_ledger_tokens_stay_fixed():
    assert redact_personal_data_text("a@x.com") == "[REDACTED_EMAIL]"


def test_a_token_the_ledger_does_not_hold_is_left_for_the_gate():
    assert restore_redactions("see [REDACTED_EMAIL_9]", {}) == "see [REDACTED_EMAIL_9]"


# ── Footer contacts, spaced DOBs, and 2-column sidebar contacts ───────────────

def test_spaced_dob_is_rejected_and_footer_contacts_are_extracted():
    """Indian B-school 1-page templates put DOB near the top and email/phone/
    LinkedIn in the bottom footer. Previously DOB landed in `phone` and the
    real footer contact details were dropped."""
    iim_cv = (
        "NAMITHA  SURESH\n"
        "F EM A L E  , 1 9 9 7 - 0 1 - 27\n"
        "MBA, Batch 22-24\n"
        "\n"
        "W O R K  E X P E R I E N C E - 1\n"
        "Capgemini Technology Services\n"
        "Manager - General Management\n"
        "Led a unified ABM strategy across 10+ global markets.\n"
        "\n"
        "A C A D E M I C  P R O F I L E\n"
        "MBA, Indian Institute of Management Kozhikode, 2022-24\n"
        "\n"
        "Email: namithas26@iimklive.com\n"
        "https://in.linkedin.com/in/namithasuresh0\n"
        "Phone: +91 8197305617\n"
    )
    contact = parse_contact(iim_cv)
    assert contact["name"] == "NAMITHA SURESH"
    assert contact["email"] == "namithas26@iimklive.com"
    assert contact["phone"] == "+91 8197305617"
    assert contact["linkedin"] == "https://in.linkedin.com/in/namithasuresh0"
    assert contact["title"] == ""

    assert not looks_like_phone("1 9 9 7 - 0 1 - 27")
    assert not looks_like_phone("1997-01-27")

    sent = sanitize_cv_text_for_ai(iim_cv)
    assert "namithas26@iimklive.com" not in sent
    assert "8197305617" not in sent
    assert "namithasuresh0" not in sent
    assert "Capgemini Technology Services" in sent


def test_mixed_chunk_uppercase_pdf_kerning_repairs_name_and_headings():
    """PDF extractors often emit mixed 1–3 char chunks like `N AM I THA SURESH`
    and `A C A D E M I C  P RO F ILE`."""
    from app.services.cv_contact import despace_letters

    assert despace_letters("N AM I THA SURESH") == "NAMITHA SURESH"
    assert despace_letters("A C A D E M I C  P RO F ILE") == "ACADEMIC PROFILE"
    assert despace_letters("MBA BBA CFA") == "MBA BBA CFA"
    assert despace_letters("Managed a team of 5 engineers") == "Managed a team of 5 engineers"

    kerning_cv = (
        "N AM I THA SURESH\n"
        "+91 8197305617 | namithas.iimk24@gmail.com | LinkedIn\n"
        "EXPERIENCE\n"
        "Manager - Sales Strategy and Growth, Capgemini\n"
    )
    assert parse_contact(kerning_cv)["name"] == "NAMITHA SURESH"


def test_letter_spaced_name_never_leaks_on_outbound_redaction():
    cv = (
        "S H R U T I  P A T H A K\n"
        "Strategy Lead\n"
        "shruti@x.com\n\n"
        "EXPERIENCE\nAnalyst, Acme"
    )
    sent = sanitize_cv_text_for_ai(cv)
    assert "S H R U T I" not in sent
    assert "SHRUTI PATHAK" not in sent
    assert "Strategy Lead" in sent


def test_sidebar_contact_mid_document_is_found_without_eating_metrics():
    two_col_linearized = (
        "JANE DOE\n"
        "Supply Chain Manager\n\n"
        "EXPERIENCE\n"
        "Operations Lead, Acme Corp\n"
        "Managed 250 500 1200 daily shipments across 14 hubs.\n\n"
        "CONTACT\n"
        "jane.doe@example.com\n"
        "Mobile: +91 9820112233\n"
        "linkedin.com/in/jane-doe-scm\n\n"
        "SKILLS\n"
        "Demand Planning, S&OP, SQL\n"
    )
    contact = parse_contact(two_col_linearized)
    assert contact["name"] == "JANE DOE"
    assert contact["title"] == "Supply Chain Manager"
    assert contact["email"] == "jane.doe@example.com"
    assert contact["phone"] == "+91 9820112233"
    assert contact["linkedin"] == "linkedin.com/in/jane-doe-scm"

