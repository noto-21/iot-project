# setup

the original sami source button (`toggle-pi-btn`) switches in both directions:
click to request raspberry pi readings, then click again to resume simulation.
its label describes the requested mode; the separate received-source status
confirms what is actually arriving. without hardware use `start.cmd sim`.
`launch-mosquitto-sub.sh` on the pi now targets `data/data_source.py`, while the
laptop launcher targets root `data_source.py`; these are different programs and
must not be interchanged.

## no hardware available

from cmd in the project directory run `start.cmd sim` to simulate all four rooms.
the living-room simulator listens for the dashboard control commands. `use real
sensor` pauses local living-room generation and waits for an external pi; `use
simulation` resumes it. the other three simulated rooms continue in both modes.
without a running pi, hardware mode cannot produce real readings. the displayed
source comes from received data and its freshness; a broker acknowledgement alone
is not hardware confirmation. use this mode only when no pi publisher is running,
to avoid two publishers owning living room. stop it before running plain
`start.cmd` with the real pi.

## integrated branch updates

the laptop still starts with `start.cmd`. the newer pi implementation is now in
`data/data_source.py` with its hardware config in `data/ds_config.json`. root
`data_source.py` is the three-room laptop simulator, and root `ds_config.json`
remains the backend's registered-device configuration. keep the four device ids
consistent across both configs. `pi_publisher.py` preserves the older annotated
serial publisher for reference; use the newer `data/data_source.py` for separate
pi mqtt publish and control-subscription credentials.

on the pi, after its environment and serial device are configured, run
`python data/data_source.py` from the repository root. both publisher and
subscriber mqtt credentials are required by that version. do not run both pi
publisher scripts at once. the dashboard has `use real sensor` and `use simulation`
buttons, and `start.cmd` requests hardware mode through the retained control
topic. the source label reflects received data. a failed serial read can still
fall back to simulation; inspect `source`
before describing a reading as real hardware data.

## shortest command for sami's laptop and the existing pi publisher

from cmd in the project folder, run:

```cmd
start.cmd
```

startup also sends retained `ON` to
`iot/sensors/temp-sensor-001/thermostat`, requesting the pi publisher's dht11
serial mode automatically. the pi must already run `data/data_source.py` and have
permission to subscribe to that control topic. broker acknowledgement confirms
delivery of the command to the broker, not successful hardware reading. the pi
script can fall back to fake values if serial fails; confirm `source=hardware`
with `python -B -m scripts.watch_sensor` and check the pi terminal. use the
dashboard source buttons to switch again after startup.

first fill in this laptop's root `.env` using the existing private credentials;
python 3.13 and internet access are required. the command prepares dependencies
and starts the subscriber, api, dashboard and three fake-room publishers together.
the connected pi supplies `temp-sensor-001` on
`iot/sensors/temp-sensor-001/temperature`; living-room simulation is excluded.
open http://127.0.0.1:8053/ and keep the terminal open. ctrl+c stops the laptop
services. the subscriber uses `MQTT_CLIENT_ID` from `.env` if set, otherwise a
machine-specific id. use `ali-temperature-SamisLaptop2` on sami's laptop and
`ali-temperature-Ali` on ali's laptop if matching the existing emqx client names.

run `start.cmd` on only one laptop at a time because it owns the fake rooms.
close any old simulation launcher before starting it. another laptop can use the
receive-only `-Laptop sami` profile below while this one owns simulation. all
publishers/subscribers use the cloud broker; do not configure the pi's public ip
as the mqtt broker. keep the existing pi publisher running independently. this
command cannot start a remote pi without ssh configuration.

## real living-room sensor through the raspberry pi

### ali and sami laptops receiving the same pi

keep the existing pi publisher running as `pi-node-temp-sensor-001` with its
`noah_publisher` login. both laptops use their own local `.env` with the
`backend_subscriber` mqtt login and its password. the public client ip/port shown
in emqx is connection metadata, not a broker address to enter in configuration.

on ali's laptop:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1 -Laptop ali
```

on sami's laptop:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1 -Laptop sami
```

