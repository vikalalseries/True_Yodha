from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.services import reader_voice
from app.services.matching import fit_bar

# Single source of type truth for the matcher's seniority verdict. Declared once
# here and reused by the matcher's Credibility output, the MatchEval read model,
# and JobMatchResponse — so the write side and read side can never disagree about
# the field's type again (the bool/str drift that 500'd the dashboard).
SeniorityCompat = Literal["compatible", "incompatible", "unknown"]

# Single source of type truth for the Match Verdict — "how good is this match for
# this user, and what should they do about it" — computed once, read identically by
# every surface (card number, next-step best-job, /market rail) and by ordering.
# strong    → a credible recommendation worth tailoring + applying to now
# worth_it  → a decent match; apply, but not the headline pick
# stretch   → closest real jobs the user is early for; honest, paired with the moves
#             that would lift them to strong (never a dead empty state)
# checking  → provisional: the async brain hasn't run yet, number is overlap-only
MatchVerdict = Literal["strong", "worth_it", "stretch", "checking"]

#: Where a pay band came from: printed on the posting, or placed by the brain
#: from company and competitor bands (`deal_breakers`, prompt v4).
CtcBasis = Literal["stated", "estimated"]

# The verdict words read the judge's lines from `fit_bar` (Strong from the
# qualified line, Worth it from WORTH_IT). The overlap floor is the hard
# guarantee behind "cannot read strong with 2/8 skills even if the brain is
# generous" — the number is the brain's holistic view, the verdict word is gated
# by real skill coverage.
_VERDICT_STRONG_OVERLAP_FLOOR = 40.0
_STRONG_RECOMMENDATIONS = frozenset({"apply", "negotiate"})


class SkillGapItem(BaseModel):
    skill: str
    is_primary: bool
    user_level: int          # 0 = user doesn't have this skill
    required_level: int      # from job_skills.required_level; fallback: primary→4, secondary→2
    missing: bool


class SkillGapResponse(BaseModel):
    job_id: str
    job_title: str
    company: str | None
    skills: list[SkillGapItem]
    gap_pct: int            # % of required skills the user is missing
    total_required: int
    missing_count: int


class UserSkillDemandItem(BaseModel):
    skill: str
    display_name: str
    current_level: int
    proficiency_title: str
    target_level: int | None = None
    needs_upgrade: bool
    job_count_30d: int
    weighted_demand: int
    # Percentile band of weighted_demand across the user's set. Single source of
    # truth for the demand badge. very_high | high | moderate | low | none.
    demand_band: str = "none"


class UserSkillDemandResponse(BaseModel):
    skills: list[UserSkillDemandItem]
    total: int


