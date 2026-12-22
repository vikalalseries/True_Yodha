"""
cv_parser.py
Real CV → Lightcast skill extractor.

Pipeline:
  1. Read the CV file in whatever form it came (`read_cv_file`): text layers
     locally, scans and photos through the vision model

  2. LLM extraction via OpenRouter — returns Lightcast-shaped skill names
  3. Validate each taxonomy_key against lightcast_skills_taxonomy.json
     (exact match → fuzzy fallback via difflib if no exact hit)
  4. Return signals matching the contract consumed by the scoring orchestrator:
        {
          "skills_detected": [
            {"taxonomy_key", "xp_awarded", "signal_type", "evidence"}
          ],
          "raw_text": str
        }

Signal types and XP (unchanged from v1 stub contract):
  "mention"    → +50   (named in skills section only)
  "project"    → +150  (used in a real project or role)
  "impact"     → +350  (applied with measurable scale / metrics)
  "leadership" → +500  (led design / architecture using this skill)

Dependencies (already pinned in backend/requirements.txt):
  pymupdf, python-docx, openai.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import zipfile
from difflib import get_close_matches
from functools import lru_cache

from app.services.cv_contact import despace_letters, is_section_heading, parse_contact
# Re-exported: `cv_parser.normalize_structured` / `.has_content` are the names the
# rest of the codebase already reaches for. The definitions live in a leaf module
# so the repository layer can import the contract without importing the parser.
from app.services.cv_structured_shape import (  # noqa: F401
    BLANK_CONTACT,
    CONTRACT_KEYS,
    coerce_sections,
    has_content,
    normalize_structured,
)
from app.services.cv_explicit_skills import extract_explicit_skills, reconcile_skill_signals
from app.services.cv_skill_evidence import apply_cv_evidence_rules
from app.security.personal_data import (
    contains_redaction_token,
    restore_redactions,
    sanitize_cv_text_for_ai,
)
from app.services.llm_provider import (
    LLMProvider,
    LLMProviderError,
    get_cv_extraction_provider,
    get_llm_provider,
    get_vision_provider,
)
from app.services.model_outcome import ModelOutcome
from app.services.taxonomy_loader import _name_index, lookup_by_name

# pymupdf (fitz) and python-docx are imported lazily inside the extract_* helpers
# so that unit tests (and environments that don't parse PDFs) can import this
# module without those heavy dependencies being present.

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

_SIGNAL_XP: dict[str, int] = {
    "mention":    50,
    "project":    150,
    "impact":     350,
    "leadership": 500,
}
_VALID_SIGNALS: set[str] = set(_SIGNAL_XP.keys())

_MAX_SKILLS = 50
_FUZZY_THRESHOLD = 0.88
_CV_TEXT_CHAR_LIMIT = 15_000  # truncate very long CVs before sending to LLM
# Output budget for the structured re-parse. 15k chars in is roughly 4k tokens,
# and the JSON restating them with keys and escaping is strictly larger — so the
# ceiling has to sit comfortably above the input, not at it.
_STRUCTURED_MAX_OUTPUT_TOKENS = 12_000
# Below this much text a file has no CV in it (CVUP4). A PDF this short is a scan,
# so the vision model reads its pages before the guard decides.
MIN_CV_TEXT_CHARS = 80
_MIN_VOWEL_RATIO = 0.15       # real text ≥ 35%; keyboard-smash is typically < 5%



# ── Input quality guard ───────────────────────────────────────────────────────

def _is_plausible_professional_text(text: str) -> bool:
    """Return False for obvious keyboard-smash — saves LLM quota and gives a
    clear 'add real content' response instead of a false provider-failure 503."""
    letters = re.sub(r"[^a-zA-Z]", "", text)
    if len(letters) < 10:
        return False
    vowels = sum(1 for c in letters.lower() if c in "aeiou")
    return (vowels / len(letters)) >= _MIN_VOWEL_RATIO


# ── Text extraction ───────────────────────────────────────────────────────────

# Layout-aware multi-column PDF extraction constants.
_GUTTER_MIN_RATIO = 0.22
_GUTTER_MAX_RATIO = 0.72
_GUTTER_TOL_PT = 4.0
_ROW_MERGE_Y_PT = 3.5
_MIN_COL_LINES = 3
_MIN_COL_CHARS = 60
_MIN_COL_WIDTH_RATIO = 0.14
_MIN_COL_Y_OVERLAP = 0.30
_DATE_OR_STUB_RE = re.compile(
    r"(?i)^(?:"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z'.]*[\s,-]*\d{2,4}"
    r"(?:\s*[-–—to]+\s*(?:present|current|now|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z'.]*[\s,-]*\d{2,4}))?"
    r"|\d{4}\s*[-–—]\s*(?:\d{2,4}|present|current|now)"
    r"|\d{1,2}\s*(?:months?|yrs?|years?)"
    r"|\d+(?:\.\d+)?\s*(?:%|cgpa|gpa|/10|/4)"
    r")$"
)


def _normalize_extracted_lines(text: str) -> str:
    """Rejoin letter-spaced display headings (`W O R K  E X P E R I E N C E`)
    while preserving layout blank lines and normal prose verbatim."""
    out: list[str] = []
    for raw in text.splitlines():
        if not raw.strip():
            out.append("")
            continue
        despaced = despace_letters(raw.strip())
        out.append(despaced if despaced != raw.strip() else raw.rstrip())
    return "\n".join(out).strip()


def _is_substantive_column_line(text: str) -> bool:
    """True when a line looks like genuine column content (prose, skills,
    bullets, headings) rather than a right-aligned date/grade stub on a
    single-column CV."""
    cleaned = despace_letters(text.strip())
    if not cleaned:
        return False
    if is_section_heading(cleaned):
        return True
    if _DATE_OR_STUB_RE.match(cleaned):
        return False
    return len(cleaned) > 22 or len(cleaned.split()) >= 4


def _merge_zone_lines(
    items: list[tuple[float, float, float, float, str, float]],
) -> list[str]:
    """Sort lines inside one zone top-to-bottom, joining fragments on the same
    visual row (within `_ROW_MERGE_Y_PT`) left-to-right."""
    if not items:
        return []
    ordered = sorted(items, key=lambda it: (round(it[1], 1), it[0]))
    rows: list[list[tuple[float, float, float, float, str, float]]] = []
    for item in ordered:
        if rows and abs(item[1] - rows[-1][0][1]) <= _ROW_MERGE_Y_PT:
            rows[-1].append(item)
        else:
            rows.append([item])
    rendered: list[str] = []
    for row in rows:
        row.sort(key=lambda it: it[0])
        joined = "  ".join(part[4].strip() for part in row if part[4].strip())
        if joined:
            rendered.append(joined)
    return rendered


def _linearize_page_lines(
    items: list[tuple[float, float, float, float, str, float]],
    page_width: float,
) -> str | None:
    """Detect a genuine 2-column PDF page and linearize it in reading order:
    full-width top banner → primary column → secondary column → full-width footer.

    Returns `None` when the page is single-column (including single-column CVs
    with right-aligned dates/locations), so the caller keeps PyMuPDF's native
    `sort=True` reading order with zero regression risk.
    """
    if page_width <= 0 or len(items) < _MIN_COL_LINES * 2:
        return None

    min_g = page_width * _GUTTER_MIN_RATIO
    max_g = page_width * _GUTTER_MAX_RATIO

    # Candidate vertical gutters: every actual right-edge + a 2% grid inside [min_g, max_g].
    candidates: set[float] = {
        round(min_g + (max_g - min_g) * step / 25.0, 1) for step in range(26)
    }
    for x0, _y0, x1, _y1, _txt, _sz in items:
        if min_g <= x1 + 2.0 <= max_g:
            candidates.add(round(x1 + 2.0, 1))
        if min_g <= x0 - 2.0 <= max_g:
            candidates.add(round(x0 - 2.0, 1))

    best_score = -1.0
    best_split: tuple[
        list[tuple[float, float, float, float, str, float]],
        list[tuple[float, float, float, float, str, float]],
        list[tuple[float, float, float, float, str, float]],
        list[tuple[float, float, float, float, str, float]],
    ] | None = None

    for g in sorted(candidates):
        left = [it for it in items if it[2] <= g + _GUTTER_TOL_PT]
        right = [it for it in items if it[0] >= g - _GUTTER_TOL_PT and it[2] > g + _GUTTER_TOL_PT]
        crossing = [it for it in items if it[0] < g - _GUTTER_TOL_PT and it[2] > g + _GUTTER_TOL_PT]

        if len(left) < _MIN_COL_LINES or len(right) < _MIN_COL_LINES:
            continue

        left_y0 = min(it[1] for it in left)
        left_y1 = max(it[3] for it in left)
        right_y0 = min(it[1] for it in right)
        right_y1 = max(it[3] for it in right)
        overlap_y0 = max(left_y0, right_y0)
        overlap_y1 = min(left_y1, right_y1)
        min_height = min(left_y1 - left_y0, right_y1 - right_y0)
        if min_height <= 0 or (overlap_y1 - overlap_y0) / min_height < _MIN_COL_Y_OVERLAP:
            continue

        col_y0 = min(left_y0, right_y0)
        col_y1 = max(left_y1, right_y1)
        top_band = [it for it in crossing if it[3] <= col_y0 + 12.0]
        bottom_band = [it for it in crossing if it[1] >= col_y1 - 12.0 and it not in top_band]
        mid_crossing = [it for it in crossing if it not in top_band and it not in bottom_band]

        # A genuine 2-column body does not have full-width lines woven through its middle.
        if len(mid_crossing) > 1 or (len(mid_crossing) / max(len(left) + len(right), 1)) > 0.08:
            continue

        left_width = max(it[2] for it in left) - min(it[0] for it in left)
        right_width = max(it[2] for it in right) - min(it[0] for it in right)
        if left_width < page_width * _MIN_COL_WIDTH_RATIO or right_width < page_width * _MIN_COL_WIDTH_RATIO:
            continue

        left_chars = sum(len(it[4].strip()) for it in left)
        right_chars = sum(len(it[4].strip()) for it in right)
        if left_chars < _MIN_COL_CHARS or right_chars < _MIN_COL_CHARS:
            continue

        # Anti-date-stub guard: right-aligned dates/locations on a 1-column CV
        # never carry section headings or substantive multi-word prose.
        right_has_heading = any(is_section_heading(it[4]) for it in right)
        right_substantive = sum(1 for it in right if _is_substantive_column_line(it[4]))
        if not right_has_heading and (right_substantive / len(right)) < 0.35:
            continue
        left_has_heading = any(is_section_heading(it[4]) for it in left)
        left_substantive = sum(1 for it in left if _is_substantive_column_line(it[4]))
        if not left_has_heading and (left_substantive / len(left)) < 0.35:
            continue

        # Prefer gutters with zero mid-body crossings and balanced substantive coverage.
        score = (
            min(left_chars, right_chars)
            + (200.0 if left_has_heading and right_has_heading else 0.0)
            - (len(mid_crossing) * 500.0)
        )
        if score > best_score:
            best_score = score
            # Any single stray mid-crossing item (e.g. a decorative divider) stays with its vertical band.
            best_split = (top_band, left, right, bottom_band + mid_crossing)

    if best_split is None:
        return None

    top_band, left_col, right_col, bottom_band = best_split
    left_ordered = sorted(left_col, key=lambda it: (it[1], it[0]))
    right_ordered = sorted(right_col, key=lambda it: (it[1], it[0]))

    # When there is no full-width header banner and the left sidebar starts with
    # a section heading (e.g. CONTACT / SKILLS) while the right main column opens
    # with the candidate's larger-font Name, read the name-bearing column first
    # so `parse_contact` and the LLM both see the identity header at line 0.
    first_col, second_col = left_col, right_col
    if not top_band and left_ordered and right_ordered:
        left_top = left_ordered[0]
        right_top = right_ordered[0]
        right_leads_with_name = (
            is_section_heading(left_top[4])
            and not is_section_heading(right_top[4])
        ) or (
            right_top[5] >= left_top[5] * 1.25
            and not is_section_heading(right_top[4])
        )
        if right_leads_with_name:
            first_col, second_col = right_col, left_col

    sections = [
        "\n".join(_merge_zone_lines(zone))
        for zone in (top_band, first_col, second_col, bottom_band)
        if zone
    ]
    return "\n\n".join(sec for sec in sections if sec.strip())


def _extract_page_text_pdf(page: object) -> str:
    """Extract one PyMuPDF page with automatic 2-column de-interleaving."""
    page_dict = page.get_text("dict")  # type: ignore[attr-defined]
    items: list[tuple[float, float, float, float, str, float]] = []
    for block in page_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans") or []
            text = "".join(str(s.get("text") or "") for s in spans).strip()
            if not text:
                continue
            bbox = line.get("bbox") or block.get("bbox")
            if not bbox or len(bbox) < 4:
                continue
            max_size = max((float(s.get("size") or 0.0) for s in spans), default=0.0)
            items.append((float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]), text, max_size))

    page_width = float(getattr(getattr(page, "rect", None), "width", 0.0) or 0.0)
    two_col = _linearize_page_lines(items, page_width)
    if two_col is not None:
        return _normalize_extracted_lines(two_col)
    return _normalize_extracted_lines(page.get_text("text", sort=True))  # type: ignore[attr-defined]


def _extract_text_pdf(file_bytes: bytes) -> str:
    """The PDF's text layer (pymupdf), layout-aware for both 1- and 2-column CVs."""
    import fitz  # pymupdf

    try:
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            pages = [_extract_page_text_pdf(page) for page in doc]
    except fitz.FileDataError:  # damaged or truncated in transit
        return ""
    return "\n\n".join(p for p in pages if p).strip()