ali runs subscriber `ali-temperature-Ali`, api, dashboard and the three simulated
rooms. sami runs subscriber `ali-temperature-SamisLaptop2`, api and dashboard,
without another simulator. the pi alone publishes living-room measurements. each
laptop opens its own http://127.0.0.1:8053/ dashboard. both subscribers receive the
same broker messages and may try to store them; the database device/timestamp
unique constraint prevents duplicate measurements. local pending indicators and
model state can differ across laptops; the cloud keeps the first stored prediction.
do not run either profile twice or reuse these client ids on another machine.

the launcher starts services on the laptop where it runs; it does not remotely
start the pi or the other laptop. if ali stops, the three fake rooms stop receiving
new data; the independently running pi can continue publishing living room.

close the previous pipeline terminal, then start the laptop with:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1 -RealSensor
```

this starts the existing subscriber, api, dashboard and three simulated rooms.
`temp-sensor-001` is reserved for the pi; the laptop does not generate its readings.
without `-RealSensor`, the original four-room simulation remains available.
open http://127.0.0.1:8053/ after startup. the pi publisher must run separately.

the pi must publish fresh utc json to `iot/sensors/temp-sensor-001/temperature`:

```json
{"device_id":"temp-sensor-001","timestamp":"2026-11-30T21:00:00+00:00","metrics":{"temperature":22.3,"units":"C"},"status":"active","source":"hardware"}
```

the timestamp above is an example; generate the current timestamp for every reading.
use the same cloud host, tls port 8883, ca certificate and publisher credentials on
the pi. the laptop uses subscriber credentials; no database password is needed on
the pi. a mqtt client being connected does not prove it is publishing measurements.

to check broker delivery from a second laptop terminal:

```powershell
.\.venv\Scripts\python.exe -B -m scripts.watch_sensor --seconds 30
```

this observer prints the first non-retained living-room message and exits. inspect
its timestamp, temperature and `source`; success verifies mqtt delivery, not a
database commit. ensure no other simulator publishes the same device id.
check `.runtime/subscriber.log` for cloud persistence results.

branch inspection: `origin/data` at `9e60de1` contains a pi serial publisher and an
arduino dht11 sketch. despite the sketch folder name mentioning bluetooth, the
checked-in sketch prints usb serial temperatures at 9600 baud; the publisher reads
`/dev/ttyACM0`. it starts with simulated data until its thermostat topic receives
`ON`/`pi`, and can fall back to simulation if hardware fails. do not mistake that
output for real bluetooth measurements. the current laptop integration accepts
your existing pi mqtt publisher; implementing the bluetooth receiver requires the
actual esp32 bluetooth sketch/protocol.

the serial pi publisher from the newer `updated-sami` branch is preserved as
`pi_publisher.py`; `data_source.py` remains the laptop simulator. for that optional
usb-serial pi setup install `python -m pip install -r requirements-pi.txt`, then
run `python pi_publisher.py`. it needs the pi's own `.env`, ca certificate and
serial device configured. it is not a bluetooth receiver; keep your already
working pi publisher if it receives your hardware through a different transport.

## 1. one-command startup on windows

install 64-bit python 3.13 once. fill in the root `.env` settings described below, then run this from the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1
```

the launcher creates `.venv` if needed, installs runtime dependencies, checks configuration and the saved model, then starts the api on port 8060, dashboard on port 8053, subscriber and simulation. later starts skip installation unless requirements change or packages are missing. no activation or separate install command is needed.

if `.env` is missing, the launcher creates it from `.env.example` and stops so you can fill in the private values. it never overwrites an existing `.env`. python installation, cloud accounts and existing database provisioning remain prerequisites; the launcher does not create cloud accounts or change database permissions.

one terminal displays the four sensor outputs. ctrl+c or closing the terminal stops the services. the execution policy option applies only to that powershell process. to prepare and check settings without starting services, add `-SetupOnly`.

## what you need

