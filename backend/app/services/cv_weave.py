"""cv_weave — "Tailor with Mentor": the whole-CV weave for one job (Lane C v2).

Grill locks 2026-07-16 (memory project_tailor_weave_mentor): draft-first. The
user taps Tailor with Mentor → a short option-driven interview over the JD's
unproven asks (cv_weave_interview) → ONE weave pass proposes each CV role's 2–4
strongest pointers rewritten against the JD — merging overlaps, speaking the
JD's language, dropping the weakest — grounded in the CV itself, the user's
banked stories, and their interview answers. The user accepts role-by-role
(L2); apply writes the job-tailored version, the living master stays untouched
(L3, CVJT1).

Money (L6): the cv_weave price (xp_policy.AI_PRICES) per weave run, charged on DELIVERY by the router —
a provider/parse failure charges nothing; the cached proposal replays free.

HONESTY (ADR-0016 + the no-DELETION/no-substance laws): guards are structural,
not prompt-hope. Per role — every number from the lines a proposal claims must
survive (loses_metrics), no number may appear that isn't in the user's material
(gains_foreign_numbers), and named specifics must survive (loses_substance).
A role that fails its guard falls back to its ORIGINAL bullets, marked
unchanged — fail-soft per role, never a silently degraded line.

Writer floor (project_mentor_writer_floor): provider=None resolves
get_click_provider() inside this module; no caller can lower the floor.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import re
from typing import Any

from app.services.cv_rewrite import (
    BORROWED_LIMIT,
    added_names,
    borrowed_words,
    dropped_specifics,
    echoed_phrases,
    gains_foreign_names,
    gains_foreign_numbers,
    loses_metrics,
    loses_substance,
    plain_text,
    strip_filler_tail,
)
from app.services.cv_weave_interview import StoryMaterial
from app.services.deepening_keys import DeepeningKey
from app.services.jd_brief import JobBrief, digest as brief_digest
from app.services.jd_coverage import CoverageItem
from app.services.jd_reflection import names_a_tool
from app.services import cv_claims, myro_voice
from app.services.llm_provider import LLMProvider, LLMProviderError, get_click_provider

# Every failure line is WARNING: the app namespace has no INFO handler
# (main.py), and a weave that 503s with no line says nothing about why.
logger = logging.getLogger(__name__)

MAX_BULLETS_PER_ROLE = 4
MAX_BULLET_CHARS = 320
_MAX_TOKENS = 2400
_MAX_JD_CHARS = 6000

CACHE_PROMPT_KEY = DeepeningKey.CV_WEAVE


# ── source shape ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class WeaveScope:
    """Which subsections of the CV the user chose to weave for this job.
    `None` on `selected_roles` / `selected_projects` means all blocks in that section."""
    selected_roles: tuple[int, ...] | None = None
    selected_projects: tuple[int, ...] | None = None
    include_summary: bool = True
    include_skills_line: bool = True


def scope_fingerprint(scope: WeaveScope | None) -> str:
    """Empty string for the default all-sections weave so legacy caches hit;
    deterministic hash whenever the user narrowed the showcase scope."""
    if scope is None or (
        scope.selected_roles is None
        and scope.selected_projects is None
        and scope.include_summary
        and scope.include_skills_line
    ):
        return ""
    payload = {
        "roles": sorted(set(scope.selected_roles)) if scope.selected_roles is not None else None,
        "projects": sorted(set(scope.selected_projects)) if scope.selected_projects is not None else None,
        "summary": bool(scope.include_summary),
        "skills": bool(scope.include_skills_line),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def experience_blocks(cv_structured: dict | None) -> list[dict[str, Any]]:
    """The CV's experience roles with indexed bullets — preserved for callers
    that inspect experience specifically."""
    blocks: list[dict[str, Any]] = []
    for i, block in enumerate((cv_structured or {}).get("experience") or []):
        blocks.append({
            "index": i,
            "section": "experience",
            "section_index": i,
            "role": str(block.get("role") or ""),
            "company": str(block.get("company") or ""),
            "dates": str(block.get("dates") or ""),
            "bullets": [str(b or "").strip() for b in block.get("bullets") or [] if str(b or "").strip()],
            "selected": True,
        })
    return blocks


def weaveable_blocks(
    cv_structured: dict | None,
    scope: WeaveScope | None = None,
) -> list[dict[str, Any]]:
    """All bulleted blocks Mentor can weave — Experience roles first, followed
    by Projects — indexed continuously so `role_index` stays a single int key."""
    allowed_roles = set(scope.selected_roles) if (scope and scope.selected_roles is not None) else None
    allowed_projects = set(scope.selected_projects) if (scope and scope.selected_projects is not None) else None
    blocks: list[dict[str, Any]] = []
    for i, block in enumerate((cv_structured or {}).get("experience") or []):
        blocks.append({
            "index": i,
            "section": "experience",
            "section_index": i,
            "role": str(block.get("role") or ""),
            "company": str(block.get("company") or ""),
            "dates": str(block.get("dates") or ""),
            "bullets": [str(b or "").strip() for b in block.get("bullets") or [] if str(b or "").strip()],
            "selected": allowed_roles is None or i in allowed_roles,
        })
    offset = len(blocks)
    for pi, proj in enumerate((cv_structured or {}).get("projects") or []):
        blocks.append({
            "index": offset + pi,
            "section": "projects",
            "section_index": pi,
            "role": str(proj.get("name") or "Project"),
            "company": "Project",
            "dates": str(proj.get("dates") or ""),
            "bullets": [str(b or "").strip() for b in proj.get("bullets") or [] if str(b or "").strip()],
            "selected": allowed_projects is None or pi in allowed_projects,
        })
    return blocks


def source_fingerprint(cv_structured: dict | None) -> str:
    """Stable hash of the weaveable paper a proposal was drafted from. Apply
    refuses on mismatch — a proposal must never land on a CV it wasn't written
    for (the master can change between weave and apply)."""
    basis: list[dict[str, Any]] = [
        {"role": b["role"], "company": b["company"], "bullets": b["bullets"]}
        for b in experience_blocks(cv_structured)
    ]
    project_rows = [
        {
            "project": str(p.get("name") or ""),
            "bullets": [str(b or "").strip() for b in (p.get("bullets") or []) if str(b or "").strip()],
        }
        for p in ((cv_structured or {}).get("projects") or [])
    ]
    if any(r["bullets"] for r in project_rows):
        basis.extend(project_rows)
    raw = json.dumps(basis, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ── prompt ─────────────────────────────────────────────────────────────────────

_TASK = (
    "THIS SURFACE: pitching the strongest truthful version of this candidate for "
    "ONE target job. You get the CV's experience roles (bullets indexed per role), "
    "the job description, the job's parsed requirements, their own banked career "
    "stories, and their interview answers.\n"
    "First decide two things from the JD's must-haves against the CV, and return them:\n"
    "- \"doubt\": the one reason this job's hiring manager would pass on this "
    "candidate after a ten-second read (years, the job's core motion, the domain, "
    "the buyer, seniority). One plain sentence about the gap, never about their worth.\n"
    "- \"pitch\": the honest answer in the hiring manager's terms, finishing \"the "
    "person who…\", built only from what the CV, stories and answers prove.\n"
    "Then rework the CV to answer that doubt — NOT minimal synonym swaps:\n"
    "- the current role's FIRST line is the strongest honest proof against the "
    "doubt; order every role's lines by how directly they answer it\n"
    "- answer the doubt ONLY with what the lines, stories and answers already "
    "state. Where nothing proves it, leave it unanswered: never describe an "
    "activity, method, meeting or artefact the candidate's material does not name\n"
    "- rework EACH role's bullets into its strongest 2-4 outcome-led lines for THIS job\n"
    "- use the JD's words only for skills, tools and domains the candidate already "
    "has, so screening software finds them; never copy its phrases about qualities "
    "or ways of working (\"middle mile\", \"challenger mindset\", \"close-ready "
    "opportunity\") — say what the candidate did, in plain words\n"
    "- merge overlapping bullets and fuse relevant banked stories + interview "
    "answers into crisp action → scope → measurable-outcome lines where they "
    "genuinely belong (best-fit role)\n"
    "- drop only the weakest, least JD-relevant lines; never keyword-stuff or "
    "tack on robotic trailing phrases (\", demonstrating…\", \", showcasing…\")\n"
    "CARRY-THROUGH (unbreakable): every number and every named specific (clients, "
    "markets, products, technologies) from the lines you keep or merge MUST "
    "survive into your output. Never invent metrics, tools, or claims absent from "
    "the CV, banked stories, or interview answers — and never move a tool or "
    "client into a role whose own lines do not name it.\n"
    "CLAIMS (unbreakable): a claim keeps the verb its line uses — a proposal stays "
    "a proposal, a move stays a move, co-built stays co-built — unless the "
    "candidate's confirmed facts say otherwise; then use exactly what they confirmed.\n"
    "ACCOUNTING (unbreakable): within each role, every original bullet index must "
    "appear either in some new line's \"from\" list or in that role's \"dropped\" "
    "list. Nothing vanishes silently.\n"
    "Return ONLY minified JSON:\n"
    '{"doubt": str, "pitch": str, "summary": str|null, "skills_line": str|null, "roles": [{"role_index": int, '
    '"why": str, "bullets": [{"text": str, "from": [int], "story_ids": [str], '
    '"used_answer": bool}], "dropped": [int]}]}\n'
    "summary/skills_line: actively tailor both to pitch the candidate directly "
    "against this JD's core asks whenever their proven experience supports a "
    "sharper fit (else null). The summary leads with the current seat, then gives "
    "the pitch in the candidate's own words, never the JD's adjectives. Do not leave "
    "an unrelated opening in place of that. Front-load skills_line with the "
    "candidate's proven skills/tools that this JD prioritizes.\n"
    "\"why\" = one plain sentence addressed TO the candidate as \"you\", saying "
    "what this rework does for their chances. It may name only motions their lines "
    "already prove. It is the ONLY field not written in their voice — never \"I\" "
    "or \"my\" there, and never a restatement of the bullets. No prose outside "
    "the JSON."
)

_SYSTEM = myro_voice.drafting_for_reader(_TASK)


def _requirements_digest(items: list[CoverageItem]) -> str:
    lines = []
    for i in items:
        # Plain-language marks: an upper-case tag ("PROVEN") was copied into a live
        # summary as a word ("PROVEN expertise in…", 2026-12-14).
        tag = {"covered": "proven", "weak": "partly proven", "gap": "not proven"}.get(i.status, i.status)
        line = f"- ({tag}) {i.requirement}"
        if i.story_pointer and i.status != "gap":
            line += f" (proven by: {i.story_pointer})"
        elif i.story_title and i.status != "gap":
            line += f" (their evidence: {i.story_title})"
        lines.append(line)
    return "\n".join(lines)


def _blocks_digest(blocks: list[dict[str, Any]]) -> str:
    parts = []
    for b in blocks:
        if b.get("section") == "projects":
            head = f"PROJECT {b['index']} (return as role_index={b['index']}): {b['role']}"
        else:
            head = f"ROLE {b['index']}: {b['role']} · {b['company']}"
        if b["dates"]:
            head += f" ({b['dates']})"
        lines = [head] + [f"  [{i}] {t}" for i, t in enumerate(b["bullets"])]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _stories_digest(stories: list[StoryMaterial]) -> str:
    lines = []
    for s in stories:
        parts = [s.title]
        if s.pointer:
            parts.append(s.pointer)
        elif s.result:
            parts.append(f"result: {s.result}")
        if s.metric_values:
            parts.append("figures: " + ", ".join(s.metric_values[:4]))
        lines.append(f"- (id {s.id}) " + " — ".join(p for p in parts if p))
    return "\n".join(lines)


def _answers_digest(answers: list[dict[str, str]]) -> str:
    return "\n".join(
        f"- Asked about \"{a.get('requirement', '')}\" — they said: {a.get('text', '')}"
        for a in answers if (a.get("text") or "").strip()
    )


def _build_messages(
    job_title: str,
    company: str,
    jd_text: str,
    coverage_items: list[CoverageItem],
    blocks: list[dict[str, Any]],
    stories: list[StoryMaterial],
    answers: list[dict[str, str]],
    brief: JobBrief | None = None,
    claims_digest: str = "",
) -> list[dict[str, str]]:
    parts = [
        f"Target job: {job_title or 'the role'} at {company or 'the company'}",
    ]
    # The understood JD leads, because the raw prose is truncated by POSITION and
    # a job post keeps its non-negotiables at the bottom: a 7,404-char JD lost
    # its whole Good-to-have block (the named target geographies, the years of
    # SaaS, the CRM) to the cap while three paragraphs of aspiration survived.
    facts = brief_digest(brief)
    if facts:
        parts.append(f"What this job screens on (the JD, boilerplate removed):\n{facts}")
    parts += [
        f"What this job requires (parsed):\n{_requirements_digest(coverage_items)}",
        # Still sent: the brief carries the facts, the prose carries the job's
        # own LANGUAGE, and mirroring that language honestly is the task.
        f"Job description:\n{(jd_text or '').strip()[:_MAX_JD_CHARS]}",
        f"The candidate's CV experience:\n{_blocks_digest(blocks)}",
    ]
    if claims_digest:
        parts.append("What the candidate confirmed about their own claims:\n" + claims_digest)
    if stories:
        parts.append("The candidate's banked career stories (verified material):\n" + _stories_digest(stories))
    if answers:
        digest = _answers_digest(answers)
        if digest:
            parts.append("The candidate's interview answers (their own words):\n" + digest)
    return [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


# ── parse + guards ─────────────────────────────────────────────────────────────

def _json_object(raw: str) -> dict | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        nl = text.find("\n")
        if nl != -1 and text[:nl].lower().startswith("json"):
            text = text[nl + 1:]
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def parse_weave_response(raw: str, blocks: list[dict[str, Any]]) -> dict | None:
    """Defensively validate the model's proposal against the actual CV shape.
    Role entries that break the contract (bad indices, empty text, unaccounted
    bullets) are discarded individually; None only when nothing usable remains."""
    obj = _json_object(raw)
    if not obj:
        return None
    by_index = {b["index"]: b for b in blocks}
    roles_out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for entry in obj.get("roles") or []:
        if not isinstance(entry, dict):
            continue
        ri = entry.get("role_index")
        if not isinstance(ri, int) or ri not in by_index or ri in seen:
            continue
        n_old = len(by_index[ri]["bullets"])
        bullets_in = entry.get("bullets")
        if not isinstance(bullets_in, list) or not bullets_in:
            continue
        bullets: list[dict[str, Any]] = []
        referenced: set[int] = set()
        ok = True
        for b in bullets_in[:MAX_BULLETS_PER_ROLE]:
            if not isinstance(b, dict):
                ok = False
                break
            text = strip_filler_tail(plain_text(str(b.get("text") or "")).strip().strip('"').strip())
            if not text:
                ok = False
                break
            frm = [i for i in (b.get("from") or []) if isinstance(i, int) and 0 <= i < n_old]
            referenced.update(frm)
            bullets.append({
                "text": text[:MAX_BULLET_CHARS],
                "from": sorted(set(frm)),
                "story_ids": [str(s) for s in (b.get("story_ids") or []) if s],
                "used_answer": bool(b.get("used_answer")),
            })
        if not ok or not bullets:
            continue
        dropped = sorted({i for i in (entry.get("dropped") or []) if isinstance(i, int) and 0 <= i < n_old})
        if referenced | set(dropped) != set(range(n_old)):
            continue  # accounting violated — this role falls back to its original lines
        seen.add(ri)
        roles_out.append({
            "role_index": ri,
            "why": str(entry.get("why") or "").strip(),
            "bullets": bullets,
            "dropped": dropped,
        })
    summary = obj.get("summary")
    skills_line = obj.get("skills_line")
    if not roles_out and not summary and not skills_line:
        return None
    return {
        "doubt": _one_line(obj.get("doubt")),
        "pitch": _one_line(obj.get("pitch")),
        "summary": plain_text(str(summary)).strip() if isinstance(summary, str) and summary.strip() else None,
        "skills_line": plain_text(str(skills_line)).strip() if isinstance(skills_line, str) and skills_line.strip() else None,
        "roles": roles_out,
    }




def _one_line(value: Any, cap: int = 240) -> str:
    """A model sentence as one plain line, or "" — never a crash on a bad type."""
    if not isinstance(value, str):
        return ""
    return " ".join(plain_text(value).split())[:cap]


def edit_kind(old_bullets: list[str], new_texts: list[str], dropped: list[int]) -> str:
    """What this role's entry actually DOES to the paper — the question
    `changed` used to answer badly.

    `changed` meant "the model returned an entry for this role", so a role whose
    lines came back verbatim still got a card, and a role whose only edit was a
    deletion got one captioned as a rework. Two readers, one flag. Split:

      none    — the same lines, in the same order. Nothing to decide.
      trim    — every surviving line is a verbatim original; some were dropped.
      rewrite — at least one line's wording changed.
    """
    plain_old = [plain_text(b) for b in old_bullets]
    if new_texts == plain_old and not dropped:
        return "none"
    originals = set(plain_old)
    return "trim" if all(t in originals for t in new_texts) else "rewrite"


def reworks_experience(proposal: dict[str, Any]) -> bool:
    """Whether this weave costs its price: at least one role rewritten or
    trimmed. A draft that touches only the summary or skills line, or nothing,
    is free (Shivam, 2026-10-22, FD5 — one person paid 50 for a summary line)."""
    return any(role.get("edit_kind") in ("rewrite", "trim") for role in proposal.get("roles") or [])


def _why_overclaims(why: str, items: list[CoverageItem]) -> bool:
    """A why that names a tool the panel ruled a gap is dropped. The bullets can
    still land. Only named tools are a string fact; whether a sentence claims
    any other motion is the judge's call, and the judge ruled the panel."""
    return any(
        item.status == "gap" and names_a_tool(item.requirement, why)
        for item in items
    )


