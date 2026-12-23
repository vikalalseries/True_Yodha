"""Title Filter — career-ops' `title_filter` per direction (#75 T1).

A pure domain module plus one judgment-lane drafter and background handler:

- **Three phrase lists:** `positive` (at least one must match the title),
  `negative` (zero may match), `seniority_boost` (orders survivors; admits
  nothing on its own).
- **Decision 3 & 8:** One judge call drafts the filter when a direction is set
  or changed (and a forward pass drafts it for returning directions that have
  none — never backfilled). Multi-word phrases outweigh single words
  ("partner manager" > "manager").
- **Decision 4:** Saved-job titles never enter search words directly; they may
  inform the judge draft as examples (ignoring employer codes, cities, and
  outliers).
- **Decision 7 (Shivam, 2026-12-13: NO):** The person's current employer is NOT
  auto-excluded by default; they may add it manually as an exclude chip.
- **Cost per direction change:** ~450 input + ~220 output tokens (~670 total)
  on the judgment lane: $0.00 on free tiers (gpt-oss-120b / llama-3.3-70b),
  ~$0.0002 (~₹0.017) on paid fallback (gpt-4o-mini).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.services import background, deal_breakers, direction
from app.services.llm_provider import LLMProvider, LLMProviderError

logger = logging.getLogger(__name__)

FilterSource = Literal["judge", "user", "fallback"]
FilterStatus = Literal["ready", "drafting", "none"]

MAX_POSITIVE_PHRASES = 40
MAX_NEGATIVE_PHRASES = 40
MAX_BOOST_PHRASES = 15
MIN_PHRASE_CHARS = 2
MAX_PHRASE_CHARS = 60

#: Claim window for background drafting so repeated reads do not double-enqueue.
_DRAFT_CLAIM_SECONDS = 15 * 60

#: Estimated token footprint of one judge draft call (measured for cost reporting).
ESTIMATED_DRAFT_INPUT_TOKENS = 450
ESTIMATED_DRAFT_OUTPUT_TOKENS = 220

_SENIOR_LEVELS = frozenset({"senior", "lead", "executive"})
_JUNIOR_NEGATIVES = ("intern", "internship", "trainee", "fresher", "apprentice")
_SENIOR_BOOSTS = ("senior", "staff", "principal", "lead", "head", "director", "vp")
_MID_BOOSTS = ("manager", "lead", "senior", "associate manager", "senior consultant")
_ENTRY_BOOSTS = ("associate", "junior", "analyst", "graduate", "entry")
_INTERN_BOOSTS = ("intern", "internship", "trainee")
_MID_DISALLOWED_BOOSTS = frozenset({
    "principal", "staff", "director", "vp", "vice president", "head",
    "head of", "chief", "executive", "partner", "managing director",
})
_ENTRY_DISALLOWED_BOOSTS = _MID_DISALLOWED_BOOSTS | frozenset({"senior", "sr", "lead", "manager"})

_NON_ALNUM_EDGES = re.compile(r"[^a-z0-9+#./&-]+")
_SHORT_ALNUM = re.compile(r"^[a-z0-9]{2,3}$")
#: Bare title/level/broad-domain single words with high corpus cardinality —
#: never allowed as 1-word positive stems, or `public.title_scan` matches tens
#: of thousands of rows and blows Postgres Micro's statement timeout (57014).
_GENERIC_SINGLE_WORDS = frozenset({
    "manager", "lead", "leader", "head", "director", "vp", "president", "chief",
    "officer", "executive", "specialist", "consultant", "coordinator", "associate",
    "assistant", "senior", "junior", "staff", "principal", "intern", "internship",
    "trainee", "fresher", "entry", "level", "role", "job", "team", "member",
    "generalist", "professional", "representative", "advisor", "partner",
    "analyst", "engineer", "developer", "architect", "designer", "administrator",
    "business", "product", "analysis", "operations", "solutions", "services",
    "management", "technology", "support", "client", "customer", "project",
    "program", "enterprise", "global", "regional", "corporate", "commercial",
    "delivery", "development", "research", "consulting", "strategy", "growth",
    "marketing", "sales", "digital", "data", "finance", "brand", "analytics",
    "systems", "platform", "engineering", "software", "cloud", "network",
    "security",
})


def normalize_phrases(raw: Any, *, cap: int = MAX_POSITIVE_PHRASES) -> tuple[str, ...]:
    """Clean, deduplicate case-insensitively, drop blanks/single-char noise."""
    if not isinstance(raw, (list, tuple)):
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if item is None:
            continue
        cleaned = " ".join(str(item).strip().split())
        if len(cleaned) < MIN_PHRASE_CHARS or len(cleaned) > MAX_PHRASE_CHARS:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
        if len(out) >= cap:
            break
    return tuple(out)


def phrase_weight(phrase: str) -> float:
    """Multi-word phrases outweigh single words (Decision 8).

    "partner manager" (2.5) > "manager" (1.0); "technical account manager" (3.5)
    outweighs a two-word phrase. Pure function shared by Python scoring and the
    T3 replay harness.
    """
    words = [w for w in phrase.strip().split() if w]
    if len(words) >= 3:
        return 3.5
    if len(words) == 2:
        return 2.5
    return 1.0


def phrase_in_title(phrase: str, lowered_title: str) -> bool:
    """Case-insensitive phrase match against a lowercased title.

    Short 2–3 character alphanumeric tokens ("ai", "ml", "vp", "hr") require
    token boundaries so "ai" never matches "retail" or "maintenance". Longer
    phrases and symbol tokens ("c++", ".net") match as case-insensitive
    substrings, matching career-ops `title_filter` semantics.
    """
    needle = " ".join(phrase.strip().lower().split())
    if len(needle) < MIN_PHRASE_CHARS or not lowered_title:
        return False
    if _SHORT_ALNUM.match(needle):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", lowered_title))
    return needle in lowered_title


@dataclass(frozen=True)
class TitleFilter:
    positive: tuple[str, ...]
    negative: tuple[str, ...] = ()
    seniority_boost: tuple[str, ...] = ()
    direction_hash: str = ""
    source: FilterSource = "fallback"
    model: str | None = None

    @property
    def filter_hash(self) -> str:
        """Deterministic key over the active phrases. Changes whenever any chip
        moves, so cached piles and cursors invalidate cleanly."""
        payload = json.dumps(
            {
                "p": [s.casefold() for s in self.positive],
                "n": [s.casefold() for s in self.negative],
                "b": [s.casefold() for s in self.seniority_boost],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def score_title(self, title: str) -> tuple[bool, float, bool]:
        """Evaluate one job title: `(passed, weighted_positive_score, has_boost)`.

        A title passes iff >= 1 `positive` phrase matches AND 0 `negative`
        phrases match. `seniority_boost` never admits a title on its own.
        """
        lowered = " ".join((title or "").strip().lower().split())
        if not lowered or not self.positive:
            return False, 0.0, False
        for neg in self.negative:
            if phrase_in_title(neg, lowered):
                return False, 0.0, False
        score = 0.0
        for pos in self.positive:
            if phrase_in_title(pos, lowered):
                score += phrase_weight(pos)
        if score <= 0.0:
            return False, 0.0, False
        boosted = any(phrase_in_title(b, lowered) for b in self.seniority_boost)
        return True, score, boosted

    def matches(self, title: str) -> bool:
        passed, _score, _boosted = self.score_title(title)
        return passed

    def to_dict(self, *, status: FilterStatus = "ready", track_id: int | None = None) -> dict[str, Any]:
        return {
            "track_id": track_id,
            "positive": list(self.positive),
            "negative": list(self.negative),
            "seniority_boost": list(self.seniority_boost),
            "direction_hash": self.direction_hash,
            "filter_hash": self.filter_hash,
            "source": self.source,
            "model": self.model,
            "status": status,
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "TitleFilter":
        source_raw = str(row.get("source") or "judge")
        source: FilterSource = source_raw if source_raw in ("judge", "user", "fallback") else "judge"
        return cls(
            positive=normalize_phrases(row.get("positive") or [], cap=MAX_POSITIVE_PHRASES),
            negative=normalize_phrases(row.get("negative") or [], cap=MAX_NEGATIVE_PHRASES),
            seniority_boost=normalize_phrases(row.get("seniority_boost") or [], cap=MAX_BOOST_PHRASES),
            direction_hash=str(row.get("direction_hash") or ""),
            source=source,
            model=row.get("model"),
        )


def direction_hash(
    profile: dict[str, Any],
    *,
    track_titles: list[str] | None = None,
) -> str:
    """Stable hash of the direction inputs that shape a Title Filter."""
    aim = direction.of(profile)
    titles = (
        [t.strip().casefold() for t in track_titles if str(t or "").strip()]
        if track_titles is not None
        else [t.casefold() for t in aim.titles]
    )
    families = [] if track_titles is not None else [f.casefold() for f in aim.families]
    wont_take = sorted(
        line.casefold() for line in deal_breakers.read(profile).wont_take
    )
    payload = json.dumps(
        {
            "titles": sorted(set(titles)),
            "families": sorted(set(families)),
            "level": aim.level or "",
            "wont_take": wont_take,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_COMPOUND_SPLIT = re.compile(r"\s*(?:/|&|,|\band\b)\s*", re.IGNORECASE)


def _expand_fallback_phrases(raw: list[str]) -> list[str]:
    """Turn raw direction titles or compound taxonomy families into searchable phrases."""
    out: list[str] = []
    for item in raw:
        cleaned = " ".join(str(item or "").strip().split())
        if not cleaned:
            continue
        parts = [p.strip() for p in _COMPOUND_SPLIT.split(cleaned) if len(p.strip()) >= MIN_PHRASE_CHARS]
        if len(parts) > 1:
            out.extend(parts)
        else:
            out.append(cleaned)
    return out


def fallback_for(
    profile: dict[str, Any],
    *,
    track_titles: list[str] | None = None,
) -> TitleFilter:
    """Deterministic baseline filter when the judge draft hasn't landed yet."""
    aim = direction.of(profile)
    raw_pos = list(track_titles) if track_titles is not None else list(aim.titles or _expand_fallback_phrases(list(aim.families)))
    positive = normalize_phrases(raw_pos, cap=MAX_POSITIVE_PHRASES)
    level = aim.level
    if level in _SENIOR_LEVELS:
        negative = _JUNIOR_NEGATIVES
        boost = _SENIOR_BOOSTS
    elif level == "mid":
        negative = ("intern", "internship", "trainee")
        boost = _MID_BOOSTS
    elif level == "entry":
        negative = ()
        boost = _ENTRY_BOOSTS
    elif level == "intern":
        negative = ("director", "vp", "principal", "head of")
        boost = _INTERN_BOOSTS
    else:
        negative = ()
        boost = ()
    return TitleFilter(
        positive=positive,
        negative=negative,
        seniority_boost=boost,
        direction_hash=direction_hash(profile, track_titles=track_titles),
        source="fallback",
        model=None,
    )


