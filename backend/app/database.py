"""Supabase clients, and the one HTTP transport every one of them shares.

Clients:
  - get_supabase_for_token(token) — anon key plus the caller's JWT; RLS applies.
    DECISIONS.md OQ2: a person's own data (`app.private_tables`) is read with
    this, and `test_private_reads_use_user_token.py` holds every signed-in GET
    route to it.
  - get_supabase_admin() — service role; RLS does NOT apply. Shared reference
    data, workers, webhooks, internal and admin routes, and every write of a
    value the server owns (`server_writer`). A route that reads with it must
    filter by the verified caller itself, because nothing in the database will.
  - get_supabase_admin_batch() — the service role with a 120s read timeout,
    for offline sweeps only.
  - get_supabase() — anon key, no user; the base of get_supabase_for_token.

Every PostgREST and Auth call leaves through `_SHARED_TRANSPORT`, which is
where reads are counted (`read_budget`), admitted (`_read_capacity`) and
retried once on a dead pooled connection. `_is_read` decides what a read is.
"""

import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from functools import lru_cache

import httpx
from supabase import Client, create_client
from supabase.lib.client_options import ClientOptions

from app.config import settings
from app.services import read_budget
from app.services.read_capacity import ReadCapacityLimiter

# Hard ceiling on any single PostgREST round-trip. A hung Supabase call must
# not occupy a request thread indefinitely — it fails fast instead of holding
# a threadpool slot for the full client timeout (the 14s 499s we saw). Kept
# generous enough for legitimately heavy reads, tight enough to bound the tail.
_logger = logging.getLogger(__name__)

_POSTGREST_TIMEOUT_SECONDS = 8
_read_capacity = ReadCapacityLimiter(
    max_inflight=settings.supabase_read_max_inflight,
    queue_timeout_seconds=settings.supabase_read_queue_timeout_seconds,
)


def _client_options() -> ClientOptions:
    return ClientOptions(postgrest_client_timeout=_POSTGREST_TIMEOUT_SECONDS)


# A PostgREST function call: `/rest/v1/rpc/<name>`, however the base URL is mounted.
_RPC_PATH = re.compile(r"/rest/v1/rpc/([A-Za-z0-9_]+)$")


class _ReadOnlyFunctions:
    """The public functions the database declares cannot write.

    supabase-py calls every function with POST, so the method cannot tell a
    function read from a write, and every function read used to leave the
    transport as a write: uncounted by `read_budget`, outside the read-capacity
    gate, never retried on a dead pooled connection. `/companies/{name}/jobs`
    logged `reads=0` on every slow request because its one read is a function
    (ARCHITECTURE_READ_PATH.md §48).

    STABLE and IMMUTABLE are the database's declaration that a function cannot
    write — Postgres refuses INSERT/UPDATE/DELETE inside one — so the names come
    from the database (`read_only_function_names()`), asked once per process,
    not from a list here that a new function would silently fall out of.

    Until the answer arrives, or while asking fails, every function call is
    treated as a write — what the transport always did — and asking again waits
    a minute. A thread that finds another thread asking does not wait for it.
    """

    RETRY_SECONDS = 60.0

    def __init__(self, ask: Callable[[], Iterable[str]]) -> None:
        self._ask = ask
        self._names: frozenset[str] | None = None
        self._next_ask = 0.0
        self._lock = threading.Lock()

    def __contains__(self, name: object) -> bool:
        names = self._names
        if names is None:
            names = self._answer()
        return name in names

    def _answer(self) -> frozenset[str]:
        if not self._lock.acquire(blocking=False):
            return frozenset()
        try:
            if self._names is not None:
                return self._names
            now = time.monotonic()
            if now < self._next_ask:
                return frozenset()
            self._next_ask = now + self.RETRY_SECONDS
            try:
                self._names = frozenset(self._ask())
            except Exception as exc:  # noqa: BLE001 — a classification must never fail the call it classifies
                _logger.warning(
                    "metric db.read_only_functions_unknown reason=%s retry_s=%d",
                    exc.__class__.__name__,
                    self.RETRY_SECONDS,
                )
                return frozenset()
            return self._names
        finally:
            self._lock.release()


def _ask_database_for_read_only_functions() -> list[str]:
    # GET, so this call is itself a plain read and never asks the question it answers.
    rows = get_supabase_admin().rpc("read_only_function_names", {}, get=True).execute().data
    return [str(name) for name in rows or []]