class MatchEval(BaseModel):
    """Typed view of the `user_job_matches` eval columns — the matcher's output
    (deterministic overlap + credibility + the LLM 5-axis eval).

    This is the read seam for a persisted match row: the repository parses raw
    Supabase dicts into this model, so `to_job_match` receives a typed, validated
    shape instead of re-guessing each field's type with `.get()`. Tolerant by
    design — every field optional, unknown columns ignored — so a new persisted
    column never 500s the read; a *type* mismatch on a known field fails here, at
    one clear seam, with a test surface, rather than at the per-user response gate.
    """

    model_config = ConfigDict(extra="ignore")

    overlap_score: float = 0
    #: Which of the user's searches found this row — NULL is track 1, the
    #: profile. Read-only here; `llm_ranker` is the only writer.
    track_id: int | None = None
    llm_rank: int | None = None
    llm_explanation: str | None = None
    matched_skills: list[str] = []
    missing_skills: list[str] = []  # required skills the user lacks (T3-1 gap chips)
    is_recommended: bool = False
    baseline_version_id: int | None = None
    target_context_hash: str | None = None
    seniority_compatibility: SeniorityCompat | None = None
    overall_score: float | None = None
    fit_score: int | None = None
    criteria: list[dict[str, Any]] | None = None
    grade: str | None = None
    recommendation: str | None = None
    application_angle: str | None = None
    summary: str | None = None
    role_fit: float | None = None
    comp_fit: float | None = None
    growth_fit: float | None = None
    culture_fit: float | None = None
    risk_score: float | None = None
    strengths: list[str] = []
    concerns: list[str] = []
    archetype: str | None = None
    legitimacy_tier: str | None = None      # high_confidence | caution | suspicious
    legitimacy_reason: str | None = None
    # Career Ops strategy block (6-block eval) — per-candidate positioning
    level_strategy: str | None = None       # level fit + how to play it
    personalization: str | None = None      # how THIS candidate tailors their application
    star_pointers: list[str] = []           # the candidate's own STAR stories to cite (no-fab)
    #: The one line written TO the reader (second person, reader_voice-checked).
    #: NULL until the row is rated under the v2 prompt. The card shows no line.
    pick_reason: str | None = None
    #: Pay band, INR lakhs per annum. NULL on rows rated before prompt v4.
    ctc_low_lpa: float | None = None
    ctc_high_lpa: float | None = None
    ctc_basis: CtcBasis | None = None

    # ── Match Verdict ─────────────────────────────────────────────────────────
    # The whole "how good is this, what should they do" decision, behind tiny
    # reads. Callers (to_job_match, to_feed_card, recommendations, every
    # frontend surface via the response) never re-derive it — this is the
    # single place the fusion lives.
    def _score_row(self) -> dict[str, Any]:
        return {"fit_score": self.fit_score, "overall_score": self.overall_score}

    @property
    def fit_value(self) -> int | None:
        """Whole-number judged fit (0–100), reading v6 `fit_score` first and
        falling back to stored `overall_score` through `fit_bar`."""
        return fit_bar.fit(self._score_row())

    @property
    def match_score(self) -> int:
        """The ONE fit number, 0–100. The brain's holistic score (`fit_score`
        on v6, `overall_score` on v5) is the spine — so a job with high raw
        skill overlap but a weak brain eval reads *low*, fixing the old '82%
        shouts but it's a bad match'. Before the brain runs the number is
        overlap-only, provisional (verdict == 'checking'), and upgrades in
        place when the brain lands."""
        judged = self.fit_value
        if judged is None:
            return round(max(0.0, min(100.0, self.overlap_score)))
        return judged

    @property
    def verdict(self) -> MatchVerdict:
        """The verdict word. 'strong' is gated by the credibility signals AND a
        real skill-overlap floor — the number can be generous, the word cannot.

        'strong' is earned by the eval itself (the brain says apply, the seniority
        is compatible, real overlap) — NOT by `is_recommended`. That flag only marks
        the weekly top-3 promotion; tying 'strong' to it would mean the market feed
        (whose warmed picks persist is_recommended=False so they don't flood the
        dashboard) could never show a genuine strong match. The four floors below
        keep 'strong' rare on their own."""
        score_row = self._score_row()
        if fit_bar.fit(score_row) is None:
            return "checking"
        rec = (self.recommendation or "").strip().lower()
        if (
            fit_bar.qualified(score_row)
            and rec in _STRONG_RECOMMENDATIONS
            and self.seniority_compatibility == "compatible"
            and self.overlap_score >= _VERDICT_STRONG_OVERLAP_FLOOR
        ):
            return "strong"
        if (
            fit_bar.at_least(score_row, fit_bar.WORTH_IT)
            and self.seniority_compatibility != "incompatible"
        ):
            return "worth_it"
        return "stretch"

    @property
    def is_strong(self) -> bool:
        """Replaces the frontend `isCredibleRecommendation` filter — the one
        boolean a surface reads to ask 'is this a headline-worthy match?'."""
        return self.verdict == "strong"

    @property
    def reader_narrative(self) -> str | None:
        """The ONE reader-facing explanation of why this role fits (ADR-0024).

        Prefers `pick_reason` (written TO the reader in second person). Falls
        back to `summary` ONLY when `summary` itself passes `reader_voice` —
        never leaking 3rd-person evaluator prose ('the candidate', 'they') onto
        any user-facing card or drawer.
        """
        for raw in (self.pick_reason, self.summary):
            text = (raw or "").strip()
            if text and reader_voice.is_clean(text):
                return text
        return None

    def criterion_score(self, key: str) -> int | None:
        """Read a v6 criterion's 0–100 score (`role`, `must_haves`, `level`,
        `growth`) when present on `criteria`."""
        for item in self.criteria or []:
            if isinstance(item, dict) and item.get("key") == key:
                val = item.get("score")
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    return max(0, min(100, round(float(val))))
        return None


class JobMatchResponse(BaseModel):
    id: int                             # user_job_matches.id
    job_id: str
    #: Which search found it. NULL = track 1 = the profile, which is every match
    #: for the 83% of users with one search.
    track_id: int | None = None
    title: str
    company: str | None
    location: str | None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    location_quality: str | None = None
    locations: list[str] = []
    industry: str | None = None
    remote: bool
    overlap_score: float                # 0–100 (deterministic skill overlap)
    # Match Verdict — the single "how good / what to do" decision every surface
    # reads. Derived server-side from the eval (see MatchEval), never in the client.
    match_score: int = 0                # 0–100 — THE fit number (brain-spined, overlap-gated)
    verdict: MatchVerdict = "checking"  # strong | worth_it | stretch | checking
    is_strong: bool = False             # verdict == strong (was frontend isCredibleRecommendation)
    llm_rank: int | None                # rank within this week's batch
    llm_explanation: str | None         # back-compat: mirrors `summary`
    batch_week: date                    # Monday this match was generated
    source_url: str | None
    matched_skills: list[str] = []
    missing_skills: list[str] = []    # required skills the user lacks (T3-1 gap chips)
    job_summary: str | None = None    # LLM-enriched ≤100-word clean prose (card body)
    # Bounded to MATCH_JD_SNIPPET_CHARS, NOT the full JD. Averaged 3,734 chars
    # and was 59.8% of this endpoint's entire payload (56KB of 93KB for 15
    # matches), while every consumer but one truncates it anyway — the card
    # snippet to 200 chars, mobile to 260. `job_description_truncated` tells the
    # one full-text consumer (desktop's JdPanel) to fetch the rest from
    # GET /jobs/{job_id}/description.
    job_description: str | None = None
    job_description_truncated: bool = False
    #: The company published only a title, so the verdict was read off it
    #: (`llm_ranker.TITLE_ONLY_JD`). False once a description lands.
    title_only: bool = False
    # Scraper structured chip columns (backlog #22) — NULL when a provider omits them
    date_posted: str | None = None
    seniority_level: str | None = None
    work_mode: str | None = None
    min_years_experience: int | None = None
    max_years_experience: int | None = None
    # Listing time: from `ListingTime.card()`, never defaulted. A default of
    # False was a builder that forgot saying "confirmed open".
    first_seen: str | None
    last_seen_at: str | None
    is_stale: bool
    is_active: bool = True
    # Matching Brain (Career Ops eval) — null until the LLM stage runs
    overall_score: float | None = None  # 0.0–5.0
    fit_score: int | None = None        # 0–100 (v6 criteria score, null on v5 rows)
    grade: str | None = None            # A+|A|A-|B+|B|B-|C+|C|C-|D|F
    recommendation: str | None = None   # Apply|Negotiate|Skip
    application_angle: str | None = None
    summary: str | None = None          # reader_voice-clean narrative (mirrors pick_reason)
    pick_reason: str | None = None      # the ONE reader-facing why-you-fit narrative (ADR-0024)
    role_fit: float | None = None       # 0.0–5.0
    comp_fit: float | None = None
    growth_fit: float | None = None
    culture_fit: float | None = None
    risk_score: float | None = None     # HIGHER = riskier
    strengths: list[str] = []
    concerns: list[str] = []
    archetype: str | None = None                 # Career Ops Block A — role archetype
    legitimacy_tier: str | None = None           # Block G — high_confidence|caution|suspicious
    legitimacy_reason: str | None = None
    level_strategy: str | None = None            # 6-block — level fit + how to play it
    personalization: str | None = None           # 6-block — per-candidate application tailoring
    star_pointers: list[str] = []                # 6-block — candidate's own STAR stories to cite
    ctc_low_lpa: float | None = None             # pay band, INR LPA (deal_breakers)
    ctc_high_lpa: float | None = None
    ctc_basis: CtcBasis | None = None
    is_recommended: bool = False
    baseline_version_id: int | None = None
    target_context_hash: str | None = None
    seniority_compatibility: SeniorityCompat | None = None  # reuses the shared alias — cannot drift from MatchEval
    listing_venue: Literal["career_page", "myro"] | None = "career_page"
    employment_kind: Literal["full_time", "internship"] | None = "full_time"
    stipend_low_inr: int | None = None
    stipend_high_inr: int | None = None
    duration_months: int | None = None
    ppo: bool | None = None


