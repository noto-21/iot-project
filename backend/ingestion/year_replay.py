"""pace a generated year through mqtt and resume from the last broker-acknowledged row."""

# file flow:
# read one historical csv row -> preserve source timing -> publish -> save progress after
# broker acknowledgement.

import csv
import hashlib
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.ingestion.devices import registered_devices
from backend.ingestion.standardizer import Standardizer


def replay_year(
    path,
    publish=None,
    limit=None,
    dry_run=False,
    restart=False,
    state_dir=None,
    clock=time.monotonic,
    sleep=time.sleep,
    now=lambda: datetime.now(timezone.utc),
):
    """stream rows without loading the year; downtime is not replayed as a backlog.

    checkpoint means mqtt broker acknowledgement, not a database commit. a crash
    between acknowledgement and checkpoint can resend a row; this is not exactly-once.
    dry runs never send messages, wait, or change the checkpoint.
    """
    path = Path(path).resolve()
    if limit is not None and limit < 1:
        raise ValueError("limit must be positive")
    if publish is None and not dry_run:
        raise ValueError("a publisher callback is required")
    root = Path(__file__).resolve().parents[2]
    state_dir = Path(state_dir) if state_dir is not None else root / ".runtime"
    key = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    state_path = state_dir / f"publisher_{key}.json"
    stat = path.stat()
    identity = {"size": stat.st_size, "modified_ns": stat.st_mtime_ns}
    state = None
    if state_path.exists() and not restart:
        state = json.loads(state_path.read_text())
        if state["identity"] != identity:
            raise RuntimeError("dataset changed; explicitly use --restart to begin a new replay")
    known = registered_devices()
    normalizer = Standardizer()
    sent = 0
    anchor, started = now(), clock()
    with path.open(encoding="utf-8", newline="") as handle:
        fields = next(csv.reader([handle.readline()]))
        if not {"timestamp", "device_id", "temperature_c"}.issubset(fields):
            raise ValueError("dataset requires timestamp, device_id and temperature_c")
        initial_offset = handle.tell()
        if state:
            position = state["next_offset"]
            if not isinstance(position, int) or not initial_offset <= position <= stat.st_size:
                raise ValueError("invalid publisher checkpoint offset")
            handle.seek(position)
        base_source = datetime.fromisoformat(state["last_source_timestamp"]) if state else None
        previous_source = base_source
        print("preview" if dry_run else "replaying", path.name, "resume:", bool(state), flush=True)
        while line := handle.readline():
            next_offset = handle.tell()
            values = next(csv.reader([line]))
            if len(values) != len(fields):
                raise ValueError("malformed generated csv row")
            row = dict(zip(fields, values))
            source_time = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            if source_time.tzinfo is None:
                raise ValueError("source timestamps need a timezone")
            if previous_source and source_time < previous_source:
                raise ValueError("source rows must be ordered by timestamp")
            if base_source is None:
                base_source = source_time
            delay = (source_time - base_source).total_seconds()
            if not dry_run and clock() - (started + delay) > 5:
                # waking from sleep must not dump queued historical readings in a burst.
                base_source = previous_source or source_time
                anchor, started = now(), clock()
                delay = (source_time - base_source).total_seconds()
            wait = max(0, started + delay - clock())
            if not dry_run:
                sleep(wait)
                # the computer may have slept during the wait itself.
                if clock() - (started + delay) > 5:
                    base_source = source_time
                    anchor, started = now(), clock()
                    delay = 0
            device = row["device_id"]
            if device not in known:
                raise ValueError("unregistered device in replay dataset")
            message = {
                "device_id": device,
                "timestamp": (now() if dry_run else anchor + timedelta(seconds=delay)).isoformat(),
                "metrics": {"temperature": float(row["temperature_c"]), "units": "C"},
                "status": "active",
                "source": "fake",
                "seed_batch": "model_year_replay_v1",
                "source_dataset": path.name,
                "source_timestamp": source_time.isoformat(),
            }
            topic = f"iot/sensors/{device}/temperature"
            normalizer.normalize(message, topic)
            if not dry_run:
                # caller waits for the broker's qos 1 acknowledgement before returning.
                publish(topic, message)
                saved = {
                    "dataset": str(path),
                    "identity": identity,
                    "next_offset": next_offset,
                    "last_source_timestamp": source_time.isoformat(),
                    "published_count": (state["published_count"] if state else 0) + 1,
                }
                state_dir.mkdir(parents=True, exist_ok=True)
                temporary = state_path.with_suffix(".tmp")
                with temporary.open("w", encoding="utf-8") as output:
                    json.dump(saved, output)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, state_path)
                state = saved
            sent += 1
            previous_source = source_time
            print(
                f"{'preview' if dry_run else 'published'}: {device} {message['metrics']['temperature']:.3f} c; gap/wait {wait:.1f}s",
                flush=True,
            )
            if limit and sent >= limit:
                break
        else:
            print("year replay complete", flush=True)
    return sent
