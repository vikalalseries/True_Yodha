"""Judge v6 — criteria with evidence, scored in code.

ARCHITECTURE_JUDGE_CRITERIA.md §3.2. The v5 judge returns its own 0–5 number
and five parts that move with it (every part correlates 0.74–0.95 with the
overall, including a culture fit Myro has no source for). v6 asks narrow
questions instead, each answered against a written anchor and with its
evidence quoted, and computes the score here:

  role        40  is this the work the person is aiming at?      the model
  must_haves  35  of the JD's must-haves, how many a CV line proves  the model names the line, code checks it
  level       15  do the years and seniority fit?               code first (the listing), the model only when it says nothing
  growth      10  does it move them toward their stated goal?   the model, only when a goal is on file

The score is the weighted mean of the criteria present (Shivam, 2026-12-18,
JD2), a whole number 0–100 read through `fit_bar`. Pay is not a criterion
(JD3): it shows beside the score. A suspicious posting is Admission's to hide
(JD7). With neither must-haves nor a level to stand on, there is no score.

The split (J4): `arm_of` puts each person on v5 or v6 for good, and
`llm_ranker.judge_prompt` / `judge_job` / `prompt_version` are the one seam that
consults it. A job with a coverage panel takes the panel's count for C2
(§3.3): the panel owns proof, the model does not rule it again.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.services import llm_ranker
from app.services.job_eligibility import (
    adjacent_source_bands,
    canonical_source_seniority,
    person_year_span,
    seniority_fit,
    seniority_for_job,
    target_seniority_for_profile,
)
from app.services.listing_description import has_description
from app.services.llm_provider import LLMProvider, LLMProviderError
from app.services.matching import fit_bar
from app.services.model_outcome import ModelOutcome

logger = logging.getLogger(__name__)

PROMPT_VERSION = "v6-criteria"

WEIGHTS: dict[str, int] = {"role": 40, "must_haves": 35, "level": 15, "growth": 10}
MAX_ASKS = 6
#: The numbered CV the judge reads fits the same 4,000 characters the v5 brief
#: reads, so every line the judge can cite is a line it was shown.
CV_BUDGET_CHARS = 3_900
MAX_LINE_CHARS = 300
_MAX_TOKENS = 1_400

#: Level points by distance (§3.2 anchors).
LEVEL_AT = 100
LEVEL_NEAR = 60
LEVEL_FAR = 20
#: Years beyond the person's span that still read as "near".
_NEAR_YEARS = 2.0

_BULLET = re.compile(r"^(?:#+|[-*•·▪◦]|\d+[.)])\s*")


#: The split (§4, slice J4): the share of people judged by v6, in percent.
#: Each person's arm is a hash of their id, so it is random across people and
#: fixed for good: one person never sees two judges. 0 puts everyone back on v5;
#: 100 is the switch for everyone (J5).
SPLIT_SHARE_PERCENT = 50
_SPLIT_SALT = "judge-split-v6"

Arm = Literal["v5", "v6"]


def arm_of(user_id: str | None) -> Arm:
    """Which judge this person is on. No id, no split: v5."""
    if not user_id:
        return "v5"
    digest = hashlib.sha256(f"{_SPLIT_SALT}:{user_id}".encode()).hexdigest()
    return "v6" if int(digest[:8], 16) % 100 < SPLIT_SHARE_PERCENT else "v5"


def active_for(profile: dict[str, Any]) -> bool:
    """Whether this profile is judged by v6. The Targeting Brief stamps the arm
    (`judge`) on every ranking profile it builds, so the prompt, the reading and
    `onboarding_service.eval_context_key` all answer from the same arm."""
    return profile.get("judge") == "v6"


#: Appended to a verdict's eval key when a coverage panel lands for its job, so
#: Verdict Currency reads it stale and the drain re-reads it (the same mark
#: family as `~text-landed`). The re-read writes the key the verdict was already
#: charged under, so the meter does not charge it twice.
PANEL_LANDED_MARK = "~panel-landed"


def panel_landed(jobs_repo: Any, user_id: str, job_id: str) -> None:
    """A coverage panel was written for this job. For a person on v6, whose C2
    takes the panel's count, the stored verdict is owed a re-read. v5 reads the
    panel as sentences and is left as it is."""
    if arm_of(user_id) != "v6" or not hasattr(jobs_repo, "mark_verdict_reread_owed"):
        return
    jobs_repo.mark_verdict_reread_owed(user_id, job_id, PANEL_LANDED_MARK)


# ── the CV as numbered evidence ─────────────────────────────────────────────


def cv_lines(cv_markdown: str) -> list[str]:
    """The CV's non-empty lines, markup stripped, within the judge's budget."""
    out: list[str] = []
    used = 0
    for raw in (cv_markdown or "").splitlines():
        line = _BULLET.sub("", raw.strip()).strip()[:MAX_LINE_CHARS]
        if not line:
            continue
        cost = len(line) + 8  # "L12: " and the newline
        if used + cost > CV_BUDGET_CHARS:
            break
        out.append(line)
        used += cost
    return out


def _numbered(lines: list[str]) -> str:
    return "\n".join(f"L{i}: {line}" for i, line in enumerate(lines, start=1))


# ── the prompt ──────────────────────────────────────────────────────────────


def build_system_prompt(profile: dict[str, Any], cv_markdown: str) -> str:
    lines = cv_lines(cv_markdown)
    goal = llm_ranker.career_goal_of(profile)
    growth_rule = (
        f'- growth: will this job move them toward their goal ("{goal}")? 100 a direct '
        "step, 50 neutral, 0 away from it. Quote the JD line."
        if goal
        else "- growth: return {\"score\": null, \"jd\": null}. There is no career goal on file."
    )
    return f"""You are Career Ops. You judge one job posting for ONE candidate by answering narrow questions. You do not give an overall score: Myro computes it from your answers. No flattery, no inflation.