class JobMatchesResponse(BaseModel):
    jobs: list[JobMatchResponse]
    batch_week: date        # Monday of the current week's batch
    total: int
    feed_updated_at: datetime | None = None    # newest ingested_at — when a row last arrived
    matches_computed_at: datetime | None = None  # when this user's matches were last computed
    new_jobs_count: int = 0  # genuinely-new live jobs (first_seen) inserted since this user last matched
    dismissed_job_ids: list[str] = []
    # Career-Ops vetting health (trust surface): vetted | overlap_only | computing
    # | failed | empty. overlap_only/failed drive the honest "not AI-vetted — retry"
    # banner. vetted_count/total let the UI flag exactly which cards are un-vetted.
    match_health: str = "empty"
    match_vetted_count: int = 0


class MatchRetryResponse(BaseModel):
    """Ack for the FREE re-vet after a failed / un-vetted match run."""
    accepted: bool
    match_health: str  # the health that justified (or refused) the retry


APPLICATION_STAGES = {"saved", "applied", "interviewing"}
APPLICATION_OUTCOMES = {"ghosted", "rejected", "offer"}
APPLICATION_STATUSES = APPLICATION_STAGES | APPLICATION_OUTCOMES


class ApplyIntentRequest(BaseModel):
    client_event_id: UUID
    surface: Literal[
        "dashboard",
        "market",
        "collections",
        "cv_playground",
        "cv_export",
        "mobile_jobs",
        "mobile_collections",
        "agent_pick",
        "internships",
        "other",
    ]
    destination_type: Literal["direct_role", "career_search", "hosted_role"]


class JobLivenessResponse(BaseModel):
    """Whether this listing is still live, checked at the moment of intent.

    ``unknown`` is a first-class answer, not a failure: an ATS that blocks or
    times out our check is no evidence the role is gone, and the surface must
    say "couldn't check" rather than imply either verdict.
    """
    job_id: str
    state: Literal["live", "closed", "unverified", "unknown"]
    checked_at: str | None = None
    verified_live_at: str | None = None
    from_cache: bool = False


class ApplicationStatusUpdate(BaseModel):
    status: str     # saved | applied | interviewing | ghosted | rejected | offer
    notes: str | None = None
    company_response: str | None = None
    followed_up: bool | None = None
    #: The door this answer came through (extension, apply prompt surface,
    #: tracker, prep, cv_export). Recorded once, on the first move to applied,
    #: as the `applied` core-loop step. None = a caller that never named one.
    surface: str | None = Field(default=None, max_length=40)


class ApplicationReviewRequest(BaseModel):
    star_rating: int            # 1–5
    last_stage: str             # one of APPLICATION_STAGES
    written_note: str | None = None


class ApplicationReviewResponse(BaseModel):
    id: str
    job_application_id: int
    company_name: str
    star_rating: int
    last_stage: str
    outcome: str
    written_note: str | None
    created_at: datetime


class CompanyReviewItem(BaseModel):
    star_rating: int
    last_stage: str
    outcome: str
    written_note: str | None
    created_at: datetime
    #: Public name of the person who wrote `written_note`. None when the review
    #: has no sentence, or the author has no ninja name. Never a user id.
    author_ninja_name: str | None = None


class CompanyPageResponse(BaseModel):
    company_name: str
    avg_star_rating: float | None
    review_count: int
    ghost_rate: float | None        # 0.0–1.0, None if no reviews
    stage_breakdown: dict[str, int]  # last_stage → count
    reviews: list[CompanyReviewItem]


class CompanyJobCardItem(BaseModel):
    job_id: str
    title: str
    location: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    primary_skills: list[str] = []
    openings: int = 1


