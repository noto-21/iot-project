"""monthly maintenance plan only; no model is trained or replaced yet."""

# file flow:
# describe a proposed monthly retraining window; this command does not train or replace a
# model.

import argparse
import json
from datetime import date, datetime, timedelta, timezone


def maintenance_plan(as_of: date) -> dict:
    month_start = as_of.replace(day=1)
    previous_start = (month_start - timedelta(days=1)).replace(day=1)
    return {
        "status": "not_implemented",
        "training_started": False,
        "proposed_window_start": previous_start.isoformat(),
        "proposed_window_end_exclusive": month_start.isoformat(),
        "steps": [
            "review historical labels and quality",
            "prepare inputs with Standardizer",
            "chronological train/validation/test split",
            "train and evaluate candidate",
            "compare with current model",
            "publish versioned artifacts only after review",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description="show the future monthly model-maintenance plan")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(timezone.utc).date()
    )
    args = parser.parse_args()
    print(json.dumps(maintenance_plan(args.as_of), indent=2))


if __name__ == "__main__":
    main()
