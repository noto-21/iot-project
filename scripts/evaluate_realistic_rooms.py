"""evaluate frozen yearly models on the realistic variant's reserved future period.

run: python -B -m scripts.evaluate_realistic_rooms
no fit, threshold changes, mqtt publishing or database writes occur.
"""

# file flow:
# load earlier frozen models -> score the reserved realistic-room period -> save comparison
# reports.

import json
from pathlib import Path

import joblib
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

from backend.ml.feature_engineering import temporal_features

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "backend/ml/datasets/processed/realistic_rooms_365d_seed20261131.csv"
REPORT = ROOT / "backend/ml/reports/realistic_rooms"


def main():
    metadata = json.loads(DATASET.with_name(DATASET.stem + "_metadata.json").read_text())
    previous = json.loads(
        (ROOT / "backend/ml/reports/synthetic_year/comparison_summary.json").read_text()
    )
    begin, end = map(pd.Timestamp, previous["boundaries"]["test"])
    # retain only the required five-minute context before the reserved scoring period.
    pieces = []
    columns = [
        "timestamp",
        "device_id",
        "temperature_c",
        "expected_anomaly",
        "fault_type",
        "event_id",
    ]
    for chunk in pd.read_csv(DATASET, usecols=columns, chunksize=200000):
        timestamps = pd.to_datetime(chunk.pop("timestamp"), format="mixed", utc=True)
        chunk.index = timestamps
        chunk.index.name = "timestamp"
        pieces.append(
            chunk.loc[
                ((timestamps >= begin - pd.Timedelta(minutes=5)) & (timestamps < end)).to_numpy()
            ]
        )
    data = pd.concat(pieces).rename(columns={"device_id": "device", "expected_anomaly": "label"})
    assert data.device.nunique() == 4 and data.temperature_c.between(18, 25.5).all()
    frames = {device: frame.copy() for device, frame in data.groupby("device")}
    features = pd.concat(
        [temporal_features(device, frame, frames) for device, frame in frames.items()]
    ).sort_index(kind="stable")
    features = features.loc[(features.index >= begin) & (features.index < end)]
    feature_columns = previous["feature_columns"]
    assert not {"label", "fault_type", "event_id"}.intersection(feature_columns)
    REPORT.mkdir(exist_ok=True)
    metrics, fault_rows, device_rows, event_rows = [], [], [], []
    plans = {event["event_id"]: event for event in metadata["event_plan"]}
    for kind in ["random_forest", "xgboost"]:
        bundle = joblib.load(ROOT / f"backend/ml/experiments/synthetic_year_{kind}.joblib")
        # load the existing trained pipeline and its existing validation threshold unchanged.
        probability = bundle["pipeline"].predict_proba(features[feature_columns])[:, 1]
        threshold = float(bundle["threshold"])
        predicted = probability >= threshold
        expected = features.label.to_numpy()
        tn, fp, fn, tp = confusion_matrix(expected, predicted, labels=[0, 1]).ravel()
        metrics.append(
            {
                "model": kind,
                "threshold": threshold,
                "readings": len(features),
                "positive_rows": int(expected.sum()),
                "precision": float(precision_score(expected, predicted, zero_division=0)),
                "recall": float(recall_score(expected, predicted, zero_division=0)),
                "f1": float(f1_score(expected, predicted, zero_division=0)),
                "roc_auc": float(roc_auc_score(expected, probability)),
                "pr_auc_ap": float(average_precision_score(expected, probability)),
                "tp": int(tp),
                "fp": int(fp),
                "fn": int(fn),
                "tn": int(tn),
                "false_alarms_per_1000_normal": float(1000 * fp / (tn + fp)),
            }
        )
        result = features.copy()
        result["predicted"] = predicted
        result["score"] = probability
        for fault, group in result.loc[result.label.eq(1)].groupby("fault_type"):
            fault_rows.append(
                {
                    "model": kind,
                    "fault": fault,
                    "readings": len(group),
                    "detected": int(group.predicted.sum()),
                    "recall": float(group.predicted.mean()),
                }
            )
        for device, group in result.groupby("device"):
            device_rows.append(
                {
                    "model": kind,
                    "device": device,
                    "precision": float(
                        precision_score(group.label, group.predicted, zero_division=0)
                    ),
                    "recall": float(recall_score(group.label, group.predicted, zero_division=0)),
                    "f1": float(f1_score(group.label, group.predicted, zero_division=0)),
                    "false_alarms": int((group.label.eq(0) & group.predicted).sum()),
                }
            )
        for event_id, group in result.loc[result.label.eq(1)].groupby("event_id"):
            plan = plans[int(event_id)]
            onset = pd.Timestamp(metadata["start_utc"]) + pd.Timedelta(
                seconds=plan["start_offset_seconds"]
            )
            hits = group.loc[group.predicted]
            event_rows.append(
                {
                    "model": kind,
                    "event_id": int(event_id),
                    "fault": plan["fault_type"],
                    "left_censored": bool(onset < begin),
                    "detected": not hits.empty,
                    "delay_seconds": float((hits.index.min() - onset).total_seconds())
                    if not hits.empty
                    else None,
                }
            )
        # retain small review samples, not a second copy of the test dataset.
        for label, mask in [
            ("false_positive", result.label.eq(0) & result.predicted),
            ("false_negative", result.label.eq(1) & ~result.predicted),
        ]:
            review = (
                result.loc[mask]
                .sort_values("score", ascending=(label == "false_negative"))
                .head(50)
            )
            review[["device", "temperature_c", "fault_type", "label", "score"]].to_csv(
                REPORT / f"{kind}_{label}_examples.csv"
            )

    metric_frame = pd.DataFrame(metrics)
    fault_frame = pd.DataFrame(fault_rows)
    event_frame = pd.DataFrame(event_rows)
    event_summaries = []
    for kind, group in event_frame.loc[~event_frame.left_censored].groupby("model"):
        event_summaries.append(
            {
                "model": kind,
                "events": len(group),
                "detected": int(group.detected.sum()),
                "recall": float(group.detected.mean()),
                "median_detected_delay_seconds": float(group.delay_seconds.median())
                if group.detected.any()
                else None,
            }
        )
    for name, frame in {
        "test_metrics": metric_frame,
        "per_fault_recall": fault_frame,
        "per_device_metrics": pd.DataFrame(device_rows),
        "event_details": event_frame,
        "event_metrics": pd.DataFrame(event_summaries),
    }.items():
        frame.to_csv(REPORT / (name + ".csv"), index=False)
    summary = {
        "dataset": DATASET.name,
        "is_synthetic": True,
        "test_start": str(begin),
        "test_end_exclusive": str(end),
        "model_training_dataset": "earlier broader synthetic year",
        "retrained": False,
        "thresholds_changed": False,
        "predictor_columns": feature_columns,
        "test_metrics": metrics,
        "event_metrics": event_summaries,
        "deployment_approved": False,
        "note": "transfer check on a new generator with subtler faults; not household accuracy",
    }
    summary = json.loads(json.dumps(summary), parse_constant=lambda value: None)
    (REPORT / "comparison_summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
    print(metric_frame.to_string(index=False))
    print(fault_frame.pivot(index="fault", columns="model", values="recall").to_string())
    print(pd.DataFrame(event_summaries).to_string(index=False))


if __name__ == "__main__":
    main()