class CompanyJobsResponse(BaseModel):
    company_name: str
    total: int
    role_total: int | None = None
    jobs: list[CompanyJobCardItem]
    page: int
    page_size: int
    has_next: bool


class RefreshTicketResponse(BaseModel):
    """POST /jobs/refresh — the search has started."""
    id: str
    state: Literal["queued", "computing", "done"]
    progress_label: str
    batch_week: date
    matches_written: int | None = None


class RefreshStateResponse(BaseModel):
    """GET /jobs/refresh/{ticket_id} — polled by frontend every ~1s."""
    ticket_id: str
    state: Literal["queued", "computing", "done", "failed"]
    progress_label: str
    batch_week: date
    matches_written: int | None = None
    outcome_kind: Literal["written", "cache_hit", "exhausted", "needs_onboarding"] | None = None
    error: str | None = None
    debug: dict[str, Any] | None = None


class CVBadge(BaseModel):
    """Summary of an application's Company CV Thread head — rendered on tracker cards.

    See CONTEXT.md ("Company CV Thread") for the canonical-CV rule.
    """
    version_id: int
    version_number: int
    kind: str
    polished: bool


class ApplicationResponse(BaseModel):
    id: int
    job_id: str
    title: str
    company: str | None
    job_description: str | None = None
    status: str
    source: str = "system_match"
    applied_at: datetime | None
    response_at: datetime | None
    checkin_sent_at: datetime | None
    followed_up_at: datetime | None = None
    closed_at: datetime | None = None
    offer_received_at: datetime | None = None
    notes: str | None
    #: The company's answer on an internship hosted on Myro, written by the
    #: person who posted it. Beside his own record; never his stage or Yes.
    employer_status: Literal["seen", "shortlisted", "passed"] | None = None
    created_at: datetime
    last_stage_changed_at: datetime | None = None  # Q7 — stale-clock signal
    # Persisted Career Ops fit for this tracked role. The global Next action uses
    # this durable value to choose the best saved role even before a feed cache warms.
    match_score: int | None = None
    #: They clicked Apply on this job and have not said whether they submitted.
    #: The Next chip asks first; Collections holds the question on the row.
    pending_apply: bool = False
    is_first_offer: bool = False                    # Q6 — set true on the first-ever offer per user (transient)
    interview_on: date | None = None
    cv_badge: CVBadge | None = None                 # CV3/CV4 — Company CV Thread head for this row's company
    #: Version of the CV tailored for THIS job, or None. `cv_badge` answers for the company.
    tailored_version: int | None = None
    # First-class card data: a tracked job (incl. extension-added) renders the
    # SAME FeedCard as a Myro match. These project the joined `jobs` row + the
    # CV-vs-job skill split so the dashboard card shows chips/location/meta
    # instead of an empty body. Populated by the list endpoint; default-empty
    # elsewhere (import/status responses don't drive the card — the list refetch does).
    skills: list[str] = []
    matched_skills: list[str] = []
    missing_skills: list[str] = []
    location: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    locations: list[str] = []
    job_summary: str | None = None
    source_url: str | None = None
    date_posted: str | None = None
    seniority_level: str | None = None
    work_mode: str | None = None
    # The corpus role bucket this job sits in. Carried so a surface that has
    # finished with one job can point at more of the same kind without a second
    # fetch — the "find similar" scope.
    role_domain: str | None = None
    min_years_experience: int | None = None
    max_years_experience: int | None = None
    coins_earned: int | None = None                    # +XP granted on this add (transient — only set by POST /import)
    xp_balance: int | None = None                   # wallet balance after the reward (transient)
    listing_venue: Literal["career_page", "myro"] | None = "career_page"
    employment_kind: Literal["full_time", "internship"] | None = "full_time"
    stipend_low_inr: int | None = None
    stipend_high_inr: int | None = None
    duration_months: int | None = None
    ppo: bool | None = None


class ApplicationInterviewUpdateRequest(BaseModel):
    interview_on: date | None = None


class JobPathTargetInput(BaseModel):
    skill: str
    is_primary: bool | None = None


class JobPathTargetsRequest(BaseModel):
    targets: list[JobPathTargetInput]


class JobPathSkillTarget(BaseModel):
    skill: str
    is_primary: bool
    selected_at: datetime | None = None
    proof_count: int = 0


class JobPathMilestoneUpdate(BaseModel):
    proof: str | None = None
    impact: str | None = None
    confidence: float | None = None
    completed: bool = True


class JobPathMilestoneResponse(BaseModel):
    id: str
    milestone_date: date
    skill: str
    is_primary: bool
    template_id: str | None = None
    title: str
    action: str
    proof_prompt: str | None = None
    impact_prompt: str | None = None
    proof: str | None = None
    impact: str | None = None
    confidence: float | None = None
    completed_at: datetime | None = None


class JobPathCVSummary(BaseModel):
    id: int | None = None
    confidence: dict
    snapshot_hash: str | None = None
    ai_polished: bool = False
    created_at: datetime | None = None


class JobPathResponse(BaseModel):
    job_id: str
    job_title: str
    company: str | None = None
    source_url: str | None = None
    listing_venue: str | None = None
    listing_confidence: str | None = None
    job_description: str | None = None
    location: str | None = None
    location_city: str | None = None
    location_mode: str | None = None
    readiness_pct: int
    readiness_tier: dict
    target_skills: list[JobPathSkillTarget]
    milestones: list[JobPathMilestoneResponse]
    today_milestone: JobPathMilestoneResponse | None = None
    cv: JobPathCVSummary | None = None
    follow_up: dict | None = None
    status: str
    applied_at: datetime | None = None


