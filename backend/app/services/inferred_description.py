"""What a company wants for a role it posted with only a title (#74).

15,075 of 64,990 live jobs carry no description (2026-12-11): the scraper's
Workday read budget, and Kotak, whose Oracle records carry none at all. The
judge reads such a job on its title (`llm_ranker.TITLE_ONLY_JD`). Tailoring
cannot: the requirement parse (`jd_coverage`), the job brief (`jd_brief`), the
weave and the prep brief all read the description, and a 133-character
placeholder gives them nothing to tailor against.

So the description to work from is written once per job, from the postings of
the same role that do carry one (`described_postings_like`): the company's own
first, then the same role at other employers in the same country. The judge
lane keeps what those postings share and what the title plainly implies, and
the text is stored in `job_inferred_descriptions`, shared by everyone who
tailors for that job. Measured on 300 title-only jobs: 259 found at least one
such posting (222 at the same company), Kotak 94 of 101. A role with none is
written from its title alone, and says so (`sources == 0`).

Years of experience are Myro's to state, never the model's. The postings a
role is read from can sit at another level: Kotak's mid-level "Credit Manager,
Personal Loan" was read from two lead-level credit postings and came back
asking for "8-10 years". So the model is told not to state years, any line that
does is dropped, and one figure goes under "Must have" only when it is known:
the job's own listing states it, or at least two postings at the job's own
level state the same one (`years_to_state`).

`working_description` is the one answer every tailoring and prep step asks for
("what does this job want, in words"): the posted description when there is
one, else this. When a description lands, the `jobs` trigger deletes the
inferred text and the caches built on it.

Fail-soft: a provider miss returns an empty text and stores nothing, so the
requirement parse finds nothing, caches nothing, and the next open tries again.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from app.services.listing_description import MIN_LISTING_JD_CHARS, has_description
from app.services.llm_provider import LLMProvider, LLMProviderError

logger = logging.getLogger("myro.inferred_description")

#: Postings read for one role. Enough to see what recurs; the prompt stays small.
SOURCE_POSTINGS = 4
#: Characters of each source posting the model reads.
_SOURCE_CHARS = 3000
#: The longest inferred description stored.
_MAX_CHARS = 4000
_MAX_TOKENS = 900
#: The scraper's stub when it read no description (133 characters).
_PLACEHOLDER = "no jd provided"
#: Postings at the job's level that must state the same years before Myro does.
_YEARS_AGREE = 2
_NUM = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen)"
#: A years-of-experience figure: "8-10 years", "5+ yrs", "two to three years".
_YEARS_FIGURE = re.compile(
    rf"\b{_NUM}\s*\+?\s*(?:(?:-|\u2013|\u2014|to)\s*{_NUM}\s*\+?\s*)?(?:years?|yrs?)\b",
    re.IGNORECASE,
)

_SYSTEM = (
    "You write the requirements a company most likely holds for a role it "
    "posted with only a title. A hiring manager screens on what the role does, "
    "the must-haves and the differentiators. Nothing else: no benefits, no "
    "culture, no equal-opportunity text, no 'apply now'."
)

_FORMAT = (
    "Plain text, these three headings exactly, each on its own line:\n"
    "What the role does\n"
    "Must have\n"
    "Good to have\n"
    "Under each, one item per line starting with '- '.\n"
    "Never state years of experience; Myro adds that from the listing."
)


@dataclass(frozen=True)
class WorkingDescription:
    """The words a job's tailoring reads, and where they came from."""

    text: str
    #: Written by Myro from other postings, not posted by the company.
    inferred: bool = False
    #: Postings it was read from; 0 means the title alone.
    sources: int = 0
    #: Of those, the company's own.
    same_company: int = 0


