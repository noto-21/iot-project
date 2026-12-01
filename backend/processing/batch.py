"""historical processing: python -m backend.processing.batch.

default/--day mode upserts one completed day's summary. --start/--end mode reads
a selected time range without cloud writes. neither mode trains a model.
"""

# file flow:
# read a completed historical period -> calculate summaries -> optionally upsert one daily
# report.

import argparse
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import mean

from backend.database.connection import StorageUnavailable
from backend.database.database_read import DatabaseRead
from backend.database.database_write import DatabaseWrite


def parse_timestamp(value: str) -> datetime:
    """require an explicit timezone so report boundaries are unambiguous."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone missing")
    except ValueError:
        raise argparse.ArgumentTypeError("use an iso timestamp with a timezone") from None
    return parsed.astimezone(timezone.utc)


def temperature_statistics(rows: list[dict], device_id: str | None = None) -> dict:
    """shared calculation for historical reports and the dashboard summary route."""
    values = [row["temperature_c"] for row in rows]
    return {
        "device_id": device_id,
        "count": len(values),
        "average_c": mean(values) if values else None,
        "minimum_c": min(values) if values else None,
        "maximum_c": max(values) if values else None,
        "aggregation": "reading_weighted",
    }


def summarize_history(rows: list[dict]) -> dict:
    """summarize past readings by sensor and utc day without inventing missing data."""
    by_device, by_day = defaultdict(list), defaultdict(list)
    for row in sorted(rows, key=lambda item: item["timestamp"]):
        by_device[row["device_id"]].append(row)
        day = datetime.fromisoformat(row["timestamp"]).astimezone(timezone.utc).date().isoformat()
        by_day[day].append(row)

    rooms = []
    for device_id, measurements in sorted(by_device.items()):
        summary = temperature_statistics(measurements, device_id)
        # net change describes the entire selected period, not the current live trend.
        summary["net_change_c"] = (
            measurements[-1]["temperature_c"] - measurements[0]["temperature_c"]
            if len(measurements) >= 2
            else None
        )
        summary["room_name"] = measurements[-1].get("room_name")
        rooms.append(summary)

    # compare period averages separately from the live API's fresh-sensor comparison.
    # differing sampling times/rates can influence this retrospective comparison.
    for room in rooms:
        other_averages = [
            other["average_c"] for other in rooms if other["device_id"] != room["device_id"]
        ]
        baseline = mean(other_averages) if other_averages else None
        room["other_rooms_period_average_c"] = baseline
        room["difference_from_other_rooms_c"] = (
            room["average_c"] - baseline if baseline is not None else None
        )

    return {
        "statistics": temperature_statistics(rows),
        "room_comparisons": rooms,
        "daily_statistics": [
            {"day_utc": day, **temperature_statistics(measurements)}
            for day, measurements in sorted(by_day.items())
        ],
        "data_quality": {
            "stored_readings": len(rows),
            "converted_readings": sum(
                any(
                    flag in ("numeric_string_converted", "converted_fahrenheit")
                    for flag in row["quality_flags"]
                )
                for row in rows
            ),
            "fake_readings": sum(row.get("raw", {}).get("source") == "fake" for row in rows),
            "rejected_messages": None,
            "duplicate_messages": None,
            "note": "rejected/duplicate arrivals are not readings; no time-filtered event report yet",
        },
        "anomaly_analysis": {
            "training_status": "not_implemented",
            "model_version": None,
            "note": "historical data is available for future training; this job trains nothing",
        },
    }


def analyze_history(database, start: datetime, end: datetime, device_id=None) -> dict:
    """read the selected range and attach its persisted alert history."""
    if start.tzinfo is None or end.tzinfo is None or start > end:
        raise ValueError("start/end must have timezones and start must not exceed end")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    rows = database.readings(device_id, start.isoformat(), end.isoformat())
    report = summarize_history(rows)
    report.update(start=start.isoformat(), end=end.isoformat(), device_id=device_id)
    # page through stored events so a report does not silently stop at the first 100.
    items, offset = [], 0
    while True:
        page = database.alerts(device_id, start, end, limit=1000, offset=offset)
        items.extend(page["items"])
        offset += len(page["items"])
        if not page["items"] or offset >= page["total"]:
            break
    report["alert_history"] = {"items": items, "total": len(items)}
    return report


def run_daily_batch(reader, writer, day_utc: date) -> dict:
    """recompute one complete utc day and upsert only that day's summary."""
    start = datetime.combine(day_utc, time.min, tzinfo=timezone.utc)
    end = start + timedelta(days=1) - timedelta(microseconds=1)
    report = analyze_history(reader, start, end)
    report["day_utc"] = day_utc.isoformat()
    writer.write_daily_summary(day_utc, report)
    return report


def main():
    parser = argparse.ArgumentParser(description="read and summarize a historical time range")
    parser.add_argument("--start", type=parse_timestamp)
    parser.add_argument("--end", type=parse_timestamp)
    parser.add_argument(
        "--day", type=date.fromisoformat, help="daily summary to persist; defaults to yesterday utc"
    )
    parser.add_argument("--device-id")
    parser.add_argument("--output", type=Path, help="optional json file; defaults to stdout")
    args = parser.parse_args()
    if bool(args.start) != bool(args.end) or (args.day and args.start):
        parser.error("use --start and --end together, or --day, not both")
    if args.device_id and not args.start:
        parser.error("--device-id is supported only with a read-only --start/--end report")
    try:
        if args.start:
            report = analyze_history(DatabaseRead(), args.start, args.end, args.device_id)
        else:
            day_utc = args.day or (datetime.now(timezone.utc).date() - timedelta(days=1))
            if day_utc >= datetime.now(timezone.utc).date():
                parser.error("daily summaries require a completed utc day")
            report = run_daily_batch(DatabaseRead(), DatabaseWrite(), day_utc)
    except (StorageUnavailable, ValueError) as error:
        parser.exit(1, str(error) + "\n")
    text = json.dumps(report, indent=2, allow_nan=False)
    if args.output:
        # exclusive creation prevents accidentally overwriting an existing report or config.
        with args.output.open("x", encoding="utf-8") as output:
            output.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