def sole_proof_texts(blocks: list[dict[str, Any]], proofs: list[list[str]]) -> set[str]:
    """Bullet texts that are the only line on this paper proving some
    requirement, per the panel's verdicts (`CoverageItem.proof_lines`)."""
    on_paper = {text for block in blocks for text in block["bullets"]}
    sole: set[str] = set()
    for lines in proofs:
        present = [text for text in dict.fromkeys(lines) if text in on_paper]
        if len(present) == 1:
            sole.add(present[0])
    return sole


def _current_company(cv_structured: dict | None) -> str:
    experience = (cv_structured or {}).get("experience") or []
    if not experience:
        return ""
    return str(experience[0].get("company") or "").strip()


def _current_role(cv_structured: dict | None) -> str:
    experience = (cv_structured or {}).get("experience") or []
    if not experience:
        return ""
    return str(experience[0].get("role") or "").strip()


def _employer(company: str) -> str:
    """The employer's own name, without the team or unit a CV appends to it:
    "Capgemini, Insights & Data (GCC Growth)" → "Capgemini"."""
    return re.split(r"[,(|]| - | – ", company, maxsplit=1)[0].strip()


def names_seat(text: str, company: str, role: str) -> bool:
    """Does this text already say where the person works now — the employer, or
    the role they hold there? Either one named means a seat lead would repeat it."""
    said = " ".join((text or "").split()).casefold()
    employer = _employer(company).casefold()
    title = " ".join(role.split()).casefold()
    return bool(employer and employer in said) or bool(title and title in said)


