"""Retired features stay retired: no app code names what they left behind.

Forge went 2026-12-10; job_reports, Diary, skill upvotes, CV evidence summary,
approved stored copies, onboarding columns, dead tables/functions, and Stage B
went 2026-12-10/11. A name on this list in app code is a reader or writer of
something the database no longer has.
"""
import re
from pathlib import Path

_ROOT = Path(__file__).parents[2]

_GONE = re.compile(
    r"forge_sessions|total_forge_minutes|forged_level_up|forgeSessions"
    r"|practice_saves|practice-saves|skill_upvotes|skill-upvotes"
    r"|\bdaily_logs\b|user_milestones|/diary/|cv/evidence|CVEvidence"
    r"|\btarget_location\b|\btarget_location_country\b|\btarget_role_title\b|\bskill_scores\b"
    r"|result_seen_at|score_gap_reviewed_at|activation_kind|preview_payload|tailored_cv_created_at"
    r"|\bjob_reports\b"
    r"|claim_jobs_for_skill_judgment|release_skill_judgment_claim"
    r"|count_jobs_awaiting_judgment|skill_judged_at|skill_judgment"
    r"|user_agent_job_picks|replace_agent_picks|regenerate_picks|_attach_verdicts"
)
_ROOTS = ("backend/app", "frontend/lib", "frontend/components", "frontend/app", "frontend/mobile")


def test_no_app_code_names_a_retired_object() -> None:
    offenders = []
    for root in _ROOTS:
        for path in (_ROOT / root).rglob("*"):
            if path.suffix not in {".py", ".ts", ".tsx", ".css"} or "node_modules" in path.parts:
                continue
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if _GONE.search(line):
                    offenders.append(f"{path.relative_to(_ROOT)}:{number}")
    assert offenders == []
