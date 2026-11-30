-- test-only schema for an isolated database named iot_pipeline_test*.
-- equivalent domain keys/partitioning to the user's schema, without cron/partman setup.
do $$ begin
    if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon; end if;
    if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated; end if;
end $$;
create table if not exists public.devices (
    device_id text primary key, room_name text, created_at timestamptz not null default now()
);
create table if not exists public.readings (
    id uuid not null default gen_random_uuid(),
    device_id text not null references public.devices(device_id),
    measured_at timestamptz not null,
    received_at timestamptz not null default now(),
    temperature_c double precision not null,
    reported_status text not null check (reported_status in ('active','inactive')),
    raw_payload jsonb not null,
    quality_flags jsonb not null default '[]',
    primary key (id, measured_at), unique (device_id, measured_at)
) partition by range(measured_at);
create table if not exists public.readings_default partition of public.readings default;
create table if not exists public.alerts (
    id uuid primary key default gen_random_uuid(),
    alert_type text not null check (alert_type in ('hot','cold','anomaly')),
    message text not null, created_at timestamptz not null default now(), resolved_at timestamptz
);
create table if not exists public.alert_readings (
    alert_id uuid not null references public.alerts(id),
    reading_id uuid not null, measured_at timestamptz not null,
    primary key(alert_id,reading_id,measured_at),
    foreign key(reading_id,measured_at) references public.readings(id,measured_at)
);