def seat_lead(cv_structured: dict | None, summary: str) -> str | None:
    """The summary, led by the current seat as a sentence: "Role at Company."
    then the summary's own words. Nothing here is new, and no bullet is lifted
    into it — a role label glued to a raw bullet (with its "▪") is what this
    used to produce."""
    role = _current_role(cv_structured)
    if not role:
        return None
    company = _current_company(cv_structured)
    seat = f"{role} at {company}." if company else f"{role}."
    rest = " ".join((summary or "").split())
    return f"{seat} {rest}" if rest else seat


def restore_sole_proof(
    source: dict, dest: dict, proofs: list[list[str]] | None,
) -> None:
    """A line that is the only proof of a requirement stays. The bullet cap yields."""
    if not proofs:
        return
    blocks = [
        {"index": b["index"], "bullets": b["bullets"]}
        for b in weaveable_blocks(source)
    ]
    sole = sole_proof_texts(blocks, proofs)
    if not sole:
        return
    present = {
        str(text)
        for sec in ("experience", "projects")
        for block in (dest.get(sec) or [])
        for text in (block.get("bullets") or [])
    }
    for sec in ("experience", "projects"):
        dest_blocks = dest.get(sec) or []
        for i, block in enumerate(source.get(sec) or []):
            if i >= len(dest_blocks):
                continue
            bullets = dest_blocks[i].setdefault("bullets", [])
            for text in block.get("bullets") or []:
                line = str(text)
                if line in sole and line not in present:
                    bullets.append(line)
                    present.add(line)


