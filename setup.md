# setup

## quick start on windows

from the project folder, install once:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

configure the private `.env` settings below once. then every time you want to run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_live.ps1
```

this process-only execution policy permits the launcher without changing your permanent policy. no activation command is needed. one terminal runs the four sensors and starts the backend services. stop with ctrl+c or close the window.

## 1. install

use windows, powershell and 64-bit python 3.13. the single-window launcher uses windows process management. run these commands from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip check
```

root `requirements.txt` installs the publisher, subscriber, api, postgres driver, isolation forest dependencies and dashboard. the saved model uses the pinned versions in `backend/ml/requirements-runtime.txt`; keep those versions together with its artifact.

if powershell blocks activation, use `.\.venv\Scripts\python.exe` instead of `python` in the commands, or open a powershell session that permits local scripts under your machine's policy.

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

api tokens can be generated locally without changing existing tokens:

```powershell
python -B -m backend.api.setup_demo_access
```

this application connects directly to supabase postgres using psycopg. a supabase publishable key is not a database password. the read, write and diagnostic urls must use the corresponding database logins, not three copies of an owner login.

for an existing configured cloud project, reuse its existing tables and role credentials. a new database needs the sql migrations in `supabase/migrations` applied in filename order and its restricted roles provisioned. the manual provisioning command is `python -B -m scripts.setup_database_security`; it requires `SUPABASE_ADMIN_DATABASE_URL`. this is a one-time setup step, not part of normal startup. installing python packages does not create cloud tables or mqtt accounts.

## 3. check the model and database

keep these included files together:

- `backend/artifacts/model.joblib`
- `backend/artifacts/model_metadata.json`

run:

```powershell
python -B -m backend.database.connection
python -B -m backend.ml.model_test
```

only load the project's trusted model artifact. live startup does not train a model or need the large training datasets.

## 4. start the pipeline

the launcher uses `.venv\Scripts\python.exe` directly; activation is optional for startup:

```powershell
.\scripts\start_live.ps1
```

one terminal shows four labeled sensor outputs. the api, subscriber and dashboard run in the background. open [the dashboard](http://127.0.0.1:8053/) or [api documentation](http://127.0.0.1:8060/docs).

ctrl+c or closing this terminal stops its services. run the same command to restart. a second launcher is rejected while the first is running. close any older separately launched services before switching to this launcher.

`ds_config.json` selects `live_fault_demo`: all four sensors publish every two seconds. bedroom rises toward 28 c, kitchen moves toward 25 then 19 c, basement falls toward 15 c, and living room stays near normal. cycles repeat every six minutes, including quiet recovery periods. these are simulated readings; isolation forest predicts anomalies in the subscriber.

backend logs are stored in `.runtime/api.log`, `.runtime/subscriber.log` and `.runtime/dashboard.log`. a broker authentication error needs the correct mqtt identity; a database permission or connection error needs the corresponding postgres login. ports 8053 and 8060 must be available.

## 5. development checks

```powershell
python -m pip install -r backend/requirements-dev.txt
python -B -m ruff check backend Webpage scripts data_source.py
python -B -m ruff format --check backend Webpage scripts data_source.py
python -B -m unittest discover -s backend/tests -p '*_test.py' -q
```

optional postgres and cloud-security tests require their explicit test settings; skipped optional tests do not verify the live cloud system. never point disposable-database tests at the application database.

notebooks and offline training are optional:

```powershell
python -m pip install -r backend/ml/requirements.txt
```

historical daily summaries can be updated manually with `python -B -m backend.api.dashboard_batch`. daily scheduling and monthly model retraining are not installed by the launcher.

when several computers use the cloud broker, each subscriber defaults to a hostname-based mqtt client id. set a distinct `MQTT_CLIENT_ID` if computers share a hostname.