def sanitize_user_filter(
    profile: dict[str, Any],
    *,
    positive: list[str],
    negative: list[str],
    seniority_boost: list[str],
    track_titles: list[str] | None = None,
) -> TitleFilter:
    """Validate and normalize a user's chip edits (`source = 'user'`)."""
    pos = normalize_phrases(positive, cap=MAX_POSITIVE_PHRASES)
    pos_keys = {p.casefold() for p in pos}
    neg = tuple(
        n for n in normalize_phrases(negative, cap=MAX_NEGATIVE_PHRASES)
        if n.casefold() not in pos_keys
    )
    boost = normalize_phrases(seniority_boost, cap=MAX_BOOST_PHRASES)
    return TitleFilter(
        positive=pos,
        negative=neg,
        seniority_boost=boost,
        direction_hash=direction_hash(profile, track_titles=track_titles),
        source="user",
        model=None,
    )


# ── One judge call ───────────────────────────────────────────────────────────

_SYSTEM_PROMPT = """You write a job-title filter for a job seeker's target direction.

Return STRICT JSON with exactly four string arrays:
{
  "positive_phrases": [...],
  "positive_stems": [...],
  "negative": [...],
  "seniority_boost": [...]
}

Rules:
1. `positive_phrases` (10–18 concise 2-word role phrases; rarely 3 words and NEVER 4+ words):
   - Core role titles employers actually post (e.g. "partner manager", "account executive", "gtm strategy", "customer success", "product manager", "data analyst", "solutions architect", "brand manager", "supply chain", "software engineer", "financial analyst", "human resources").
   - Cover realistic synonyms and adjacent titles across BOTH target role titles and target role families.
   - NEVER prefix phrases with seniority words ("senior", "lead", "principal", "staff", "associate", "junior", "head of", "director of") — seniority belongs ONLY in `seniority_boost`.
   - NEVER include company names, requisition codes (like "USI-EH27"), city names, or "/" / "&" taxonomy strings.
2. `positive_stems` (0–4 specific single-word niche stems ONLY):
   - Narrow, low-noise words that catch non-standard ATS titles (e.g. "gtm", "revops", "pre-sales", "partnerships", "alliances", "procurement", "devops", "frontend", "backend", "fullstack", "accounting", "recruiting", "ux", "clinical", "pharma", "embedded", "cybersecurity").
   - NEVER put generic role nouns ("manager", "lead", "analyst", "engineer", "consultant", "specialist", "director") OR high-volume broad domain words ("business", "product", "analysis", "consulting", "strategy", "marketing", "sales", "growth", "brand", "operations", "management", "data", "digital", "finance", "services", "solutions") here — express those as 2-word phrases in `positive_phrases` instead.
3. `negative` (5–18 phrases):
   - Off-direction title phrases that commonly collide with your positives (e.g. "software engineer", "python", "devops", "recruiter", "nurse", "intern", "trainee").
   - Use crisp single-word exclusions for won't-take domains when they do not collide with any positive phrase (e.g. "tax", "audit", "forensic", "sap", "servicenow", "branch" — NOT overly narrow 2-word phrases like "tax consulting" that miss "Tax Manager").
   - NEVER include a word that is a substring of any of your own `positive_phrases` or `positive_stems` (e.g. never put "engineer" in `negative` if "solutions engineer" is positive; write "software engineer" instead).
   - Honour any won't-take lines and exclude clearly off-band levels (e.g. "intern", "trainee" for mid/senior; "director", "vp", "principal" for entry/intern).
   - NEVER add the candidate's current employer to `negative` (the user decides employer exclusions manually).
4. `seniority_boost` (0–8 phrases):
   - Match their stated target seniority strictly:
     - `mid`: e.g. "manager", "lead", "senior consultant", "associate manager", "assistant manager", "senior associate" (NEVER "principal", "staff", "director", or "vp").
     - `senior` / `lead` / `executive`: e.g. "senior", "lead", "principal", "staff", "head", "director", "vp".
     - `entry`: e.g. "associate", "junior", "analyst", "graduate" (or empty).
     - `intern`: e.g. "intern", "internship", "trainee".
5. If saved-job examples are provided, treat them ONLY as clues to role types the user likes. Strip out any employer codes, cities, requisition IDs, or obvious one-off outliers.
6. Output ONLY the JSON object, no markdown fences or commentary."""


