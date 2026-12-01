# removable fake temperature data

run `seed.sql` in the supabase sql editor after applying the partitioned four-table schema supplied in chat. this script does not run the older local migration, install extensions, create partitions, or schedule jobs. existing partitions must cover october and november 2026. inserts target the parent readings table, which routes them by measured_at.

the fixed range is october 1 through november 26, 2026 inclusive (utc). four rooms share 25 sample times per week: 100 readings per full seven-day period, 816 readings including the final partial week. the rooms have different baselines, daily oscillation, small deterministic variation, whole-house warming, kitchen spikes, and basement cold drops. the first seven-day period begins october 1, not monday.

readings are stored in public tables for future dashboard integration. raw_payload marks source=fake, seed_batch=temperature_demo_v1, and the scenario. quality_flags contains fake. the fake schema exposes a filtered view plus a registry of devices created by this seed. it is not a separate copy of all business tables. no random invalid messages or gaps are generated, so rejected/missing data counts cannot be demonstrated by this seed.

demo anomaly alerts are scenario labels, not trained-model predictions. do not use the scenario, source, seed marker, or derived alert type as model input features. these regular synthetic patterns are for dashboard development, not evidence of real model performance. at roughly seven hours between readings per room, a five-minute window has insufficient history. historical rows will also be stale for current-temperature comparisons. use wider historical windows or a separate live simulator for those panels.

rerunning seed.sql skips existing device/timestamp readings and deterministic alert ids. it does not overwrite real rows. extra source/seed/scenario fields in raw_payload are metadata; device_id, timestamp, metrics, and status retain noah's wire shape.

inspect with `select * from fake.readings order by measured_at limit 20;`. remove with the complete `remove.sql` transaction after previewing the count. dropping the fake schema alone does not delete readings in public. cleanup is intended once per seeded batch; it preserves real tables and their partitions. other dependencies stop the transaction rather than being cascaded away.

these files have not been applied to the cloud project. the backend still needs supabase repository integration before its routes can read this data.
