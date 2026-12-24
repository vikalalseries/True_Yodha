from datetime import datetime
from pydantic import BaseModel, field_validator


class GapSkillResponse(BaseModel):
    skill: str              # display name
    taxonomy_key: str
    current_level: int      # 0–5
    target_level: int       # current + 1, capped at 5
    gap_score: float        # (5 - current_level) × market_demand_weight
    job_count_30d: int      # how many jobs require this skill
    why_it_matters: str     # LLM-generated explanation
    score_delta: float = 0.0  # honest projected Myro Score gain from +1 level (T2-3)
    domain: str = ""          # scoring domain code (SD/DE/…) this gap rolls up to


class MirrorScoreResponse(BaseModel):
    """
    IMPORTANT: rank_tier (internal tier label) is NEVER included here.

    The band percentile IS surfaced: the score is seniority-band-relative, so
    "top X% for {band}" is the honest confidence line beside the number. Fields:
      band            — the seniority band the score was measured against
      band_percentile — percentile RANK within that band (0–100, higher=better)
      top_percent     — presentation of the rank ("top {top_percent}% for {band}")
    band_percentile is null until the population has been ranked at least once.
    """
    total_score: float                  # 0–100
    domain_scores: dict[str, float]     # {"SD": 72.0, "DE": 45.0, ...}
    gap_skills: list[GapSkillResponse]  # top 5 upgrade priorities
    skills_assessed: int
    computed_at: datetime
    band: str = "unknown"               # six-band seniority, or unknown — never invent entry
    band_percentile: float | None = None
    top_percent: int | None = None      # 100 − rank, floored at 1
    version: int = 1                    # 1 = equal-domain mean (gone); 2 = skill-weighted
    change_30d: float | None = None     # score now minus newest history row >= 30d old (W5)

    @field_validator("total_score")
    @classmethod
    def round_score(cls, v: float) -> float:
        return round(v, 1)


class ComputeScoreResponse(BaseModel):
    """Returned immediately after POST /scores/compute."""
    score: MirrorScoreResponse
    skills_updated: int     # number of user_skills rows written
