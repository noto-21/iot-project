# IoT Smart-Home Temperature Monitor

Smart-home temperature monitoring for the *Design & Analysis of IoT Software* course.

Sensors publish readings over MQTT (TLS) to a managed EMQX Cloud broker. A subscriber validates and standardizes each reading, scores it with an Isolation Forest anomaly model, and stores it in Supabase Postgres. A FastAPI service exposes the data and a Dash dashboard shows it live.

One sensor, `temp-sensor-001` (living room), can be **real**: an Arduino with a DHT11 plugged into a Raspberry Pi. The other three rooms (bedroom, kitchen, basement) are simulated.

```
 Pi + Arduino DHT11 ──┐
                      ├──► EMQX Cloud ──► subscriber ──► Supabase ──► API ──► Dashboard
 simulated rooms ─────┘      (MQTT/TLS)    + ML model     Postgres    :8060     :8053
```

The services run locally on Windows laptops; only the broker and database are in the cloud.

## Quick start

**Needs:** Windows, 64-bit Python 3.13, internet access, free ports 8053 and 8060, and the private credentials from the team (database logins, MQTT logins, API tokens).

```cmd
start.cmd
```

First run creates `.venv`, installs dependencies, and creates `.env` from `.env.example` if it is missing, then stops so you can fill in the private values. Run it again to start. Then open:

- Dashboard: <http://127.0.0.1:8053/>
- API docs: <http://127.0.0.1:8060/docs>

Keep the terminal open; `Ctrl+C` stops the laptop services.

| Command | What runs |
| --- | --- |
| `start.cmd` | Subscriber, API, dashboard and 3 simulated rooms. The living room is left to the real Pi, and a retained `ON` asks the Pi for DHT11 mode. |
| `start.cmd sim` | Same, but all four rooms are simulated. Use this when no Pi is publishing. |
| `scripts\start_live.ps1` (no flags) | Same as `sim`: the original four-room simulation. |

> **Only one publisher may own each device ID.** Run the simulator on one laptop at a time, and never `start.cmd sim` while the real Pi is publishing. Two publishers for the same ID mix their readings.

### Launcher options

`start.cmd` is a wrapper for `powershell -ExecutionPolicy Bypass -File scripts\start_live.ps1` with these options:

| Option | Effect |
| --- | --- |
| `-RealSensor` | Don't simulate `temp-sensor-001`; the Pi supplies it |
| `-HardwareOn` | Publish a retained `ON` asking the Pi for real DHT11 readings |
| `-SimulateAll` | Simulate all four rooms |
| `-Laptop ali` / `-Laptop sami` | Preset profile with a unique MQTT client ID. `ali` runs subscriber, API, dashboard and the simulator; `sami` is receive-only (no simulator). |
| `-SetupOnly` | Install and check settings without starting anything |
| `-RefreshOnly` | Used by the receive-only profile |
| `-Only api\|subscriber\|dashboard\|publisher` | Start a single service (not combinable with `-Laptop`) |

Two laptops can share one Pi: Ali runs `-Laptop ali`, Sami runs `-Laptop sami`. Both subscribers see the same messages, and the database's device/timestamp unique constraint prevents duplicate readings.

## Configuration

Copy `.env.example` to `.env` (the launcher does this for you). **Never commit `.env`.**

