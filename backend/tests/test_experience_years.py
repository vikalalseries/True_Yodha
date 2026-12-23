from datetime import date

import pytest

from app.services.experience_years import parse_experience_range, seniority_from_cv, total_experience_years


TODAY = date(2026, 7, 31)


@pytest.mark.parametrize("value", [
    "Jan 2020– June 2022", "May 2025 - Present", "06/2020 – 07/2022",
    "2024 – PRESENT", "Jun'26-Present", "2025",
])
def test_parses_observed_cv_date_formats(value: str) -> None:
    assert parse_experience_range(value, today=TODAY) is not None


@pytest.mark.parametrize("value", ["N/A", "Currently Pursuing", "Not specified", ""])
def test_unreadable_cv_dates_remain_unknown(value: str) -> None:
    assert parse_experience_range(value, today=TODAY) is None


def test_overlapping_roles_are_merged_not_double_counted() -> None:
    years = total_experience_years(["Jan 2020 - Dec 2022", "Jan 2022 - Dec 2023"], today=TODAY)
    assert years is not None
    assert 3.9 < years < 4.1


def test_seniority_from_cv_excludes_internships_when_full_time_roles_exist() -> None:
    baseline = {
        "cv_structured": {
            "experience": [
                {"company": "Capgemini", "role": "Manager - Sales Strategy", "dates": "Jul'24 - Present"},
                {"company": "Capgemini", "role": "General Management Intern", "dates": "Apr'23 - Jun'23"},
                {"company": "L&T", "role": "Embedded Systems Analyst", "dates": "Jun'19 - Apr'22"},
            ]
        }
    }
    res = seniority_from_cv(baseline, today=date(2026, 5, 1))
    # 1.83 yrs + 2.91 yrs = 4.74 yrs -> mid (NOT inflated by the 3-month MBA internship into senior)
    assert res["value"] == "mid"

    intern_only = {
        "cv_structured": {
            "experience": [
                {"company": "Acme", "role": "Business Analyst Intern", "dates": "Jan 2025 - Jun 2025"},
            ]
        }
    }
    assert seniority_from_cv(intern_only, today=TODAY)["value"] == "entry"