_read_only_functions = _ReadOnlyFunctions(_ask_database_for_read_only_functions)


def _is_read(request: httpx.Request) -> bool:
    """A table read (GET/HEAD), or a call to a function that cannot write."""
    if request.method in ("GET", "HEAD"):
        return True
    if request.method != "POST":
        return False
    call = _RPC_PATH.search(request.url.path)
    return call is not None and call.group(1) in _read_only_functions


class _RetryingHTTPTransport(httpx.HTTPTransport):
    """Retries a read once on a transient pooled-connection failure.

    httpx/httpcore's built-in ``retries=`` only covers the TCP-connect phase
    (``ConnectError``/``ConnectTimeout``). It does NOT cover a connection that
    was already established, sat idle in the keep-alive pool, got closed by
    Supabase's edge between requests, and only fails once httpx reuses it and
    tries to read a response — exactly the shape of the prod 500s on
    ``/companies/{name}`` (``httpcore.ReadError``/``RemoteProtocolError``
    inside ``_receive_response_headers``, after the request was already sent
    on a connection the pool believed was still alive). This is a well-known
    gap in pooled HTTP clients (same class of bug urllib3's Retry(connect=,
    read=) exists for) — disabling HTTP/2 (see below) fixed the H2-specific
    manifestation but not this more general one.

    Reads only (``_is_read``): a failure here happens strictly after
    ``_send_request_body`` succeeds, so for a write the request may already
    have reached the server — blindly retrying a POST/PATCH risks a double
    write. A table read or a call to a function that cannot write is safe to
    retry once on a fresh connection.
    """

    _RETRYABLE = (httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        # Bound reads at the application boundary, before they claim a scarce
        # database worker.  We leave writes outside this short queue so a
        # retrying reader can never delay a user mutation; write idempotency
        # has its own contracts.
        if _is_read(request):
            # Every read in the process leaves through here, sequential or
            # fanned out, admin client or token client. That makes this the
            # only honest place to count a request's reads — see
            # app/services/read_budget.py for why the fan-out seam was not.
            read_budget.record_read()
            with _read_capacity.claim():
                return self._send(request, retry=True)
        return self._send(request, retry=False)

    def _send(self, request: httpx.Request, *, retry: bool) -> httpx.Response:
        # Timed here, inside the read-capacity claim: the wait for a slot is a
        # queue, the trip is the query. A Notice names a slow trip's caller.
        started = time.perf_counter()
        try:
            return super().handle_request(request)
        except self._RETRYABLE:
            if not retry:
                raise
            return super().handle_request(request)
        finally:
            read_budget.record_round_trip((time.perf_counter() - started) * 1000.0)


# ONE transport, shared by every client this module builds.
#
# The transport owns the httpcore connection pool; the httpx client owns the
# headers. That split is the whole reason this is safe, and it is the ONLY safe
# way to get connection reuse here:
#
#   `get_supabase_for_token` MUTATES a client — `client.postgrest.auth(token)`
#   writes `Authorization` into that client's own headers. Caching the CLIENT
#   (an `@lru_cache` on `get_supabase`, the obvious-looking "make it faster"
#   change) would therefore share one Authorization header across every
#   concurrent authed request: user A's query could execute under user B's
#   token, and RLS would hand back B's rows. A cross-user data leak, from a
#   one-line performance change. Do not do it.
#
# Sharing the TRANSPORT leaks nothing — no token ever touches it — while giving
# the reuse that actually mattered: previously every authed request built a
# client with an empty pool, so a 6-way fan-out opened six fresh TLS connections
# to Supabase. That is the most likely cause of the `fanout.slow` outliers where
# trivial reads (`get_current_score`, `next_version_number`) cost ~430ms against
# this path's ~165ms one-round-trip floor.
#
# httpcore's sync pool is threadsafe, which the fan-outs require — they call
# through this from several threads at once.
#
# Keepalive is sized to `supabase_read_max_inflight` (40): the app will not hold
# more concurrent reads than that, so a warm connection per in-flight read is
# the useful ceiling. Below it, the surplus reads pay a handshake anyway.
_SHARED_TRANSPORT = _RetryingHTTPTransport(
    http2=False,
    limits=httpx.Limits(
        max_connections=100,
        max_keepalive_connections=max(20, settings.supabase_read_max_inflight),
    ),
)


def _force_postgrest_http1(client: Client) -> Client:
    """postgrest hardcodes ``http2=True`` on its httpx session. A
    long-lived (lru_cached) client plus an HTTP/2 keepalive pool throws
    ``httpcore.RemoteProtocolError: Server disconnected`` whenever Supabase
    drops an idle connection and httpx then reuses the now-dead one — a 500
    with no partial body, independent of query content. HTTP/2 buys a
    synchronous request/response client nothing (no multiplexing), so rebuild
    the PostgREST session as HTTP/1.1, which reconnects cleanly on an idle drop.
    Also swaps in ``_RetryingHTTPTransport`` (see above) — HTTP/1.1 alone
    doesn't eliminate stale-connection reuse, only the H2-specific crash mode.
    Mirrors the exact factory params (base_url / headers / timeout /
    follow_redirects) so behaviour is otherwise unchanged.

    The transport (and therefore the connection pool) is shared; the session,
    and with it the Authorization header, stays per-client. See
    ``_SHARED_TRANSPORT``.
    """
    old = client.postgrest.session
    client.postgrest.session = httpx.Client(
        base_url=old.base_url,
        headers=old.headers,
        timeout=old.timeout,
        follow_redirects=True,
        transport=_SHARED_TRANSPORT,
    )
    return client


def _force_auth_http1(client: Client) -> Client:
    """The Auth (GoTrue) client gets the fix `_force_postgrest_http1` gave PostgREST.

    gotrue builds its own httpx client with ``http2=True``. When Supabase drops
    an idle HTTP/2 connection, the next call on it dies with
    ``AuthRetryableError: Server disconnected`` — eight times in prod between
    2026-10-05 and 10-09, every one a partner SSO call (`create_user`, the
    magic-link mint) answered with a 500 at the front door. HTTP/1.1 through the
    shared transport discards a connection the peer closed before reusing it.
    The service key travels in each request's headers, never in the transport.
    """
    shared = httpx.Client(
        transport=_SHARED_TRANSPORT,
        timeout=client.auth._http_client.timeout,
        follow_redirects=True,
    )
    client.auth._http_client = shared
    client.auth.admin._http_client = shared
    return client


@lru_cache(maxsize=1)
def get_supabase_admin() -> Client:
    """Service role client — RLS does not apply; see the module docstring."""
    return _force_auth_http1(
        _force_postgrest_http1(
            create_client(
                settings.supabase_url,
                settings.supabase_service_key,
                options=_client_options(),
            )
        )
    )


@lru_cache(maxsize=1)
def get_supabase_admin_batch() -> Client:
    """Service role client for BATCH work, with a batch-sized read timeout.

    ``_POSTGREST_TIMEOUT_SECONDS`` is 8s because a web request that has not
    answered in 8s has already failed its user. A corpus sweep is not a web
    request: a corpus-wide anti-join legitimately runs for tens of seconds, and
    inheriting the web tier's deadline made a healthy 2s query look like an
    outage. Offline callers only — never wire this into a route, or a slow query
    holds a request thread for a minute instead of failing fast.
    """
    return _force_postgrest_http1(
        create_client(
            settings.supabase_url,
            settings.supabase_service_key,
            options=ClientOptions(postgrest_client_timeout=120),
        )
    )


def get_supabase() -> Client:
    """Anon client — respects RLS. Use in user-facing FastAPI routes."""
    return _force_postgrest_http1(
        create_client(
            settings.supabase_url,
            settings.supabase_anon_key,
            options=_client_options(),
        )
    )


_TOKEN_SCOPED = "_myro_token_scoped"


def get_supabase_for_token(token: str) -> Client:
    """Anon client with the user's JWT attached for RLS-protected PostgREST calls."""
    client = get_supabase()
    client.postgrest.auth(token)
    setattr(client, _TOKEN_SCOPED, True)
    return client


def server_writer(db: Client) -> Client:
    """The client that writes a value the server owns (DECISIONS OQ2).

    A person may read their own score, skills, matches, piles, persona and merge
    verdicts, but only the server computes them, so RLS gives `authenticated`
    no write on those tables. A repository that was handed the caller's token
    to read still writes these through the service role; any other client
    (a worker's, a test's) writes as itself.
    """
    return get_supabase_admin() if getattr(db, _TOKEN_SCOPED, False) is True else db