def _build_draft_messages(
    profile: dict[str, Any],
    *,
    saved_titles: list[str] | None = None,
    track_titles: list[str] | None = None,
) -> list[dict[str, str]]:
    aim = direction.of(profile)
    titles = list(track_titles) if track_titles is not None else list(aim.titles)
    families = [] if track_titles is not None else list(aim.families)
    lines = [
        f"Target role titles: {', '.join(titles) if titles else 'none'}",
    ]
    if families:
        lines.append(f"Target role families: {', '.join(families)}")
    if aim.level:
        lines.append(f"Target seniority: {aim.level}")
    years = profile.get("years_experience")
    if years is not None:
        lines.append(f"Years of experience: {years}")
    wont_take = deal_breakers.read(profile).wont_take
    if wont_take:
        lines.append(f"Won't take: {'; '.join(wont_take)}")
    known = [str(f).strip() for f in (profile.get("known_facts") or []) if str(f).strip()][:5]
    if known:
        lines.append("Remembered direction notes:")
        lines.extend(f"- {fact}" for fact in known)
    examples = [str(t).strip() for t in (saved_titles or []) if str(t).strip()][:15]
    if examples:
        lines.append("Saved-job examples (extract clean role patterns only; ignore codes, cities, outliers):")
        lines.extend(f"- {title}" for title in examples)
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