def lead_proven_tools(skills_line: str, requirements: list[str]) -> str:
    """Tools a requirement names lead the line. Nothing is added."""
    parts = [part.strip() for part in (skills_line or "").split(",") if part.strip()]
    if len(parts) < 2 or not requirements:
        return skills_line
    lead = [part for part in parts if any(names_a_tool(req, part) for req in requirements)]
    rest = [part for part in parts if part not in lead]
    ordered = lead + rest
    if ordered == parts:
        return skills_line
    return ", ".join(ordered)


def extras_guard_ok(text: str | None, allowed_text: str) -> bool:
    """The honesty floor for the CV-WIDE lines (summary, skills line).

    These have no source bullet to carry through, so `loses_metrics` and
    `loses_substance` have nothing to compare against — the one law that still
    bites is ADR-0016: a figure absent from the user's own material may not
    appear. A failing extra is dropped from the proposal, so it is never shown
    and never landed.
    """
    body = (text or "").strip()
    if not body:
        return True
    return not gains_foreign_numbers("", body, allowed_text)


_TAG_LEAK = re.compile(r"\b(?:UN)?PROVEN\b|\bPARTIAL\b|\((?:partly |not )?proven\)")


def summary_guard_ok(text: str | None, own_material: str, cv_text: str = "", claim_words: str = "") -> bool:
    """The summary's floor: the extras law, plus no name the person's material or
    CV never states ("Digital Native customers" for someone who sold to
    enterprises) and no requirement mark copied out of the prompt."""
    body = (text or "").strip()
    if not body:
        return True
    return (
        extras_guard_ok(body, own_material)
        and not gains_foreign_names("", body, f"{own_material} {cv_text}")
        and not cv_claims.upgrades(f"{own_material} {cv_text}", body, claim_words)
        and not _TAG_LEAK.search(body)
    )