def build_messages(job: dict[str, Any], postings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The prompt: the role, then the postings it is read from."""
    company = str(job.get("company_name") or "the company").strip()
    title = str(job.get("job_title") or "").strip()
    level = _level(job)
    head = (
        f"Role: {title}\nCompany: {company}\n"
        f"Place: {job.get('location') or job.get('location_city') or 'not stated'}\n"
        f"Level: {level or 'not stated'}\n\n"
    )
    own_words = " ".join(str(job.get("job_description") or "").split())
    if own_words and not own_words.lower().startswith(_PLACEHOLDER):
        # A short posting is still the company's own words; nothing outranks them.
        head += f"What the posting itself says (short): {own_words}\n\n"
    if not postings:
        body = (
            "No posting of this role carries a description. Write only what a "
            "role with this exact title at this company plainly implies. At most "
            "4 lines under each heading. Do not invent tools, products, numbers "
            "or years the title does not state.\n\n"
        )
    else:
        own = sum(1 for p in postings if p.get("same_company"))
        blocks = []
        for i, posting in enumerate(postings, start=1):
            text = " ".join(str(posting.get("job_description") or "").split())[:_SOURCE_CHARS]
            blocks.append(
                f"--- Posting {i}: {posting.get('company_name') or 'n/a'} · "
                f"{posting.get('job_title') or 'n/a'} · level: {_level(posting) or 'not stated'} ---\n{text}"
            )
        body = (
            f"{len(postings)} postings of this role that do carry a description "
            f"({own} at {company}, {len(postings) - own} at other employers):\n\n"
            + "\n\n".join(blocks)
            + f"\n\nWrite what {company} most likely asks for this role. Keep an "
            "ask only if it recurs across these postings or the title plainly "
            f"implies it. Where {company}'s own postings and other employers' "
            f"differ, follow {company}'s. A posting at another level tells you "
            "what the role does, not how senior it is. At most 6 lines under each "
            "heading.\n\n"
        )
    return [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": head + body + _FORMAT},
    ]


def years_to_state(job: dict[str, Any], postings: list[dict[str, Any]]) -> str | None:
    """The one years figure Myro may state for this job, or None.

    The job's own listing, else the figure at least two postings at the job's
    own level agree on. Postings at another level never set it."""
    own = _years(job.get("min_years_experience"), job.get("max_years_experience"))
    if own:
        return own
    level = str(job.get("seniority_level") or "").strip().casefold()
    if not level:
        return None
    stated = [
        (p.get("min_years_experience"), p.get("max_years_experience"))
        for p in postings
        if str(p.get("seniority_level") or "").strip().casefold() == level
        and _years(p.get("min_years_experience"), p.get("max_years_experience"))
    ]
    if len(stated) >= _YEARS_AGREE and len(set(stated)) == 1:
        return _years(*stated[0])
    return None


def parse(raw: str | None, years: str | None = None) -> str | None:
    """The model's text if it has the three headings and is long enough to be a
    description by the same bar every surface uses; else None.

    Any line stating years of experience is dropped; `years`, when known, is
    the one figure written under "Must have"."""
    text = (raw or "").strip()
    if not text:
        return None
    for heading in ("What the role does", "Must have"):
        if heading.lower() not in text.lower():
            return None
    lines: list[str] = []
    for line in text.splitlines():
        if _YEARS_FIGURE.search(line):
            continue
        lines.append(line)
        if years and line.strip().strip(":").casefold() == "must have":
            lines.append(f"- {years} of experience")
    text = "\n".join(lines)[:_MAX_CHARS].strip()
    return text if len(text) >= MIN_LISTING_JD_CHARS else None


def stored(repo: Any, job: dict[str, Any]) -> WorkingDescription:
    """No model: the posted description, else the stored inferred one, else
    the empty text (nothing to tailor against yet)."""
    posted = str(job.get("job_description") or "")
    if has_description(posted):
        return WorkingDescription(text=posted)
    row = repo.get_inferred_description(str(job.get("job_id") or "")) if job.get("job_id") else None
    if row and has_description(row.get("description")):
        return WorkingDescription(
            text=str(row["description"]),
            inferred=True,
            sources=len(row.get("source_job_ids") or []),
            same_company=int(row.get("same_company") or 0),
        )
    return WorkingDescription(text="")


async def working_description(
    repo: Any, job: dict[str, Any], provider: LLMProvider | None = None,
) -> WorkingDescription:
    """The words every tailoring and prep step reads for this job: posted,
    stored, or written now from the role's described postings and stored."""
    found = stored(repo, job)
    if found.text or not job.get("job_id"):
        return found
    job_id = str(job["job_id"])
    matches = repo.described_postings_like(job_id, SOURCE_POSTINGS)
    own = {str(m["job_id"]) for m in matches if m.get("same_company")}
    metas = {str(m["job_id"]): m for m in repo.get_jobs_by_ids([str(m["job_id"]) for m in matches])}
    postings = [
        {**metas[str(m["job_id"])], "same_company": str(m["job_id"]) in own}
        for m in matches if str(m["job_id"]) in metas
    ]
    if provider is None:
        from app.services.llm_provider import get_click_provider

        provider = get_click_provider()
    try:
        raw = await provider.complete(build_messages(job, postings), max_tokens=_MAX_TOKENS)
    except LLMProviderError:
        logger.warning("metric inferred_description.provider_failed job=%s", job_id)
        return WorkingDescription(text="")
    text = parse(raw, years_to_state(job, postings))
    if text is None:
        logger.warning("metric inferred_description.unreadable job=%s", job_id)
        return WorkingDescription(text="")
    sources = [str(p["job_id"]) for p in postings]
    same = sum(1 for p in postings if p["same_company"])
    repo.save_inferred_description(job_id, text, sources, same)
    logger.warning(
        "metric inferred_description.written job=%s sources=%d same_company=%d",
        job_id, len(sources), same,
    )
    return WorkingDescription(text=text, inferred=True, sources=len(sources), same_company=same)


def _level(row: dict[str, Any]) -> str:
    """"mid, 3-5 years": the listing's own level and years, as stated."""
    return ", ".join(
        str(part) for part in (
            row.get("seniority_level"),
            _years(row.get("min_years_experience"), row.get("max_years_experience")),
        ) if part
    )


def _years(low: Any, high: Any) -> str | None:
    if low is None and high is None:
        return None
    if high is None:
        return f"{low}+ years"
    if low is None:
        return f"up to {high} years"
    return f"{low}-{high} years"