async def draft_with_judge(
    profile: dict[str, Any],
    *,
    saved_titles: list[str] | None = None,
    track_titles: list[str] | None = None,
    provider: LLMProvider | None = None,
) -> TitleFilter:
    """Draft a TitleFilter in ONE judgment-lane call. Falls back cleanly on error."""
    from app.services.llm_provider import get_judgment_provider

    base = fallback_for(profile, track_titles=track_titles)
    if not base.positive:
        return base
    llm = provider or get_judgment_provider()
    messages = _build_draft_messages(profile, saved_titles=saved_titles, track_titles=track_titles)
    try:
        raw = await llm.complete(messages, temperature=0.1, max_tokens=900)
    except LLMProviderError as exc:
        logger.warning("metric title_filter.judge_unavailable reason=%s", exc.__class__.__name__)
        return base
    parsed = _parse_json_object(raw)
    if not parsed:
        logger.warning("metric title_filter.judge_malformed")
        return base

    raw_phrases = [
        p
        for p in (list(parsed.get("positive_phrases") or []) + list(parsed.get("positive") or []))
        if str(p or "").strip().casefold() not in _GENERIC_SINGLE_WORDS
    ]
    raw_stems = [
        s
        for s in (parsed.get("positive_stems") or [])
        if str(s or "").strip().casefold() not in _GENERIC_SINGLE_WORDS
    ][:6]
    positive = normalize_phrases(raw_phrases + raw_stems, cap=MAX_POSITIVE_PHRASES)
    if not positive:
        positive = base.positive
    pos_lower = [p.lower() for p in positive]
    raw_negatives = list(parsed.get("negative") or [])
    if base.negative and not any(
        str(n or "").strip().casefold() in {b.casefold() for b in base.negative}
        for n in raw_negatives
    ):
        raw_negatives.extend(base.negative)
    negative = tuple(
        n
        for n in normalize_phrases(raw_negatives, cap=MAX_NEGATIVE_PHRASES)
        if not any(phrase_in_title(n, pl) for pl in pos_lower)
    )
    level = direction.of(profile).level
    raw_boost = normalize_phrases(parsed.get("seniority_boost") or [], cap=MAX_BOOST_PHRASES)
    if level == "mid":
        boost = tuple(b for b in raw_boost if b.casefold() not in _MID_DISALLOWED_BOOSTS) or base.seniority_boost
    elif level == "entry":
        boost = tuple(b for b in raw_boost if b.casefold() not in _ENTRY_DISALLOWED_BOOSTS)
    else:
        boost = raw_boost
    model_name = getattr(llm, "last_model", None) or getattr(llm, "model", None)
    return TitleFilter(
        positive=positive,
        negative=negative,
        seniority_boost=boost,
        direction_hash=base.direction_hash,
        source="judge",
        model=str(model_name) if model_name else None,
    )