def _extract_text_plain(file_bytes: bytes) -> str:
    """A text file's text. A byte-order mark names the encoding; otherwise UTF-8."""
    if file_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return file_bytes.decode("utf-16").strip()
    return file_bytes.decode("utf-8-sig").strip()


def _extract_docx_table(table: object) -> list[str]:
    """Extract a Word table without duplicating merged cells.

    2-column (or 3-column) page-layout tables (multi-line cells or CV section
    headings inside columns) are read column-by-column so sidebar and main
    content never interleave. Standard data tables (e.g. academic grade rows)
    stay row-by-row.
    """
    rows_cells: list[list[tuple[int, str]]] = []
    max_cols = 0
    for row in getattr(table, "rows", []):
        row_items: list[tuple[int, str]] = []
        seen_row_tcs: set[int] = set()
        for cell in row.cells:
            tc_id = id(cell._tc)
            if tc_id in seen_row_tcs:
                continue
            seen_row_tcs.add(tc_id)
            text = "\n".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
            row_items.append((tc_id, text))
        max_cols = max(max_cols, len(row_items))
        rows_cells.append(row_items)

    if not rows_cells:
        return []

    is_layout_table = False
    if 2 <= max_cols <= 3:
        multiline_or_heading = 0
        non_empty_cells = 0
        seen_tcs: set[int] = set()
        for row_items in rows_cells:
            for tc_id, text in row_items:
                if tc_id in seen_tcs or not text:
                    continue
                seen_tcs.add(tc_id)
                non_empty_cells += 1
                lines = [ln for ln in text.splitlines() if ln.strip()]
                if len(lines) >= 3 or any(is_section_heading(ln) for ln in lines):
                    multiline_or_heading += 1
        is_layout_table = non_empty_cells >= 2 and multiline_or_heading >= 2

    out: list[str] = []
    seen_emitted: set[int] = set()
    if is_layout_table:
        for col_idx in range(max_cols):
            for row_items in rows_cells:
                if col_idx >= len(row_items):
                    continue
                tc_id, text = row_items[col_idx]
                if tc_id in seen_emitted or not text:
                    continue
                seen_emitted.add(tc_id)
                out.append(text)
    else:
        for row_items in rows_cells:
            row_parts: list[str] = []
            for tc_id, text in row_items:
                if tc_id in seen_emitted or not text:
                    continue
                seen_emitted.add(tc_id)
                row_parts.append(text)
            if row_parts:
                out.append(" | ".join(row_parts))
    return out