def skills_guard_ok(text: str | None, own_material: str, cv_text: str = "") -> bool:
    """The skills line's floor: the extras law, plus no skill or tool the person's
    material never names ("MEDDPICC qualification" on a CV that never says it,
    2026-12-18 replay). Each item opens its own phrase, so its capital is grammar."""
    body = (text or "").strip()
    if not body:
        return True
    items = re.sub(r"\s*[,·|•]\s*", "; ", body)
    return extras_guard_ok(body, own_material) and not gains_foreign_names(
        "", items, f"{own_material} {cv_text}",
    )


def _echoes(text: str | None, cv_structured: dict | None, jd_text: str, own_material: str) -> bool:
    """A CV-wide line (summary, pitch) that wears the job ad: a copied phrase, or
    the ad's words for work the CV never states."""
    if not text or not jd_text:
        return False
    cv_text = _cv_text(cv_structured)
    return bool(echoed_phrases(cv_text, text, jd_text, own_material)) or (
        len(borrowed_words(cv_text, text, jd_text, own_material)) >= BORROWED_LIMIT
    )


def _cv_text(value: Any) -> str:
    """Every string the person put on their CV — education, titles, skills — so a
    summary may name what the CV names anywhere, not only in bullets."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_cv_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_cv_text(v) for v in value)
    return ""


def allowed_material(stories: list[StoryMaterial], answers: list[dict[str, str]]) -> str:
    """The person's own words beyond the CV: banked stories and interview answers."""
    return " ".join(
        [s.pointer + " " + s.result + " " + " ".join(s.metric_values) for s in stories]
        + [a.get("text") or "" for a in answers]
    )


def role_guard_refusal(
    old_bullets: list[str], entry: dict[str, Any], allowed_text: str, header: str = "",
    claim_words: str = "", jd_text: str = "",
) -> str | None:
    """The structural honesty floor, per role: the law a rewrite broke, or None
    when it broke none. Source = the old lines this entry claims (dropped lines
    excluded — dropping is allowed, mangling is not)."""
    # Filler already on the paper ("…, strengthening Data Management") is not
    # substance: cutting it is the fix, not a loss.
    old_bullets = [strip_filler_tail(plain_text(b)) for b in old_bullets]
    referenced = sorted({i for b in entry["bullets"] for i in b["from"]})
    src = " ".join(old_bullets[i] for i in referenced)
    new = " ".join(b["text"] for b in entry["bullets"])
    if gains_foreign_numbers(src, new, allowed_text):
        return "foreign_number"
    # Names may move between this role's own lines and its title, never in from
    # another role.
    if gains_foreign_names(" ".join(old_bullets) + " " + header, new, allowed_text):
        return "name_added"
    # "pitched" may not become "won", nor "moved" "selected", unless confirmed.
    if cv_claims.upgrades(" ".join(old_bullets), new, claim_words):
        return "claim_upgraded"
    # The job ad's phrases are the hiring manager's words, not the candidate's record.
    own = " ".join(old_bullets) + " " + header
    if jd_text and (
        echoed_phrases(own, new, jd_text, allowed_text)
        or len(borrowed_words(own, new, jd_text, allowed_text)) >= BORROWED_LIMIT
    ):
        return "jd_echo"
    if loses_metrics(src, new):
        return "number_lost"
    if loses_substance(src, new):
        return "substance_lost"
    return None


# ── proposal (the renderable, cacheable artifact) ─────────────────────────────

