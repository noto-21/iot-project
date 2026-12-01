"""train isolation forest on normal synthetic rooms; calibrate on validation only.

run: python -B -m scripts.train_room_isolation
all 365 days are generated separately. chronological splits are whole calendar days.
only the future test period is evaluated after model and threshold selection.
"""

# file flow:
# prepare chronological splits -> fit clean training samples -> select on validation ->
# score the untouched test period.

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import RobustScaler

from backend.ml.room_cycles import FEATURES, SEED, feature_day

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / f"backend/ml/datasets/processed/room_cycles_365d_seed{SEED}.npz"
REPORT = ROOT / "backend/ml/reports/room_cycles_isolation"
ARTIFACT = ROOT / "backend/ml/experiments/room_cycles_isolation_forest.joblib"


def read_day(archive, day):
    return {
        key: archive[f"day_{day:03}_{key}"]
        for key in ("temperature_c", "normal_c", "expected_anomaly", "event_id")
    }


def metrics(y, score, threshold):
    pred = score >= threshold
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return dict(
        readings=len(y),
        positive_readings=int(np.sum(y)),
        threshold=float(threshold),
        precision=float(precision_score(y, pred, zero_division=0)),
        recall=float(recall_score(y, pred, zero_division=0)),
        f1=float(f1_score(y, pred, zero_division=0)),
        roc_auc=float(roc_auc_score(y, score)),
        pr_auc_ap=float(average_precision_score(y, score)),
        tn=int(tn),
        fp=int(fp),
        fn=int(fn),
        tp=int(tp),
        false_positive_rate=float(fp / (fp + tn)),
        false_alerts_per_10000_normal=float(10000 * fp / (fp + tn)),
    )


def choose_threshold(y, scores):
    # labels calibrate the decision threshold; they are never fitted estimator features.
    precision, recall, thresholds = precision_recall_curve(y, scores)
    p = precision[:-1]
    r = recall[:-1]
    tp = r * np.sum(y)
    fp = tp * (1 / np.maximum(p, 1e-12) - 1)
    fpr = fp / np.sum(y == 0)
    f1 = 2 * p * r / np.maximum(p + r, 1e-12)
    eligible = np.flatnonzero(fpr <= 0.001)
    selected = eligible[np.argmax(f1[eligible])]
    return float(thresholds[selected])