| Setting | Purpose |
| --- | --- |
| `SUPABASE_READ_DATABASE_URL` | Restricted reader, used by the API |
| `SUPABASE_WRITE_DATABASE_URL` | Restricted writer, used by ingestion and daily summaries |
| `SUPABASE_DIAGNOSTIC_DATABASE_URL` | Restricted login for connectivity checks |
| `SUPABASE_ADMIN_DATABASE_URL` | Manual provisioning only; never used at runtime |
| `MQTT_HOST`, `MQTT_PORT` | Cloud broker hostname and TLS port (8883) |
| `MQTT_CA_CERT` | `certs/emqxsl-ca.crt` |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Subscriber MQTT login |
| `MQTT_PUBLISHER_USERNAME`, `MQTT_PUBLISHER_PASSWORD` | Publisher MQTT login |
| `MQTT_CLIENT_ID` | Optional. Set a distinct one if computers share a hostname. |
| `IOT_NOAH_TOKEN`, `IOT_SAMI_TOKEN`, `IOT_ADMIN_TOKEN` | Distinct application tokens: write, read, admin |
| `IOT_MODEL_ENABLED` | `true` turns on anomaly detection (`.env.example` leaves it `false`) |
| `MQTT_BATCH_SECONDS` | Max wait before committing a small batch (default 5) |
| `IOT_ANOMALY_MIN_DEVIATION_C` | Min degrees from room baseline for an alert (default 2) |

- The three database URLs must be three *different* restricted logins, not copies of an owner login. They are Postgres credentials, not Supabase publishable keys.
- Missing API tokens can be generated after the first run: `.venv\Scripts\python.exe -B -m backend.api.setup_demo_access`
- The MQTT host in the config is the cloud broker. Don't enter the Pi's IP as the broker.

### New database

An existing configured cloud project needs nothing extra. A new database needs the SQL in `supabase/migrations/` applied in filename order and its restricted roles provisioned (`supabase/access_roles.sql`, or `.venv\Scripts\python.exe -B -m scripts.setup_database_security`, which needs `SUPABASE_ADMIN_DATABASE_URL`). This is one-time setup, not part of normal startup.

## MQTT contract

| Topic | Direction | Payload |
| --- | --- | --- |
| `iot/sensors/<device_id>/temperature` | sensor → broker | JSON reading (below) |
| `iot/sensors/<device_id>/thermostat` | anything → sensor | `ON` / `pi` for real DHT11, `OFF` / `sim` for simulated |

```json
{
  "device_id": "temp-sensor-001",
  "timestamp": "2026-11-30T21:00:00+00:00",
  "metrics": { "temperature": 22.3, "units": "C" },
  "status": "active",
  "source": "hardware"
}
```

`source` is `hardware` for a genuine DHT11 reading and `fake` for anything simulated. **Check this field to know whether you are looking at real data.** Timestamps must be fresh UTC.

Rooms are registered in the root `ds_config.json`:

| Device | Room |
| --- | --- |
| `temp-sensor-001` | living room (the real sensor) |
| `temp-sensor-002` | bedroom |
| `temp-sensor-003` | kitchen |
| `temp-sensor-004` | basement |

## The Raspberry Pi sensor node

The Pi node lives in `data/`. It is **not** the root `data_source.py`.

> **Two different `data_source.py` files.**
> - `data/data_source.py` is the **Pi sensor node**.
> - `./data_source.py` (repo root) is the **laptop simulator** for the three fake rooms.
>
> Never swap them. `data/launch-mosquitto-sub.sh` runs the Pi one; the laptop launcher runs the root one. Likewise there are two `ds_config.json` files: `data/ds_config.json` is the Pi's hardware config, and the root one is the backend's registered-device config. Keep the four device IDs consistent across both.

### Files

| File | Purpose |
| --- | --- |
| `data/data_source.py` | The Pi node. Reads the Arduino, publishes readings, listens for thermostat commands. |
| `data/ds_config.json` | Device ID, base temperature, simulation limits, serial port and baud rate. |
| `data/thermostat.sh` | Sends `on` / `off` to the thermostat topic with `mosquitto_pub`. |
| `data/launch-mosquitto-sub.sh` | Starts the Pi node (and a background traffic monitor). |
| `arduino-tempsens-btle/arduino-tempsens-btle.ino` | Arduino sketch. Prints one temperature per line over USB serial at 9600 baud. |
| `pi_publisher.py` | The older annotated serial publisher, kept for reference. Use `data/data_source.py` instead. |

The sketch folder name mentions Bluetooth, but the sketch is plain USB serial. Nothing here uses Bluetooth.

### How it behaves

