-- Which public functions only read: the database's own word for it.
--
-- supabase-py calls every function with POST, and the API's HTTP transport
-- told reads from writes by method, so function reads were never counted
-- against a request's read budget, never admitted through the read-capacity
-- gate, and never retried on a dead pooled connection. STABLE and IMMUTABLE
-- are the database's declaration that a function cannot write (Postgres
-- refuses INSERT/UPDATE/DELETE inside one), so the transport asks for these
-- names once per process instead of keeping its own list
-- (ARCHITECTURE_READ_PATH.md §48).
--
-- A name counts as read-only only when every overload of it is.
create or replace function public.read_only_function_names()
returns setof text
language sql
stable
set search_path = ''
as $$
  select p.proname::text
  from pg_catalog.pg_proc p
  where p.pronamespace = 'public'::regnamespace
    and p.prokind = 'f'
  group by p.proname
  having bool_and(p.provolatile in ('s', 'i'))
$$;

revoke all on function public.read_only_function_names() from public, anon, authenticated;
grant execute on function public.read_only_function_names() to service_role;