class SkillSuggestion(BaseModel):
    label: str
    taxonomy_key: str | None = None
    normalized_label: str | None = None
    skill_type: str | None = None
    confidence: float = 0.0


class EmergingSkillInput(BaseModel):
    label: str
    skill_type: str
    source: str = "user_added"


class JobImportPreviewRequest(BaseModel):
    source_url: str | None = None
    source_platform: str | None = None
    role_name: str
    company_name: str | None = None
    location: str | None = None
    job_description: str
    page_title: str | None = None
    capture_method: str = "visible_page"
    # Hybrid extraction backstop (extension): the client flags a weakly-sourced
    # field and forwards the page's JSON-LD so the server can fill/validate.
    needs_backstop: bool = False
    json_ld: dict[str, Any] | None = None


class JobImportPreviewResponse(BaseModel):
    role_name: str
    company_name: str | None = None
    location: str | None = None
    job_description: str
    primary_skills: list[SkillSuggestion]
    secondary_skills: list[SkillSuggestion]
    emerging_skills: list[SkillSuggestion]
    warnings: list[str] = []
    #: Provisional `match_score` (0-100): the overlap this job carries the moment
    #: it is saved, before the brain's verdict. None = no resolvable skills.
    match_score: int | None = None
    matched_skills: list[str] = []
    top_gaps: list[str] = []


class JobImportRequest(BaseModel):
    source_url: str | None = None
    source_platform: str | None = None
    role_name: str
    company_name: str | None = None
    location: str | None = None
    job_description: str
    primary_skills: list[str] = []
    secondary_skills: list[str] = []
    emerging_skills: list[EmergingSkillInput] = []
    capture_method: str = "visible_page"
    status: str = "saved"  # one of APPLICATION_STATUSES; manual web add sends "applied", extension defaults to saved
    # The pasted link was a live listing Myro holds (extract-url said so): save
    # that listing instead of minting an `ext_` copy of it.
    listing_job_id: str | None = None


class JobImportedDetailsUpdate(BaseModel):
    """User correction of a mis-parsed imported job's role/company."""
    title: str | None = None
    company: str | None = None


class JobImportedDetailsResponse(BaseModel):
    job_id: str
    job_title: str
    company: str | None = None


class JobUrlExtractRequest(BaseModel):
    """A public posting URL to fetch and parse into tracker fields."""
    url: str


class JobTextExtractRequest(BaseModel):
    """A job description the person pasted."""
    text: str = Field(max_length=30_000)


class JobFileExtractResponse(BaseModel):
    """Fields lifted from a job posting (PDF / DOCX / image / URL / pasted text)."""
    company: str = ""
    role: str = ""
    location: str = ""
    job_description: str = ""
    # A link only: the live listing Myro already holds at that page.
    listing_job_id: str | None = None


class NameCountItem(BaseModel):
    name: str
    count: int
    last_seen_at: str | None = None
    velocity_bins: list[int] | None = None
    country: str | None = None
    industry: str | None = None


class SkillCountItem(BaseModel):
    skill: str
    count: int


class JobSearchItem(BaseModel):
    job_id: str
    job_title: str
    company_name: str | None
    job_description: str | None
    location: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    location_quality: str | None = None


class JobSearchResponse(BaseModel):
    jobs: list[JobSearchItem]
    available_total: int
    returned_total: int
    page: int
    page_size: int
    has_next_page: bool