1. **Starts simulated.** It publishes drifting "extreme" values toward 35 °C. Each switch to `OFF` flips the target between 35 °C and 10 °C so you can trigger high and low alerts.
2. **`ON` means real.** It reads the Arduino every 2 seconds and publishes with `source: "hardware"`.
3. **Fallback.** If `ON` is active but the serial read fails (unplugged, wrong port, bad line, `ERR`), it publishes simulated values near 22 °C with `source: "fake"`. This looks like "nothing changed", so check `source` and the Pi's console.
4. **`Ctrl+C`** closes the serial port and disconnects cleanly.

It opens two MQTT connections: a **publisher** login (`MQTT_PUBLISHER_*`) for readings and a **subscriber** login (`MQTT_USERNAME` / `MQTT_PASSWORD`) for commands. Each falls back to the other's credentials if its own aren't set. Both logins are expected to be set. Don't run two Pi publishers at once.

### Hardware

- DHT11 data pin on **Arduino digital pin 2** (`DHTPIN 2`). A comment in the sketch says "Pin 4"; the code is what counts.
- Arduino connected to the Pi by USB, normally `/dev/ttyACM0` (an Uno or Nano clone may appear as `/dev/ttyUSB0`).
- The sketch must print only a bare number (e.g. `24.50`) or `ERR`. Any extra text breaks parsing.
- Your user must be in the `dialout` group: `sudo usermod -aG dialout $USER`, then log out and back in.

### Setup on the Pi

From the repository root:

```bash
python3 -m venv venv
source venv/bin/activate
cp .env.example .env    # then fill in the MQTT keys; the Pi needs no database credentials
```

Install the three packages the node needs. The root `requirements.txt` is the full laptop pipeline, so don't use it on the Pi:

```bash
pip install "paho-mqtt>=2.1" "python-dotenv" "pyserial>=3.5"
```

> **Python 3.7 (Raspberry Pi OS Buster):** the node needs paho-mqtt 2.x for `CallbackAPIVersion`, and 2.1.0 is the newest that declares 3.7 support. The latest `python-dotenv` (1.x) won't install on 3.7 either, so use:
>
> ```bash
> pip install "paho-mqtt==2.1.0" "python-dotenv==0.21.1" "pyserial==3.5"
> ```
>
> `requirements-pi.txt` (for `pi_publisher.py`) asks for `python-dotenv>=1,<2`, which has the same problem on 3.7.

The node reads `.env` from `data/` or the repository root. Pi-relevant keys:

```
MQTT_HOST=
MQTT_PORT=8883
MQTT_CA_CERT=certs/emqxsl-ca.crt
MQTT_USERNAME=              # subscriber login (listens for commands)
MQTT_PASSWORD=
MQTT_PUBLISHER_USERNAME=    # publisher login (sends readings)
MQTT_PUBLISHER_PASSWORD=
SERIAL_PORT=                # optional override of data/ds_config.json
BAUD_RATE=
```

### Run

```bash
python data/data_source.py       # start the node (from the repo root)
# or: ./data/launch-mosquitto-sub.sh   (also starts a traffic monitor)

./data/thermostat.sh on          # switch to real DHT11 readings
./data/thermostat.sh off         # switch back to simulated extreme data
```

`launch-mosquitto-sub.sh` is misnamed: it starts the node. The `mosquitto_sub` monitor it launches only duplicates what the node prints. When debugging, run the monitor in its own terminal:

```bash
set -a; source .env; set +a
mosquitto_sub -d -h "$MQTT_HOST" -p "${MQTT_PORT:-8883}" --cafile certs/emqxsl-ca.crt \
  -u "$MQTT_USERNAME" -P "$MQTT_PASSWORD" -t "iot/sensors/#" -v
```

`thermostat.sh` reads `device_id` from `data/ds_config.json`, the same source as the Pi node, so both agree on the topic.

You can also switch modes from the dashboard's **use real sensor** / **use simulation** buttons. The label shows the *requested* mode; the separate received-source status shows what is actually arriving.

### Required broker permissions

