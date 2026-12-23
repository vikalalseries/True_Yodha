"""Open-role counts per door role, for a partner page that states them.

The Finlatics page says how many jobs each role has open. It must say the
number the first screen will show a learner a minute later, so it reads the
same roles with the same phrases (`services/role_door`), uncached.

Usage (from backend/):
    PYTHONPATH=. .venv/bin/python -m scripts.role_door_counts
"""
from __future__ import annotations

from collections import Counter
from datetime import date

from app.database import get_supabase_admin
from app.repositories.jobs import JobsRepository
from app.services import role_door


def main() -> None:
    admin = get_supabase_admin()
    repo = JobsRepository(admin, admin)
    print(f"as of {date.today().isoformat()}")
    for role in role_door.ROLES:
        rows = repo.live_title_phrases(role.phrases, limit=role_door.WINDOW)
        companies = Counter(str(row.get("company_name") or "") for row in rows if row.get("company_name"))
        total = f"{len(rows)}+" if len(rows) >= role_door.WINDOW else str(len(rows))
        top = ", ".join(name for name, _ in companies.most_common(4))
        print(f"{role.label:20} {total:>5} open  {len(companies):>3} companies  top: {top}")


if __name__ == "__main__":
    main()
