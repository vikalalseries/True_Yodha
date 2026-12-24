"""Myro as the agent sees it: one signed-in person's data, trimmed and contact-free.

Everything the agent knows comes through here, over Myro's own API and with the
person's own login (ADR 0001). Callers get plain dicts small enough to hand to a
model. What this module hides: paths, payload shapes, reading each thing once, and
dropping contact details so no caller can forget to.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

JD_CHARS = 3500
#: Myro's product aliases, as a person should hear them.
_PACKS = {"apply_pack": "Apply Pack", "filing_intake": "Apply Pack with LinkedIn and filing"}
_LIVE = ("saved", "applied", "interviewing")


class MyroError(Exception):
    """Myro said no, or did not answer. `say` is safe to show the person."""

    def __init__(self, status: int, say: str) -> None:
        super().__init__(f"{status}: {say}")
        self.status = status
        self.say = say


class Myro:
    """One person. Reads are kept for as long as this object is; make a new one to see changes."""

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._headers = {"Authorization": f"Bearer {token}"}
        self._kept: dict[str, asyncio.Task[Any]] = {}

    # ── who they are ─────────────────────────────────────────────────────────

    async def balance(self) -> int:
        """Coins. Also the cheapest call that proves the login is real."""
        return int((await self._get("/users/me/xp")).get("balance") or 0)

    async def person(self) -> dict[str, Any]:
        me = await self._get("/users/me")
        direction = me.get("direction") or {}
        return {
            "target_roles": direction.get("titles") or me.get("target_role_titles") or [],
            "target_cities": me.get("target_locations") or [],
            "level": me.get("target_seniority"),
            "years_experience": me.get("years_experience"),
            "will_not_accept": me.get("deal_breakers") or [],
            "has_cv": bool(me.get("has_cv")),
        }

    async def cv(self) -> dict[str, Any]:
        """The main CV without its contact block."""
        try:
            doc = await self._get("/cv/structured")
        except MyroError as exc:
            if exc.status == 404:
                return {"has_cv": False}
            raise
        return {
            "has_cv": True,
            "summary": doc.get("summary") or "",
            "experience": [
                {k: row.get(k) for k in ("company", "role", "dates", "bullets")}
                for row in doc.get("experience") or []
            ],
            "projects": [
                {k: row.get(k) for k in ("name", "dates", "bullets")} for row in doc.get("projects") or []
            ],
            "education": [
                {k: row.get(k) for k in ("institution", "degree", "dates")}
                for row in doc.get("education") or []
            ],
            "skills": " ".join(str(doc.get("skills_line") or "").split()),
        }

    async def facts(self) -> list[str]:
        """What they have told Myro to remember."""
        found = (await self._get("/memory")).get("facts") or []
        return [str(f["text"]) for f in found if f.get("text")][:20]

    async def tracks(self) -> dict[str, Any]:
        """Their active job searches (tracks) and whether they can open another."""
        got = await self._get("/tracks")
        return {
            "tracks": [
                {
                    "id": t.get("id"),
                    "label": t.get("label"),
                    "role_titles": list(t.get("role_titles") or []),
                    "is_profile": bool(t.get("is_profile")),
                }
                for t in got.get("tracks") or []
            ],
            "can_open": bool(got.get("can_open")),
            "blocked_reason": got.get("blocked_reason"),
        }

    async def following(self) -> list[str]:
        """Companies they currently follow."""
        rows = (await self._get("/users/me/following/companies")).get("companies") or []
        return [str(r["company_name"]) for r in rows if r.get("company_name")]

    # ── jobs ─────────────────────────────────────────────────────────────────

    async def picks(self) -> list[dict[str, Any]]:
        """Myro's list for them, best first. A job still being read has no verdict."""
        jobs = (await self._get("/jobs/feed")).get("jobs") or []
        return [
            {
                "job_id": str(j["job_id"]),
                "title": j.get("job_title"),
                "company": j.get("company_name"),
                "city": j.get("location_city") or j.get("location"),
                "fit": j.get("match_score") if j.get("verdict") != "checking" else None,
                "verdict": j.get("verdict"),
                "why": j.get("pick_reason"),
                "source_url": j.get("source_url"),
                "listing_venue": j.get("listing_venue"),
                "listing_confidence": j.get("listing_confidence"),
            }
            for j in jobs[:12]
        ]

    async def search(self, words: str, company: str = "") -> dict[str, Any]:
        """Live jobs by title and city; with `company`, only that company's."""
        asked = {"q": words, "company": company}
        query = "&".join(f"{k}={quote(v[:80])}" for k, v in asked.items() if len(v) > 1)
        found = await self._get(f"/jobs/door?{query}")
        return {
            "live_jobs": f"{found['total']}+" if found.get("capped") else found.get("total", 0),
            "counted": "at all companies, Indian and multinational together",
            "jobs": [
                {
                    "job_id": str(j["job_id"]),
                    "title": j.get("title"),
                    "company": j.get("company"),
                    "city": j.get("location_city"),
                    "first_seen": j.get("first_seen"),
                    "source_url": j.get("source_url"),
                }
                for j in (found.get("jobs") or [])[:12]
            ],
        }

    async def job(self, job_id: str) -> dict[str, Any]:
        """One job: is it still open, what it says, and their skills against it."""
        at = quote(job_id, safe="")
        gap, words, live = await asyncio.gather(
            self._get(f"/jobs/{at}/skill-gap"),
            self._get(f"/jobs/{at}/description"),
            self._get(f"/jobs/{at}/liveness"),
            return_exceptions=True,
        )
        if isinstance(gap, BaseException):
            raise gap
        return {
            "job_id": job_id,
            "title": gap.get("job_title"),
            "company": gap.get("company"),
            "open": "not checked" if isinstance(live, BaseException) else live.get("state"),
            "skills_asked": [
                {
                    "key": str(s.get("skill") or ""),
                    "skill": s["skill"],
                    "you": s.get("user_level") or 0,
                    "asked": s.get("required_level"),
                    "has_drill": True,
                }
                for s in (gap.get("skills") or [])[:20]
            ],
            "description": ""
            if isinstance(words, BaseException)
            else (words.get("job_description") or "")[:JD_CHARS],
        }

    # ── prep ─────────────────────────────────────────────────────────────────

    async def rooms(self) -> list[dict[str, Any]]:
        """Every job they are preparing for, hottest first: interviewing, applied, saved."""
        ladder, applications = await asyncio.gather(
            self._get("/preparations/ladder"), self._get("/jobs/applications")
        )
        named = {str(a["job_id"]): a for a in applications}
        rooms = []
        for room in ladder.get("rooms") or []:
            app = named.get(str(room["job_id"]))
            if not app or app.get("status") not in _LIVE:
                continue
            evidence, rehearsal = room.get("evidence") or {}, room.get("rehearsal") or {}
            # This job's own CV. `cv_badge` answers for the company, and claimed a CV was ready
            # for a second job there that had none (2026-12-24).
            cv_version = app.get("tailored_version")
            levels = room.get("levels") or []
            raw_steps = room.get("steps")
            steps = (
                [int(s) for s in raw_steps[:4]]
                if isinstance(raw_steps, list) and len(raw_steps) >= 4
                else _infer_steps(evidence, rehearsal, levels)
            )
            rooms.append(
                {
                    "job_id": str(room["job_id"]),
                    "title": app.get("title"),
                    "company": app.get("company"),
                    "stage": app["status"],
                    "has_tailored_cv": cv_version is not None,
                    "cv_version": cv_version,
                    "source_url": app.get("source_url"),
                    "listing_venue": app.get("listing_venue"),
                    "listing_confidence": app.get("listing_confidence"),
                    "interview_on": app.get("interview_on"),
                    "ready_pct": room.get("pct") or 0,
                    "steps": steps,
                    "current_step": int(room.get("current_step") or _current_step(steps)),
                    "requirements_shown": evidence.get("answered") or 0,
                    "requirements_asked": evidence.get("total") or 0,
                    "stories_rehearsed": rehearsal.get("answered") or 0,
                    "stories_to_rehearse": rehearsal.get("total") or 0,
                    "skills": [
                        {
                            "key": str(s.get("key") or s["name"]),
                            "skill": s["name"],
                            "you": s.get("held") or 0,
                            "asked": s.get("required"),
                            "has_drill": bool(s.get("has_drill", True)),
                        }
                        for s in levels
                    ],
                }
            )
        rooms.sort(
            key=lambda r: (
                -_LIVE.index(r["stage"]),
                r["interview_on"] or "9999-12-31",
                not r["has_tailored_cv"] if r["stage"] == "saved" else False,
                r["requirements_asked"] == 0,
                -r["ready_pct"],
            )
        )
        return rooms

    async def jobs_read(self) -> list[str]:
        """Rooms whose requirements Myro has already worked out. Quicker than `rooms`."""
        ladder = await self._get("/preparations/ladder")
        return [str(r["job_id"]) for r in ladder.get("rooms") or [] if (r.get("evidence") or {}).get("total")]

    async def requirements(self, job_id: str) -> list[dict[str, Any]]:
        """What one job asks for, and what of theirs answers it: covered, weak or gap.

        The first read of a job makes Myro work it out, which takes several seconds.
        """
        got = await self._kept_read(
            f"coverage:{job_id}", lambda: self._send("POST", "/cv/jd-coverage", {"job_id": job_id})
        )
        return [
            {
                "requirement": r["requirement"],
                "status": r["status"],
                "story_id": r.get("story_id"),
                "proof": r.get("story_pointer") or r.get("story_title") or "",
            }
            for r in got.get("requirements") or []
        ]

    async def role_skills(self) -> dict[str, Any]:
        """What live jobs for their target role ask for, most wanted first."""
        path = await self._get("/career-skill-path")
        anchor = path.get("anchor") or {}
        cards = []
        for card in anchor.get("cards") or []:
            demand = card.get("demand") or {}
            key = str(card.get("taxonomy_key") or card.get("display_name") or "")
            cards.append(
                {
                    "key": key,
                    "skill": card.get("display_name") or card.get("taxonomy_key"),
                    "you": card.get("current_level") or 0,
                    "asked": card.get("required_level"),
                    "has_drill": bool(card.get("drillable", True)),
                    "on_cv": card.get("state") != "not_evidenced",
                    "jobs_asking": demand.get("job_count"),
                }
            )
        cards.sort(key=lambda c: -(c["jobs_asking"] or 0))
        return {
            "role": (path.get("snapshot") or {}).get("role_title"),
            "live_jobs_read": anchor.get("job_count"),
            "skills": cards[:15],
        }

    # ── the market, and what Myro sells ──────────────────────────────────────

    async def demand(self, city: str) -> dict[str, Any]:
        """Skills live jobs in a city ask for. Unknown city: the ones Myro can answer for."""
        found = await self._get(f"/jobs/skill-demand?city={quote(city.strip().title())}")
        if found.get("skills"):
            return {"city": found["city"], "days": 30, "skills": found["skills"]}
        cities = (await self._get("/jobs/skill-demand/cities")).get("cities") or []
        return {"city": city, "skills": [], "cities_with_numbers": [c["city"] for c in cities]}

    async def packs(self) -> list[dict[str, Any]]:
        found = (await self._get("/api/catalogue")).get("products") or []
        return [
            {
                "pack": _PACKS[p["alias"]],
                "rupees": p["price_paise"] // 100,
                "coins": p.get("coins"),
                "human_checks": p.get("human_checks"),
            }
            for p in found
            if p.get("available") and p["alias"] in _PACKS
        ]

    async def has_pack(self) -> bool:
        """They have paid: every pack comes with a Human Check."""
        return bool((await self._get("/human-checks")).get("checks"))

    # ── changes. Only ever called for something the person just did ───────────

    async def save_job(self, job_id: str) -> None:
        await self._send("POST", f"/jobs/save/{quote(job_id, safe='')}")

    async def follow(self, company: str) -> None:
        await self._send("POST", "/users/me/following/companies", {"company_name": company})

    async def remember(self, fact: str) -> None:
        await self._send("POST", "/memory", {"kind": "preference", "text": fact})

    async def save_story(self, job_id: str | None, requirement: str, answer: str) -> None:
        body = {"job_id": job_id, "requirement": requirement[:400], "answer": answer[:4000]}
        await self._send("POST", "/cv/jd-coverage/answer", body)

    async def mark_rehearsed(self, job_id: str, story_id: str) -> None:
        path = f"/preparations/{quote(job_id, safe='')}/rehearsal"
        await self._send("PUT", path, {"story_id": story_id, "rehearsed": True})

    async def set_stage(self, job_id: str, stage: str, on: str | None = None) -> None:
        """Where one of their jobs now stands, and the day of the interview if they named it."""
        path = f"/jobs/applications/{quote(job_id, safe='')}"
        await self._send("PUT", path, {"status": stage, "surface": "mentor"})
        if on:
            await self._send("PUT", f"{path}/interview", {"interview_on": on})

    async def commit(self, kind: str, title: str, payload: dict[str, Any], summary: str = "") -> str:
        """Apply one confirmed action card through Myro's token-scoped write seam (0 coins)."""
        proposal = {
            "kind": kind,
            "title": " ".join(title.split())[:90] or kind.replace("_", " ").capitalize(),
            "summary": " ".join(summary.split())[:220],
            "payload": payload,
        }
        got = await self._send("POST", "/mentor/commit", {"proposal": proposal})
        return str(got.get("summary") or "Saved")

    # ── plumbing ─────────────────────────────────────────────────────────────

    async def _get(self, path: str) -> Any:
        return await self._kept_read(path, lambda: self._send("GET", path))

    async def _kept_read(self, key: str, read: Callable[[], Awaitable[Any]]) -> Any:
        """Two callers wanting the same thing at once share one request. A failure is not kept."""
        if key not in self._kept:
            self._kept[key] = asyncio.ensure_future(read())
        try:
            return await asyncio.shield(self._kept[key])
        except MyroError:
            self._kept.pop(key, None)
            raise

    async def _send(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        # A deploy of Myro drops the connections it holds. A read is asked again; a change is not,
        # because the first one may have gone through.
        for last_try in (False, True) if method == "GET" else (True,):
            try:
                response = await self._client.request(method, path, json=body, headers=self._headers)
                break
            except httpx.HTTPError as exc:
                if last_try or isinstance(exc, httpx.TimeoutException):
                    raise MyroError(503, "Myro did not answer. Try again in a minute.") from exc
        if response.status_code == 401:
            raise MyroError(401, "Your session ended. Sign in again.")
        if response.status_code >= 400:
            raise MyroError(response.status_code, _reason(response))
        return response.json() if response.content else {}


def _reason(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return detail if isinstance(detail, str) else "That did not go through."


def _infer_steps(evidence: dict[str, Any], rehearsal: dict[str, Any], levels: list[dict[str, Any]]) -> list[int]:
    """Mirror `prep_ladder.py` 0/1/2 step states when a fixture omits `steps`."""
    ev_ans, ev_tot = int(evidence.get("answered") or 0), int(evidence.get("total") or 0)
    step1 = 2 if ev_tot > 0 and ev_ans >= ev_tot else (1 if ev_ans > 0 else 0)
    drillable = [s for s in levels if s.get("has_drill", True) and s.get("required")]
    if not drillable or all((s.get("held") or 0) >= (s.get("required") or 0) for s in drillable):
        step2 = 2
    elif any((s.get("held") or 0) > 0 for s in drillable):
        step2 = 1
    else:
        step2 = 0
    reh_ans, reh_tot = int(rehearsal.get("answered") or 0), int(rehearsal.get("total") or 0)
    step3 = 2 if reh_tot > 0 and reh_ans >= reh_tot else (1 if reh_ans > 0 else 0)
    return [step1, step2, step3, 0]


def _current_step(steps: list[int]) -> int:
    for idx, value in enumerate(steps[:4], start=1):
        if value < 2:
            return idx
    return 4

