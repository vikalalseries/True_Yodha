"""Proof test closing `work_lane:drill_write:UnregisteredJobTypeError`.

`app.services.skill_drill` (`JOB_TYPE = "drill_write"`) must be registered in
the background worker handler registry on boot so worker replicas never reject
queued drill writes as unregistered.
"""
from __future__ import annotations

from app.services.background.registry import registered_job_types
from app.services.skill_drill import JOB_TYPE

NOTICE_CAUSE_KEY = "work_lane:drill_write:UnregisteredJobTypeError"


def test_drill_write_handler_is_registered_for_workers() -> None:
    assert JOB_TYPE == "drill_write"
    assert JOB_TYPE in registered_job_types()