In EMQX Cloud → Access Control → Authorization:

| Login | Action | Topic |
| --- | --- | --- |
| Publisher (`MQTT_PUBLISHER_USERNAME`) | Publish | `iot/sensors/+/temperature` **and** `iot/sensors/+/thermostat` |
| Subscriber (`MQTT_USERNAME`) | Subscribe | `iot/sensors/+/thermostat` |

EMQX silently drops publishes that the ACL denies, and `mosquitto_pub` still exits 0. So `thermostat.sh` can print "Thermostat set to ON" even though nothing was delivered. The startup line `[SUB] Subscription result ... Granted QoS 1` only confirms the subscribe side.

### Retained commands

`start.cmd` publishes `ON` with the retain flag, so a Pi that reconnects or restarts switches back to hardware mode, even if you sent a non-retained `OFF` earlier. To clear it:

```bash
mosquitto_pub -h "$MQTT_HOST" -p 8883 --cafile certs/emqxsl-ca.crt \
  -u "$MQTT_PUBLISHER_USERNAME" -P "$MQTT_PUBLISHER_PASSWORD" \
  -t iot/sensors/temp-sensor-001/thermostat -n -r
```

### Confirming the sensor is real

From a laptop, with the broker credentials in `.env`:

```cmd
.venv\Scripts\python.exe -B -m scripts.watch_sensor --seconds 30
```

It prints the first non-retained living-room message. Look for `source=hardware`. A broker acknowledgement or retained command only proves the command reached the broker, not that the DHT11 was read, and a received message does not prove a database commit (check `.runtime/subscriber.log` for that).

To test the serial side alone on the Pi: `python3 -m serial.tools.miniterm /dev/ttyACM0 9600` should show clean numbers.

### Pi troubleshooting

| Symptom | Likely cause |
| --- | --- |
| No `>>> [THERMOSTAT ON] ... <<<` line in the node | The command isn't arriving. Check the publisher ACL and run the `mosquitto_sub` monitor while you run `thermostat.sh on`. |
| `[WARN] Ignored unrecognized thermostat command` | Payload isn't one of `on/off/true/false/1/0/active/inactive/enable/disable/pi/sim`. |
| ON banner appears but `source` stays `fake` | The serial read is failing. Read the `[WARN] DHT11 ...` lines, then check the port, `dialout` group, and that the sketch prints a bare number. |
| "Connected" lines keep repeating | Two copies of the node share a client ID and keep kicking each other off. Check `pgrep -af data_source.py`. |

## How it works

1. A publisher sends JSON to `iot/sensors/<device_id>/temperature`.
2. The subscriber (`backend/ingestion/`) listens on `iot/sensors/+/temperature`. Validation rejects bad messages; standardization normalizes units and timestamps.
3. Causal feature preparation adds room-baseline and peer context, and the saved Isolation Forest (`backend/ml/`) scores the reading.
4. An alert needs **both** the model's score cutoff **and** a deviation from the room's baseline of at least `IOT_ANOMALY_MIN_DEVIATION_C` (default 2 °C).
5. Readings, processing metadata and alert evidence are written to Supabase in transactions. The device/timestamp unique constraint prevents duplicates.
6. The FastAPI service (`backend/api/`, port 8060) serves authenticated live and historical data. The Dash dashboard (`Webpage/`, port 8053) shows the floor plan, room inspector, history with anomaly markers, and alerts.

### Simulated fault demo

By default the simulator runs a repeating six-minute cycle with random small steps, pauses and reversals: the bedroom warms toward about 28 °C then recovers, the kitchen goes to about 25 °C then 19 °C, the basement cools toward 15 °C then recovers, and the living room stays near 22 °C. Quiet recovery periods are intentional. Simulated readings are marked `source=fake`.

The root `data_source.py` can also replay a generated year of data (`--generate-year`, `--year PATH`, `--dry-run`, `--limit N`) or run the older random-walk simulator (`--legacy`). Datasets are excluded from git.

### Reliability

