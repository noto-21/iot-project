-- apply after the partitioned four-table schema supplied in chat.
-- existing seed readings remain intact and receive an empty processing object.
begin;

alter table public.readings
    add column if not exists processing jsonb not null default '{}'::jsonb;

-- separate operational counters from the four domain entities.
create schema if not exists backend_internal;
revoke all on schema backend_internal from public, anon, authenticated;
create table if not exists backend_internal.ingestion_events (
    id uuid primary key,
    outcome text not null check (outcome in ('accepted', 'duplicate', 'rejected')),
    received_at timestamptz not null,
    reason text
);
alter table backend_internal.ingestion_events enable row level security;
revoke all on backend_internal.ingestion_events from public, anon, authenticated;

commit;
