-- run after the partitioned schema supplied in chat, not the older local migration.
-- 100 readings per seven-day period across four rooms, not 100 per room.
-- fixed dates and deterministic values make reruns reproducible.
begin;
set local time zone 'UTC';

create schema if not exists fake;
revoke all on schema fake from public, anon, authenticated;

-- remember only devices created by this script, so cleanup preserves existing devices.
create table if not exists fake.created_devices (device_id text primary key);
revoke all on fake.created_devices from public, anon, authenticated;

with added as (
    insert into public.devices (device_id, room_name, created_at)
    values
        ('fake-living-room', 'fake living room', '2026-10-01 00:00:00+00'),
        ('fake-bedroom', 'fake bedroom', '2026-10-01 00:00:00+00'),
        ('fake-kitchen', 'fake kitchen', '2026-10-01 00:00:00+00'),
        ('fake-basement', 'fake basement', '2026-10-01 00:00:00+00')
    on conflict (device_id) do nothing
    returning device_id
)
insert into fake.created_devices select device_id from added
on conflict do nothing;

-- four simultaneous room readings per sample; 25 samples per week gives 100 readings.
with settings as (
    select timestamptz '2026-10-01 00:00:00+00' as starts_at,
           timestamptz '2026-11-27 00:00:00+00' as ends_at
), samples as (
    select sample_number, starts_at + sample_number * interval '7 days' / 25 as measured_at
    from settings cross join generate_series(0, 203) as series(sample_number)
    where starts_at + sample_number * interval '7 days' / 25 < ends_at
), rooms as (
    select * from (values
        ('fake-living-room', 22.0, 0),
        ('fake-bedroom', 21.0, 1),
        ('fake-kitchen', 22.5, 2),
        ('fake-basement', 20.0, 3)
    ) as room(device_id, baseline, room_number)
), scenarios as (
    select *, case
        when device_id = 'fake-kitchen' and sample_number % 50 in (20, 21)
            then 'isolated_spike'
        when device_id = 'fake-basement' and sample_number % 60 in (35, 36)
            then 'cold_drop'
        when sample_number % 75 between 55 and 60 then 'whole_house_warming'
        else 'normal'
    end as scenario
    from samples cross join rooms
), temperatures as (
    select *, round((baseline
        + 0.6 * sin(2 * pi() * extract(hour from measured_at) / 24.0)
        + 0.15 * sin(sample_number * 1.7 + room_number)
        + case scenario
            when 'isolated_spike' then 6.0
            when 'cold_drop' then -3.5
            when 'whole_house_warming' then 1.0
            else 0.0
          end)::numeric, 2)::double precision as temperature_c
    from scenarios
)
insert into public.readings (
    device_id, measured_at, received_at, temperature_c,
    reported_status, raw_payload, quality_flags
)
select device_id, measured_at, measured_at + interval '1 second', temperature_c,
       'active', jsonb_build_object(
           'device_id', device_id,
           'timestamp', measured_at,
           'metrics', jsonb_build_object('temperature', temperature_c, 'units', 'C'),
           'status', 'active',
           'source', 'fake',
           'seed_batch', 'temperature_demo_v1',
           'scenario', scenario
       ), '["fake"]'::jsonb
from temperatures
on conflict (device_id, measured_at) do nothing;

-- a labelled view makes the seeded rows easy to inspect without copying them.
create or replace view fake.readings as
select * from public.readings
where raw_payload ->> 'source' = 'fake'
  and raw_payload ->> 'seed_batch' = 'temperature_demo_v1';
revoke all on fake.readings from public, anon, authenticated;

-- demo threshold events and labelled scenario events, not actual model predictions.
-- deterministic ids keep alert creation idempotent on reruns.
with candidates as (
    select r.*, t.alert_type
    from fake.readings r
    cross join lateral (
        select 'hot' as alert_type where r.temperature_c >= 24.5
        union all
        select 'cold' where r.temperature_c <= 19
        union all
        select 'anomaly' where r.raw_payload ->> 'scenario' in ('isolated_spike', 'cold_drop')
    ) t
)
insert into public.alerts (id, alert_type, message, created_at)
select md5('temperature_demo_v1:' || id::text || ':' || alert_type)::uuid,
       alert_type, 'fake temperature_demo_v1: ' || alert_type || ' demonstration', measured_at
from candidates
on conflict (id) do nothing;

insert into public.alert_readings (alert_id, reading_id, measured_at)
select a.id, r.id, r.measured_at
from fake.readings r
join public.alerts a on a.id in (
    md5('temperature_demo_v1:' || r.id::text || ':hot')::uuid,
    md5('temperature_demo_v1:' || r.id::text || ':cold')::uuid,
    md5('temperature_demo_v1:' || r.id::text || ':anomaly')::uuid
)
on conflict do nothing;

commit;

-- inspect counts by month and scenario; expected total: 816 readings.
select date_trunc('month', measured_at) as month,
       raw_payload ->> 'scenario' as scenario, count(*) as readings
from fake.readings
group by 1, 2 order by 1, 2;