def build_proposal(
    cv_structured: dict | None,
    parsed: dict,
    stories: list[StoryMaterial],
    answers: list[dict[str, str]],
    coverage_items: list[CoverageItem],
    *,
    scope: WeaveScope | None = None,
    claims: dict[str, Any] | None = None,
    jd_text: str = "",
) -> dict | None:
    """Every weaveable block (experience roles + projects), in CV order, changed
    or not — the accept stepper renders straight from this. Guard-failing blocks
    fall back to their original bullets (changed=False + guarded flag), and so
    does an unselected block or one the model handed back untouched (`edit_kind`
    "none"). None when not one block survives AND there's no summary/skills
    change — a worthless artifact must not be delivered (or charged for)."""
    blocks = weaveable_blocks(cv_structured, scope)
    titles = {s.id: s.title for s in stories}
    allowed_text = allowed_material(stories, answers)
    # The CV's own lines count as the user's material for the CV-WIDE extras: a
    # summary may restate a figure the CV already states, and nothing else.
    own_material = " ".join([allowed_text] + [t for b in blocks for t in b["bullets"]])
    by_index = {e["role_index"]: e for e in parsed.get("roles") or []}
    roles_out: list[dict[str, Any]] = []
    changed_count = 0
    sole = sole_proof_texts(blocks, [item.proof_lines for item in coverage_items])
    for b in blocks:
        entry = by_index.get(b["index"]) if b.get("selected", True) else None
        base = {
            "role_index": b["index"],
            "section": b["section"],
            "section_index": b["section_index"],
            "role": b["role"],
            "company": b["company"],
            "changed": False,
            "guarded": False,
            # "none" | "trim" | "rewrite" — what a Take would actually do.
            "edit_kind": "none",
            "why": "",
            "bullets": [{"text": t, "from_lines": [], "story_titles": [], "used_answer": False} for t in b["bullets"]],
            "dropped_lines": [],
        }
        if entry and b["bullets"]:
            refusal = role_guard_refusal(
                b["bullets"], entry, allowed_text, _header(b),
                cv_claims.allowed_words(claims, b["company"]), jd_text,
            )
            if refusal is None:
                kind = edit_kind(b["bullets"], [nb["text"] for nb in entry["bullets"]], entry["dropped"])
                if kind == "none":
                    roles_out.append(base)
                    continue
                base["changed"] = True
                base["edit_kind"] = kind
                why = entry["why"] if kind == "rewrite" else ""
                base["why"] = "" if _why_overclaims(why, coverage_items) else why
                base["bullets"] = [
                    {
                        "text": nb["text"],
                        "from_lines": [b["bullets"][i] for i in nb["from"]],
                        "story_titles": [titles[sid] for sid in nb["story_ids"] if sid in titles],
                        "used_answer": nb["used_answer"],
                    }
                    for nb in entry["bullets"]
                ]
                base["dropped_lines"] = [b["bullets"][i] for i in entry["dropped"]]
                kept = [item["text"] for item in base["bullets"]]
                carried = {line for item in base["bullets"] for line in item["from_lines"]}
                for text in list(base["dropped_lines"]):
                    if text in sole and text not in kept and text not in carried:
                        base["bullets"].append({
                            "text": text,
                            "from_lines": [text],
                            "story_titles": [],
                            "used_answer": False,
                        })
                        base["dropped_lines"].remove(text)
                        kept.append(text)
                changed_count += 1
            else:
                base["guarded"] = True
                logger.warning(
                    "metric cv_weave.role_guard_failed role_index=%d rule=%s", b["index"], refusal,
                )
        roles_out.append(base)
    allow_summary = scope is None or scope.include_summary
    allow_skills = scope is None or scope.include_skills_line

    summary: str | None = None
    if allow_summary:
        raw_summary = parsed.get("summary")
        summary = raw_summary.strip() if isinstance(raw_summary, str) and raw_summary.strip() else None
        if not summary_guard_ok(
            summary, own_material, _cv_text(cv_structured), cv_claims.allowed_words(claims),
        ) or _echoes(summary, cv_structured, jd_text, own_material):
            summary = None
            logger.warning("metric cv_weave.extras_guard_failed field=summary")
        company = _current_company(cv_structured)
        existing = str((cv_structured or {}).get("summary") or "")
        if coverage_items and company and not names_seat(
            summary or existing, company, _current_role(cv_structured),
        ):
            seated = seat_lead(cv_structured, summary or existing)
            if extras_guard_ok(seated, own_material):
                summary = seated

    reqs = [item.requirement for item in coverage_items]
    skills_line: str | None = None
    if allow_skills:
        raw_skills = parsed.get("skills_line")
        if not isinstance(raw_skills, str) or not raw_skills.strip():
            current_skills = (cv_structured or {}).get("skills_line")
            candidate_skills = current_skills if isinstance(current_skills, str) else None
            if isinstance(candidate_skills, str):
                ordered = lead_proven_tools(candidate_skills, reqs)
                skills_line = None if ordered == candidate_skills else ordered
        elif reqs:
            skills_line = lead_proven_tools(raw_skills.strip(), reqs)
        else:
            skills_line = raw_skills.strip()
        if not skills_guard_ok(
            skills_line if isinstance(skills_line, str) else None, own_material, _cv_text(cv_structured),
        ):
            skills_line = None
            logger.warning("metric cv_weave.extras_guard_failed field=skills_line")

    # The hiring manager's doubt, and the candidate's answer to it, shown above the
    # review. The pitch is a claim about the person, so it meets the summary's floor.
    pitch = parsed.get("pitch") or ""
    if pitch and not (
        summary_guard_ok(pitch, own_material, _cv_text(cv_structured), cv_claims.allowed_words(claims))
        and not _echoes(pitch, cv_structured, jd_text, own_material)
    ):
        logger.warning("metric cv_weave.extras_guard_failed field=pitch")
        pitch = ""
    doubt = parsed.get("doubt") or ""
    if _TAG_LEAK.search(doubt):
        doubt = ""

    if changed_count == 0 and not summary and not skills_line:
        logger.warning("metric cv_weave.nothing_survived roles=%d", len(roles_out))
        return None
    return {
        "fingerprint": source_fingerprint(cv_structured),
        "scope_key": scope_fingerprint(scope),
        "summary": summary,
        "skills_line": skills_line,
        "doubt": doubt if pitch else "",
        "pitch": pitch,
        "roles": roles_out,
        "changed_roles": changed_count,
        "requirements_total": len(coverage_items),
        "asks_unproven": sum(1 for i in coverage_items if i.status != "covered"),
    }


# ── weave (LLM) ────────────────────────────────────────────────────────────────

