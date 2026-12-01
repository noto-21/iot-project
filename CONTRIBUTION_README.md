# ali's contribution: iot concepts and implementation

## context to paste into another chatgpt chat

i am ali, one of three students building a smart home temperature monitoring project. noah's main area is the data source, mqtt communication and broker integration. sami's main area is visualization and the dashboard. my main area is real-time processing, anomaly detection, storage and backend services. i also integrated the pipeline with sami's ui, improved security and reliability, and simplified startup. ownership describes our agreed areas; some integration work is shared.

repository: https://github.com/noto-21/iot-project  
working branch: `ali-ai`

the current application uses python, paho-mqtt, pydantic, isolation forest from scikit-learn, supabase postgres, fastapi, and sami's dash/plotly dashboard. the broker is managed emqx cloud. python services and the dashboard run locally on windows; using cloud storage and a cloud broker does not mean the entire backend is cloud-hosted.

please use the implementation details below when helping me write my report or explain my work. distinguish demonstrated features from future work. do not claim that every topic taught in the course was implemented.

## what i built

| responsibility | what it does | main files |
| --- | --- | --- |
| mqtt ingestion | subscribes to registered temperature sensors, queues messages and processes batches | `backend/ingestion/subscriber.py` |
| validation | checks incoming message structure, supported values and device identity | `backend/ingestion/validation.py`, `backend/ingestion/devices.py` |
| standardization | normalizes readings, units and timestamps; prepares model inputs and database records while retaining the original payload | `backend/ingestion/standardizer.py` |
| live feature preparation | derives causal room-baseline and peer context from prior/available readings | `backend/ml/live_baseline.py`, `backend/ml/room_cycles.py` |
| anomaly inference | loads a saved isolation forest, scores readings and combines the model flag with a room-baseline deviation rule | `backend/ml/inference.py` |
| database integration | separates connections, python table schemas, historical reads and transactional writes | `backend/database/connection.py`, `table_models.py`, `database_read.py`, `database_write.py` |
| historical analysis | calculates statistics and writes reusable daily summaries | `backend/processing/batch.py`, `backend/api/dashboard_batch.py` |
| dashboard api | exposes authenticated live and historical reading, status, statistics and anomaly information | `backend/api/routes.py`, `dashboard_stream.py`, `dashboard_batch.py` |
| access control | separates read, write and admin api permissions; uses restricted postgres credentials | `backend/api/auth.py`, `backend/database/connection.py` |
| ui integration | connects sami's dashboard to stored backend data and keeps credentials server-side | `Webpage/data_client.py`, `Webpage/dashboard.py` |
| simulation integration | supplies repeatable room heating/cooling patterns to exercise the complete pipeline | `backend/ingestion/demo_source.py`, `data_source.py` |
| verification and setup | tests validation, processing, access rules and presentation; provides one-window startup | `backend/tests/`, `scripts/live_pipeline.py`, `scripts/start_live.ps1`, `setup.md` |

## the data lifecycle

1. four simulated sensors generate temperature readings approximately every two seconds.
2. the publisher sends json to `iot/sensors/<device_id>/temperature` over mqtt with tls.
3. the subscriber listens to `iot/sensors/+/temperature`.
4. validation rejects unsuitable messages; standardization prepares a common normalized reading.
5. causal feature preparation supplies room-baseline and peer context to the saved model.
6. inference produces a model score. the alert decision additionally requires a meaningful baseline deviation, normally at least 2 c.
7. transactional database writes persist accepted readings, processing metadata and applicable alert evidence. ingestion outcomes are also recorded.
8. mqtt acknowledgement follows successful processing/storage handling; database uniqueness prevents duplicate measurements from becoming duplicate reading rows.
9. the authenticated api retrieves stored data. the dashboard polls approximately every two seconds.
10. a separate daily batch command can persist historical summaries; it is not automatically scheduled by the launcher.

a two-second polling interval is not a guarantee of two-second end-to-end latency. network delays, database work and model startup can increase it.

## mapping my work to the course topics

