"""Schemas for the Practice → Upskilling overhaul (PRD §7).

The MCQ ladder: GET /skills, POST /sets, POST /sets/{id}/submit.

The answer key (`correct_index`) is NEVER present in any served-set response —
grading happens only in the submit path. Result schemas carry it back after
grading so the client can render the per-question review.
"""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

# ── Surface A — ladder list ──────────────────────────────────────────────────


class UpskillingSkill(BaseModel):
    skill_id: int
    skill_key: str
    display_name: str
    cleared_level: int = 0          # highest cleared L1–L5 (0 = none)
    next_level: int = 1             # min(cleared+1, 5)
    assessed_level: int = 0         # demonstrated-knowledge level (DEC-1a driver)
    on_cv: bool = True
    demand: str = "none"            # very_high | high | moderate | low | none
    job_count: int = 0
    max_bank_level: int = 0         # highest level with a servable bank (≥ SET_SIZE)
    locked: bool = False            # no servable bank at all yet


# ── Served set (NO answer key) ───────────────────────────────────────────────


class ServedQuestion(BaseModel):
    id: int
    question_text: str
    options: list[str]              # exactly 4 — correct_index withheld


class StartSetRequest(BaseModel):
    """A skill by id (the /practice ladder) or by taxonomy key (a Preparation
    room's level row). `job_id` is the room the set was started from."""

    skill_id: int | None = None
    taxonomy_key: str | None = Field(default=None, min_length=1, max_length=200)
    level: int = Field(ge=1, le=5)
    job_id: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _one_skill(self) -> "StartSetRequest":
        if (self.skill_id is None) == (self.taxonomy_key is None):
            raise ValueError("Provide exactly one of skill_id or taxonomy_key.")
        return self


class DrillBuilding(BaseModel):
    """The questions are being written now; ask `GET /upskilling/drills` when
    they are ready, then start the set again."""

    building: Literal[True] = True
    skill_id: int
    level: int


class DrillStateResponse(BaseModel):
    state: Literal["ready", "building", "idle"]


class StartSetResponse(BaseModel):
    set_id: str                     # quiz_attempts.id
    skill_id: int
    skill_key: str
    level: int
    questions: list[ServedQuestion]


# ── Submit + graded results ──────────────────────────────────────────────────


class SubmittedAnswer(BaseModel):
    question_id: int
    selected_index: int = Field(ge=0, le=3)


class SubmitSetRequest(BaseModel):
    answers: list[SubmittedAnswer]
    idempotency_key: str = Field(min_length=1)


class QuestionResult(BaseModel):
    question_id: int
    correct_index: int
    is_correct: bool
    explanation: str
    rationales: dict = Field(default_factory=dict)


class SubmitSetResponse(BaseModel):
    score: int
    max: int
    passed: bool
    first_clear: bool
    tokens_awarded: int
    next_level_unlocked: int | None  # null when already at L5
    results: list[QuestionResult]
    certificate: dict | None = None


# ── Practice activity (home streak) ──────────────────────────────────────────


class ActivityDatesResponse(BaseModel):
    dates: list[str]
