"""isolated memory repository for authentication tests only."""

# file flow:
# store test readings in memory -> simulate writes and counters -> discard everything when
# the test ends.

from copy import deepcopy
from threading import Lock

from backend.database.database_read import DatabaseRead


class FakeDatabase:
    """small demo repository; fake data only, with serialized writes."""

    def __init__(self):
        self._rows = {}
        self._events = {}
        self._lock = Lock()

    def health(self):
        return {"provider": "fake_memory", "connected": True}

    def readings(self, device_id=None, start=None, end=None):
        with self._lock:
            return deepcopy(
                sorted(
                    [
                        row
                        for row in self._rows.values()
                        if (device_id is None or row["device_id"] == device_id)
                        and (start is None or row["timestamp"] >= start)
                        and (end is None or row["timestamp"] <= end)
                    ],
                    key=lambda row: (row["timestamp"], row["device_id"]),
                )
            )

    def write_batch(self, readings, events):
        outcomes = []
        with self._lock:
            for reading in readings:
                key = (reading["device_id"], reading["measured_at"])
                outcome = "duplicate" if key in self._rows else "accepted"
                outcomes.append(outcome)
                if outcome == "accepted":
                    row = DatabaseRead.to_contract(
                        reading | {"room_name": reading.get("_room_name")}
                    )
                    self._rows[key] = row
                self._events.setdefault(reading["_event_id"], outcome)
            for event in events:
                self._events.setdefault(event["id"], event["outcome"])
        return {
            "outcomes": outcomes,
            "accepted": outcomes.count("accepted"),
            "duplicates": outcomes.count("duplicate"),
            "rejected": len(events),
        }

    def quality(self):
        with self._lock:
            return {
                outcome: list(self._events.values()).count(outcome)
                for outcome in ("accepted", "duplicate", "rejected")
            }
