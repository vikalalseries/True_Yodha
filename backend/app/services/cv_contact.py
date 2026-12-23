"""Deterministic CV header parsing — the contact block, read locally.

Why this is not an LLM job
--------------------------
The contact block (name, title, email, phone, location, LinkedIn) is the one
part of a CV that is *positional and literal*, not interpretive. An LLM adds
nothing here and costs two things: a round-trip, and — fatally — it cannot see
the header at all, because `sanitize_cv_text_for_ai` strips direct identifiers
before anything leaves the machine. Asking the model for a name it was never
shown is how `[REDACTED_CV_HEADER]` ended up printed as a user's name on a
downloaded CV.

So the header never leaves. It is parsed here, on our own machine, from the
raw extracted text. This is simultaneously the most private and the most
accurate option available.

Contract
--------
Pure, offline, no network, no LLM. Every field is verbatim from the CV or an
empty string — this module never guesses a name (ADR-0016, no fabrication).
"""

from __future__ import annotations

import re

# Headings that end the header block. Includes the ones `cv_compose` emits, so
# a Myro-composed CV round-trips through this parser unchanged.
_SECTION_WORDS = {
    "experience", "work experience", "professional experience", "employment",
    "employment history", "work history", "career history",
    "education", "academic background", "academic profile", "qualifications",
    "skills", "technical skills", "core skills", "key skills", "competencies",
    "core competencies",
    "projects", "personal projects", "academic projects",
    "certifications", "certificates", "licenses",
    "summary", "professional summary", "career summary", "executive summary",
    "profile", "professional profile", "objective", "career objective", "about",
    "achievements", "key achievements", "awards", "awards and achievements",
    "honors", "honours", "publications", "positions of responsibility",
    "extra curricular activities", "extracurricular activities",
    "contact", "contact details", "contact info", "contact information",
    "personal details", "personal information",
    "interests", "hobbies", "languages", "references", "volunteering",
}

_MAX_HEADER_LINES = 12  # a header longer than this is not a header
_MAX_FOOTER_LINES = 8   # Indian B-school / Word templates often place contact in the footer

_EMAIL = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?![\w.-])")
_LINKEDIN = re.compile(r"(?i)\b(?:https?://)?(?:[\w-]+\.)?linkedin\.com/[^\s|·•,]+")
_URL = re.compile(r"(?i)\bhttps?://[^\s|·•,]+|\b(?:www\.)[^\s|·•,]+")
# A candidate digit run. Validated by `looks_like_phone` — the raw shape alone
# matches dates and metric triples, which is exactly the bug this replaces.
PHONE_CANDIDATE = re.compile(r"(?<!\w)(\+?\(?\d[\d\s().-]{6,17}\d)(?!\w)")
_DMY_DATE = re.compile(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}$")
_YMD_DATE = re.compile(r"^(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}$")
_DEMOGRAPHIC_LINE = re.compile(r"(?i)^(?:female|male|gender|dob|date of birth|d\.?o\.?b\.?)\b")
_YEARISH = re.compile(r"\b(?:19|20)\d{2}\b")
_DELIMITERS = re.compile(r"\s*[|·•‧∙]\s*|\s+[–—]\s+")
# Starts with a letter and holds no digits. Unicode-aware, so "José Álvarez" and
# "Ashwani Maurya" are both names — an ASCII-only shape silently dropped the
# former and fell back to a profile name that may not match the CV.
_NAME_ALLOWED = re.compile(r"^[^\W\d_][^\d]*$", re.UNICODE)
# Anything outside letters, spaces, and name punctuation disqualifies it.
_NAME_BAD_CHARS = re.compile(r"[^\w .'\-]", re.UNICODE)
# "Bengaluru, India" — a location, not a job title.
_LOCATION_SHAPE = re.compile(r"^[^\d]{2,40}$")


def looks_like_phone(token: str) -> bool:
    """True only for a real phone-shaped token.

    Rejects dates (`dd-mm-yyyy`, `yyyy-mm-dd`, and letter-spaced DOBs like
    `1 9 9 7 - 0 1 - 27`) and space-separated metric triples (`250 500 1200`).
    A phone has 7–15 digits and is not a date.
    """
    tok = token.strip()
    compact = re.sub(r"\s+", "", tok)
    if _DMY_DATE.match(compact) or _YMD_DATE.match(compact):
        return False
    if len(_YEARISH.findall(tok)) >= 2 or len(_YEARISH.findall(compact)) >= 2:
        return False
    digits = re.sub(r"\D", "", tok)
    if not 7 <= len(digits) <= 15:
        return False
    # A bare digit run of exactly 8 digits containing a 4-digit year and a
    # date separator is a DOB/date, never a phone number.
    return not (len(digits) == 8 and _YEARISH.search(compact) and any(sep in compact for sep in ("-", "/", ".")))


# A phone written unambiguously: country code, parenthesised area code, or
# punctuated groups. Metrics are written with spaces, never with these.
_PHONE_LABEL = re.compile(r"(?i)(?:phone|tel|telephone|mob|mobile|cell|contact|whatsapp|\bm|\bp)\W{0,3}$")