async def weave(
    *,
    job_title: str,
    company: str,
    jd_text: str,
    coverage_items: list[CoverageItem],
    cv_structured: dict | None,
    stories: list[StoryMaterial],
    answers: list[dict[str, str]],
    brief: JobBrief | None = None,
    scope: WeaveScope | None = None,
    provider: LLMProvider | None = None,
    claims: dict[str, Any] | None = None,
) -> dict | None:
    """One weave pass → the proposal dict, or None on provider/parse/guard-total
    failure (the router then charges nothing). `provider` is a test-only
    override — the writer floor is owned here."""
    all_blocks = weaveable_blocks(cv_structured, scope)
    selected_blocks = [b for b in all_blocks if b.get("selected", True) and b["bullets"]]
    if not selected_blocks:
        logger.warning("cv_weave: no selected experience or project bullets to weave")
        return None
    provider = provider or get_click_provider()
    messages = _build_messages(
        job_title, company, jd_text, coverage_items, selected_blocks, stories, answers, brief,
        cv_claims.digest(claims),
    )
    try:
        raw = await provider.complete(messages, max_tokens=_MAX_TOKENS)
    except LLMProviderError:
        logger.warning("cv_weave: all providers failed")
        return None
    parsed = parse_weave_response(raw or "", selected_blocks)
    if parsed is None:
        logger.warning("cv_weave: unparseable proposal")
        return None
    note, refused = repair_note(parsed, selected_blocks, allowed_material(stories, answers), claims, jd_text)
    if refused:
        # A refused role used to fall back to its original lines in silence — on a
        # real CV, the current role, the one the job reads first (2026-12-14). One
        # turn naming exactly what broke the law recovers most of them.
        logger.warning("metric cv_weave.repair_attempted roles=%s", ",".join(map(str, refused)))
        try:
            raw2 = await provider.complete(
                messages + [{"role": "assistant", "content": raw or ""}, {"role": "user", "content": note}],
                max_tokens=_MAX_TOKENS,
            )
        except LLMProviderError:
            raw2 = None
        repaired = parse_weave_response(raw2 or "", selected_blocks) if raw2 else None
        if repaired:
            fixed = {e["role_index"]: e for e in repaired["roles"] if e["role_index"] in refused}
            parsed["roles"] = [fixed.get(e["role_index"], e) for e in parsed["roles"]]
    return build_proposal(
        cv_structured, parsed, stories, answers, coverage_items, scope=scope, claims=claims, jd_text=jd_text,
    )


def _header(block: dict[str, Any]) -> str:
    return f"{block.get('role') or ''} {block.get('company') or ''}"


def repair_note(
    parsed: dict, blocks: list[dict[str, Any]], allowed_text: str, claims: dict[str, Any] | None = None,
    jd_text: str = "",
) -> tuple[str, list[int]]:
    """The correction for every role the guards would refuse, in the model's terms:
    which names or figures it dropped, which it brought in. ("", []) when none."""
    by_index = {b["index"]: b for b in blocks}
    lines: list[str] = []
    refused: list[int] = []
    for entry in parsed.get("roles") or []:
        block = by_index.get(entry["role_index"])
        if not block:
            continue
        claim_words = cv_claims.allowed_words(claims, block["company"])
        refusal = role_guard_refusal(block["bullets"], entry, allowed_text, _header(block), claim_words, jd_text)
        if refusal is None:
            continue
        refused.append(entry["role_index"])
        olds = [strip_filler_tail(plain_text(b)) for b in block["bullets"]]
        src = " ".join(olds[i] for i in sorted({i for b in entry["bullets"] for i in b["from"]}))
        new = " ".join(b["text"] for b in entry["bullets"])
        problems = []
        lost = dropped_specifics(src, new)
        if lost:
            problems.append("you dropped " + ", ".join(lost) + " — keep every one")
        added = added_names(" ".join(olds) + " " + _header(block), new, allowed_text)
        if added:
            problems.append("you added " + ", ".join(added) + ", which this role's own lines never name — remove it")
        upgraded = cv_claims.upgrades(" ".join(olds), new, claim_words)
        if upgraded:
            problems.append(
                "you wrote " + ", ".join(f'"{w}"' for w in upgraded)
                + ", which the candidate never confirmed — keep the verb their line uses"
            )
        echoed = echoed_phrases(" ".join(olds) + " " + _header(block), new, jd_text, allowed_text) if jd_text else []
        if echoed:
            problems.append(
                "you copied the job ad's " + ", ".join(f'"{e}"' for e in echoed)
                + " — say what the candidate did, in plain words"
            )
        borrowed = borrowed_words(" ".join(olds) + " " + _header(block), new, jd_text, allowed_text) if jd_text else []
        if len(borrowed) >= BORROWED_LIMIT:
            problems.append(
                "you described work the lines never state, in the job ad's words ("
                + ", ".join(borrowed) + ") — keep only what the lines say"
            )
        if refusal == "foreign_number":
            problems.append("you wrote a figure the candidate never stated — use only their figures")
        lines.append(f"ROLE {entry['role_index']}: " + "; ".join(problems or [refusal]))
    if not refused:
        return "", []
    note = (
        "Some roles broke the carry-through law and cannot be shown:\n"
        + "\n".join(lines)
        + "\nReturn the same JSON shape with ONLY those roles, corrected. Keep the same "
        "\"from\"/\"dropped\" accounting, and set summary and skills_line to null."
    )
    return note, refused


# ── apply (compose the accepted CV) ────────────────────────────────────────────

