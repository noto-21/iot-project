-- daily reports are operational aggregates, not another copy of the sensor readings.
begin;
create table if not exists backend_internal.daily_summaries (
    day_utc date primary key,
    report jsonb not null check (jsonb_typeof(report)='object'),
    updated_at timestamptz not null default now()
);
alter table backend_internal.daily_summaries enable row level security;
revoke all on backend_internal.daily_summaries from public, anon, authenticated;

-- optional backend roles may already exist; do not create accounts or passwords here.
do $$ declare role_name text; begin
    foreach role_name in array array['iot_reader','iot_writer','iot_diagnostic'] loop
        if exists (select 1 from pg_roles where rolname=role_name) then
            execute format('grant usage on schema backend_internal to %I',role_name);
            execute format('grant select on backend_internal.daily_summaries to %I',role_name);
            if not exists (select 1 from pg_policies where schemaname='backend_internal'
                           and tablename='daily_summaries' and policyname=role_name || '_daily_read') then
                execute format('create policy %I on backend_internal.daily_summaries for select to %I using (true)',role_name || '_daily_read',role_name);
            end if;
        end if;
    end loop;
    if exists (select 1 from pg_roles where rolname='iot_writer') then
        grant insert, update on backend_internal.daily_summaries to iot_writer;
        if not exists (select 1 from pg_policies where schemaname='backend_internal'
                       and tablename='daily_summaries' and policyname='iot_daily_write') then
            create policy iot_daily_write on backend_internal.daily_summaries
                for insert to iot_writer with check (true);
            create policy iot_daily_update on backend_internal.daily_summaries
                for update to iot_writer using (true) with check (true);
        end if;
    end if;
end $$;
commit;
