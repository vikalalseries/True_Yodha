"""A small Myro that answers in the live API's shapes (recorded 2026-12-23), and a scripted model."""
from __future__ import annotations

import base64
import json
from typing import Any

import httpx

from career_agent.model import Reply, ToolCall


def token(person: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"sub": person}).encode()).decode().rstrip("=")
    return f"h.{body}.s"


def requirement(text: str, status: str = "covered", story: str | None = None) -> dict[str, Any]:
    return {"requirement": text, "status": status, "story_id": story, "story_title": "", "story_pointer": ""}


class World:
    """Edit the attributes, then hand `transport` to the app. `sent` is every change made."""

    def __init__(self) -> None:
        self.people = {"asha", "ravi"}
        self.has_cv = True
        self.targets = ["Business Analyst"]
        self.memory_facts = ["Wants to work from Pune"]
        self.jobs: dict[str, tuple[str, str]] = {"J1": ("Business Analyst", "Deloitte"), "J2": ("Data Analyst", "Adobe")}
        self.stages = {"J1": "applied", "J2": "saved"}
        self.apply_urls: dict[str, str | None] = {
            "J1": "https://careers.deloitte.com/jobs/J1",
            "J2": "https://adobe.wd5.myworkdayjobs.com/jobs/J2",
        }
        self.venues: dict[str, str | None] = {}
        self.confidences: dict[str, str | None] = {}
        self.tailored: dict[str, int] = {}
        self.room_steps: dict[str, list[int]] = {}
        self.room_levels: dict[str, list[dict[str, Any]]] = {}
        self.coverage: dict[str, list[dict[str, Any]]] = {
            "J1": [
                requirement("Build dashboards for leaders", "gap"),
                requirement("Run stakeholder workshops", "covered", "S1"),
                requirement("Bachelor's degree in engineering", "gap"),
            ],
            "J2": [],
        }
        self.down: set[str] = set()
        self.paid: set[str] = set()
        self.commit_error: tuple[int, str] | None = None
        self.dropped = 0  # connections still to be cut before one goes through
        self.sent: list[tuple[str, str, Any]] = []
        self.reads: list[str] = []
        self.queries: list[str] = []
        self.experience: list[dict[str, Any]] = []
        self.found: list[dict[str, Any]] = []

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.dropped:
            self.dropped -= 1
            raise httpx.ReadError("cut", request=request)
        person = self._person(request)
        if person not in self.people:
            return httpx.Response(401, json={"detail": "bad token"})
        if path in self.down:
            return httpx.Response(500, json={"detail": {"trace": "x"}})
        body = json.loads(request.content) if request.content else None
        if request.method == "GET":
            self.reads.append(path)
            self.queries.append(request.url.query.decode())
        elif path != "/cv/jd-coverage":
            self.sent.append((request.method, path, body))
            if path == "/mentor/commit":
                if self.commit_error:
                    status, detail = self.commit_error
                    return httpx.Response(status, json={"detail": detail})
                return httpx.Response(200, json={"applied": True, "summary": "Updated from commit."})
            return httpx.Response(200, json={})
        if path == "/human-checks":
            return httpx.Response(200, json={"checks": [{"id": "h1"}] if person in self.paid else []})
        found = self._read(path, request.url.params, body)
        return httpx.Response(404, json={"detail": "Not found."}) if found is None else httpx.Response(200, json=found)

    @staticmethod
    def _person(request: httpx.Request) -> str:
        try:
            middle = request.headers["Authorization"].split(".")[1]
            return json.loads(base64.urlsafe_b64decode(middle + "=="))["sub"]
        except (KeyError, IndexError, ValueError):
            return ""

    def _read(self, path: str, params: httpx.QueryParams, body: Any) -> Any:
        match path.strip("/").split("/"):
            case ["users", "me", "xp"]:
                return {"balance": 900}
            case ["users", "me"]:
                return {
                    "email": "asha@example.com", "direction": {"titles": self.targets}, "target_locations": ["Pune"],
                    "target_seniority": "mid", "years_experience": 3.0, "deal_breakers": [], "has_cv": self.has_cv,
                }
            case ["memory"]:
                return {"facts": [{"id": str(i), "text": t} for i, t in enumerate(self.memory_facts, 1)]}
            case ["tracks"]:
                return {
                    "tracks": [
                        {"id": None, "label": "Primary", "role_titles": self.targets, "position": 0, "is_profile": True},
                        {"id": 7, "label": "Ops track", "role_titles": ["Supply Chain Manager"], "position": 1, "is_profile": False},
                    ],
                    "can_open": True,
                    "blocked_reason": None,
                }
            case ["users", "me", "following", "companies"]:
                return {"companies": [{"company_name": "Zepto", "created_at": "2026-12-20T00:00:00Z"}], "total": 1}
            case ["cv", "structured"]:
                return {
                    "contact": {"name": "Asha Rao", "email": "asha@example.com", "phone": "+91 9876543210"},
                    "summary": "Analyst", "experience": self.experience, "projects": [], "education": [], "skills_line": "SQL",
                }
            case ["preparations", "ladder"]:
                return {"rooms": [self._room(j) for j in self.stages]}
            case ["jobs", "applications"]:
                return [
                    {
                        "job_id": j,
                        "title": self.jobs[j][0],
                        "company": self.jobs[j][1],
                        "status": stage,
                        "source_url": self.apply_urls.get(j),
                        "listing_venue": self.venues.get(j),
                        "listing_confidence": self.confidences.get(j),
                        "tailored_version": self.tailored.get(j),
                    }
                    for j, stage in self.stages.items()
                ]
            case ["cv", "jd-coverage"]:
                return {"requirements": self.coverage.get(body["job_id"], [])}
            case ["career-skill-path"]:
                card = {
                    "taxonomy_key": "SQL",
                    "display_name": "SQL",
                    "current_level": 1,
                    "required_level": 3,
                    "drillable": True,
                    "state": "on_cv",
                }
                return {
                    "snapshot": {"role_title": "Business Analyst"},
                    "anchor": {"job_count": 940, "cards": [{**card, "demand": {"job_count": 412}}]},
                }
            case ["jobs", "door"]:
                return {
                    "total": 120, "capped": True,
                    "jobs": self.found or [{"job_id": "J9", "title": "Product_Manager - Cards", "company": "Axis Bank", "location_city": "Mumbai",
                              "source_url": "https://careers.axisbank.com/J9"}],
                }
            case ["jobs", "feed"]:
                return {
                    "jobs": [
                        {
                            "job_id": "J8",
                            "job_title": "Strategy Manager",
                            "company_name": "Sanofi",
                            "location_city": "Mumbai",
                            "match_score": 84,
                            "verdict": "strong",
                            "pick_reason": "Matches commercial analytics.",
                            "source_url": "https://sanofi.wd3.myworkdayjobs.com/jobs/J8",
                            "listing_venue": "career_page",
                            "listing_confidence": "active",
                        }
                    ]
                }
            case ["api", "catalogue"]:
                return {"products": [{"alias": "apply_pack", "price_paise": 19900, "coins": 1500, "human_checks": 1, "available": True}]}
        return None

    def _room(self, job_id: str) -> dict[str, Any]:
        rows = self.coverage.get(job_id, [])
        levels = self.room_levels.get(
            job_id,
            [{"key": "SQL", "name": "SQL", "held": 1, "required": 3, "has_drill": True}],
        )
        out: dict[str, Any] = {
            "job_id": job_id, "pct": 25,
            "evidence": {"answered": sum(r["status"] == "covered" for r in rows), "total": len(rows)},
            "rehearsal": {"answered": 0, "total": 1},
            "levels": levels,
        }
        if job_id in self.room_steps:
            out["steps"] = self.room_steps[job_id]
        return out


class Script:
    """A model that says what the test tells it to, in order, and keeps what it was shown."""

    def __init__(self, *lines: Reply | str) -> None:
        self.lines = list(lines)
        self.shown: list[list[dict[str, Any]]] = []

    async def reply(self, messages: list[dict[str, Any]], *, tools: Any = None, as_json: bool = False, must_call: str | None = None) -> Reply:
        self.shown.append(list(messages))
        line = self.lines.pop(0)
        return Reply(line, message={"role": "assistant", "content": line}) if isinstance(line, str) else line


def calls(*wanted: tuple[str, dict[str, Any]]) -> Reply:
    made = [ToolCall(f"c{i}", name, args) for i, (name, args) in enumerate(wanted)]
    return Reply("", made, {"role": "assistant", "content": "", "tool_calls": []})


def marks(*four: int, better: str = "", fix: str = "Say what changed.") -> str:
    names = ("answers_it", "your_part", "specific", "result")
    return json.dumps({**dict(zip(names, four, strict=True)), "good": "", "fix": fix, "better": better})
