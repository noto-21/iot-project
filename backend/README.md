# Backend handoff for Sami

Run all commands from the repository root on branch `ali-ai`.

```powershell
python -m pip install -r backend/requirements.txt
python -m uvicorn backend.services.data_to_feature:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs for interactive route documentation and response examples from real ingested data. In another terminal, with Noah's broker running:

For dashboard development before the broker is available, `services/response_examples.json` contains clearly labelled synthetic responses for all routes. These examples are not loaded by the server. `services/openapi.json` is an exported route/parameter specification. No HTTP service is left running by this setup.

```powershell
python -m backend.services.subscriber
```

Run Noah's `python data_source.py` in a third terminal. Broker connection settings default to the existing `ds_config.json`. Override them with MQTT_HOST, MQTT_PORT, MQTT_USERNAME, MQTT_PASSWORD, MQTT_TLS=true. TLS is also enabled automatically for port 8883. Subscribing with QoS 1 cannot upgrade Noah's current QoS 0 publications.

## What is implemented

| Feature | Route | Contract |
|---|---|---|
| Current temperatures and threshold status | GET /readings/latest | items plus inclusive cold/hot thresholds |
| History | GET /readings | device_id, start, end, offset, limit; ascending readings |
| Average/min/max | GET /statistics | same device/time filters; null values when empty |
| Recent trends | GET /trends | window_minutes, rolling average, latest change, degrees/minute |
| Room comparison | GET /comparisons | fresh active sensors only; null other-room baseline with one sensor |
| ML panel | GET /anomalies | not_ready, null flags/scores; never fabricated predictions |
| Threshold alert history | GET /alerts | hot/cold opened/resolved transitions, filters and pagination |
| Sensor freshness | GET /sensors/status | measurement and receipt timestamps; fresh/stale |
| Data quality | GET /quality | ingestion counts, duplicates, conversions; missing detection not implemented |
| Service status | GET /health | local storage availability and explicit Supabase/model status |

Noah's current messages supply device_id, timestamp, metrics.temperature, metrics.units and status. These are sufficient for all non-ML calculations above for one sensor. Multiple-room comparisons require at least two publishers with distinct device IDs. Room names are not in Noah's payload: Sami must display the device ID until the team supplies an agreed room mapping. No target temperature, heating actuator, forecast, or trained anomaly output is available.

Thresholds match Sami's prototype: cold <=19 C, hot >=24.5 C. Trend labels use +/-0.1 C/minute. Agree these settings with the team. Averages are reading-weighted, not time-weighted. History summaries include all validated readings, including flagged hot/cold values and reported inactive sensors; comparisons exclude inactive and stale sensors. Alert count describes the last measured threshold state, not proof that a stale sensor is still hot.

## Storage and limits

`database.py` uses a persistent local SQLite DEVELOPMENT database so separate API/subscriber processes share readings. `IOT_DB_PATH` overrides the path; both processes must use the same path. Supabase is an explicit placeholder, not an established connection. SUPABASE_URL and SUPABASE_KEY only indicate configuration presence; they do not activate it. Do not commit credentials. No generated/demo readings are loaded at startup. UTC-aware timestamps are required; duplicate device/timestamp messages are ignored. Rejected payloads are counted, not stored. Raw accepted data and quality flags are retained. Missing values are rejected, not filled. Unseen sensors cannot be reported as offline without a sensor registry.

The subscriber is the ingestion entry point; there is no public write route. The API is intended for local development, without authentication or production deployment. Sami's Python Dash callbacks can call these GET routes directly; browser fetches from another origin would need an explicit CORS configuration. Route return shapes are documented here; OpenAPI currently infers response bodies generically. Aggregate endpoints currently scan stored readings in Python; migrate queries to PostgreSQL before scaling.

## Verification

```powershell
python -m unittest discover -s backend/testing -v
```

Tests use Noah-shaped JSON through the exact ingestion path and query the API. They do not prove a running Mosquitto connection. `ml/training.ipynb` is a plan only; no model is trained.