{llm_ranker.candidate_brief(profile, _numbered(lines) or "No CV on file.")}

Each CV line above carries a number (L1, L2, …). Cite a line ONLY by its number, and only a line that is shown.

Answer these:
- role: is the core work of this job the work this candidate is aiming at (their target roles; with "not set", their own trajectory on the CV)? 100 one of their target roles at their level; 75 the same function under a different title they can credibly pitch; 50 adjacent work their past makes credible; 25 a pivot that leans on old skills and moves away from their targets; 0 unrelated. Quote the JD line that names the core work. PAST SKILLS QUALIFY A CANDIDATE; THEY DO NOT SET THEIR DIRECTION.
- must_haves: up to {MAX_ASKS} requirements the JD states as must-haves, each quoted from the JD. For each, the number of the ONE CV line that proves it, or null. A line proves a requirement only when it shows the candidate doing or having that thing; a keyword alone is not proof. When the JD names no requirements, return [].
- level: only when the job message says the listing states no level, judge it from the JD: 100 at their level, 60 one step off, 20 further. Otherwise return {{"score": null, "jd": null}}.
{growth_rule}

Also give, as before:
- legitimacy_tier ("high_confidence" | "caution" | "suspicious") and legitimacy_reason, from the description alone. A missing description is not a ghost-job signal.
- summary, pick_reason, strengths, concerns, application_angle, archetype, level_strategy, personalization, star_pointers (real CV items only; [] if none), ctc_lpa [low, high] with ctc_basis "stated" or "estimated", and breaks (the numbers of the won't-take lines this posting breaks; [] if none).

`pick_reason` is written TO the candidate: "you" and "your", never "the candidate". Name the specific thing that makes this job worth their time and the one thing that does not. One sentence, at most 20 words, led by the reason itself: never open with "You should consider" or "This role". No filler.

Respond ONLY with valid JSON, matching exactly:
{{
  "role": {{"score": int, "jd": "quoted JD line"}},
  "must_haves": [{{"ask": "quoted from the JD", "cv_line": int or null}}],
  "level": {{"score": int or null, "jd": "quoted JD line or null"}},
  "growth": {{"score": int or null, "jd": "quoted JD line or null"}},
  "summary": "2-3 sentences",
  "pick_reason": "1 sentence, at most 20 words, to the candidate",
  "strengths": ["..."],
  "concerns": ["..."],
  "application_angle": "1-2 sentences",
  "archetype": "1-3 words",
  "legitimacy_tier": "high_confidence|caution|suspicious",
  "legitimacy_reason": "short phrase",
  "level_strategy": "one sentence",
  "personalization": "2-3 sentences grounded in the CV",
  "star_pointers": ["..."],
  "ctc_lpa": [low, high],
  "ctc_basis": "stated|estimated",
  "breaks": []
}}"""


def _jd_of(job: dict[str, Any]) -> str:
    return str(job.get("description_full") or job.get("description") or "")


def job_message(job: dict[str, Any]) -> str:
    """The job as v6 reads it: the whole JD, and who decides its level."""
    jd = _jd_of(job)
    body = jd if has_description(jd) else llm_ranker.TITLE_ONLY_JD
    if _level_stated(job):
        level = "Level: decided by Myro from the listing. Return level as null."
    else:
        level = "Level: the listing states none. Judge it from the JD, or return null."
    if _panel_asks(job):
        level += "\nMust-haves: decided by Myro's coverage panel below. Return must_haves as []."
    reflection = str(job.get("jd_reflection") or "").strip()
    reflection_block = f"\n\n{reflection}" if reflection else ""
    return f"""Job Title: {job.get('title')}
Company: {job.get('company') or 'n/a'}
Industry: {job.get('industry') or 'n/a'}
Location: {job.get('location') or 'n/a'}
{level}

Job Description:
{body}{reflection_block}"""


# ── level, by rule first ────────────────────────────────────────────────────


def _level_stated(job: dict[str, Any]) -> bool:
    return (
        job.get("min_years_experience") is not None
        or job.get("max_years_experience") is not None
        or bool(seniority_for_job(job))
    )


def level_by_rule(profile: dict[str, Any], job: dict[str, Any]) -> tuple[int | None, dict[str, Any]]:
    """The level criterion from the listing's own facts, or None when it says nothing
    a rule can read. Stated years first; the seniority tag when no years are stated."""
    job_lo = job.get("min_years_experience")
    job_hi = job.get("max_years_experience")
    person_known = profile.get("years_experience") is not None or bool(target_seniority_for_profile(profile))
    if person_known and (job_lo is not None or job_hi is not None):
        lo, hi = person_year_span(profile)
        floor = float(job_lo or 0)
        ceiling = float(job_hi) if job_hi is not None else None
        evidence = {"jd": f"{job_lo if job_lo is not None else 0}–{job_hi if job_hi is not None else '+'} yrs",
                    "cv": f"{(lo + hi) / 2:g} yrs"}
        if floor <= hi and (ceiling is None or ceiling >= lo):
            return LEVEL_AT, evidence
        gap = floor - hi if floor > hi else lo - (ceiling if ceiling is not None else lo)
        return (LEVEL_NEAR if gap <= _NEAR_YEARS else LEVEL_FAR), evidence

    target = target_seniority_for_profile(profile)
    actual = seniority_for_job(job)
    if not target or not actual:
        return None, {}
    evidence = {"jd": actual, "cv": target}
    if seniority_fit(target, actual) == "compatible":
        return LEVEL_AT, evidence
    lower, higher = adjacent_source_bands(target)
    two_below = adjacent_source_bands(lower)[0] if lower else None
    near = {canonical_source_seniority(b) for b in (higher, two_below) if b}
    return (LEVEL_NEAR if actual in near else LEVEL_FAR), evidence


# ── reading the answer ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Reading:
    verdict: dict[str, Any] | None
    detail: str | None = None


def _points(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(0, min(100, round(float(value))))
    except (TypeError, ValueError):
        return None


def _part(obj: dict[str, Any], key: str) -> dict[str, Any]:
    part = obj.get(key)
    return part if isinstance(part, dict) else {}


def _line_number(value: Any, count: int) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, int) and 1 <= value <= count:
        return value
    return None


def _panel_asks(job: dict[str, Any]) -> list[dict[str, Any]]:
    """The coverage panel's verdicts for this job, when it has a panel (§3.3)."""
    raw = job.get("coverage")
    asks: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, (list, tuple)) and len(item) == 2 and str(item[0] or "").strip():
            asks.append({"ask": str(item[0]).strip()[:200], "cv": item[1] or None})
    return asks