# ── Read + background wiring ─────────────────────────────────────────────────

def resolve_for_user(
    repo: Any,
    user_id: str,
    profile: dict[str, Any],
    *,
    track_id: int | None = None,
    track_titles: list[str] | None = None,
) -> tuple[TitleFilter, FilterStatus]:
    """Read-only lookup: stored filter or deterministic fallback. Zero LLM calls."""
    aim = direction.of(profile)
    has_target = bool(track_titles) if track_titles is not None else aim.is_set
    if not has_target:
        return TitleFilter(positive=(), direction_hash="", source="fallback"), "none"

    expected_hash = direction_hash(profile, track_titles=track_titles)
    row = repo.get(user_id, track_id=track_id) if hasattr(repo, "get") else None
    if row:
        stored = TitleFilter.from_row(row)
        if stored.positive and (stored.source == "user" or stored.direction_hash == expected_hash):
            return stored, "ready"
        # Stale judge draft after direction change: return fallback while new draft lands.
        return fallback_for(profile, track_titles=track_titles), "drafting"
    return fallback_for(profile, track_titles=track_titles), "drafting"


def enqueue_draft(
    user_id: str,
    *,
    track_id: int | None = None,
    force: bool = False,
    dir_hash: str | None = None,
) -> bool:
    """Queue one background judge draft on the fast lane. Never runs on HTTP read."""
    claim_key = f"title_filter:draft:{user_id}:{track_id or 0}:{dir_hash or 'any'}"
    if not force and not background.claim(claim_key, _DRAFT_CLAIM_SECONDS):
        return False
    background.enqueue(
        background.LANE_FAST,
        "draft_title_filter",
        payload={"user_id": user_id, "track_id": track_id, "force": force},
    )
    return True