def _target_location(entry: dict, fallback_index: int) -> tuple[str, int]:
    sec = str(entry.get("section") or "experience")
    if sec not in ("experience", "projects"):
        sec = "experience"
    raw_idx = entry.get("section_index")
    idx = raw_idx if isinstance(raw_idx, int) and raw_idx >= 0 else fallback_index
    return sec, idx


def compose_weave(
    cv_structured: dict,
    proposal: dict,
    accepted_roles: set[int],
    *,
    accept_summary: bool = True,
    accept_skills_line: bool = True,
    edited_summary: str | None = None,
    edited_skills_line: str | None = None,
    role_overrides: dict[int, dict[str, Any]] | None = None,
    proofs: list[list[str]] | None = None,
) -> dict:
    """cv_structured for the tailored version: accepted+changed roles/projects
    take their proposed bullets (plus any inline user edits or rescued lines),
    everything else carries over verbatim. Pure."""
    next_cv = json.loads(json.dumps(cv_structured))
    overrides = role_overrides or {}
    for entry in proposal.get("roles") or []:
        ri = entry.get("role_index")
        if not isinstance(ri, int) or not entry.get("changed") or ri not in accepted_roles:
            continue
        sec, sec_idx = _target_location(entry, ri)
        target_list = next_cv.get(sec) or []
        if 0 <= sec_idx < len(target_list):
            ov = overrides.get(ri) or {}
            target_list[sec_idx]["bullets"] = _take_bullets(
                entry,
                set(ov.get("original_indexes") or ()),
                edited_bullets=ov.get("edited_bullets"),
                kept_dropped=ov.get("kept_dropped"),
            )
    if accept_summary and proposal.get("summary"):
        custom_sum = (edited_summary or "").strip()
        next_cv["summary"] = custom_sum or proposal["summary"]
    if accept_skills_line and proposal.get("skills_line"):
        custom_sk = (edited_skills_line or "").strip()
        next_cv["skills_line"] = custom_sk or proposal["skills_line"]
    restore_sole_proof(cv_structured, next_cv, proofs)
    return next_cv


def _take_bullets(
    entry: dict,
    original_indexes: set[int],
    *,
    edited_bullets: dict[int, str] | None = None,
    kept_dropped: list[int] | None = None,
) -> list[str]:
    """Mentor's line, unless flipped back to original or inline-edited by the user,
    followed by any dropped lines the user explicitly chose to keep on the CV."""
    edits = {
        int(k): str(v).strip()[:MAX_BULLET_CHARS]
        for k, v in (edited_bullets or {}).items()
        if str(v or "").strip()
    }
    out: list[str] = []
    for i, b in enumerate(entry.get("bullets") or []):
        if i in original_indexes:
            from_lines = [str(x) for x in (b.get("from_lines") or []) if str(x).strip()]
            out.extend(from_lines or [str(b.get("text") or "")])
        elif i in edits:
            out.append(edits[i])
        else:
            out.append(str(b.get("text") or ""))
    dropped_lines = [str(x or "").strip() for x in (entry.get("dropped_lines") or [])]
    for di in dict.fromkeys(kept_dropped or []):
        if isinstance(di, int) and 0 <= di < len(dropped_lines):
            rescued = dropped_lines[di]
            if rescued and rescued not in out:
                out.append(rescued)
    return out


def land_extras(
    cv_structured: dict,
    proposal: dict,
    *,
    action: str,
    master: dict,
    accept_summary: bool = False,
    accept_skills_line: bool = False,
    edited_summary: str | None = None,
    edited_skills_line: str | None = None,
) -> dict:
    """Land the CV-WIDE lines on the working draft."""
    next_cv = json.loads(json.dumps(cv_structured))
    if action == "undo":
        next_cv["summary"] = (master or {}).get("summary")
        next_cv["skills_line"] = (master or {}).get("skills_line")
        return next_cv
    if accept_summary and proposal.get("summary"):
        custom_sum = (edited_summary or "").strip()
        next_cv["summary"] = custom_sum or proposal["summary"]
    if accept_skills_line and proposal.get("skills_line"):
        custom_sk = (edited_skills_line or "").strip()
        next_cv["skills_line"] = custom_sk or proposal["skills_line"]
    return next_cv


def land_role(
    cv_structured: dict,
    proposal: dict,
    role_index: int,
    *,
    action: str,
    master: dict,
    original_indexes: list[int] | None = None,
    edited_bullets: dict[int, str] | None = None,
    kept_dropped: list[int] | None = None,
    proofs: list[list[str]] | None = None,
) -> dict:
    """Patch one role or project onto the working draft. Take writes Mentor's
    bullets (plus per-pointer original, inline user edits, and rescued dropped
    lines); undo restores the master's; keep leaves the paper as-is."""
    next_cv = json.loads(json.dumps(cv_structured))
    by_index = {r["role_index"]: r for r in proposal.get("roles") or []}
    entry = by_index.get(role_index)
    sec, sec_idx = _target_location(entry or {}, role_index)
    blocks = next_cv.get(sec) or []
    master_blocks = (master or {}).get(sec) or []
    originals = set(original_indexes or [])
    if 0 <= sec_idx < len(blocks):
        if action == "take":
            if entry and entry.get("changed"):
                blocks[sec_idx]["bullets"] = _take_bullets(
                    entry,
                    originals,
                    edited_bullets=edited_bullets,
                    kept_dropped=kept_dropped,
                )
        elif action == "undo" and sec_idx < len(master_blocks):
            blocks[sec_idx]["bullets"] = [
                str(b) for b in (master_blocks[sec_idx].get("bullets") or [])
            ]
    if action == "take":
        restore_sole_proof(cv_structured, next_cv, proofs)
    return next_cv