class JobFeedItem(BaseModel):
    """One job card: the authed /market list (`published_list`) and Agent Picks."""

    job_id: str
    job_title: str
    company_name: str | None
    job_description: str | None
    location: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    location_quality: str | None = None
    locations: list[str] = []  # per-city array for multi-location postings (firecrawl #6)
    role_domain: str | None = None
    #: The family retrieval matched against the user's target roles — the same
    #: vocabulary their role chips are written in, so the chips can narrow.
    role_family: str | None = None
    career_band: str | None = None
    seniority_level: str | None = None
    min_years_experience: int | None = None
    max_years_experience: int | None = None
    industry: str | None = None
    source_url: str | None = None
    # Listing time: from `ListingTime.card()`, never defaulted. A default of
    # False was a builder that forgot saying "confirmed open".
    first_seen: str | None  # ISO discovery day
    last_seen_at: str | None  # ISO day of a real open-confirmation, or None
    is_stale: bool  # not confirmed open — warn before Apply 404
    is_active: bool = True
    #: How many openings this role has at this company, in every city (#82).
    #: Counted when the search index is rebuilt; None for a job newer than that.
    openings: int | None = None
    skills: list[str] = []  # top main_skills display names, capped
    matched_skills: list[str] = []  # which of the requesting user's CV skills this job needs (T3-1)
    matched_skill_count: int = 0  # overlap with the requesting user's CV skills (0 if anon)
    target_role_match: int = 0  # how many of the user's target roles this job covers (0 if none set)
    # Matching-Brain badges from the cached eval (Consolidation D). Present only
    # when the brain already ran on this job for this user (prior refresh / open);
    # absent = deterministic overlap only, no LLM call at read time.
    overall_score: float | None = None
    grade: str | None = None
    recommendation: str | None = None
    legitimacy_tier: str | None = None
    legitimacy_reason: str | None = None
    archetype: str | None = None
    # Match Verdict — the single "how good / what to do" decision (see MatchEval),
    # derived server-side, never in the client. Set only when the brain has ranked
    # this card; a card with no verdict is an un-warmed browse row.
    match_score: int | None = None      # 0–100 — brain-spined fit number
    verdict: MatchVerdict | None = None  # strong | worth_it | stretch (None = un-warmed)
    is_strong: bool = False
    #: A real verdict judged for this CV and direction, before the brain's
    #: rules or this person's facts last moved; re-read in place by the drain
    #: (`matching/verdict_currency`, stale). Listed after every current card.
    rereading: bool = False
    #: The company published only a title, so the verdict was read off the title
    #: (`llm_ranker.TITLE_ONLY_JD`). False once a description lands.
    title_only: bool = False
    #: The person follows this company. Their jobs are read first (#72 M0,
    #: `matching/pile`); the card says so.
    followed_company: bool = False
    #: Which of the user's searches found this card. NULL is track 1 — the
    #: profile — which is every card for the 83% who have one search, and every
    #: card in the browse tail, which no search found at all.
    track_id: int | None = None
    #: The line written to the reader. A missing line drops no card.
    pick_reason: str | None = None
    #: Pay band, INR lakhs per annum, and whether even its top sits under the
    #: person's pay floor. A floor never hides a card; it is said here instead.
    #: None when there is no band or no floor.
    ctc_low_lpa: float | None = None
    ctc_high_lpa: float | None = None
    ctc_basis: CtcBasis | None = None
    pay_below_floor: bool | None = None
    listing_venue: Literal["career_page", "myro"] | None = "career_page"
    employment_kind: Literal["full_time", "internship"] | None = "full_time"
    stipend_low_inr: int | None = None
    stipend_high_inr: int | None = None
    duration_months: int | None = None
    ppo: bool | None = None
    #: A post hosted on Myro: held (pending) until a person at Myro clears it.
    #: None on every scraped listing.
    hosted_review: Literal["pending", "cleared", "refused"] | None = None
    #: Why this job is on the list. The three facts retrieval decided it on, so a
    #: card can say what it was chosen for — a list of forty that cannot say why
    #: is indistinguishable from forty that were not chosen.
    #: True when the job asks for at least two of the direction's core skills
    #: (`matching/direction_fit`). False covers off-direction and unknown — a
    #: missing grade is not a tag. `jobs.role_family` is not this field.
    on_direction: bool = False
    level_stated: bool = False      # the employer published a years range
    checked_recently: bool = False  # we opened the link inside the freshness window


class HostedInternshipRequest(BaseModel):
    """A Myro Supported opening. Internships stay paid. A job has no stipend
    and states its years instead: from (0 = fresher), and an optional to."""

    company_name: str
    job_title: str
    employment_kind: Literal["full_time", "internship"] = "internship"
    stipend_low_inr: int | None = None
    stipend_high_inr: int | None = None
    duration_months: int | None = None
    ppo: bool = False
    min_years_experience: int | None = Field(default=None, ge=0, le=40)
    max_years_experience: int | None = Field(default=None, ge=0, le=40)
    location: str | None = None
    location_mode: Literal["onsite", "hybrid", "remote"] = "onsite"
    job_description: str
    skills: list[str] = []


class InternshipsResponse(BaseModel):
    jobs: list[JobFeedItem]


class InternshipsForYou(BaseModel):
    #: Live paid internships hosted on Myro, all of them — the Apply here
    #: filter only appears when this is above zero.
    total: int
    #: The ones this person fits (private.hosted_fit), newest first, at most 5.
    jobs: list[JobFeedItem]


class InternshipReach(BaseModel):
    matched: int
    active_30d: int


class HostedPost(JobFeedItem):
    applicant_count: int = 0


class HostedPostsResponse(BaseModel):
    jobs: list[HostedPost]


EmployerStatus = Literal["seen", "shortlisted", "passed"]


class HostedApplicant(BaseModel):
    application_id: int
    name: str
    applied_at: str
    employer_status: EmployerStatus | None = None


class HostedApplicantsResponse(BaseModel):
    applicants: list[HostedApplicant]


class HostedApplicantView(HostedApplicant):
    #: The CV he had on Myro when he applied, frozen then (cv_of_record).
    cv: dict[str, Any] | None = None
    score: float | None = None
    skills: list[str] = []


class EmployerDecision(BaseModel):
    status: Literal["shortlisted", "passed"]


class HostedReviewItem(JobFeedItem):
    poster_id: str | None = None
    #: Whoever posted it — the reviewer's clue that the company is real.
    poster_email: str | None = None


class HostedReviewQueue(BaseModel):
    jobs: list[HostedReviewItem]


class HostedReviewDecision(BaseModel):
    decision: Literal["clear", "refuse"]


class MarketJudgment(BaseModel):
    """Where the career-ops read of this person's aspirations stands.

    `reading` is true while jobs that match their aspirations are still
    unjudged. `notice` is the one sentence once that read has a cause, or
    when the CV on screen is the one they replaced. The count while a read
    is open is `read` / `pending` / `cleared`; it is not this sentence.
    `shortlist_size` on the parent stays 0. This list is not truncated, and
    a cap of 0 is how the client knows not to call the remainder "the closest
    we found".
    """

    reading: bool = False
    #: The list holds its target and the pile still has unread jobs (ADR-0027):
    #: scrolling past the judged cards asks POST /jobs/feed/read-more for the next 15.
    can_read_more: bool = False
    #: True when the drain is paused at 0 Myro Coins — scroll pauses cleanly.
    out_of_coins: bool = False
    #: True once the cached Pile is built and every matching role in it has been checked.
    pile_exhausted: bool = False
    read: int = 0
    pending: int = 0
    cleared: int = 0
    notice: str | None = None
    cause: Literal["skills", "aspirations"] | None = None
    skills: list[str] = []
    cv_replaced: bool = False


