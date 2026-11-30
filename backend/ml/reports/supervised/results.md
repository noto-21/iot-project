# supervised temperature experiment: interpretation

**decision: neither candidate is suitable for live deployment on this evidence.**
random forest and xgboost can use time-history features, but algorithm choice alone
does not make unsuitable or sparse labels informative. these results are against
labels supplied by the dataset authors, including injected events. we added no new
synthetic evaluation faults.

## input and cleaning

source: SmartHome-IoT-Federated-Anomaly-Dataset.zip, canonical curated client files.
7,005,585 rows before cleaning; 6,901,808 usable rows after exclusions. 65,490 rows
have unusable temperatures; 1,086 have ambiguous label types (9 overlap invalid
temperatures); 37,210 duplicate device/timestamp rows are collapsed. no conflicting
binary labels were found at duplicate keys. the four devices are pi4/pi5/pi6/pi7,
not established living-room/bedroom mappings.

| device | raw_rows | invalid_timestamps | unusable_temperature | unusable_label | raw_positive_labels | temperature_positive_labels | temperature_positives_with_invalid_reading | conflicting_rows_quarantined | duplicate_device_times_removed | usable_rows |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pi4 | 1779729 | 0 | 31754 | 0 | 7846 | 0 | 0 | 0 | 0 | 1747975 |
| pi5 | 1626894 | 0 | 12274 | 0 | 15274 | 3910 | 3786 | 0 | 37210 | 1577410 |
| pi6 | 1776257 | 0 | 2348 | 0 | 7977 | 182 | 0 | 0 | 0 | 1773909 |
| pi7 | 1822705 | 0 | 19114 | 1086 | 11551 | 3197 | 3002 | 0 | 0 | 1802514 |

most temperature-sensor failure labels have missing measurements. these are outside
the numeric ml cohort and belong to the validation/data-quality path. excluding them
means the following ml results do not describe total end-to-end fault detection.

## time split and samples

an initial 70/15/15 split contained zero usable temperature positives in the final
holdout. before any fitting or score evaluation, event-calendar inspection chose:
training before 2026-01-16; validation 2026-01-16 through 2026-01-18; test from
2026-01-19 through the end. validation/test each start with a five-minute embargo.
cutoffs are common to all devices; timestamps are explicitly assumed utc.

train retains all eligible positives plus up to 50,000 sampled normal rows per
device. validation and test retain all eligible rows at natural prevalence.

| task | split | rows | positives | prevalence |
| --- | --- | --- | --- | --- |
| temperature | train | 200182 | 182 | 0.000909 |
| temperature | validation | 340977 | 195 | 0.000572 |
| temperature | test | 1859756 | 124 | 0.000067 |
| broad | train | 204380 | 4380 | 0.021431 |
| broad | validation | 341524 | 742 | 0.002173 |
| broad | test | 1888864 | 29232 | 0.015476 |

## what each target means

- temperature: normal rows and listed temperature-capable sensor fault labels;
  unrelated positive labels are excluded rather than relabeled normal.
- broad: all usable dataset anomaly flags. this includes motion, gas, acceleration
  and system faults that may have no observable temperature signature.

train temperature positives occur on january 15; validation positives occur on
january 17/18; test positives occur on january 24/26. the test has only two retained
temperature-fault events, both dht_fail on pi5. training positives are heat/cooldown/
dropout events on pi6. this is a severe device/fault-type shift, not a broad test
of general temperature anomalies. dht_fail can describe a sensor failure without
proving that every retained numeric temperature is physically anomalous.

## predictors and leakage controls

use temperature, change/rate, trailing five-minute mean/deviation, fresh peer
comparison, rolling standard deviation/range, unchanged duration, elapsed seconds,
cyclic utc hour/weekday and one-hot device identity. peer matching is backward-only
with 30-second freshness. no label, anomaly type/source, original flag or absolute
date enters the model. imputer/scaler/encoder fit only training rows. 20 sampled
comparisons match the existing Standardizer base features; future perturbation
leaves earlier features unchanged. additional features still require an inference
adapter before any deployment, and pi ids cannot simply be treated as our rooms.

## validation selection

rf: 160 trees, depth 14, minimum leaf 3, balanced subsample weights.
xgboost: 250 trees, depth 4, learning rate 0.05, histogram training, training class
weights. settings are fixed; threshold maximizes validation f1 and preferred
algorithm is chosen on validation average precision. no test-based retuning.

