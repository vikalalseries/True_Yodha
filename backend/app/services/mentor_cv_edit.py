"""mentor_cv_edit — a confirmed Mentor card, applied to a master CV's structure.

Pure: a `cv_structured` dict and a card's payload in, a new dict and a plain
list of what changed out. Writing it, validating it for storage (R-CV1) and
saving the revision (SE1) belong to `mentor_commit`; this only edits.

Two rules keep a confirmed card from damaging a CV:

* **Find or refuse.** A role or bullet the card names must match exactly one
  thing on the CV. A near miss is an error the person can read, never a
  guess that edits the wrong job.
* **Nothing is invented.** Contact fields change only to a value the card
  carries, and a bullet is the text on the card, character for character.
"""
from __future__ import annotations

import copy
from typing import Any

from app.services.mentor_proposals import EditMasterCvPayload


class CvPatchError(Exception):
    """A card that cannot be applied to this CV. `str(exc)` is for the person."""


def _key(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


def _find_role(experience: list[dict[str, Any]], company: str, role: str) -> dict[str, Any]:
    hits = [
        row for row in experience
        if _key(row.get("company")) == _key(company) and _key(row.get("role")) == _key(role)
    ]
    if len(hits) != 1:
        raise CvPatchError(
            f"I couldn't find {role} at {company} on your CV."
            if not hits else f"{role} at {company} appears more than once on your CV."
        )
    return hits[0]


def apply(structured: dict[str, Any], payload: EditMasterCvPayload) -> tuple[dict[str, Any], list[str]]:
    """`(new_structured, changes)`. `changes` empty means it was already there."""
    new = copy.deepcopy(structured)
    changes: list[str] = []
    experience: list[dict[str, Any]] = new.setdefault("experience", [])

    if payload.contact:
        contact = new.setdefault("contact", {})
        for field, value in payload.contact.model_dump().items():
            value = (value or "").strip()
            if value and contact.get(field) != value:
                contact[field] = value
                changes.append(f"contact {field}")

    for field in ("summary", "skills_line"):
        value = getattr(payload, field)
        if value and new.get(field) != value:
            new[field] = value
            changes.append(field.replace("_", " "))

    if payload.role_update:
        u = payload.role_update
        row = _find_role(experience, u.company, u.old_role)
        for field, value in (("role", u.new_role), ("dates", u.new_dates), ("location", u.new_location)):
            if value and value.strip() and row.get(field) != value.strip():
                row[field] = value.strip()
                changes.append(f"{u.company} {field}")

    if payload.add_role:
        a = payload.add_role
        if any(_key(r.get("company")) == _key(a.company) and _key(r.get("role")) == _key(a.role)
               and _key(r.get("dates")) == _key(a.dates) for r in experience):
            pass  # the same card tapped twice must not stack a second copy
        else:
            experience.insert(0, {
                "company": a.company.strip(), "role": a.role.strip(), "dates": a.dates.strip(),
                "location": (a.location or "").strip(),
                "bullets": [b.strip() for b in a.bullets if b.strip()],
            })
            changes.append(f"new role {a.role} at {a.company}")

    if payload.bullet_edit:
        b = payload.bullet_edit
        row = _find_role(experience, b.company, b.role)
        bullets: list[str] = row.setdefault("bullets", [])
        text = b.new_text.strip()
        if b.old_text and b.old_text.strip():
            at = [i for i, existing in enumerate(bullets) if _key(existing) == _key(b.old_text)]
            if len(at) != 1:
                raise CvPatchError("I couldn't find that bullet on your CV any more.")
            if bullets[at[0]] != text:
                bullets[at[0]] = text
                changes.append(f"bullet at {b.company}")
        elif not any(_key(existing) == _key(text) for existing in bullets):
            bullets.append(text)
            changes.append(f"new bullet at {b.company}")

    return new, changes