def main():
    REPORT.mkdir(parents=True, exist_ok=True)
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    if ARTIFACT.exists():
        raise RuntimeError("candidate already exists; preserve this evaluation before retraining")
    rng = np.random.default_rng(SEED)
    normal_parts = []
    validation_parts = []
    validation_labels = []
    # every day contributes, rather than copying a small day repeatedly into a year.
    with np.load(DATA, allow_pickle=False) as archive:
        for day in range(310):
            x, meta = feature_day(read_day(archive, day), day)
            if day < 255:
                normal = np.flatnonzero(meta.event_id.to_numpy() == 0)
                chosen = rng.choice(normal, size=min(1100, len(normal)), replace=False)
                normal_parts.append(x[chosen])
            else:
                chosen = rng.choice(len(x), size=min(4000, len(x)), replace=False)
                validation_parts.append(x[chosen])
                validation_labels.append(meta.label.to_numpy()[chosen])
            if day % 30 == 0 or day == 309:
                print(f"prepared train/validation through day {day + 1}/310", flush=True)

    # step 1: assemble clean fitting samples and a separate labelled validation sample.
    normal = np.concatenate(normal_parts)
    if len(normal) > 200000:
        normal = normal[rng.choice(len(normal), 200000, replace=False)]
    validation = np.concatenate(validation_parts)
    y_validation = np.concatenate(validation_labels)
    candidates = []
    selected = None

    # step 2: choose parameters and a score cutoff using validation results only.
    for trees, samples in ((100, 256), (100, 1024), (200, 256), (200, 1024)):
        pipeline = make_pipeline(
            RobustScaler(),
            IsolationForest(
                n_estimators=trees,
                max_samples=samples,
                contamination="auto",
                random_state=SEED,
                n_jobs=4,
            ),
        )
        pipeline.fit(normal)
        score = -pipeline.score_samples(validation)
        threshold = choose_threshold(y_validation, score)
        evaluation = metrics(y_validation, score, threshold)
        params = dict(n_estimators=trees, max_samples=samples)
        candidates.append(dict(parameters=params, validation=evaluation))
        print("candidate", params, "validation f1", round(evaluation["f1"], 4), flush=True)
        if selected is None or evaluation["f1"] > selected["validation"]["f1"]:
            selected = dict(
                pipeline=pipeline, threshold=threshold, parameters=params, validation=evaluation
            )
    print("selected using validation only:", selected["parameters"], flush=True)

    # step 3: freeze the selection before reading the reserved future test days.
    score_parts = []
    label_parts = []
    rule_parts = []
    event_parts = []
    per_device = []
    examples = []
    events = []
    baseline_count = 0
    with np.load(DATA, allow_pickle=False) as archive:
        for day in range(310, 365):
            x, meta = feature_day(read_day(archive, day), day)
            score = -selected["pipeline"].score_samples(x)
            y = meta.label.to_numpy()
            predicted = score >= selected["threshold"]
            rule = meta.deviation_c.abs().to_numpy() >= 2.0
            score_parts.append(score.astype("float32"))
            label_parts.append(y)
            rule_parts.append(rule)
            event_parts.append(meta.event_id.to_numpy())
            baseline_count += len(y)
            for device, indices in meta.groupby("device").groups.items():
                positions = np.asarray(indices)
                tn, fp, fn, tp = confusion_matrix(
                    y[positions], predicted[positions], labels=[0, 1]
                ).ravel()
                per_device.append(
                    dict(
                        device_id=f"temp-sensor-{device + 1:03}",
                        day=day,
                        tn=int(tn),
                        fp=int(fp),
                        fn=int(fn),
                        tp=int(tp),
                    )
                )
            for event_id, group in meta.loc[meta.label == 1].groupby("event_id"):
                indices = group.index.to_numpy()
                detected = indices[predicted[indices]]
                events.append(
                    dict(
                        event_id=int(event_id),
                        day=day,
                        device_id=f"temp-sensor-{int(group.device.iloc[0]) + 1:03}",
                        detected=bool(len(detected)),
                        delay_seconds=int(meta.second.iloc[detected[0]] - group.second.iloc[0])
                        if len(detected)
                        else None,
                    )
                )
            unusual = np.flatnonzero(predicted != y)
            for position in unusual[:10]:
                row = meta.iloc[position].to_dict()
                examples.append(
                    row
                    | dict(
                        anomaly_score=float(score[position]), predicted=bool(predicted[position])
                    )
                )
            if day % 5 == 0 or day == 364:
                print(
                    f"evaluated future test day {day + 1}/365; {baseline_count:,} test readings",
                    flush=True,
                )

    # step 4: keep raw model metrics, gated alerts and the simple baseline rule separate.
    scores = np.concatenate(score_parts)
    y_test = np.concatenate(label_parts)
    rule = np.concatenate(rule_parts)
    raw = metrics(y_test, scores, selected["threshold"])
    # this operational gate is reported separately from raw model performance.
    gated = (scores >= selected["threshold"]) & rule
    gated_metrics = metrics(y_test, gated.astype(float), 0.5)
    gated_metrics.pop("roc_auc")
    gated_metrics.pop("pr_auc_ap")
    baseline_metrics = metrics(y_test, rule.astype(float), 0.5)
    baseline_metrics.pop("roc_auc")
    baseline_metrics.pop("pr_auc_ap")
    event_frame = pd.DataFrame(events)
    delays = event_frame.loc[event_frame.detected, "delay_seconds"]
    event_report = dict(
        events=len(events),
        detected_events=int(event_frame.detected.sum()),
        event_recall=float(event_frame.detected.mean()),
        median_delay_seconds=float(delays.median()) if len(delays) else None,
        p95_delay_seconds=float(delays.quantile(0.95)) if len(delays) else None,
    )
    metadata = json.loads(DATA.with_suffix(".json").read_text())
    summary = dict(
        status="experimental_offline_candidate",
        model="isolation_forest",
        feature_columns=FEATURES,
        seed=SEED,
        dataset_readings=metadata["readings"],
        dataset_anomaly_readings=metadata["anomaly_readings"],
        fault_events=len(metadata["events"]),
        interval_seconds=2,
        split_days=dict(train=[0, 255], validation=[255, 310], test=[310, 365]),
        fitting_normal_readings=len(normal),
        validation_sample_readings=len(validation),
        test_readings=len(y_test),
        warmup_seconds_per_day=1800,
        fitting="normal readings outside injected events only; no labels as input",
        validation_selection="maximum f1 subject to <=0.1% validation false positive rate",
        parameters=selected["parameters"],
        threshold=selected["threshold"],
        validation=selected["validation"],
        test_raw=raw,
        test_with_baseline_gate=gated_metrics,
        baseline_rule=baseline_metrics,
        events=event_report,
        candidates=candidates,
        deployment_approved=False,
        limitations=[
            "all faults and labels are synthetic; this is not real-home accuracy",
            "labels use a two-degree injected-offset rule, so a direct rule is a necessary baseline",
            "daily features exclude their first 30 minutes for causal baseline warmup",
            "test thresholds and model parameters were not tuned on test outcomes",
        ],
    )

    # step 5: save the fitted candidate and its evidence; training does not deploy it.
    joblib.dump(
        dict(
            pipeline=selected["pipeline"],
            threshold=selected["threshold"],
            kind="isolation_forest",
            metadata=summary,
        ),
        ARTIFACT,
    )
    (REPORT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    pd.DataFrame(candidates).to_json(REPORT / "candidates.json", indent=2)
    event_frame.to_csv(REPORT / "event_detection.csv", index=False)
    pd.DataFrame(examples).to_csv(REPORT / "error_examples.csv", index=False)
    totals = pd.DataFrame(per_device).groupby("device_id")[["tn", "fp", "fn", "tp"]].sum()
    totals["precision"] = totals.tp / (totals.tp + totals.fp)
    totals["recall"] = totals.tp / (totals.tp + totals.fn)
    totals["f1"] = 2 * totals.precision * totals.recall / (totals.precision + totals.recall)
    totals.to_csv(REPORT / "per_device.csv")
    np.savez_compressed(REPORT / "test_plot_sample.npz", scores=scores[::100], labels=y_test[::100])
    (REPORT / "results.md").write_text(
        "# labelled room-cycle isolation forest\n\n"
        + f"365 days, {metadata['readings']:,} readings, 2-second sampling, four rooms.\n\n"
        + "| evaluation | precision | recall | f1 | false positives | missed anomalies |\n|---|---:|---:|---:|---:|---:|\n"
        + "".join(
            f"| {name} | {m['precision']:.4f} | {m['recall']:.4f} | {m['f1']:.4f} | {m['fp']:,} | {m['fn']:,} |\n"
            for name, m in (
                ("raw isolation forest", raw),
                ("model plus baseline gate", gated_metrics),
                ("baseline rule", baseline_metrics),
            )
        )
        + f"\nraw roc auc: {raw['roc_auc']:.4f}; average precision: {raw['pr_auc_ap']:.4f}.\n\n"
        + f"events detected: {event_report['detected_events']}/{event_report['events']}; median delay: {event_report['median_delay_seconds']} seconds.\n\n"
        + "synthetic-data evaluation only. the candidate has not replaced the live model.\n"
    )
    print(
        json.dumps(
            {
                key: summary[key]
                for key in (
                    "parameters",
                    "threshold",
                    "test_raw",
                    "test_with_baseline_gate",
                    "baseline_rule",
                    "events",
                )
            },
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
