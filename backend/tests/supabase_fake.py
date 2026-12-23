"""Shared in-memory Supabase/PostgREST test adapter (ADR-0028).

Replaces ad-hoc per-file `_FakeSupabase` / `_Db` / `_Query` / `_Table` stubs
across `backend/tests/`. New backend tests touching Supabase use this adapter;
existing tests with bespoke stubs migrate onto it as they are touched.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


@dataclass
class FakeResult:
    data: Any
    count: int | None = None


@dataclass(frozen=True)
class QueryRecord:
    table: str
    op: str
    filters: list[tuple[str, str, Any]] = field(default_factory=list)
    payload: Any = None
    limit: int | None = None
    order: list[tuple[str, bool]] = field(default_factory=list)

    def filter_map(self) -> dict[str, Any]:
        """Convenience dict matching common test assertions: `col` for eq, `col__in` for in_."""
        out: dict[str, Any] = {}
        for op, col, val in self.filters:
            key = col if op == "eq" else f"{col}__{op}"
            out[key] = val
        return out


def _matches_filter(row: dict[str, Any], op: str, col: str, val: Any, *, strict: bool) -> bool:
    if not strict and op != "or" and col not in row:
        return True
    actual = row.get(col)
    if op == "or":
        return any(
            str(row.get(name)) == wanted
            for name, _, wanted in (term.split(".", 2) for term in str(val).split(","))
        )
    if op == "eq":
        return actual == val
    if op == "neq":
        return actual != val
    if op == "in":
        return actual in val
    if op == "is":
        if val == "null" or val is None:
            return actual is None
        if val == "true":
            return actual is True
        if val == "false":
            return actual is False
        return actual is val
    if op == "not_is":
        if val == "null" or val is None:
            return actual is not None
        if val == "true":
            return actual is not True
        if val == "false":
            return actual is not False
        return actual is not val
    if op == "gt":
        return actual is not None and actual > val
    if op == "gte":
        return actual is not None and actual >= val
    if op == "lt":
        return actual is not None and actual < val
    if op == "lte":
        return actual is not None and actual <= val
    if op == "ilike":
        if actual is None:
            return False
        needle = str(val).replace("%", "").lower()
        return needle in str(actual).lower()
    return True


class _NotProxy:
    def __init__(self, query: "_FakeQuery") -> None:
        self._query = query

    def is_(self, col: str, val: Any) -> "_FakeQuery":
        self._query._filters.append(("not_is", col, val))
        return self._query

    def in_(self, col: str, vals: Any) -> "_FakeQuery":
        self._query._filters.append(("not_in", col, list(vals)))
        return self._query


class _FakeQuery:
    def __init__(self, db: "InMemorySupabase", table: str) -> None:
        self._db = db
        self._table = table
        self._op = "select"
        self._payload: Any = None
        self._on_conflict: str | None = None
        self._filters: list[tuple[str, str, Any]] = []
        self._order: list[tuple[str, bool]] = []
        self._limit: int | None = None
        self._range: tuple[int, int] | None = None
        self._single = False
        self._maybe_single = False
        self._want_count = False
        self.not_ = _NotProxy(self)

    def select(self, *_cols: Any, count: str | None = None, **_kw: Any) -> "_FakeQuery":
        if self._op == "select":
            self._want_count = count is not None
        return self

    def insert(self, payload: dict[str, Any] | list[dict[str, Any]]) -> "_FakeQuery":
        self._op = "insert"
        self._payload = payload
        return self

    def upsert(
        self,
        payload: dict[str, Any] | list[dict[str, Any]],
        *,
        on_conflict: str | None = None,
        **_kw: Any,
    ) -> "_FakeQuery":
        self._op = "upsert"
        self._payload = payload
        self._on_conflict = on_conflict
        return self

    def update(self, payload: dict[str, Any]) -> "_FakeQuery":
        self._op = "update"
        self._payload = payload
        return self

    def delete(self) -> "_FakeQuery":
        self._op = "delete"
        return self

    def eq(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("eq", col, val))
        return self

    def neq(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("neq", col, val))
        return self

    def in_(self, col: str, vals: Any) -> "_FakeQuery":
        self._filters.append(("in", col, list(vals)))
        return self

    def is_(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("is", col, val))
        return self

    def or_(self, terms: str) -> "_FakeQuery":
        """PostgREST `or=(a.eq.x,b.eq.y)`; equality terms only."""
        self._filters.append(("or", "", terms))
        return self

    def gt(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("gt", col, val))
        return self

    def gte(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("gte", col, val))
        return self

    def lt(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("lt", col, val))
        return self

    def lte(self, col: str, val: Any) -> "_FakeQuery":
        self._filters.append(("lte", col, val))
        return self

    def ilike(self, col: str, pattern: str) -> "_FakeQuery":
        self._filters.append(("ilike", col, pattern))
        return self

    def order(self, col: str, *, desc: bool = False, **_kw: Any) -> "_FakeQuery":
        self._order.append((col, desc))
        return self

    def limit(self, n: int) -> "_FakeQuery":
        self._limit = n
        return self

    def range(self, start: int, end: int) -> "_FakeQuery":
        self._range = (start, end)
        return self

    def single(self) -> "_FakeQuery":
        self._single = True
        return self

    def maybe_single(self) -> "_FakeQuery":
        self._maybe_single = True
        return self

    def _row_matches(self, row: dict[str, Any]) -> bool:
        for op, col, val in self._filters:
            if op == "not_in":
                if self._db.strict_filters or col in row:
                    if row.get(col) in val:
                        return False
            elif not _matches_filter(row, op, col, val, strict=self._db.strict_filters):
                return False
        return True

    def execute(self) -> FakeResult:
        self._db.queries.append(
            QueryRecord(
                table=self._table,
                op=self._op,
                filters=list(self._filters),
                payload=deepcopy(self._payload),
                limit=self._limit,
                order=list(self._order),
            )
        )
        rows = self._db.tables.setdefault(self._table, [])

        if self._op == "insert":
            batch = self._payload if isinstance(self._payload, list) else [self._payload]
            copies = [deepcopy(item) for item in batch]
            if self._db.auto_ids:
                for offset, copy in enumerate(copies, start=len(rows) + 1):
                    copy.setdefault("id", f"{self._table}-{offset}")
            rows.extend(copies)
            self._db.inserted.setdefault(self._table, []).extend(deepcopy(copies))
            return FakeResult(data=copies)

        if self._op == "upsert":
            batch = self._payload if isinstance(self._payload, list) else [self._payload]
            keys = [k.strip() for k in (self._on_conflict or "").split(",") if k.strip()]
            written: list[dict[str, Any]] = []
            for item in batch:
                copy = deepcopy(item)
                replaced = False
                if keys:
                    for idx, existing in enumerate(rows):
                        if all(existing.get(k) == copy.get(k) for k in keys):
                            rows[idx] = {**existing, **copy}
                            written.append(deepcopy(rows[idx]))
                            replaced = True
                            break
                if not replaced:
                    rows.append(copy)
                    written.append(deepcopy(copy))
            self._db.inserted.setdefault(self._table, []).extend(deepcopy(written))
            return FakeResult(data=written)

        if self._op == "update":
            self._db.updated.setdefault(self._table, []).append(deepcopy(self._payload))
            updated_rows: list[dict[str, Any]] = []
            for row in rows:
                if self._row_matches(row):
                    row.update(deepcopy(self._payload))
                    updated_rows.append(deepcopy(row))
            return FakeResult(data=updated_rows)

        if self._op == "delete":
            kept: list[dict[str, Any]] = []
            removed: list[dict[str, Any]] = []
            for row in rows:
                if self._row_matches(row):
                    removed.append(deepcopy(row))
                else:
                    kept.append(row)
            self._db.tables[self._table] = kept
            self._db.deleted.setdefault(self._table, []).extend(deepcopy(removed))
            return FakeResult(data=removed)

        # select
        matched = [deepcopy(row) for row in rows if self._row_matches(row)]
        total = len(matched)
        for col, desc in reversed(self._order):
            matched.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=desc)
        if self._range is not None:
            start, end = self._range
            matched = matched[start : end + 1]
        if self._limit is not None:
            matched = matched[: self._limit]

        count = total if self._want_count else None
        if self._single:
            if len(matched) != 1:
                raise RuntimeError(f"Expected 1 row in {self._table}, got {len(matched)}")
            return FakeResult(data=matched[0], count=count)
        if self._maybe_single:
            return FakeResult(data=matched[0] if matched else None, count=count)
        return FakeResult(data=matched, count=count)


class _FakeRpc:
    def __init__(self, db: "InMemorySupabase", name: str, params: dict[str, Any]) -> None:
        self._db = db
        self._name = name
        self._params = params

    def execute(self) -> FakeResult:
        self._db.rpc_calls.append((self._name, deepcopy(self._params)))
        handler = self._db.rpcs.get(self._name)
        if isinstance(handler, Exception):
            raise handler
        if callable(handler):
            out = handler(self._params)
            return out if isinstance(out, FakeResult) else FakeResult(data=out)
        return FakeResult(data=deepcopy(handler))


class InMemorySupabase:
    """In-memory PostgREST client adapter for backend unit and router tests.

    Args:
        tables: Initial table rows keyed by table name.
        rpcs: Mapping of RPC name -> return value, Exception, or callable(params).
        strict_filters: When True (default), filters match row keys strictly.
            Set False when stub rows intentionally omit filter columns.
        auto_ids: Give inserted rows an `id`, as the database does, for code
            that reads back the row it just made.
    """

    def __init__(
        self,
        tables: dict[str, list[dict[str, Any]]] | None = None,
        *,
        rpcs: dict[str, Any | Exception | Callable[[dict[str, Any]], Any]] | None = None,
        strict_filters: bool = True,
        auto_ids: bool = False,
    ) -> None:
        self.auto_ids = auto_ids
        self.tables: dict[str, list[dict[str, Any]]] = {
            k: [deepcopy(row) for row in v] for k, v in (tables or {}).items()
        }
        self.rpcs: dict[str, Any] = dict(rpcs or {})
        self.strict_filters = strict_filters
        self.queries: list[QueryRecord] = []
        self.inserted: dict[str, list[dict[str, Any]]] = {}
        self.updated: dict[str, list[dict[str, Any]]] = {}
        self.deleted: dict[str, list[dict[str, Any]]] = {}
        self.rpc_calls: list[tuple[str, dict[str, Any]]] = []

    def table(self, name: str) -> _FakeQuery:
        return _FakeQuery(self, name)

    from_ = table

    def rpc(self, name: str, params: dict[str, Any] | None = None) -> _FakeRpc:
        return _FakeRpc(self, name, dict(params or {}))