- windows and 64-bit python 3.13 installed with its launcher or `python` available.
- this repository checked out on branch `updated-sami`, with `certs/emqxsl-ca.crt` and the included model artifacts.
- internet access to install packages and reach mqtt port 8883 and your postgres pooler port 5432.
- private database login urls, mqtt credentials, and three distinct api tokens in `.env`.
- an already provisioned cloud database and mqtt broker. no local postgres server, node.js or separate frontend installation is required for the live pipeline.
- free local ports 8053 and 8060.

## 2. configure private settings

create `.env` only if it does not already exist:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

fill in these settings locally; do not replace an existing configured file:

| settings | purpose |
| --- | --- |
| `SUPABASE_READ_DATABASE_URL` | restricted postgres reader used by the api |
| `SUPABASE_WRITE_DATABASE_URL` | restricted writer used by ingestion and daily summaries |
| `SUPABASE_DIAGNOSTIC_DATABASE_URL` | restricted login for connectivity checks |
| `MQTT_HOST`, `MQTT_PORT` | cloud broker hostname and tls port, normally 8883 |
| `MQTT_CA_CERT` | `certs/emqxsl-ca.crt` |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | subscriber mqtt identity |
| `MQTT_PUBLISHER_USERNAME`, `MQTT_PUBLISHER_PASSWORD` | publisher mqtt identity |
| `IOT_NOAH_TOKEN`, `IOT_SAMI_TOKEN`, `IOT_ADMIN_TOKEN` | separate write, read and admin api tokens |
| `IOT_MODEL_ENABLED` | set to `true` to run the included isolation forest |
| `MQTT_BATCH_SECONDS` | ingestion batching delay, normally 1 |
| `IOT_ANOMALY_MIN_DEVIATION_C` | room-baseline alert tolerance, normally 2 |

set `IOT_MODEL_ENABLED=true` for anomaly detection; `.env.example` leaves it disabled until you choose to enable the included trusted model.

api tokens must be distinct; they are application tokens, not supabase api keys. you can generate missing tokens after the first launcher run has installed packages, without changing existing tokens:

```powershell
.\.venv\Scripts\python.exe -B -m backend.api.setup_demo_access
```

this application connects directly to supabase postgres using psycopg. a supabase publishable key is not a database password. the read, write and diagnostic urls must use the corresponding database logins, not three copies of an owner login.

for an existing configured cloud project, reuse its existing tables and role credentials. a new database needs the sql migrations in `supabase/migrations` applied in filename order and its restricted roles provisioned. the manual provisioning command is `.\.venv\Scripts\python.exe -B -m scripts.setup_database_security`; it requires `SUPABASE_ADMIN_DATABASE_URL`. this is a one-time setup step, not part of normal startup. installing python packages does not create cloud tables or mqtt accounts.

## 3. check the model and database

keep these included files together:

- `backend/artifacts/model.joblib`
- `backend/artifacts/model_metadata.json`

run:

```powershell
.\.venv\Scripts\python.exe -B -m backend.database.connection
.\.venv\Scripts\python.exe -B -m backend.ml.model_test
```

the restricted diagnostic login can report `public tables: none` because table visibility follows its permissions; that alone does not mean the application tables are missing.

only load the project's trusted model artifact. live startup does not train a model or need the large training datasets.

## 4. start the pipeline

the launcher uses `.venv\Scripts\python.exe` directly; activation is optional for startup:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1
```

one terminal shows four labeled sensor outputs. the api, subscriber and dashboard run in the background. open [the dashboard](http://127.0.0.1:8053/) in your local chrome or edge browser, or [api documentation](http://127.0.0.1:8060/docs).

ctrl+c or closing this terminal stops its services. run the same command to restart. a second launcher is rejected while the first is running. close any older separately launched services before switching to this launcher.

`ds_config.json` selects `live_fault_demo`: all four sensors publish every two seconds. bedroom rises toward 28 c, kitchen moves toward 25 then 19 c, basement falls toward 15 c, and living room stays near normal. cycles repeat every six minutes, including quiet recovery periods. these are simulated readings; isolation forest predicts anomalies in the subscriber.

backend logs are stored in `.runtime/api.log`, `.runtime/subscriber.log` and `.runtime/dashboard.log`. a broker authentication error needs the correct mqtt identity; a database permission or connection error needs the corresponding postgres login. ports 8053 and 8060 must be available.

## 5. development checks

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -B -m ruff check backend Webpage scripts data_source.py
.\.venv\Scripts\python.exe -B -m ruff format --check backend Webpage scripts data_source.py
.\.venv\Scripts\python.exe -B -m unittest discover -s backend/tests -p '*_test.py' -q
```