def _extract_docx_container(container: object) -> list[str]:
    """Unique non-empty text lines from a Word header or footer container."""
    parts: list[str] = []
    for p in getattr(container, "paragraphs", []):
        if p.text.strip():
            parts.append(p.text.strip())
    for table in getattr(container, "tables", []):
        parts.extend(_extract_docx_table(table))
    return parts


def _extract_text_office(file_bytes: bytes) -> str:
    """Text of an Office package. The bytes decide what it is, not the name.

    A Word package reads headers, body paragraphs, layout-aware tables (column-
    by-column for 2-column resume tables, row-by-row for grade tables), and
    footers. A PowerPoint package reads its slides. Anything else is empty text.
    """
    from docx import Document  # lazy import

    try:
        package = zipfile.ZipFile(io.BytesIO(file_bytes))
    except zipfile.BadZipFile:
        return ""
    if _DECK_MAIN_PART in package.namelist():
        return _extract_text_slides(package)
    try:
        doc = Document(io.BytesIO(file_bytes))
    except ValueError:  # python-docx: not a Word package (PackageNotFoundError, or another main part)
        return ""

    header_parts: list[str] = []
    footer_parts: list[str] = []
    seen_hf: set[str] = set()
    for section in getattr(doc, "sections", []):
        for line in _extract_docx_container(getattr(section, "header", None)):
            if line not in seen_hf:
                seen_hf.add(line)
                header_parts.append(line)
        for line in _extract_docx_container(getattr(section, "footer", None)):
            if line not in seen_hf:
                seen_hf.add(line)
                footer_parts.append(line)

    body_parts: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        body_parts.extend(_extract_docx_table(table))

    parts = [*header_parts, *body_parts, *footer_parts]
    return _normalize_extracted_lines("\n".join(parts))


