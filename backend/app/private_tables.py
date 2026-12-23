"""The tables a signed-in route reads with the caller's own token (DECISIONS OQ2).

Shivam, 2026-12-24: shared reference data every user can see anyway (jobs,
companies, market, role families, locations) may be read with the service-role
client. A person's own data must be read with their token, so Row Level Security
is what keeps one user out of another's rows, not every caller remembering a
`.eq("user_id", ...)`.

Every table here has a `user_id` (or, for `user_profiles`, an `id`) and a SELECT
policy that returns the caller's own rows, so a token read works today.
`test_private_reads_use_user_token.py` drives every signed-in GET route and
fails when one of these is read through the admin client.

Writes are a separate rule. A value the server computes (score, skills,
matches, piles, persona, merge verdicts) is written only by the service role
(`app.database.server_writer`); a person's own input stays theirs to write.
"""

from __future__ import annotations

PRIVATE_TABLES: frozenset[str] = frozenset({
    # The CV and how it was read
    "cv_versions", "cv_master_revisions", "cv_points", "cv_dump_entries",
    "cv_skill_overrides", "cv_upload_jobs", "cv_upload_phase_events",
    "cv_upload_fallback_requests", "cv_application_attempts",
    # Baseline: score and skills
    "mirror_scores", "mirror_score_history", "user_skills", "skill_assessed_level",
    # Applications and apply intents
    "job_applications", "job_application_milestones", "job_application_skill_targets",
    "job_apply_intents", "job_tracks", "filing_intakes", "job_filing_authorizations",
    "job_deepenings",
    # Payments and billing
    "billing_payments", "coin_ledger", "job_passes", "human_checks",
    "myrology_bookings", "myrology_intake",
    # Notes and memory
    "user_memory", "user_persona", "career_profile", "career_roles", "career_stories",
    "role_merge_verdicts", "story_merge_verdicts",
    # Notifications
    "user_notifications",
    # Profile and preferences
    "user_profiles", "user_onboarding_state", "followed_companies",
    "direction_title_filters", "user_dismissed_job_cards", "reach_targets",
    "user_connections",
    # Preparation
    "quiz_attempts", "skill_certificates", "learning_path_requests", "preflight_orders",
    # What Myro found for them, and what they told it
    "user_job_matches", "user_piles", "career_target_snapshots", "search_queries",
    "job_feedback_events", "user_feedback",
})