class MatchSkillDemandItem(BaseModel):
    """One skill demanded across the user's matched jobs (spec #80 W3)."""

    skill: str
    jobs: int
    have: bool


class JobFeedResponse(BaseModel):
    """The jobs the career-ops judge scored as worth this person's time.

    No `page`, no `has_next_page`, no `sort`. An unscored job is not on
    `jobs`. Search did not go away; it is `/jobs/search`, which is a
    different act.
    """

    jobs: list[JobFeedItem]
    #: 0 when the judged list is not truncated. A positive cap is what the
    #: client uses to append "the closest we found".
    shortlist_size: int
    # Equal to `len(jobs)`. Every card on this list has been judged, so the
    # client draws no unread divider.
    ranked_count: int = 0
    judgment: MarketJudgment | None = None
    skill_demand: list[MatchSkillDemandItem] = []


class AgentPickItem(JobFeedItem):
    """One card in the "Myro Agent Picks" band — derived live from the user's
    current Career-Ops evaluations (`user_job_matches`) through the single
    recommendation seam (`matching/recommendations.py`).

    `agent_comment` stays blank so a pick never paints a second competing essay
    above the card's single `Why you fit` narrative (`pick_reason`)."""

    agent_rank: int
    agent_tier: str | None = None  # 'bullseye' | 'strong' | 'reach'
    agent_comment: str = ""        # blanked to prevent duplicate Pick vs Why-you-fit stories
    #: How this pick graded against the user's aspirational direction
    #: (`matching/recommendations`): on_direction | off_direction | unknown.
    agent_direction: str | None = None


class AgentPicksResponse(BaseModel):
    picks: list[AgentPickItem]
    total: int = 0
    #: Directions this user rejected twice, which the gate has stopped choosing
    #: (`matching/passed_on`). Named on the band so the rule is visible and the
    #: way back is one tap, never a state the user can only infer from absence.
    passed_on: list[str] = []


class FeedWarmResponse(BaseModel):
    """Result of POST /jobs/feed/warm — the request queued a Background Job.

    The call used to rank inside the request. That took ~100s (ten jobs, three
    at a time, 45s per call) and the client abandoned it at 7s, so the list
    stayed in retrieval order. The request now only enqueues. `ready` is True
    once it returns: the feed is safe to paint. `warmed` stays 0 here — this
    call computed nothing. `pending` means a warm is queued or already in
    flight; the client re-reads GET /jobs/feed, whose `ranked_count` is how
    many of those rows are read."""

    ready: bool = True
    warmed: int = 0
    pending: bool = False


class MatchBrainResult(BaseModel):
    """On-demand single-job brain eval (Consolidation D). Returned by
    POST /jobs/{job_id}/brain. That POST is a Durable Answer: stored verdict
    or `available=False`. A miss enqueues `job_brain_eval`; it does not wait
    on a model. `cached=True` means the row was already written."""

    job_id: str
    cached: bool = False
    available: bool = True  # False when the brain couldn't run (provider down / job gone)
    overall_score: float | None = None
    grade: str | None = None
    recommendation: str | None = None
    summary: str | None = None
    #: The line written TO the reader (second person, reader_voice-checked).
    #: NULL until the row is rated under the v2 prompt. No summary stands in.
    pick_reason: str | None = None
    application_angle: str | None = None
    role_fit: float | None = None
    comp_fit: float | None = None
    growth_fit: float | None = None
    culture_fit: float | None = None
    risk_score: float | None = None
    strengths: list[str] = []
    concerns: list[str] = []
    archetype: str | None = None
    legitimacy_tier: str | None = None
    legitimacy_reason: str | None = None


class HiddenJobItem(BaseModel):
    job_id: str
    job_title: str
    company_name: str | None = None
    location: str | None = None
    dismissed_at: datetime | None = None


class CompanyOpenRoleItem(BaseModel):
    job_id: str
    job_title: str
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    created_at: str | None = None


class CompanyOpenRolesResponse(BaseModel):
    company: str
    jobs: list[CompanyOpenRoleItem]


class CompanyHiringItem(BaseModel):
    company_name: str
    open_count: int
    location_country: str | None = None
    last_seen_at: str | None = None


class TopCompaniesAtResponse(BaseModel):
    kind: str  # "industry" | "city"
    value: str
    companies: list[CompanyHiringItem]


class GlobalJobHit(BaseModel):
    job_id: str
    job_title: str
    company_name: str | None
    location_city: str | None = None
    location_country: str | None = None
    location_mode: str | None = None
    created_at: str | None = None


class GlobalJobSearchResponse(BaseModel):
    query: str
    hits: list[GlobalJobHit]


class SnapshotRefreshAcceptedResponse(BaseModel):
    accepted: bool = True
    tasks: list[str]


class SnapshotRefreshStatusItem(BaseModel):
    task: str
    status: str
    requested_at: datetime
    requested_by: str
    started_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    attempts: int
    result: dict[str, Any]
    updated_at: datetime
    stale: bool


class SnapshotRefreshStatusResponse(BaseModel):
    tasks: list[SnapshotRefreshStatusItem]