def _must_haves(
    obj: dict[str, Any], job: dict[str, Any], lines: list[str],
) -> tuple[int | None, list[dict[str, Any]], str | None]:
    """C2: the share of must-haves a CV line proves, its asks, and who decided.
    A job with a coverage panel takes the panel's count; the model does not rule
    proof again."""
    panel = _panel_asks(job)
    if panel:
        proven = sum(1 for ask in panel if ask["cv"])
        return round(100 * proven / len(panel)), panel, "panel"
    if not has_description(_jd_of(job)):
        return None, [], None
    raw = obj.get("must_haves")
    asks: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        ask = str(item.get("ask") or "").strip()
        if not ask:
            continue
        number = _line_number(item.get("cv_line"), len(lines))
        asks.append({"ask": ask[:200], "cv": lines[number - 1] if number else None})
        if len(asks) == MAX_ASKS:
            break
    if not asks:
        return None, [], None
    proven = sum(1 for ask in asks if ask["cv"])
    return round(100 * proven / len(asks)), asks, "model"


def _grade(fit: int) -> str:
    for floor, grade in ((90, "A+"), (80, "A"), (70, "B+"), (60, "B"), (50, "C+"), (40, "C")):
        if fit >= floor:
            return grade
    return "D"


def reading(text: str, *, job: dict[str, Any], profile: dict[str, Any], lines: list[str]) -> Reading:
    """The verdict a v6 answer supports, or why there is none."""
    obj = llm_ranker.extract_json(text or "")
    if obj is None:
        return Reading(None, "unparseable")
    role_part = _part(obj, "role")
    role = _points(role_part.get("score"))
    if role is None:
        return Reading(None, "unparseable")

    must, asks, must_by = _must_haves(obj, job, lines)

    level, level_evidence = level_by_rule(profile, job)
    level_by = "rule" if level is not None else None
    if level is None:
        level_part = _part(obj, "level")
        level = _points(level_part.get("score"))
        if level is not None:
            level_by, level_evidence = "model", {"jd": level_part.get("jd")}

    goal = llm_ranker.career_goal_of(profile)
    growth_part = _part(obj, "growth")
    growth = _points(growth_part.get("score")) if goal else None

    if must is None and level is None:
        return Reading(None, "not_enough_to_judge")

    scores = {"role": role, "must_haves": must, "level": level, "growth": growth}
    present = {key: value for key, value in scores.items() if value is not None}
    weight = sum(WEIGHTS[key] for key in present)
    fit = round(sum(value * WEIGHTS[key] for key, value in present.items()) / weight)

    criteria = [
        {"key": "role", "score": role, "weight": WEIGHTS["role"],
         "evidence": {"jd": role_part.get("jd")}, "decided_by": "model"},
        {"key": "must_haves", "score": must, "weight": WEIGHTS["must_haves"],
         "evidence": {"asks": asks}, "decided_by": must_by},
        {"key": "level", "score": level, "weight": WEIGHTS["level"],
         "evidence": level_evidence, "decided_by": level_by},
        {"key": "growth", "score": growth, "weight": WEIGHTS["growth"],
         "evidence": {"jd": growth_part.get("jd"), "goal": goal} if goal else {},
         "decided_by": "model" if growth is not None else None},
    ]
    scored = {"fit_score": fit}  # a bare number would read as the stored 0–5 column
    if not fit_bar.qualified(scored):
        recommendation = "Skip"
    elif fit_bar.lead(scored):
        recommendation = "Apply"
    else:
        recommendation = "Negotiate"
    verdict = {
        "fit_score": fit,
        "overall_score": fit_bar.mirror(fit),
        "criteria": criteria,
        "grade": _grade(fit),
        "role_fit": None,
        "comp_fit": None,
        "growth_fit": None,
        "culture_fit": None,
        "risk_score": None,
        "recommendation": recommendation,
        **llm_ranker.shared_fields(obj),
    }
    return Reading(verdict)


def read(text: str, *, job: dict[str, Any], profile: dict[str, Any], lines: list[str]) -> dict[str, Any] | None:
    return reading(text, job=job, profile=profile, lines=lines).verdict


async def evaluate_job(
    job: dict[str, Any],
    system_prompt: str,
    provider: LLMProvider,
    profile: dict[str, Any],
) -> ModelOutcome:
    """Judge one job under v6. A Model Outcome, never a collapsed None."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": job_message(job)},
    ]
    try:
        content = await provider.complete(messages, max_tokens=_MAX_TOKENS)
    except LLMProviderError:
        logger.error("judge v6: providers failed for job=%s", job.get("job_id"))
        return ModelOutcome.unavailable("provider")
    if not (content or "").strip():
        return ModelOutcome.malformed("empty")
    result = reading(
        content, job=job, profile=profile, lines=cv_lines(profile.get("cv_markdown") or "")
    )
    if result.verdict is None:
        logger.warning("judge v6: %s for job=%s", result.detail, job.get("job_id"))
        if result.detail == "not_enough_to_judge":
            return ModelOutcome.invalid_input("not_enough_to_judge")
        return ModelOutcome.malformed(result.detail or "unparseable")
    return ModelOutcome.ok(result.verdict)