| task | model | threshold | precision | recall | f1 | roc_auc | pr_auc_ap |
| --- | --- | --- | --- | --- | --- | --- | --- |
| temperature | random_forest | 0.006250 | 0.024961 | 0.246154 | 0.045326 | 0.618246 | 0.005641 |
| temperature | xgboost | 0.000393 | 0.014291 | 0.210256 | 0.026762 | 0.720805 | 0.002749 |
| broad | random_forest | 0.000000 | 0.002173 | 1.000000 | 0.004336 | 0.453489 | 0.001886 |
| broad | xgboost | 0.000073 | 0.002261 | 0.993261 | 0.004512 | 0.364890 | 0.001610 |

## test classification metrics

| task | model | precision | recall | f1 | roc_auc | pr_auc_ap | accuracy | balanced_accuracy | mcc |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| temperature | random_forest | 0.000000 | 0.000000 | 0.000000 | 0.499368 | 0.000067 | 0.999254 | 0.499660 | -0.000213 |
| temperature | xgboost | 0.000000 | 0.000000 | 0.000000 | 0.215664 | 0.000052 | 0.999228 | 0.499648 | -0.000217 |
| broad | random_forest | 0.015476 | 1.000000 | 0.030480 | 0.495312 | 0.015987 | 0.015476 | 0.500000 | 0.000000 |
| broad | xgboost | 0.015523 | 0.986351 | 0.030566 | 0.541047 | 0.016802 | 0.031714 | 0.501529 | 0.002949 |

pr_auc_ap is average precision, not trapezoidal area. the temperature baseline
positive prevalence is 0.0000667; broad prevalence is 0.015476. roc-auc near 0.5
means weak ranking. high accuracy is misleading when positives are rare. the
all-normal classifier would have about 99.9933% temperature accuracy and 98.4524%
broad accuracy while detecting no anomalies.

## confusion counts and operational burden

| task | model | tp | fp | fn | tn | false_alarms_per_1000_normal | flagged_fraction | specificity | brier_score | log_loss |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| temperature | random_forest | 0 | 1264 | 124 | 1858368 | 0.679704 | 0.000680 | 0.999320 | 0.000067 | 0.002413 |
| temperature | xgboost | 0 | 1311 | 124 | 1858321 | 0.704978 | 0.000705 | 0.999295 | 0.000067 | 0.000828 |
| broad | random_forest | 29232 | 1859632 | 0 | 0 | 1000.000000 | 1.000000 | 0.000000 | 0.030312 | 0.380938 |
| broad | xgboost | 28833 | 1828562 | 399 | 31070 | 983.292393 | 0.983340 | 0.016708 | 0.049571 | 0.189269 |

temperature rf missed all 124 positive rows and raised 1,264 false alarms. xgboost
also missed all 124 and raised 1,311 false alarms. broad rf's validation threshold
is zero, flagging every row; its 100% recall is therefore not useful detection.
broad xgboost flags about 98.33% of readings, also operationally unusable. a safer
application would refuse deployment rather than automatically use these thresholds.
weighted/sampled classifier scores are not calibrated fault probabilities.

## event metrics and uncertainty

| task | model | events | events_detected | event_recall | median_detected_delay_seconds |
| --- | --- | --- | --- | --- | --- |
| broad | random_forest | 221 | 221 | 1.000000 | 0.000000 |
| broad | xgboost | 221 | 221 | 1.000000 | 0.000000 |
| temperature | random_forest | 2 | 0 | 0.000000 | not defined |
| temperature | xgboost | 2 | 0 | 0.000000 | not defined |

see day_bootstrap_intervals.csv for day-block intervals, and per_device_metrics.csv,
per_fault_recall.csv and per_source_recall.csv for detailed breakdowns. a zero-width
bootstrap interval from two missed temperature events does not establish zero
population uncertainty or broad generalization. undetected-event delay is undefined,
not zero. broad event recall is inflated by flagging nearly everything.

## next experiment

use temperature-specific labels with multiple independent events of each target
fault (including stuck sensors) across training, validation and future test days.
review missing readings in the validation/quality subsystem separately. a full
multi-sensor classifier would require humidity/motion/gas/acceleration inputs that
our current mqtt contract does not supply. evaluate fresh physical-sensor data and
an alert budget before integration. do not repeatedly tune against this inspected
holdout. comparisons with the previous isolation forest use different data/labels,
so these figures cannot establish that one algorithm is generally better.

source attribution: Alend Jarjis and Yasar Becerikli, Smart-Home IoT Dataset for
Federated Anomaly Detection, version 1.0, 2026, CC BY 4.0,
https://doi.org/10.5281/zenodo.19780148. modifications: column selection, cleaning,
causal feature engineering, temporal splitting and supervised training/evaluation.