_DECK_MAIN_PART = "ppt/presentation.xml"
_DRAWING_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_DECK_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"


def _extract_text_slides(package: zipfile.ZipFile) -> str:
    """Text of a PowerPoint package: one line per paragraph, slides in show order.

    Show order is the presentation's slide list, not slide file numbers, which
    keep their names when slides are moved. A package that does not resolve is
    empty text, like a Word file that does not open. Expat bounds entity
    expansion and never fetches external entities, so stdlib XML is safe here.
    """
    import posixpath
    import xml.etree.ElementTree as ET

    try:
        show = ET.fromstring(package.read(_DECK_MAIN_PART))
        rels = ET.fromstring(package.read("ppt/_rels/presentation.xml.rels"))
        target = {r.get("Id"): r.get("Target") or "" for r in rels.iter(_PKG_REL)}
        lines: list[str] = []
        for slide_id in show.iter(f"{_DECK_NS}sldId"):
            path = target[slide_id.get(_REL_ID)]
            path = path.lstrip("/") if path.startswith("/") else posixpath.normpath(posixpath.join("ppt", path))
            slide = ET.fromstring(package.read(path))
            for para in slide.iter(f"{_DRAWING_NS}p"):
                line = "".join(run.text or "" for run in para.iter(f"{_DRAWING_NS}t")).strip()
                if line:
                    lines.append(line)
    except (KeyError, ET.ParseError):
        return ""
    return "\n".join(lines)


# ── Any form of CV ────────────────────────────────────────────────────────────
#
# A CV arrives however the person keeps it: a PDF, a Word file, slides, a text
# file, a phone photo, a screenshot, a scan (Shivam, 2026-11-22). The bytes
# decide what it is; names and browser MIME types are wrong often enough
# (Drive strips extensions, people rename files to get past a picker).

SCAN_PAGE_LIMIT = 3      # a CV is one or two pages; a longer scan is mostly not CV
_SCAN_DPI = 150          # small print stays legible; one page is ~200 KB as JPEG
_TRANSCRIBE_MAX_TOKENS = 4096

_TRANSCRIBE_PROMPT = (
    "These images are a CV: a phone photo, a screenshot or a scan. Transcribe "
    "every word on them exactly as written, in reading order, one line of the "
    "CV per line, across all images in the order given. Plain text only: no "
    "commentary, no markdown, nothing added or corrected. If an image holds no "
    "CV text, write nothing for it."
)

_SAVE_AS = "Open it in Word or Google Docs, save it as PDF or DOCX, then upload that."


class UnsupportedCVFile(Exception):
    """Bytes that are no form of CV we read. `message` says what to upload instead."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class CVReaderUnavailable(Exception):
    """The vision model could not read a scan or photo right now. Retrying can work."""


def _image_mime(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def _is_plain_text(file_bytes: bytes) -> bool:
    try:
        text = _extract_text_plain(file_bytes)
    except UnicodeDecodeError:
        return False
    return "\x00" not in text and not text.startswith("{\\rtf")


def _scan_pages(file_bytes: bytes) -> list[bytes]:
    """The first pages of a PDF rendered as JPEG, for a PDF with no text layer."""
    import fitz  # pymupdf

    try:
        with fitz.open(stream=file_bytes, filetype="pdf") as doc:
            return [
                page.get_pixmap(dpi=_SCAN_DPI).tobytes("jpg", jpg_quality=80)
                for page in list(doc)[:SCAN_PAGE_LIMIT]
            ]
    except fitz.FileDataError:
        return []


async def _transcribe(images: list[bytes], mime: str, vision: LLMProvider) -> str:
    """The text on pictures of a CV. The contact header is in the picture, so
    unlike CV text it reaches this model; everything after it is CV text again."""
    content: list[dict] = [{"type": "text", "text": _TRANSCRIBE_PROMPT}]
    content += [
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"}}
        for image in images
    ]
    try:
        text = await vision.complete(
            [{"role": "user", "content": content}],
            max_tokens=_TRANSCRIBE_MAX_TOKENS,
            temperature=0,
        )
    except LLMProviderError as exc:
        raise CVReaderUnavailable("vision transcription failed") from exc
    return text.strip()


async def read_cv_file(file_bytes: bytes, *, vision: LLMProvider | None = None) -> str:
    """The text of a CV file in any form we take. The one door every CV upload uses.

    Text layers (PDF, Word, PowerPoint, plain text) are read here with no model
    call. A photo, a screenshot, or a PDF with too little text to be a CV (a scan)
    is read by the vision model. Empty text means the file holds no CV; callers
    already refuse that (CVUP4).

    Raises UnsupportedCVFile for bytes we cannot read at all, and
    CVReaderUnavailable when the vision model is down.
    """
    head = file_bytes[:16]
    image_mime = _image_mime(head)
    if image_mime:
        return await _transcribe([file_bytes], image_mime, vision or get_vision_provider())
    if head.startswith(b"%PDF"):
        text = _extract_text_pdf(file_bytes)
        if len(text) >= MIN_CV_TEXT_CHARS:
            return text
        pages = _scan_pages(file_bytes)
        if not pages:
            return text
        return await _transcribe(pages, "image/jpeg", vision or get_vision_provider())
    if head.startswith(b"PK\x03\x04"):
        return _extract_text_office(file_bytes)
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise UnsupportedCVFile(f"That's an older Word file (.doc). {_SAVE_AS}")
    if _is_plain_text(file_bytes):
        return _extract_text_plain(file_bytes)
    if file_bytes.lstrip().startswith(b"{\\rtf"):
        raise UnsupportedCVFile(f"That's a Rich Text file (.rtf). {_SAVE_AS}")
    raise UnsupportedCVFile(
        "We read PDF, Word, PowerPoint, text files and photos of a CV. "
        "Upload one of those, or paste your CV text."
    )


# ── LLM extraction ────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """You are an expert CV analyst. Given a candidate's CV text, return BOTH a comprehensive Lightcast-skill list AND a structured breakdown of the CV's sections.

