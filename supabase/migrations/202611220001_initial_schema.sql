-- minimal temperature monitoring schema matching noah's mqtt message.
-- apply to the intended supabase project using the sql editor or migrations.
begin;

create table public.devices (
    device_id text primary key,
    room_name text,
    created_at timestamptz not null default now()
);

create table public.readings (
    id uuid primary key default gen_random_uuid(),
    device_id text not null references public.devices(device_id),
    measured_at timestamptz not null,
    received_at timestamptz not null default now(),
    temperature_c double precision not null,
    reported_status text not null check (reported_status in ('active', 'inactive')),
    quality_flags jsonb not null default '[]'::jsonb,
    raw_payload jsonb not null,
    constraint readings_device_time_unique unique (device_id, measured_at),
    constraint readings_temperature_finite check (
        temperature_c > '-Infinity'::double precision
        and temperature_c < 'Infinity'::double precision
    ),
    constraint readings_flags_array check (jsonb_typeof(quality_flags) = 'array'),
    constraint readings_raw_object check (jsonb_typeof(raw_payload) = 'object')
);

create table public.alerts (
    id uuid primary key default gen_random_uuid(),
    reading_id uuid not null references public.readings(id),
    alert_type text not null check (alert_type in ('hot', 'cold', 'anomaly')),
    message text not null,
    created_at timestamptz not null default now(),
    unique (reading_id, alert_type)
);

create table public.events_logging (
    id uuid primary key default gen_random_uuid(),
    device_id text references public.devices(device_id),
    event_type text not null check (
        event_type in ('rejected', 'duplicate', 'connection_error', 'connection_restored')
    ),
    message text not null,
    created_at timestamptz not null default now()
);

-- room names remain unset until the team agrees on a mapping.
insert into public.devices (device_id) values ('temp-sensor-001');

create index readings_measured_at_idx on public.readings (measured_at);
create index alerts_created_at_idx on public.alerts (created_at);
create index events_logging_created_at_idx on public.events_logging (created_at);

-- access is through the backend; browser access is not enabled by this migration.
alter table public.devices enable row level security;
alter table public.readings enable row level security;
alter table public.alerts enable row level security;
alter table public.events_logging enable row level security;
revoke all on public.devices, public.readings, public.alerts, public.events_logging
    from anon, authenticated;

commit;