optional postgres and cloud-security tests require their explicit test settings; skipped optional tests do not verify the live cloud system. never point disposable-database tests at the application database.

notebooks and offline training are optional:

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend/ml/requirements.txt
```

historical daily summaries can be updated manually with `.\.venv\Scripts\python.exe -B -m backend.api.dashboard_batch`. daily scheduling and monthly model retraining are not installed by the launcher.

## expected result and troubleshooting

- the console prints `settings and runtime dependencies ready`, followed by the four service names and labeled sensor readings.
- the dashboard shows `connected`, four fresh sensors, changing room temperatures and four history lines. a brief startup delay is normal while the model and cloud connections initialize.
- the room patterns heat, cool and recover; quiet periods within the six-minute cycle are intentional.
- `-SetupOnly` verifies installed imports, required settings and the saved artifact. it does not verify remote authentication or table permissions; the connectivity command and running pipeline verify those separately.
- if the dashboard says backend unavailable, check `.runtime/api.log` and `.runtime/dashboard.log`. if readings are stale, check `.runtime/subscriber.log` and the publisher output. a successful installation alone does not prove cloud credentials work.
- if startup reports missing settings, fill in only those keys in `.env` and rerun the same command. do not paste passwords into github or screenshots.
- if ports are occupied, stop the older project launcher before restarting. the launcher does not stop unrelated applications.
- with several teammates sharing the same four device ids and database, keep one publisher active. otherwise independent simulations mix readings for the same devices. use an isolated broker topic/device registry and database for independent full simulations; the default setup intentionally shares the same four devices.

when several computers use the cloud broker, each subscriber defaults to a hostname-based mqtt client id. set a distinct `MQTT_CLIENT_ID` if computers share a hostname.

## time-bounded subscriber batches

mqtt reception and live display do not wait for supabase. validated measurements are durably saved in `.runtime/subscriber_spool.sqlite3` before acknowledgement. a local inference worker uses bounded recent context; a separate cloud writer handles persistence.

| setting | value |
| --- | --- |
| memory wake-up queue | 100 slots |
| maximum cloud batch | 50 readings |
| cloud flush interval | 5 seconds; `MQTT_BATCH_SECONDS` overrides it |
| normal-reading ttl | 60 seconds from original queue entry |
| cloud write statement timeout | 3 seconds per statement, not a total transaction deadline |
| cloud retry backoff | 1, 2, 4, 8, 16, then at most 30 seconds |
| browser refresh | 2 seconds |
| cloud history refresh | queued, at most once per 5 seconds |
| cloud alert history refresh | 30 seconds |

only a scored normal reading within normal temperature thresholds can expire or be evicted. anomalies, threshold warnings and unknown readings are protected in the durable spill queue. disk usage can therefore exceed 100 records; the limit bounds memory and disposable normal backlog, not protected durable storage.

retries retain original timestamps. counters for expired normals, normal overflow, durable overflow and database errors are logged periodically in `.runtime/subscriber.log`. deliberate normal-data loss can leave gaps in historical training data. adaptive publisher control (algorithm c) is not implemented; generation still follows the requested room patterns.

the dashboard labels live readings as queued for cloud storage until a historical snapshot confirms persistence. cached cloud history is not represented as current cloud data. the sqlite spool and its journal files must be retained through restarts; deleting them can lose measurements that mqtt already acknowledged. this local durability does not protect against laptop disk failure.