The candidate's contact header has been removed before you see this text — it is
read locally. Do not ask for it, infer it, or invent one.

Return JSON only — no prose, no markdown fences. Top-level shape:
{
  "skills":     [{"taxonomy_key": "...", "signal_type": "...", "evidence": "..."}],
  "structured": {
    "summary":      "string | null",
    "education":    [{"institution":"...","degree":"...","dates":"...","grade":"...","location":"...","bullets":["...", "..."]}],
    "experience":   [{"company":"...","role":"...","dates":"...","location":"...","bullets":["...", "..."]}],
    "projects":     [{"name":"...","dates":"...","bullets":["...", "..."]}],
    "skills_line":  "string | null",
    "achievements": ["...", "..."],
    "certs":        ["...", "..."]
  }
}

For each skill in "skills":
  - "taxonomy_key": the Lightcast skill name. Prefer canonical forms — e.g. "Python (Programming Language)" not just "Python", "SQL (Programming Language)" not "SQL", "Data Warehousing", "Stakeholder Management".
  - "signal_type": one of: "mention", "project", "impact", "leadership"
      mention    — named in a skills list only, no evidence of use
      project    — used in a real project, role, or product
      impact     — applied with measurable outcome / metrics / scale
      leadership — led design, architecture, or team using this skill
  - "evidence": a short phrase or sentence from the CV that justifies the signal (≤200 chars)

Skill rules:
  - Include hard skills, tools, methodologies, AND human skills when evidenced
  - Skip generic filler ("Innovation", "Collaboration" alone) unless there is concrete evidence tied to a project/outcome
  - Never extract a skill whose only evidence is an employer, school, job title, or a metric with no skill named
  - If the CV mentions a skill in multiple contexts, use the HIGHEST signal_type
  - Return 20–50 skills. Extract only what is evidenced — do not invent skills
  - Use proper Lightcast capitalisation (e.g. "Apache Spark", "Amazon Web Services (AWS)")

Structured-section rules:
  - "summary": a profile paragraph about the person's work, else null. Do NOT put leadership roles, awards, scholarships, sports, or competitions in summary — put those in "achievements".
  - "education": every degree row. Use empty string for missing fields, not omission. dates as printed (e.g. "March 2024", "Jun 2020")
  - "experience": every role. Preserve role order top→bottom of CV. "bullets" = each "•" / "-" / numbered line under that role, verbatim, ≤300 chars each. No bullet-merging. If a role has no bullets, return [].
  - "projects": only true "Projects" / "Personal Projects" sections. Do NOT duplicate role-level work as projects.
  - "skills_line": the single skills paragraph (comma/pipe-separated list) verbatim, or null if no dedicated skills section
  - "achievements": positions of responsibility, leadership, awards, scholarships, sports, competitions — each as a single string. Empty array if none.
  - "certs": each certification as a single string. Empty array if none.
  - Do NOT invent fields, dates, or bullets. Extract only what is present in the CV text."""

_SKILLS_SYSTEM_PROMPT = """Extract every evidenced professional skill from this CV.
Return JSON only as an array of objects with exactly these keys:
[{"taxonomy_key":"canonical Lightcast skill name","signal_type":"mention|project|impact|leadership","evidence":"short verbatim evidence"}]