| course topic | technique in my work | what i can explain |
| --- | --- | --- |
| 1. iot fundamentals | continuous telemetry, device identity, timestamps, device-to-service data flow | how a measurement becomes actionable information rather than remaining an isolated sensor value |
| 2. iot architecture | separate ingestion, ml, database, processing and api modules | separation of concerns, layered responsibilities, architectural views and independent subsystem maintenance |
| 3. sensors and hardware | sampling interval, unit conversion, validation of sensor measurements | how timing and measurement quality affect analysis; physical adc, bit depth and wiring are outside this simulated implementation |
| 4. hardware protocols | no uart, spi, i2c or pwm implementation in my backend | these would belong to a future physical device connection; mqtt does not replace a sensor's board-level interface |
| 5. energy management | configurable reporting frequency | the conceptual tradeoff between frequent updates and communication cost; no measured battery budget or sleep-mode implementation |
| 6. network communication | mqtt over tcp/tls, http api requests, queues, retry handling | transport reliability versus application correctness, cloud connection failures, and latency |
| 7. bluetooth and ble | not implemented | no claim of gap, gatt, pairing, advertising or ble characteristic handling |
| 8. mqtt | publish-subscribe, topic hierarchy, single-level wildcard, qos 1, persistent subscriber sessions and manual acknowledgement | how publishing is decoupled from processing, why duplicate delivery is possible, and why storage needs idempotency |
| 9. coap | not implemented; http api uses request-response/rest concepts | explain protocol alternatives without claiming that http routes implement coap |
| 10. iot design methodology | requirements, domain model, information model, service contracts, functional and operational views | connect the design steps to entities, validated json, api routes, module integration and test evidence |
| 11. iot cloud services | managed mqtt broker, managed postgres, local stream processing and rest services | distinguish managed cloud infrastructure from the locally executed application and explain the deployment boundary |

the project uses qos 1, not qos 2. do not claim exactly-once mqtt delivery, retained-message support, a deployed distributed cluster, or measured horizontal scalability without separate evidence.

## the iotwf seven-layer interpretation

this is a mapping of responsibilities, not a claim that seven separately deployed systems exist.

| layer | project example | my involvement |
| --- | --- | --- |
| 1. physical devices and controllers | simulated room sensors | integrated the simulation with processing; no physical controller demonstrated by this pipeline |
| 2. connectivity | cloud mqtt topics and tls connections | subscriber integration, shared with noah |
| 3. edge computing | validation, normalization, feature preparation and inference before persistence | implemented the processing function; current deployment is local python, not a separately demonstrated embedded edge gateway |
| 4. data accumulation | persistent readings and events in supabase postgres | database write layer and stream-to-storage integration |
| 5. data abstraction | queries, summaries and api responses | database read layer, aggregation and fastapi service contracts |
| 6. application | room map, current values, history and anomaly indicators | integrated my backend with sami's ui |
| 7. collaboration and processes | users interpret temperature and anomaly status | supports human decisions; automated hvac actions and external notification workflows are future work |

security and management cut across these layers rather than belonging to only one layer.

## database concepts in my work

| concept | implementation | why it matters |
| --- | --- | --- |
| entities and relationships | devices, readings, alerts, alert_readings, ingestion_events and daily_summaries | separates sensor identity, observations, supporting alert evidence, processing outcomes and cached reports |
| one-to-many relationship | one device has many readings | historical measurements retain their sensor identity |
| many-to-many relationship | alert_readings links alerts to readings | an alert can reference multiple readings, and a reading can support multiple alerts |
| schema validation | one pydantic model per table plus incoming-message validation | distinguishes transport input from the database's stored representation |
| database integrity | primary keys, foreign keys, check constraints and unique device/timestamp combinations | rejects inconsistent or duplicate records at the storage boundary |
| time-series organization | timestamps and monthly reading partitions | organizes continuous historical measurements by time |
| transactions | commit or rollback related writes | prevents partially stored reading/alert relationships |
| idempotency | conflict handling for repeated readings and stable ingestion-event identifiers | makes retries safer under at-least-once delivery |
| least privilege | restricted read, write and diagnostic database logins | database permissions remain enforced even if application code attempts an unauthorized operation |
| batch aggregation | daily report upsert | reuses completed-day results rather than repeatedly writing new copies of the same report |
| traceability | original json, quality flags and processing metadata | allows inspection of input, transformations and inference results |

the first four entities are in the public schema; ingestion events and daily summaries are in the backend_internal schema. database access uses psycopg connections to supabase postgres. it does not use a supabase publishable key as a postgres password.

