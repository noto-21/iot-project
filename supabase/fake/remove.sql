-- removes temperature_demo_v1 rows only, not the real tables or partitions.
-- preview first: select count(*) from fake.readings;
begin;

-- remove links to seeded alerts before removing those alerts and readings.
delete from public.alert_readings link
using public.alerts alert
where link.alert_id = alert.id
  and alert.message like 'fake temperature_demo_v1: %'
  and exists (
      select 1 from fake.readings r
      where alert.id in (
          md5('temperature_demo_v1:' || r.id::text || ':hot')::uuid,
          md5('temperature_demo_v1:' || r.id::text || ':cold')::uuid,
          md5('temperature_demo_v1:' || r.id::text || ':anomaly')::uuid
      )
  );

delete from public.alerts alert
where alert.message like 'fake temperature_demo_v1: %'
  and exists (
      select 1 from fake.readings r
      where alert.id in (
          md5('temperature_demo_v1:' || r.id::text || ':hot')::uuid,
          md5('temperature_demo_v1:' || r.id::text || ':cold')::uuid,
          md5('temperature_demo_v1:' || r.id::text || ':anomaly')::uuid
      )
  );

-- real alerts referencing fake readings cause a foreign-key failure and rollback,
-- rather than silently deleting those real alerts.
delete from public.readings
where raw_payload ->> 'source' = 'fake'
  and raw_payload ->> 'seed_batch' = 'temperature_demo_v1';

-- keep devices that gained other readings or log references.
delete from public.devices device
using fake.created_devices owned
where device.device_id = owned.device_id
  and not exists (select 1 from public.readings r where r.device_id = device.device_id);

drop view fake.readings;
drop table fake.created_devices;
-- no cascade: unexpected dependencies stop cleanup rather than being removed.
drop schema fake;
commit;