async def run_draft(
    db: Any,
    user_id: str,
    *,
    track_id: int | None = None,
    force: bool = False,
    provider: LLMProvider | None = None,
) -> TitleFilter | None:
    """Worker body: checks currency, drafts with one judge call, persists."""
    from app.repositories.job_tracks import JobTracksRepository
    from app.repositories.jobs import JobsRepository
    from app.repositories.title_filters import TitleFiltersRepository
    from app.services.matching import targeting

    jobs_repo = JobsRepository(db, db)
    profile = targeting.for_currency(jobs_repo, user_id).ranking_profile()
    track_titles: list[str] | None = None
    if track_id is not None:
        track = JobTracksRepository(db).get(user_id, track_id)
        if not track:
            return None
        track_titles = list(track.get("role_titles") or [])
    elif not direction.of(profile).is_set:
        return None

    expected_hash = direction_hash(profile, track_titles=track_titles)
    tf_repo = TitleFiltersRepository(db)
    existing = tf_repo.get(user_id, track_id=track_id)
    if existing and not force:
        stored = TitleFilter.from_row(existing)
        if stored.positive and (stored.source == "user" or stored.direction_hash == expected_hash):
            return stored

    saved_titles = tf_repo.saved_job_titles(user_id, limit=20)
    drafted = await draft_with_judge(
        profile,
        saved_titles=saved_titles,
        track_titles=track_titles,
        provider=provider,
    )
    if not drafted.positive:
        return None
    tf_repo.upsert(
        user_id,
        direction_hash=drafted.direction_hash,
        positive=list(drafted.positive),
        negative=list(drafted.negative),
        seniority_boost=list(drafted.seniority_boost),
        source=drafted.source,
        model=drafted.model,
        track_id=track_id,
    )
    from app.services.matching import pile

    pile.invalidate(db, user_id, track_id=track_id)
    logger.info(
        "metric title_filter.drafted user=%s track=%s source=%s pos=%d neg=%d boost=%d",
        user_id, track_id or 0, drafted.source,
        len(drafted.positive), len(drafted.negative), len(drafted.seniority_boost),
    )
    return drafted


@background.handler("draft_title_filter")
async def _draft_title_filter_handler(payload: dict[str, Any], allow_retry: bool) -> None:  # noqa: ARG001
    from app.database import get_supabase_admin

    user_id = str(payload["user_id"])
    raw_track = payload.get("track_id")
    track_id = int(raw_track) if raw_track is not None else None
    force = bool(payload.get("force"))
    await run_draft(get_supabase_admin(), user_id, track_id=track_id, force=force)