MQTT reception and the live display don't wait for Supabase. Validated readings are saved to a local SQLite spool (`.runtime/subscriber_spool.sqlite3`) before acknowledgement, scored locally, and written to the cloud in batches (up to 50 readings, flushed every 5 seconds) with exponential-backoff retries that keep original timestamps. Normal readings can expire after 60 seconds if the cloud is unreachable; anomalies and threshold warnings are never dropped. **Keep the spool and its journal files across restarts:** deleting them can lose readings MQTT already acknowledged. See `setup.md` for the full table of limits.

## Checks

```cmd
.venv\Scripts\python.exe -B -m backend.database.connection
.venv\Scripts\python.exe -B -m backend.ml.model_test
.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.venv\Scripts\python.exe -B -m ruff check backend Webpage scripts data_source.py
.venv\Scripts\python.exe -B -m unittest discover -s backend/tests -p "*_test.py" -q
```

The diagnostic login can report `public tables: none`; that alone doesn't mean the tables are missing. Optional Postgres and cloud-security tests need their own test settings, and skipped tests don't verify the live system. Never point disposable-database tests at the application database.

Live acceptance checks: `scripts.test_live` (labeled MQTT probes) and `scripts.check_live_pipeline` (live inference, alerts and recovery). Both need the pipeline running.

### Troubleshooting

- Logs are in `.runtime/api.log`, `.runtime/subscriber.log` and `.runtime/dashboard.log`. Check them first.
- Dashboard says "backend unavailable": see `api.log` and `dashboard.log`. Stale readings: see `subscriber.log` and the publisher output.
- Startup reports missing settings: fill in only those keys in `.env` and rerun.
- Ports occupied: stop the older launcher. A second launcher is rejected while the first runs.
- Broker auth error means the wrong MQTT login; a database error means the wrong Postgres login.
- With teammates sharing the same four device IDs and database, keep one publisher active.

## Repository layout

| Path | Contents |
| --- | --- |
| `start.cmd`, `scripts/` | Launchers, live checks (`watch_sensor.py`, `pi_mode.py`, `test_live.py`), training and evaluation tools |
| `backend/ingestion/` | MQTT subscriber, validation, standardizing, adaptive batching, local spool, simulators |
| `backend/ml/` | Inference, feature engineering, room baselines, training notebooks, evaluation reports |
| `backend/artifacts/` | Trained `model.joblib` and `model_metadata.json`. Keep these two together. |
| `backend/database/`, `supabase/` | Postgres access (separate read/write/diagnostic logins) and SQL migrations |
| `backend/api/`, `backend/processing/` | FastAPI service with token auth; daily summaries |
| `Webpage/` | Dash dashboard |
| `data/` | Raspberry Pi sensor node and its scripts |
| `arduino-tempsens-btle/` | Arduino DHT11 sketch |
| `backend/tests/` | Unit and integration tests |
| `certs/` | EMQX CA certificate (public, safe to commit) |

## More documentation

- [`setup.md`](setup.md): detailed setup, settings, spool limits and troubleshooting
- [`CONTRIBUTION_README.md`](CONTRIBUTION_README.md): Ali's contribution and its link to the course concepts
- [`CODE_MAP.md`](CODE_MAP.md): per-file line counts
- [`Webpage/README.md`](Webpage/README.md): dashboard notes
- [`backend/README.md`](backend/README.md): backend notes
- [`backend/ml/reports/live_pipeline.md`](backend/ml/reports/live_pipeline.md): live pipeline verification

## Team

- **Noah**: data source, MQTT communication and broker integration
- **Sami**: visualization and dashboard
- **Ali**: real-time processing, anomaly detection, storage and backend services

Some integration work is shared.

## Security

- `.env` holds database URLs, MQTT passwords and API tokens. It is git-ignored; never paste its contents into issues, chats or screenshots.
- API tokens are application tokens, kept server-side and never stored in the browser.
- Only load the project's own trusted `model.joblib`. Loading a joblib file from an untrusted source can execute arbitrary code.
