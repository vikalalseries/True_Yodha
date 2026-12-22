"""intent_chat_service — Myro reading what someone wants from their search.

`mentor.converse` calls `converse(profile, messages, provider)` on every Mentor
surface: Mentor chat interviews (ONE focused question at a time, never a form),
and Myro Search's "say what you want" step extracts. When it understands enough
it proposes a CONCRETE filter diff -> {reply, proposed_diff|None}.

The LLM never mutates anything — it only proposes. The person answers each
proposed line in Myro Search, and `/preflight/order/apply` writes it.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Literal

from app.services import myro_voice
from app.services.career_target import MAX_TARGET_ROLES
from app.services.llm_provider import LLMProvider, LLMProviderError
from app.services import direction

logger = logging.getLogger("myro.intent_chat")

_MAX_TOKENS = 500
# Chat and catch-up also return action cards, which is a second JSON array on
# top of the reply.
_MAX_TOKENS_WITH_ACTIONS = 900
_MAX_RAW_ACTIONS = 6  # validated and capped to 3 per turn by mentor_proposals
_MAX_TURNS = 12  # bound the conversation the model sees

_TASK = (
    "THIS SURFACE: the feed disappointed them. You are shaping the search after "
    "they have already told you what they want — ask what was wrong, then propose "
    "a concrete change. The pre-flight BEFORE a search is a different call "
    "(extract mode): it already asked the one question.\n"
    "RULES:\n"
    "- Ask at most ONE focused question per reply. Never dump a list of questions "
    "or read like a form. Short.\n"
    "- Use what you already know (their current target roles / locations / "
    "seniority below) — don't re-ask what you already have.\n"
    "- When you understand enough to improve the search, STOP asking and propose a "
    "concrete change. Do not over-interview.\n"
    "- Only propose REAL changes grounded in what they said. Never invent a "
    "location or role they didn't imply.\n"
    "Return ONLY a compact JSON object, no prose outside it:\n"
    '  "reply": your next message to them (a question, or a one-line '
    "summary of the change you\\'re proposing),\n"
    '  "proposed_diff": null while still clarifying, OR an object once you propose '
    "a change:\n"
    '     {"add_roles": [titles to add], "remove_roles": [titles to drop], '
    '"locations": [replacement target locations] or [], "seniority": one of '
    '"intern|entry|mid|senior|lead|executive" or null, "work_mode": '
    '"remote|hybrid|onsite" or null, "salary": short text or null, '
    '"deal_breakers": [things they will not accept] or [], "career_goal": '
    'where they want to be, in their words, or null, "superpower": what they '
    'are unusually good at, in their words, or null}\n'
    "Leave arrays empty and scalars null when a field isn't changing.\n"
    "- deal_breakers / career_goal / superpower are the three inputs the run uses "
    "that a form asks for and most people cannot answer cold. Fill them from what "
    "they SAY, in their own words — never from what you assume a person like them "
    "would want."
)

# Action cards, shared by Mentor chat and the catch-up interview. The model only
# PROPOSES: nothing here writes. A person taps Apply on a card, and
# `POST /mentor/commit` is the only thing that saves it.
_ACTIONS_RULES = (
    "ACTION CARDS (optional): when they have clearly asked for, or agreed to, a "
    "concrete change, add up to 3 cards in `action_proposals`. Each card is "
    '{"kind", "title" (under 80 chars), "summary" (one line, before -> after), '
    '"payload"}. Kinds:\n'
    '- "update_targets": payload {"add_roles": [], "remove_roles": [], '
    '"locations": [replacement list], "seniority": intern|entry|mid|senior|lead|'
    'executive|null, "work_mode": remote|hybrid|onsite|null, "deal_breakers": []}\n'
    '- "follow_companies": payload {"follow": [company names], "unfollow": [names]}. '
    "Only names they said or that are on their followed list.\n"
    '- "manage_track": payload {"action": "open"|"rename"|"close", "track_id": '
    'number|null (from the tracks below), "label": str, "role_titles": []}. '
    "Open only when the tracks section says another can be opened.\n"
    '- "edit_master_cv": payload may hold contact {name,title,email,phone,'
    'location,linkedin} (ONLY values they typed this conversation), summary, '
    "skills_line, role_update {company, old_role, new_role, new_dates, "
    "new_location}, add_role {company, role, dates, location, bullets[]}, "
    "bullet_edit {company, role, old_text (omit to add a new bullet), new_text}, "
    "story_context {title, narrative (their own words), result}.\n"
    '- "ui_action": payload {"action": open_replace_cv|open_dump_past|open_tailor|'
    "open_prep|open_companies, job_id}. Use it to point them at a screen, not to "
    "change anything.\n"
    "Never put a card on screen for something they did not ask for. Leave "
    "`action_proposals` as [] when there is nothing to apply."
)

_CATCH_UP_TASK = (
    "THIS SURFACE: CV catch-up. Their master CV has fallen behind what they have "
    "actually done, and you are helping them bring it up to date in a couple of "
    "minutes. They may type rough memories, voice-to-text, or paste an appraisal "
    "self-review.\n"
    "RULES:\n"
    "- Ask exactly ONE short question per reply. Never a list or a form.\n"
    "- Start from what the CV below already says (their latest role, dates) — do "
    "not re-ask it. Good first questions: what they own now, or what they "
    "shipped since the CV was written.\n"
    "- When a messy paragraph or pasted notes already hold a win, do not ask for "
    "it again: turn it into one bullet.\n"
    "- Bullets: strong verb, what changed, how, result (STAR / XYZ), one line. "
    "Use only facts they gave you.\n"
    "- NEVER invent a number, scale, team size or outcome. If a win has no figure, "
    "ask ONE optional follow-up: roughly what scale or outcome, or they can say "
    "'skip number' and you keep the bullet clean. A skipped number stays out.\n"
    "- Once you have a role change, a new role or a bullet worth saving, STOP "
    "interviewing for it and put it on an `edit_master_cv` card. Include "
    "`story_context` with their own words so it is kept in Dump your past.\n"
    "- A promotion or new tenure is a `role_update` or `add_role`, not a bullet.\n"
    "Return ONLY a compact JSON object, no prose outside it:\n"
    '  "reply": your next message (one question, or one line saying what the card '
    'will change),\n'
    '  "action_proposals": [] or up to 3 cards.\n'
    + _ACTIONS_RULES
)

# Pre-flight screen 1 already asked. A question in `reply` has no yes/no on that
# screen, so it cannot be closed. Extract every named claim into proposed_diff;
# a memory extra (another city they once mentioned) is also a field they can
# settle — never a sentence they cannot answer.
EXTRACT_TASK = (
    "THIS SURFACE: they have just told you, in one utterance, what work they "
    "want you to look for. Screen 1 already asked the one question. Your job "
    "now is to EXTRACT what they named into proposed_diff so they can yes/no "
    "each claim. You are not interviewing.\n"
    "RULES:\n"
    "- proposed_diff MUST include every role, location, and pay floor they named "
    "in this utterance, in their words, tidied. Do not drop a named claim "
    "because you also have something else to float.\n"
    "- If memory holds an extra they did not say just now (another city, a "
    "seniority), put it in proposed_diff as its own field so they can settle "
    "it. Do not ask about it.\n"
    "- TWO SEARCHES: if they named two distinct kinds of work rather than one "
    "said several ways (\"15-20 consulting and 15-20 marketing\", \"both "
    "product and strategy roles\"), put the SECOND one in `second_search` and "
    "leave the first in add_roles. Two ways of saying one intent "
    "(\"Software Engineer / Full Stack / Frontend\") is ONE search — leave "
    "second_search null. When in doubt it is one search.\n"
    "- reply is ONE short sentence acknowledging what you heard. Never a "
    "question. No question mark.\n"
    "- Only propose things grounded in this utterance or in the memory below. "
    "Never invent a role or place that is in neither.\n"
    "Return ONLY a compact JSON object, no prose outside it:\n"
    '  "reply": one-line acknowledgement, never a question,\n'
    '  "proposed_diff": an object with the fields they named (empty arrays / '
    "nulls for the rest):\n"
    '     {"add_roles": [titles to add], "remove_roles": [titles to drop], '
    '"locations": [target locations] or [], "seniority": one of '
    '"intern|entry|mid|senior|lead|executive" or null, "work_mode": '
    '"remote|hybrid|onsite" or null, "salary": short text or null, '
    '"deal_breakers": [things they will not accept] or [], "career_goal": '
    "where they want to be, in their words, or null, \"superpower\": what they "
    "are unusually good at, in their words, or null, \"second_search\": "
    '{"label": two or three words naming it, "role_titles": [titles]} or null}\n'
    "Leave arrays empty and scalars null when a field isn't changing.\n"
    "- deal_breakers / career_goal / superpower are filled from what they SAY, "
    "in their own words — never from what you assume a person like them would want."
)

# The interview prompt asks for a diff; chat also answers with action cards.
_TASK_WITH_ACTIONS = (
    _TASK
    + "\nIn the same JSON object also return \"action_proposals\" (a list, usually "
    "empty). The search-filter `proposed_diff` above still works as before.\n"
    + _ACTIONS_RULES
)

# Both surfaces are Myro speaking TO the reader, so both are composed once here
# and used verbatim by converse() below — the string the voice contract checks is
# the string sent to the model. Recomposing at call time is what let this module
# alone drift out from under the one-Myro contract (06d0b512).
_SYSTEM = myro_voice.speaking_to_reader(_TASK_WITH_ACTIONS)
_CATCH_UP_SYSTEM = myro_voice.speaking_to_reader(_CATCH_UP_TASK)
_EXTRACT_SYSTEM = myro_voice.speaking_to_reader(EXTRACT_TASK)

_EXTRACT_ACK = "Got it. Say yes to the ones that are right."
_CATCH_UP_FALLBACK = (
    "What have you been working on lately that your CV doesn't show yet? "
    "Rough is fine."
)
_INTERVIEW_FALLBACK = (
    "Tell me what kind of role you're really after — the title, the place, or "
    "what's been missing in what you've seen."
)


def reply_for_extract(reply: str) -> str:
    """A question in the pre-flight bubble cannot be closed. Strip it."""
    text = (reply or "").strip()
    if not text or "?" in text:
        return _EXTRACT_ACK
    return text


def _profile_context(profile: dict[str, Any]) -> str:
    titles = list(direction.of(profile).titles)
    locations = direction.locations(profile)
    seniority = profile.get("target_seniority") or "any"
    lines = [
        f"Current target roles: {', '.join(titles) or 'none set'}.",
        f"Current target locations: {', '.join(locations) or 'none set'}.",
        f"Current seniority: {seniority}.",
    ]
    # Phase-4 semantic recall: what Myro already remembers about this person,
    # relevant to what they just said. Use it — don't re-ask what you already know.
    known = [f for f in (profile.get("known_facts") or []) if f]
    if known:
        lines.append("What Myro remembers about them: " + "; ".join(known) + ".")
    stories = [s for s in (profile.get("known_stories") or []) if s]
    if stories:
        lines.append("Career stories Myro holds for them: " + "; ".join(stories) + ".")
    lines.extend(_journey_lines(profile.get("journey")))
    return "\n".join(lines)


def _journey_lines(journey: Any) -> list[str]:
    """What the app already knows about their CV, companies and tracks, so the
    model proposes against real state. Structure only: no contact values."""
    if not isinstance(journey, dict):
        return []
    lines: list[str] = []
    cv = journey.get("cv")
    fresh = journey.get("freshness") or {}
    if isinstance(cv, dict):
        roles = "; ".join(
            f"{r.get('role') or '?'} at {r.get('company') or '?'} ({r.get('dates') or 'no dates'})"
            for r in (cv.get("roles") or [])[:6]
        )
        lines.append(f"Master CV roles, newest first: {roles or 'none parsed'}.")
        if fresh.get("cv_age_months") is not None:
            lines.append(f"The CV is {fresh['cv_age_months']} months old.")
        if fresh.get("missing_contact_fields"):
            lines.append("CV is missing: " + ", ".join(fresh["missing_contact_fields"]) + ".")
    elif fresh.get("has_baseline_cv") is False:
        lines.append("They have not uploaded a CV yet, so offer an upload card, not CV edits.")
    followed = journey.get("followed_companies")
    if isinstance(followed, dict):
        lines.append(
            f"Followed companies ({followed.get('count', 0)}): "
            + (", ".join(followed.get("names") or []) or "none") + "."
        )
    tracks = journey.get("tracks")
    if isinstance(tracks, dict):
        described = "; ".join(
            f"[{t.get('id') if t.get('id') is not None else 'profile'}] {t.get('label')}"
            for t in (tracks.get("items") or [])
        )
        lines.append(
            f"Job searches: {described}. Another can be opened: "
            f"{'yes' if tracks.get('can_open_another') else 'no'}."
        )
    job = journey.get("job")
    if isinstance(job, dict):
        lines.append(
            f"They are looking at {job.get('job_title')} at {job.get('company_name')} "
            f"(job_id {job.get('job_id')}); a tailored CV for it "
            f"{'exists' if job.get('has_tailored_cv') else 'does not exist yet'}."
        )
    return lines


def _strip_fence(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1] if "```" in text[3:] else text.strip("`")
        text = text[4:].strip() if text.lower().startswith("json") else text.strip()
    return text


async def converse(
    profile: dict[str, Any],
    messages: list[dict[str, str]],
    provider: LLMProvider | None,
    *,
    mode: Literal["interview", "extract", "catch_up"] = "interview",
    grounding: str = "",
) -> dict[str, Any]:
    """One turn: given the conversation so far, return the next reply + optional diff.

    `extract` is the pre-flight after they have already said what they want —
    every named claim becomes a proposal, the reply is never a question.
    `interview` is the disappointed-feed chat, which still asks one thing at a time.
    `catch_up` interviews them back up to date on what they have done, one
    question per turn, and proposes CV edits. `grounding` is the playbook and
    story block that keeps its bullets honest.

    Whatever the mode, this proposes and never writes.
    """
    extract = mode == "extract"
    catch_up = mode == "catch_up"
    fallback = {
        "reply": _EXTRACT_ACK if extract else (_CATCH_UP_FALLBACK if catch_up else _INTERVIEW_FALLBACK),
        "proposed_diff": None,
        "action_proposals": [],
    }
    if provider is None or not messages:
        return fallback

    system = _EXTRACT_SYSTEM if extract else (_CATCH_UP_SYSTEM if catch_up else _SYSTEM)
    context = _profile_context(profile)
    if grounding:
        context += "\n\n" + grounding
    convo = [{"role": "system", "content": system + "\n\n" + context}]
    for m in messages[-_MAX_TURNS:]:
        role = "assistant" if m.get("role") == "assistant" else "user"
        convo.append({"role": role, "content": str(m.get("content", ""))[:1500]})

    try:
        raw = await provider.complete(
            convo, max_tokens=_MAX_TOKENS if extract else _MAX_TOKENS_WITH_ACTIONS
        )
    except LLMProviderError:
        logger.info("intent_chat: provider failed; graceful fallback")
        return fallback

    try:
        parsed = json.loads(_strip_fence(raw))
    except (json.JSONDecodeError, ValueError):
        logger.info("intent_chat: non-JSON model output; graceful fallback")
        return fallback
    if not isinstance(parsed, dict) or not isinstance(parsed.get("reply"), str):
        return fallback

    reply = parsed["reply"].strip()
    if extract:
        reply = reply_for_extract(reply)
    # `answered` marks a reply the model wrote; the fallback carries none, so a
    # caller that charges for a turn never charges a canned one.
    actions = parsed.get("action_proposals")
    return {
        "reply": reply,
        "proposed_diff": None if catch_up else _coerce_diff(parsed.get("proposed_diff")),
        # Raw on purpose: `mentor_proposals.validate` is the one place that decides
        # which of these the person may see.
        "action_proposals": (
            [a for a in actions if isinstance(a, dict)][:_MAX_RAW_ACTIONS]
            if isinstance(actions, list) and not extract else []
        ),
        "answered": True,
    }


def _coerce_diff(diff: Any) -> dict[str, Any] | None:
    if not isinstance(diff, dict):
        return None

    def _titles(key: str) -> list[str]:
        raw = diff.get(key)
        return [s.strip() for s in raw if isinstance(s, str) and s.strip()][:MAX_TARGET_ROLES] if isinstance(raw, list) else []

    def _scalar(key: str, allowed: set[str] | None = None) -> str | None:
        v = diff.get(key)
        if not isinstance(v, str) or not v.strip():
            return None
        s = v.strip()
        return s if (allowed is None or s.lower() in allowed) else None

    coerced = {
        "add_roles": _titles("add_roles"),
        "remove_roles": _titles("remove_roles"),
        "locations": _titles("locations"),
        "seniority": (_scalar("seniority", {"intern", "entry", "mid", "senior", "lead", "executive"}) or "").lower() or None,
        "work_mode": (_scalar("work_mode", {"remote", "hybrid", "onsite"}) or "").lower() or None,
        "salary": _scalar("salary"),
        # The three the pre-flight form asks for and most people cannot answer
        # cold. Without them a conversation could fill only two of the modal's five
        # editable rows, which is not "tell Myro what you want" — it is a filter
        # tweak wearing that label.
        "deal_breakers": _titles("deal_breakers"),
        "career_goal": _scalar("career_goal"),
        "superpower": _scalar("superpower"),
        # A SECOND SEARCH, not a second way of saying the first. 88 of 106 users
        # with a target set exactly one role title, and most of the 18 who set
        # more said one intent three ways — so the default here is None and the
        # prompt says "when in doubt it is one search". Proposed only; a track
        # is never created because somebody typed a sentence.
        "second_search": _second_search(diff.get("second_search")),
    }
    # A diff with nothing actionable is not a diff.
    if not any(coerced.values()):
        return None
    return coerced


def _second_search(raw: Any) -> dict[str, Any] | None:
    """`{label, role_titles}` or nothing.

    A track is the user's own words, never a taxonomy key: 40 hand-verified
    matches for one candidate spread across 31 distinct `role_family` values,
    only 11 of them in the eight a human would call consulting or marketing. So
    this carries a label and titles and nothing derived.
    """
    if not isinstance(raw, dict):
        return None
    label = str(raw.get("label") or "").strip()
    titles = raw.get("role_titles")
    titles = [s.strip() for s in titles if isinstance(s, str) and s.strip()][:MAX_TARGET_ROLES] if isinstance(titles, list) else []
    if not label or not titles:
        return None
    return {"label": label[:80], "role_titles": titles}