class MarketAnalyticsResponse(BaseModel):
    total_jobs: int
    total_companies: int
    total_industries: int
    latest_batch: str | None
    total_jobs_today: int = 0
    jobs_added_1h: int = 0
    companies_added_7d: int = 0
    by_company: list[NameCountItem]
    by_industry: list[NameCountItem]
    by_role: list[NameCountItem] = []
    by_location_city: list[NameCountItem] = []
    by_location_country: list[NameCountItem] = []
    by_location_mode: list[NameCountItem] = []
    top_skills: list[SkillCountItem]
    company_skills: dict[str, list[str]] = {}
    industry_skills: dict[str, list[str]] = {}
    company_skill_counts: dict[str, list[SkillCountItem]] = {}
    industry_skill_counts: dict[str, list[SkillCountItem]] = {}
    industry_roles: dict[str, list[NameCountItem]] = {}


class MarketAnalyticsSummaryResponse(BaseModel):
    total_jobs: int
    total_companies: int
    total_industries: int
    latest_batch: str | None
    total_jobs_today: int = 0
    jobs_added_1h: int = 0
    companies_added_7d: int = 0
    by_company: list[NameCountItem]
    by_industry: list[NameCountItem]
    by_role: list[NameCountItem] = []
    by_location_city: list[NameCountItem] = []
    by_location_country: list[NameCountItem] = []
    by_location_mode: list[NameCountItem] = []
    industry_roles: dict[str, list[NameCountItem]] = {}
    # Market-wide top skills by active-job count (universal, same for every user
    # — powers the /market rail's "Skill-demand movers"). Location-filterable via
    # the same query params as the rest of this summary.
    top_skills: list[SkillCountItem] = []


class EntitySkillsResponse(BaseModel):
    entity: str
    type: str
    skills: list[SkillCountItem]



class SkillHeatmapResponse(BaseModel):
    matrix: dict[str, dict[str, int]]  # company_name -> skill_display_name -> job_count


class JobProvenanceResponse(BaseModel):
    """Who put the jobs here, and how many we have recently seen alive.

    ``verified_live`` is the honest headline — listings our verifier has opened
    within ``verified_window_days``. ``total`` is the denominator, not a boast:
    the two together show the unchecked remainder instead of hiding it.
    """
    total: int
    agent: int
    community: int
    verified_live: int
    verified_window_days: int
    # This caller's own contributions; 0 on the public counters.
    mine: int = 0


# ── Collection Record ────────────────────────────────────────────────────────
# CONTEXT.md → Collection Record. One entry per job, one stage, resolved by
# `app/services/collections/resolve.py`. The stage names are the chip labels'
# keys and the client filters on them; nothing filters on `source` any more.
STAGE_FOUND = "found"
STAGE_SAVED = "saved"
STAGE_TAILORED = "tailored"
STAGE_APPLIED = "applied"
STAGE_CLOSED = "closed"

CollectionStage = Literal["found", "saved", "tailored", "applied", "closed"]
CollectionOrigin = Literal["myro", "you", "extension"]
CollectionLiveness = Literal["live", "uncertain", "down"]


class CollectionEntry(BaseModel):
    """One job in one user's Collection. Exactly one stage, always."""
    job_id: str
    stage: CollectionStage
    #: Who put it here. A LABEL — never a filter (see the contract).
    origin: CollectionOrigin
    #: Is the ad still up. A dead listing is not an entry.
    liveness: CollectionLiveness
    #: The card body. A real brain verdict where one exists; otherwise the
    #: application's job columns with `verdict: "checking"` — never a fake score.
    job: JobMatchResponse
    #: The raw application status (`saved`/`applied`/`interviewing`/…), or None
    #: for an untouched match. `stage` is what surfaces render; this is what the
    #: Prep room and the status control read.
    status: str | None = None
    notes: str | None = None
    cv_badge: CVBadge | None = None
    #: An apply click this user never answered. The surface must ask again.
    pending_apply: bool = False
    saved_at: datetime | None = None
    applied_at: datetime | None = None
    #: The company's answer on an internship hosted on Myro (seen, shortlisted,
    #: passed). Sits beside his own record: never his stage, never his Yes.
    employer_status: Literal["seen", "shortlisted", "passed"] | None = None
    #: Does this entry still ask something of the user — the landing rule's input.
    needs_user: bool = False


class PageEntry(BaseModel):
    """The Collection entry for the page the user is on (the extension's read).

    Narrow on purpose: the popup renders a stage and names the job. Stage and
    liveness come from the same resolver as `CollectionEntry`; origin and the
    verdict are not read here, so they are not shipped.
    """
    job_id: str
    stage: CollectionStage
    title: str
    company: str | None = None
    liveness: CollectionLiveness
    pending_apply: bool = False


class PageLookupRequest(BaseModel):
    url: str = Field(max_length=4096)


class PageEntryResponse(BaseModel):
    #: None = this page is not in the user's Collection; the popup offers Save.
    entry: PageEntry | None = None


class CollectionResponse(BaseModel):
    entries: list[CollectionEntry]
    #: Chip counts, keyed by stage. THE number — the nav badge and both skins
    #: read this one, instead of three call sites deriving three answers.
    stages: dict[str, int]
    #: The stage to open on: the first one still asking something of the user.
    landing: CollectionStage = "found"
    #: Ranked below the bar — they live on /market, not here.
    below_bar_count: int = 0
    #: Rejected for cause (scam tier / an honest Skip).
    rejected_count: int = 0
    #: Career-Ops vetting health, same values as /jobs/matches. Carried here so
    #: the "not AI-vetted — retry" banner still has its input on a surface that
    #: no longer reads /jobs/matches; without it the banner silently never renders.
    match_health: str = "empty"
