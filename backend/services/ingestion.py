"""Single ingestion path used by MQTT and integration tests."""
import json
from backend.ml.preprocessing import normalize


def ingest(database, payload, topic):
    try:
        if isinstance(payload, (bytes, str)):
            payload = json.loads(payload)
        reading = normalize(payload, topic)
    except (ValueError, TypeError, KeyError, OverflowError):
        database.record_quality('rejected')
        raise
    return database.insert(reading)
