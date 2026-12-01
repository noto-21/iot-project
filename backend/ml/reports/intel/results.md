# intel temperature benchmark results

all 12 code cells executed; saved model reload checks passed. 60 sampled comparisons
matched the current Standardizer base features, future-input leakage checks passed,
and matching base sensor/time keys overlap zero times between splits.

## data and splitting

741,414 temperature scenario rows reuse 123,569 base sensor/time keys across six
injected-fault scenarios and ten sensors. these rows are not independent recordings.
use non-interpolated data only; light and clean copies are not extra predictors or
extra records. preserve finite intentionally injected extremes instead of deleting
positive labels with a comfort-temperature filter.

train: 518,958 rows. validation: 104,196 rows. test: 117,546 rows, including 20,168
positive labels and 97,378 normal labels. five-minute validation/test embargoes
remove overlapping context from scoring. fit a seeded label-stratified 150,000-row
training sample; isolation forest fits only its known-normal rows. all validation
and test rows retain their benchmark prevalence.

cutoffs: train before 2004-03-04 21:35:52.8 utc-assumed; validation begins five
minutes later and ends 2004-03-05 22:47:47.4; test begins five minutes after that.
this is a future-time test on known sensors in the same lab, not unseen-house testing.

## tuning and frozen selections

four random forest settings vary tree count/depth/minimum leaf size; four xgboost
settings vary boosting rounds/depth/learning rate; two isolation forest settings
vary trees/max samples. imputation/scaling/encoding fit training only. thresholds
maximize validation f1, and each algorithm's candidate is selected by validation
average precision. xgboost won the validation algorithm comparison. no test-based
retuning or replacement of the chosen algorithm was performed.

| model | candidate | parameters | threshold | precision | recall | f1 | roc_auc | pr_auc_ap |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| xgboost | 7 | {"n_estimators": 300, "max_depth": 6, "learning_rate": 0.1} | 0.968505 | 0.985167 | 0.968580 | 0.976803 | 0.998616 | 0.995844 |
| random_forest | 3 | {"n_estimators": 200, "max_depth": null, "min_samples_leaf": 8} | 0.630693 | 0.978760 | 0.968315 | 0.973510 | 0.997983 | 0.994560 |
| isolation_forest | 8 | {"n_estimators": 100, "max_samples": 256} | 0.493122 | 0.628195 | 0.786889 | 0.698643 | 0.943566 | 0.625029 |

## future test results

| model | precision | recall | f1 | roc_auc | pr_auc_ap | accuracy | balanced_accuracy | mcc |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| xgboost | 0.990652 | 0.956317 | 0.973182 | 0.999555 | 0.997984 | 0.990957 | 0.977224 | 0.967963 |
| random_forest | 0.983788 | 0.974861 | 0.979304 | 0.999527 | 0.998144 | 0.992930 | 0.985767 | 0.975056 |
| isolation_forest | 0.768102 | 0.752678 | 0.760312 | 0.953632 | 0.664077 | 0.918577 | 0.852807 | 0.711329 |

pr_auc_ap means average precision. the positive-prevalence baseline is 0.171575.
the all-normal classifier has about 82.84% accuracy and zero anomaly recall.
isolation forest receives the favorable assumption of labeled-normal training,
but it is substantially weaker on this benchmark, especially bias faults.

| model | tp | fp | fn | tn | specificity | false_alarms_per_1000_normal | flagged_fraction |
| --- | --- | --- | --- | --- | --- | --- | --- |
| xgboost | 19287 | 182 | 881 | 97196 | 0.998131 | 1.869005 | 0.165629 |
| random_forest | 19661 | 324 | 507 | 97054 | 0.996673 | 3.327240 | 0.170019 |
| isolation_forest | 15180 | 4583 | 4988 | 92795 | 0.952936 | 47.064019 | 0.168130 |

xgboost: 19,287 labeled positives detected, 881 missed, 182 false alarms. random
forest: 19,661 detected, 507 missed, 324 false alarms. rf has slightly higher test
f1/recall; xgboost has higher precision and fewer false alarms. this post-hoc test
comparison does not change the validation-selected algorithm or threshold.

## fault-specific recall

| fault | isolation_forest | random_forest | xgboost |
| --- | --- | --- | --- |
| bias | 0.399400 | 1.000000 | 1.000000 |
| drift | 0.999754 | 0.998280 | 0.999263 |
| malfunction | 0.868897 | 0.953374 | 0.889559 |
| polynomial drift | 0.779333 | 0.937643 | 0.930262 |
| random | 1.000000 | 1.000000 | 1.000000 |

## events, uncertainty and interpretation

| model | events | left_censored_excluded | events_detected | event_recall | median_detected_delay_seconds |
| --- | --- | --- | --- | --- | --- |
| isolation_forest | 888 | 14 | 888 | 1.000000 | 0.000000 |
| random_forest | 888 | 14 | 888 | 1.000000 | 0.000000 |
| xgboost | 888 | 14 | 888 | 1.000000 | 0.000000 |

events are heuristic groups of constant positive fault codes separated by normal
observations or >5-minute gaps. 14 left-censored events are excluded for each model.
all three models flag at least one observation in each of the remaining 888 events;
row recall still differs substantially. therefore 100% event recall must not be
presented as detecting every anomalous reading. median zero delay is measured at
sampled observation times, not a guarantee of instantaneous physical detection.

see block_bootstrap_intervals.csv for approximate shared two-hour block intervals;
scenarios/sensors are resampled together. only 13 held-out blocks and about one day
of test coverage limit claims beyond this experiment. see per_device_metrics.csv,
per_scenario_metrics.csv and feature_importance.csv for further breakdowns.

## deployment decision

retain all three as offline candidates. current live inference remains not_ready.
benchmark faults are researcher-injected and prevalence is designed, not a measured
household fault rate. ten historical lab sensors, cadence, physical location and
sensor identities differ from our four devices. additional variability/flatline
features still require a matching live inference adapter. no folder name establishes
that every malfunction is a stuck-temperature fault. evaluate fresh physical-sensor
readings, alert budgets and held-out faults before approving a live artifact.

## attribution

Benchmark datasets, release v3, by Bas de Bruijn, Tuan Anh Nguyen, Doina Bucur and
Kenji Tei. CC BY-SA 4.0. original readme/license retained in the ignored extracted
archive folder. modifications: temperature selection, timestamp normalization,
causal temporal features, chronological splitting and model tuning/evaluation.