def is_unambiguous_phone(token: str, preceding: str = "") -> bool:
    """True when `token` is a phone by *shape or label*, not merely by digit count.

    In a CV body, `250 500 1200` is a metric far more often than a phone, and
    redacting it damages the user's own bullet. The header parser can afford the
    permissive test because its context already says "this is the contact block";
    the body backstop cannot, so it demands a positive signal.
    """
    if not looks_like_phone(token):
        return False
    tok = token.strip()
    return (
        tok.startswith("+")
        or "(" in tok
        or ")" in tok
        or len(re.findall(r"[-.]", tok)) >= 2
        or bool(_PHONE_LABEL.search(preceding[-24:]))
    )


def find_phone(text: str, *, strict: bool = False) -> str:
    """First validated phone in `text`, or "".

    `strict=True` applies `is_unambiguous_phone` — use it anywhere the
    surrounding text is professional content rather than a contact block.
    """
    for match in PHONE_CANDIDATE.finditer(text):
        token = match.group(1).strip()
        if strict:
            if is_unambiguous_phone(token, text[: match.start()]):
                return token
        elif looks_like_phone(token):
            return token
    return ""


def is_section_heading(line: str) -> bool:
    """True when `line` reads as a CV section heading rather than content."""
    stripped = despace_letters(line).strip().strip(":").strip()
    if not stripped or len(stripped) > 48:
        return False
    cleaned = re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", stripped.lower())).strip()
    return cleaned in _SECTION_WORDS


def footer_lines(text: str, max_lines: int = _MAX_FOOTER_LINES) -> list[str]:
    """Trailing non-empty lines of the CV (where B-school/Word templates often place contact info)."""
    non_empty = [raw.strip() for raw in (text or "").splitlines() if raw.strip()]
    return non_empty[-max_lines:] if non_empty else []


def header_lines(text: str) -> list[str]:
    """The CV's header block: non-empty lines before the first section heading,
    capped at `_MAX_HEADER_LINES`.

    Detected, never positional. A CV whose name and contact share one line has a
    one-line header; a CV with six contact lines has a six-line header. The old
    "blank the first three lines" rule deleted real experience rows from the
    former and left identifiers in the latter.
    """
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if is_section_heading(line):
            break
        out.append(line)
        if len(out) >= _MAX_HEADER_LINES:
            break
    return out


def has_direct_identifier(line: str) -> bool:
    """True when the line carries an email, phone, or URL."""
    return bool(_EMAIL.search(line) or _LINKEDIN.search(line) or _URL.search(line)) or bool(find_phone(line))


def _segments(line: str) -> list[str]:
    return [s.strip() for s in _DELIMITERS.split(line) if s.strip()]


def _name_candidate(segment: str) -> str:
    """`segment` as a person's name, or "" when it is not name-shaped."""
    seg = segment.strip().strip(",")
    if not seg or len(seg) > 60 or is_section_heading(seg):
        return ""
    if not _NAME_ALLOWED.match(seg) or _NAME_BAD_CHARS.search(seg):
        return ""
    words = seg.split()
    # Collapse the runs of whitespace PDF extraction leaves between words.
    return " ".join(words) if 1 <= len(words) <= 5 else ""


def _collapse_uppercase_kerning(segment: str) -> str:
    """Repair mixed-chunk tracked-out uppercase PDF text like `N AM I THA SURESH`
    -> `NAMITHA SURESH` or `P RO F ILE` -> `PROFILE` while keeping normal
    uppercase words (`SURESH`) and ordinary prose untouched."""
    tokens = segment.split()
    if len(tokens) < 3:
        return segment
    alpha_chars = [ch for ch in segment if ch.isalpha()]
    if not alpha_chars or not all(ch.isupper() for ch in alpha_chars):
        return segment

    out: list[str] = []
    i = 0
    while i < len(tokens):
        if tokens[i].isalpha() and len(tokens[i]) <= 3:
            j = i
            while j < len(tokens) and tokens[j].isalpha() and len(tokens[j]) <= 3:
                j += 1
            run = tokens[i:j]
            singles = sum(1 for t in run if len(t) == 1)
            short2 = sum(1 for t in run if len(t) <= 2)
            # Collapse only genuinely fragmented words (e.g. `N AM I THA`, `P RO F ILE`,
            # `WO RK E X P E R I EN C E`): at least 3 chunks, at least one single letter,
            # and mostly 1–2 char fragments (never ordinary 3-letter acronyms like `MBA BBA CFA`).
            if len(run) >= 3 and singles >= 1 and short2 >= 2:
                out.append("".join(run))
            else:
                out.extend(run)
            i = j
        else:
            out.append(tokens[i])
            i += 1
    return " ".join(out)