Rules:
- Include explicit hard skills, tools, methods, and evidenced human skills.
- Prefer canonical Lightcast names such as "Python (Programming Language)".
- mention = listed only; project = used in work/project; impact = measurable outcome; leadership = led team/design/architecture.
- Keep the strongest signal when a skill appears more than once.
- Extract only evidenced skills. Never infer or invent a skill.
- Never extract a skill from an employer name, school, job title, or a metric that does not name the skill.
- Return at most 50 skills. No prose or markdown fences."""


async def _llm_extract_skills(
    cv_text: str,
    provider: LLMProvider | None = None,
) -> tuple[list[dict] | None, dict[str, object]]:
    """Fast judgment path: skill extraction only, with model provenance."""
    messages = [
        {"role": "system", "content": _SKILLS_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"CV text:\n---\n{sanitize_cv_text_for_ai(cv_text)[:_CV_TEXT_CHAR_LIMIT]}\n---\nReturn the JSON array only.",
        },
    ]
    selected = provider or get_llm_provider()
    metadata: dict[str, object] = {}
    try:
        if hasattr(selected, "complete_with_metadata"):
            completion = await selected.complete_with_metadata(
                messages,
                max_tokens=3072,
                temperature=0,
            )
            raw = completion.content
            metadata = {
                "llm_model": completion.model,
                "llm_elapsed_ms": completion.elapsed_ms,
            }
        else:
            raw = await selected.complete(messages, max_tokens=3072, temperature=0)
    except LLMProviderError:
        logger.error("All CV skill extraction providers failed")
        return None, metadata

    skills, _structured = _parse_llm_json(raw)
    if skills is None:
        logger.warning("CV skill extraction returned unparseable JSON")
    return skills, metadata


async def _llm_extract(
    cv_text: str,
    provider: LLMProvider | None = None,
) -> tuple[list[dict] | None, dict | None]:
    """Single LLM call → (skills, cv_structured).

    Returns:
        (list[dict], dict)  — both extracted cleanly
        (list[dict], None)  — skills parsed but structured payload missing/invalid (degraded but usable)
        (None, None)        — every provider failed or returned unparseable output
    """
    ledger: dict[str, str] = {}
    truncated = sanitize_cv_text_for_ai(cv_text, ledger=ledger)[:_CV_TEXT_CHAR_LIMIT]
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"CV text:\n---\n{truncated}\n---\n\n"
            "Return JSON only with top-level keys 'skills' and 'structured' per the rules."
        )},
    ]
    try:
        raw = await (provider or get_llm_provider()).complete(messages, max_tokens=4096, temperature=0)
    except LLMProviderError:
        logger.error("All CV extraction providers failed")
        return None, None

    skills, structured = _parse_llm_json(raw)
    skills, structured = restore_redactions([skills, structured], ledger)
    if structured is not None and contains_redaction_token(structured):
        # The model altered a token, so its original cannot be put back. The
        # save gate would refuse the CV; absent is honest, half is not.
        logger.warning("metric cv.redaction_echo path=full_parse")
        structured = None
    if skills is None:
        logger.warning("CV extraction: provider responded but returned unparseable JSON")
    elif structured is None:
        logger.info("CV extraction: skills parsed but 'structured' payload missing")
    return skills, attach_contact(structured, cv_text)


def attach_contact(structured: dict | None, raw_text: str) -> dict | None:
    """Fill `structured["contact"]` from the raw CV text, deterministically.

    The single place a parsed CV gets its identity. Every path that produces a
    `cv_structured` payload must run through here, because the model is never
    shown the header and therefore can never supply one.
    """
    if structured is None:
        return None
    structured["contact"] = parse_contact(raw_text)
    return structured


def _parse_llm_json(text: str) -> tuple[list[dict] | None, dict | None]:
    """Pull skills + structured out of an LLM response — tolerates code fences.

    Returns:
        (list[dict], dict | None)  — skills parsed (possibly with structured payload)
        (None, None)               — could not locate or decode valid JSON
    """
    if not text:
        return None, None

    if "```" in text:
        match = re.search(r"```(?:json)?\s*(.+?)```", text, flags=re.DOTALL)
        if match:
            text = match.group(1).strip()

    start_obj = text.find("{")
    start_arr = text.find("[")
    starts = [s for s in (start_obj, start_arr) if s >= 0]
    if not starts:
        return None, None

    try:
        parsed, _ = json.JSONDecoder().raw_decode(text, min(starts))
    except json.JSONDecodeError:
        logger.warning("CV extractor: could not parse LLM response as JSON")
        return None, None

    if isinstance(parsed, list):
        # Legacy bare-list response — skills only, no structure.
        return parsed, None

    if isinstance(parsed, dict):
        skills: list[dict] | None = None
        structured: dict | None = None

        if "skills" in parsed and isinstance(parsed["skills"], list):
            skills = parsed["skills"]
        else:
            # Fallback: accept any list-valued field as skills (legacy clients).
            for v in parsed.values():
                if isinstance(v, list):
                    skills = v
                    break

        if "structured" in parsed and isinstance(parsed["structured"], dict):
            structured = _validate_structured(parsed["structured"])

        return skills, structured

    return None, None


def _validate_structured(raw: dict) -> dict | None:
    """Coerce an LLM structured payload into the contract, with a blank contact.

    `contact` is NOT taken from the model. The header is stripped before the
    prompt is built, so anything the model returns there is a hallucination or —
    as shipped for two weeks — the redaction placeholder itself. Callers holding
    the raw text fill it via `attach_contact`.
    """
    if not isinstance(raw, dict):
        return None
    out = coerce_sections(raw, ingest=True)
    out["contact"] = dict(BLANK_CONTACT)
    return out


# ── Validation / Lightcast mapping ────────────────────────────────────────────

@lru_cache(maxsize=1)
def _lightcast_name_list() -> list[str]:
    """Cached lowercase list of all Lightcast names for fuzzy matching."""
    return list(_name_index().keys())


def _fuzzy_match(name: str) -> str | None:
    """Return the canonical Lightcast name if a close match exists."""
    norm = name.lower().strip()
    if not norm:
        return None
    candidates = get_close_matches(norm, _lightcast_name_list(), n=1, cutoff=_FUZZY_THRESHOLD)
    if not candidates:
        return None
    return _name_index()[candidates[0]].name


def _validate_and_normalize(raw_skills: list[dict]) -> list[dict]:
    """
    Keep only skills whose taxonomy_key resolves to a real Lightcast name.
    - Coerce signal_type to a known value (defaults to "mention")
    - Compute xp_awarded from signal_type
    - Dedupe by canonical name, keeping the highest-signal occurrence
    - Cap at _MAX_SKILLS, sorted by xp descending
    """
    best_by_key: dict[str, dict] = {}

    for raw in raw_skills[: _MAX_SKILLS * 2]:
        if not isinstance(raw, dict):
            continue

        name = str(raw.get("taxonomy_key") or raw.get("name") or "").strip()
        signal = str(raw.get("signal_type") or "mention").strip().lower()
        evidence = str(raw.get("evidence") or "").strip()

        if not name:
            continue
        if signal not in _VALID_SIGNALS:
            signal = "mention"

        # Resolve to canonical Lightcast name
        lc = lookup_by_name(name)
        canonical = lc.name if lc else _fuzzy_match(name)
        if canonical is None:
            logger.info("Dropped one non-Lightcast skill from CV extraction")
            continue

        new_xp = _SIGNAL_XP[signal]
        prev = best_by_key.get(canonical)
        if prev is None or prev["xp_awarded"] < new_xp:
            best_by_key[canonical] = {
                "taxonomy_key": canonical,
                "xp_awarded": new_xp,
                "signal_type": signal,
                "evidence": evidence[:300],
            }

    return sorted(best_by_key.values(), key=lambda s: -s["xp_awarded"])[:_MAX_SKILLS]


def _honest_skills(raw_text: str, deterministic: list, enriched: list) -> list:
    """Literal floor plus model enrich, after dropping employer/metric strays.

    Rules run on each source BEFORE reconcile so a high-XP invented receipt
    cannot erase a skill the CV actually named.
    """
    return reconcile_skill_signals(
        apply_cv_evidence_rules(deterministic, raw_text, _SIGNAL_XP),
        apply_cv_evidence_rules(enriched, raw_text, _SIGNAL_XP),
    )


# ── Main entry points ─────────────────────────────────────────────────────────

def extract_raw_text(file_bytes: bytes, file_type: str) -> str:
    """A file's text layer, read locally with no model call.

    "docx" is any Office package (Word or PowerPoint). For a CV whose form is not
    known, `read_cv_file` decides from the bytes and reads scans and photos too.
    """
    if file_type == "pdf":
        return _extract_text_pdf(file_bytes)
    if file_type == "docx":
        return _extract_text_office(file_bytes)
    if file_type == "txt":
        return _extract_text_plain(file_bytes)
    raise ValueError(f"Unsupported file_type: {file_type!r}")


async def parse_cv_text(raw_text: str, provider: LLMProvider | None = None) -> dict:
    """Parse free-form self-description text and return skill signals + structured sections.

    Result keys:
        skills_detected  — validated skill list (may be empty)
        cv_structured    — {summary, education[], experience[], projects[], skills_line, achievements[], certs[]} or None
        raw_text         — original input
        provider_failed  — True when every LLM provider errored or returned
                           unparseable output; False when at least one responded
                           with valid JSON (even if skills list is empty)
    """
    if not raw_text or len(raw_text.strip()) < MIN_CV_TEXT_CHARS:
        return {"skills_detected": [], "cv_structured": None, "raw_text": raw_text, "provider_failed": False}

    if not _is_plausible_professional_text(raw_text):
        logger.info("CV text rejected as non-linguistic input (%d chars)", len(raw_text))
        return {"skills_detected": [], "cv_structured": None, "raw_text": raw_text, "provider_failed": False}

    # Literal recall first, exactly as the persisted-CV path does.
    #
    # This path used to trust the model alone, so the SAME CV could yield fewer
    # skills — or none at all — before signup than after it. A CV naming taxonomy
    # skills outright would 422 with "we couldn't pull skills from this CV" on the
    # free preview and then succeed once uploaded, because only `parse_cv_skills`
    # reconciled the deterministic signal. That asymmetry sat on the widest step of
    # the funnel, where most people who never come back are lost.
    deterministic = extract_explicit_skills(raw_text)
    raw_skills, structured = await _llm_extract(raw_text, provider)
    enriched = _validate_and_normalize(raw_skills or [])
    skills = _honest_skills(raw_text, deterministic, enriched)
    # A model outage with real deterministic skills in hand is a degraded read,
    # not a failure — callers fork on this to decide 503 vs. serve what we have.
    provider_failed = raw_skills is None and not skills
    logger.info(
        "Self-description parsed: %d chars → %d deterministic + %d raw → %d validated Lightcast skills (structured=%s, provider_failed=%s)",
        len(raw_text), len(deterministic), len(raw_skills or []), len(skills),
        structured is not None, provider_failed,
    )
    return {
        "skills_detected": skills,
        "cv_structured":   structured,
        "raw_text":        raw_text,
        "provider_failed": provider_failed,
    }


async def parse_cv_skills(raw_text: str, provider: LLMProvider | None = None) -> dict:
    """Trusted persisted-CV path: literal recall plus model enrichment.

    Explicit taxonomy skills are deterministic, so an incomplete model response
    can enrich but can never erase what the candidate actually wrote.
    """
    deterministic = extract_explicit_skills(raw_text)
    if not raw_text or len(raw_text.strip()) < MIN_CV_TEXT_CHARS:
        skills = apply_cv_evidence_rules(deterministic, raw_text or "", _SIGNAL_XP)
        return {
            "skills_detected": skills,
            "cv_structured": None,
            "raw_text": raw_text,
            "provider_failed": not bool(skills),
            "provenance": {
                "deterministic_skill_count": len(deterministic),
                "llm_skill_count": 0,
                "validated_skill_count": len(skills),
            },
        }

    raw_skills, model_metadata = await _llm_extract_skills(raw_text, provider)
    enriched = _validate_and_normalize(raw_skills or [])
    skills = _honest_skills(raw_text, deterministic, enriched)
    llm_failed = raw_skills is None
    return {
        "skills_detected": skills,
        "cv_structured": None,
        "raw_text": raw_text,
        "provider_failed": llm_failed and not skills,
        "llm_enrichment_failed": llm_failed,
        "provenance": {
            "deterministic_skill_count": len(deterministic),
            "llm_skill_count": len(raw_skills or []),
            "validated_llm_skill_count": len(enriched),
            "validated_skill_count": len(skills),
            **model_metadata,
        },
    }


async def parse_cv(file_bytes: bytes, file_type: str, provider: LLMProvider | None = None) -> dict:
    """
    Parse a CV and return detected skill signals mapped to Lightcast.

    Args:
        file_bytes: Raw bytes of the uploaded PDF or DOCX.
        file_type:  "pdf" or "docx".

    Returns:
        {"skills_detected": [
             {"taxonomy_key", "xp_awarded", "signal_type", "evidence"}
         ],
         "raw_text": str}

        Empty `skills_detected` signals to the caller that the file is likely
        scanned/empty or extraction failed — router should translate to HTTP 422.

    Raises:
        ValueError — unsupported file_type.
    """
    if file_type == "pdf":
        raw_text = _extract_text_pdf(file_bytes)
    elif file_type == "docx":
        raw_text = _extract_text_office(file_bytes)
    else:
        raise ValueError(f"Unsupported file_type: {file_type!r}")

    return await parse_cv_text(raw_text, provider)


# ── Structured re-parse (lazy backfill) ───────────────────────────────────────

_STRUCTURED_ONLY_PROMPT = """You are an expert CV analyst. Given a candidate's CV text, return ONLY the structured section breakdown — no skills extraction.