## the ten design-methodology steps applied

| step | evidence from my work |
| --- | --- |
| purpose and requirements | monitor four rooms, preserve history and identify unusual temperature behavior |
| process specification | receive, validate, standardize, infer, store, query and display |
| domain model | devices, readings, alerts and their relationships |
| information model | mqtt json, pydantic schemas, normalized records and feature fields |
| service specification | separate authenticated read/write capabilities and dashboard endpoints |
| functional view | ingestion, inference, storage, analytics and visualization responsibilities |
| operational view | windows processes, cloud mqtt/postgres, credentials, ports and lifecycle management |
| iot-level specification | multiple simulated devices with managed cloud connectivity/storage and local processing; assign a numbered course level only after checking the course's exact definition |
| component integration | publisher-to-subscriber-to-database-to-ui verification |
| application development | backend implementation, dashboard integration, tests and repeatable launcher |

## simulation and machine learning

the current simulation repeats six-minute cycles with recovery and quiet periods:

- living room stays around 22.1 c with small variation.
- bedroom rises from about 22 c toward 28 c, then returns.
- kitchen moves from abso iout 22.3 c toward 25 c, then 19 c, then returns.
- basement falls from about 22.4 c toward 15 c, then returns.

the saved isolation forest runs independently from offline training. an alert combines its raw model flag with a separate baseline-deviation gate. model scores are not calibrated probabilities. synthetic expected-anomaly labels are for audit/evaluation, not predictive inputs.

a recorded live verification observed basement detection at 40 seconds, recovery at 156 seconds, bedroom heating detection and zero living-room alerts. that same run recorded 90 true positives, 33 false positives and 32 false negatives across 316 scored readings. it demonstrates an operational pipeline, not perfect detection or proven real-home accuracy.

evidence: `backend/ml/reports/room_cycles_isolation/live_verification.json`. use the repository's saved evaluation reports for broader offline results, and identify their synthetic-data limitations.

## security and reliability i can discuss

- mqtt authentication and tls certificate verification.
- separate publisher and subscriber identities; broker-side acls must be checked independently before claiming exact publish/subscribe restrictions.
- authenticated api requests with noah write, sami read and admin read/write roles.
- restricted postgres logins independent of the api roles.
- bounded incoming queues, batched processing, transactions and duplicate handling.
- checkpointed baseline state following committed processing.
- unique default mqtt subscriber ids per computer.
- backend credentials kept on the server rather than sent to the browser.
- one-console process lifecycle and duplicate-launch prevention.

these measures do not establish high availability, disaster recovery or zero data loss under every failure.

## what remains future work

- physical sensor deployment and hardware-level measurements.
- automatically scheduled daily processing and monthly model retraining.
- more representative labeled faults and evaluation on real sensor deployments.
- improved false-positive/missed-fault behavior and alert lifecycle management.
- external notifications and automatic hvac control.
- cloud hosting for local application services, load testing and demonstrated scaling.

## where this belongs in the project report

| report section | my contribution |
| --- | --- |
| 2.3 middleware and ingestion | subscriber integration and reliable arrival handling, shared with noah |
| 2.4 real-time processing | validation, standardization, features, inference and anomaly decisions |
| 2.5 storage and backend | schemas, database integration, transactions, historical summaries and api routes |
| 2.6 visualization | backend integration with sami's dashboard |
| 2.7 security and reliability | api permissions, database roles and reliable processing |
| 3. results | live verification, saved model evaluation and software tests |
| 5. future work | scheduling, retraining, hardware expansion and deployment improvements |

## short contribution paragraph

my main contribution was the processing and backend part of the smart home temperature system. i implemented the path from mqtt subscription through validation, standardization and isolation forest inference into supabase postgres. i separated database reads and writes, exposed authenticated fastapi routes for sami's dashboard, and added historical summary processing. i also worked on database access restrictions, duplicate handling, integration tests and a one-command windows launcher. this applies the course concepts of layered iot architecture, publish-subscribe communication, data accumulation, data abstraction, cloud integration, security and reliability.

## running the project

with python 3.13 installed and the private root `.env` configured:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1
```

see [setup.md](setup.md) for prerequisites and troubleshooting. credentials are not included in this document.