def despace_letters(line: str) -> str:
    """Rejoin a letter-spaced heading: `S H R U T I  P A T H A K` → `SHRUTI PATHAK`
    and mixed-chunk uppercase PDF kerning: `N AM I THA SURESH` → `NAMITHA SURESH`.

    PDF extraction reproduces tracked-out display type one character per token
    (and occasionally pairs two or three glyphs like `F EM A L E`, `N AM I THA`,
    or `W O R K  E X P E R I E N C E - 1`). Ordinary mixed-case prose is never touched.
    """
    tokens = line.split()
    if len(tokens) < 3:
        return line
    if len(tokens) >= 4 and all(len(t) <= 2 or not t.isalpha() for t in tokens):
        single_alpha = sum(1 for t in tokens if len(t) == 1 and t.isalpha())
        single_any = sum(1 for t in tokens if len(t) == 1)
        if single_alpha >= 4 and (single_any / len(tokens)) >= 0.70:
            # Two or more spaces separate words; single spaces separate letters.
            return " ".join("".join(word.split()) for word in re.split(r"\s{2,}", line.strip()))
    # Mixed-chunk ALL-CAPS kerning (e.g. `N AM I THA SURESH`, `A C A D E M I C  P RO F ILE`).
    parts = [_collapse_uppercase_kerning(part) for part in re.split(r"\s{2,}", line.strip()) if part.strip()]
    joined = " ".join(parts)
    return joined if joined != " ".join(tokens) else line


def _looks_like_location(segment: str) -> bool:
    """"Bengaluru, India" — a comma-joined place, not a job title."""
    seg = segment.strip()
    return "," in seg and bool(_LOCATION_SHAPE.match(seg))


def parse_contact(raw_text: str) -> dict[str, str]:
    """Extract the contact block from raw CV text.

    Header lines are scanned first. When email, LinkedIn, or phone are absent
    from the top header (e.g. IIM/B-school footers or 2-column sidebars), falls
    back to footer lines and then strict full-document scanning so contact
    identity is never silently dropped while body metrics stay safe.

    Returns every key always; a field we cannot read verbatim is "". Callers
    fall back to the profile name — which only works because this never returns
    a placeholder.
    """
    empty = {"name": "", "title": "", "email": "", "phone": "", "location": "", "linkedin": ""}
    text = raw_text or ""
    lines = header_lines(text)

    window = "\n".join(lines)
    email_match = _EMAIL.search(window) if window else None
    linkedin_match = _LINKEDIN.search(window) if window else None
    email = email_match.group(0) if email_match else ""
    linkedin = linkedin_match.group(0) if linkedin_match else ""
    phone = find_phone(window) if window else ""

    # Footer & sidebar fallback for direct identifiers missing from the top header.
    if not (email and linkedin and phone):
        footer_window = "\n".join(footer_lines(text))
        for fallback_window in (footer_window, text):
            if not fallback_window:
                continue
            if not email:
                m = _EMAIL.search(fallback_window)
                if m:
                    email = m.group(0)
            if not linkedin:
                m = _LINKEDIN.search(fallback_window)
                if m:
                    linkedin = m.group(0)
            if not phone:
                phone = find_phone(fallback_window, strict=True)
            if email and linkedin and phone:
                break

    if not lines:
        return {**empty, "email": email, "phone": phone, "linkedin": linkedin}

    # The name sits on the first header line, alone or ahead of the contact
    # details. Splitting *every* header line on delimiters and taking the first
    # name-shaped fragment found a tagline word ("Growth", from
    # "Market Development & Strategy | Growth · Partnerships") on real CVs. Past
    # the first line, only a whole line counts — a fragment does not.
    name = ""
    name_line_index = -1
    for index, line in enumerate(lines):
        # On line 0 the name is written before the contact details, so only the
        # leading segment can be it — scanning later segments turned a CV with no
        # name at all into one called "Growth".
        candidates = _segments(line)[:1] if index == 0 else [line]
        for segment in candidates:
            candidate = _name_candidate(despace_letters(segment))
            if candidate and not _DEMOGRAPHIC_LINE.match(candidate):
                name, name_line_index = candidate, index
                break
        if name:
            break

    # Location: a "City, Country" shaped segment that is neither the name nor an
    # identifier. Anything less certain stays empty rather than guessed.
    location = ""
    for line in lines:
        for segment in _segments(line):
            cleaned_seg = despace_letters(segment)
            if (
                segment != name
                and cleaned_seg != name
                and not _DEMOGRAPHIC_LINE.match(cleaned_seg)
                and not has_direct_identifier(segment)
                and _looks_like_location(segment)
            ):
                location = segment
                break
        if location:
            break

    # The line under the name is the headline/current role, unless it is the
    # location, a demographic/DOB line, or an identifier we just read.
    title = ""
    if 0 <= name_line_index < len(lines) - 1:
        nxt = lines[name_line_index + 1]
        segments = _segments(nxt)
        first = segments[0] if segments else ""
        cleaned_first = despace_letters(first)
        if (
            first
            and first != location
            and not _looks_like_location(first)
            and not _DEMOGRAPHIC_LINE.match(cleaned_first)
            and not _YMD_DATE.search(re.sub(r"\s+", "", cleaned_first))
            and not has_direct_identifier(nxt)
            and len(first) <= 80
            and not is_section_heading(first)
        ):
            title = first

    return {
        "name": name,
        "title": title,
        "email": email,
        "phone": phone,
        "location": location,
        "linkedin": linkedin,
    }