Return JSON only — no prose, no markdown fences. Shape:
{
  "summary":      "string | null",
  "education":    [{"institution":"...","degree":"...","dates":"...","grade":"...","location":"...","bullets":["...", "..."]}],
  "experience":   [{"company":"...","role":"...","dates":"...","location":"...","bullets":["...", "..."]}],
  "projects":     [{"name":"...","dates":"...","bullets":["...", "..."]}],
  "skills_line":  "string | null",
  "achievements": ["...", "..."],
  "certs":        ["...", "..."]
}

Rules:
  - "summary": a profile paragraph about the person's work, else null. Do NOT put leadership roles, awards, scholarships, sports, or competitions in summary — put those in "achievements".
  - "education": every degree row with dates, grade/CGPA/percentage, and "bullets" for any achievements, clubs, PORs, scholarships, or academic highlights under that degree (empty list if none). Use empty string for missing text fields.
  - "experience": every role. Preserve order. "bullets" = each "•" / "-" / numbered line under that role, verbatim, ≤300 chars each. No bullet-merging.
  - "projects": only true "Projects" sections — do NOT duplicate role-level work.
  - "skills_line": dedicated skills paragraph verbatim, or null
  - "achievements": positions of responsibility, leadership, awards, scholarships, sports, competitions — each as a single string (empty list if none)
  - "certs": each certification as a single string
  - Do NOT invent fields, dates, or bullets."""


def _structured_output_budget(input_chars: int) -> int:
    """Size output token reservation to the CV's actual length so OpenRouter
    does not pre-reserve 12,000 output tokens on a 1-page student CV, while a
    dense 15k-char CV still receives the full `_STRUCTURED_MAX_OUTPUT_TOKENS` ceiling."""
    scaled = int(max(0, input_chars) * 0.75) + 1200
    return min(_STRUCTURED_MAX_OUTPUT_TOKENS, max(2048, scaled))


async def reparse_structured_only(raw_text: str) -> ModelOutcome:
    """Re-parse existing cv_raw_text to fill cv_structured (lazy backfill).

    Returns a Model Outcome, never a collapsed None.
    """
    if not raw_text or len(raw_text.strip()) < MIN_CV_TEXT_CHARS:
        return ModelOutcome.invalid_input("short_text")

    ledger: dict[str, str] = {}
    truncated = sanitize_cv_text_for_ai(raw_text, ledger=ledger)[:_CV_TEXT_CHAR_LIMIT]
    output_budget = _structured_output_budget(len(truncated))
    messages = [
        {"role": "system", "content": _STRUCTURED_ONLY_PROMPT},
        {"role": "user", "content": (
            f"CV text:\n---\n{truncated}\n---\n\n"
            "Return JSON only with the structured sections per the rules."
        )},
    ]
    try:
        raw = await get_cv_extraction_provider().complete(
            messages, max_tokens=output_budget, temperature=0
        )
    except LLMProviderError:
        logger.error("Structured re-parse: all providers failed")
        return ModelOutcome.unavailable("provider")

    if not raw:
        return ModelOutcome.malformed("empty")

    if "```" in raw:
        match = re.search(r"```(?:json)?\s*(.+?)```", raw, flags=re.DOTALL)
        if match:
            raw = match.group(1).strip()

    start = raw.find("{")
    if start < 0:
        logger.warning(
            "Structured re-parse: no JSON object in %d-char response; head=%r",
            len(raw), raw[:200],
        )
        return ModelOutcome.malformed("no_json")
    try:
        parsed, _ = json.JSONDecoder().raw_decode(raw, start)
    except json.JSONDecodeError:
        # Log enough to tell the two causes apart without a second incident.
        # A response that simply STOPS mid-structure is the output budget running
        # out; one that ends with prose or a stray fence is the model ignoring the
        # format. "unparseable JSON" alone forced that call to be guesswork.
        logger.warning(
            "Structured re-parse: unparseable JSON (%d chars, looks_truncated=%s) tail=%r",
            len(raw),
            not raw.rstrip().endswith("}"),
            raw[-200:],
        )
        return ModelOutcome.malformed("unparseable")

    if not isinstance(parsed, dict):
        return ModelOutcome.malformed("not_object")
    # The prompt copies bullets verbatim, so the tokens it was shown come back.
    parsed = restore_redactions(parsed, ledger)
    if contains_redaction_token(parsed):
        # A token the model altered. Retrying the same text at temperature 0
        # returns the same thing, and the save gate refuses it every time.
        logger.warning("metric cv.redaction_echo path=structured_reparse")
        return ModelOutcome.malformed("redaction_echo")
    payload = attach_contact(_validate_structured(parsed), raw_text)
    if not isinstance(payload, dict) or not has_content(payload):
        return ModelOutcome.malformed("empty_structure")
    return ModelOutcome.ok(payload)
