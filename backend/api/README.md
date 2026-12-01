# quality and security

this folder documents controls agreed with the team; the implementation stays beside the code it protects.

current controls live with the code they protect: input validation in `ingestion/validation.py`, encrypted database connections in `database/connection.py`, and optional mqtt tls and credentials in `ingestion/subscriber.py`.

batch writes now commit readings, threshold alerts, and operational counters atomically. mqtt qos 1 acknowledgements follow successful commits; failures retain pending batches. qos 0 remains best-effort and there is no durable local spool. api storage errors return a safe 503 without credentials. database read sessions use read-only transactions.

`auth.py` implements separate bearer identities and read/write permissions for the api. noah is write-only, sami read-only, and admin can do both. all dashboard data routes are protected. `setup_demo_access.py` writes strong separate demo tokens to the ignored private `.env`, never to source or logs. this is a static-token demo, not a production user login/session system. tokens must remain separate when distributed.

`supabase/access_roles.sql` prepares least-privilege database permission groups. actual cloud login assignment, migration application, and credential configuration are still required; local tests verify group permissions. http roles do not automatically configure mqtt topic permissions or direct database access. next tasks include request limits, production identity/session integration, and broker/cloud deployment verification. automated checks belong in `tests/`.
