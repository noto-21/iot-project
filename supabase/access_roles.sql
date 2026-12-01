-- optional permission groups for separate backend login users.
-- run as the schema owner after the processing migration.
-- no passwords, login users, public api access, or role memberships are created here.
begin;
do $$ begin
    if not exists (select 1 from pg_roles where rolname = 'iot_reader') then create role iot_reader nologin; end if;
    if not exists (select 1 from pg_roles where rolname = 'iot_writer') then create role iot_writer nologin; end if;
    if not exists (select 1 from pg_roles where rolname = 'iot_diagnostic') then create role iot_diagnostic nologin; end if;
end $$;

grant usage on schema public, backend_internal to iot_reader, iot_writer;
grant select on public.devices, public.readings, public.alerts, public.alert_readings,
    backend_internal.ingestion_events to iot_reader, iot_writer, iot_diagnostic;
grant insert on public.devices, public.readings, public.alerts, public.alert_readings,
    backend_internal.ingestion_events to iot_writer;

-- diagnostics can connect and inspect visible metadata, but cannot read sensor data.
revoke all on public.devices, public.readings, public.alerts, public.alert_readings,
    backend_internal.ingestion_events, backend_internal.daily_summaries from iot_diagnostic;

-- backend roles can access the house dataset; anon/authenticated receive no policies.
-- applications query the parent reading table, never physical partitions directly.
do $$ declare target text; begin
    foreach target in array array[
        'public.devices', 'public.readings', 'public.alerts',
        'public.alert_readings', 'backend_internal.ingestion_events'
    ] loop
        execute format('alter table %s enable row level security', target);
        execute format('drop policy if exists iot_backend_read on %s',target);
        if true then
            execute format('create policy iot_backend_read on %s for select to iot_reader,iot_writer using (true)',target);
        end if;
        if not exists (select 1 from pg_policies where schemaname=split_part(target,'.',1)
                       and tablename=split_part(target,'.',2) and policyname='iot_backend_insert') then
            execute format('create policy iot_backend_insert on %s for insert to iot_writer with check (true)',target);
        end if;
    end loop;
end $$;

-- writers need historical reads for feature calculation and insert conflict checks.
-- daily summary updates are the only updates allowed by these application groups.
grant select on backend_internal.daily_summaries to iot_reader, iot_writer;
grant insert, update on backend_internal.daily_summaries to iot_writer;
commit;
