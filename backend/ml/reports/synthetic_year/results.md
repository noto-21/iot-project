# synthetic-year model evaluation

**best measured model: xgboost, f1 84.85%, precision 91.94%, recall 78.77%.**
these measure the held-out portion of the synthetic year, not real-house accuracy.
they do not replace the earlier 55% transfer score on the different third_test.csv.
that original 30-minute fixture was not rescored or used for tuning here.

## training and leakage controls

source: 2,366,907 generated readings, four logical devices, 365 synthetic days using
Intel-profile daily patterns and irregular sampling. annual/weather variation and
fault events are assumptions of the generator. common chronological 70/15/15 cutoffs
with five-minute warmup/embargoes and exclusion of the one fault event crossing a
boundary. no labeled event overlaps scored splits. 20 checks match the existing
Standardizer base features; future-input invariance passed.

available scored training: 1,657,737 rows; validation: 354,067; future test: 354,972,
including 8,426 faulty and 346,546 normal readings. models fit a reproducible
label-stratified sample of 150,000 training rows. validation/test retain all eligible
rows and natural generator prevalence. test dates: 2025-11-07 06:05 utc through
the end of 2025. target/fault/event/split/synthetic/lab-profile fields are not predictors.

fit training-only median imputation, scaling and one-hot device encoding. use the
same Intel-style causal feature order and shared helper, including variability,
unchanged duration and backward peer joins. normal baseline/profile values are not
provided as privileged inputs. two candidate configurations per algorithm; threshold
maximizes validation f1, candidate selection uses validation average precision.
no test-driven parameter changes. xgboost won validation selection.

## selected parameters

| model | parameters | threshold | precision | recall | f1 | pr_auc_ap |
| --- | --- | --- | --- | --- | --- | --- |
| xgboost | {"n_estimators": 300, "max_depth": 6, "learning_rate": 0.1} | 0.829197 | 0.940724 | 0.798694 | 0.863911 | 0.879038 |
| random_forest | {"n_estimators": 100, "max_depth": 16, "min_samples_leaf": 2} | 0.434551 | 0.912942 | 0.790386 | 0.847255 | 0.866807 |

## full future test metrics

| model | threshold | rows | positives | prevalence | precision | recall | f1 | roc_auc | pr_auc_ap | accuracy | balanced_accuracy | mcc | specificity | false_alarms_per_1000_normal | flagged_fraction | tp | fp | fn | tn |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| xgboost | 0.829197 | 354972 | 8426 | 0.023737 | 0.919379 | 0.787681 | 0.848450 | 0.967977 | 0.871850 | 0.993321 | 0.893001 | 0.847697 | 0.998321 | 1.679431 | 0.020337 | 6637 | 582 | 1789 | 345964 |
| random_forest | 0.434551 | 354972 | 8426 | 0.023737 | 0.900832 | 0.770828 | 0.830775 | 0.965516 | 0.863334 | 0.992546 | 0.884383 | 0.829614 | 0.997937 | 2.063218 | 0.020311 | 6495 | 715 | 1931 | 345831 |

xgboost detected 6,637 faulty readings, missed 1,789, and flagged 582 normal readings.
random forest detected 6,495, missed 1,931, and flagged 715 normal readings. xgboost
has about 1.68 false-positive readings per 1,000 normal readings. these are reading
flags, not distinct notifications or user-visible alert counts. notification grouping
and cooldowns are a separate application concern.

the all-normal accuracy baseline is 97.63%; its recall/f1 are zero. therefore accuracy
alone is insufficient. pr_auc_ap is average precision; its no-skill prevalence baseline
is 0.023737. weighted classifier scores are not calibrated fault probabilities.

## fault-specific detection

| fault | random_forest | xgboost |
| --- | --- | --- |
| bias | 0.598569 | 0.655803 |
| drift | 0.772445 | 0.803889 |
| noise | 0.936585 | 0.895122 |
| polynomial_drift | 0.693690 | 0.697195 |
| spike | 0.971223 | 0.956835 |
| stuck | 0.923438 | 0.926042 |

stuck recall is now 92.60% for xgboost and 92.34% for rf on this synthetic-year
holdout. this is not a new result for the earlier 30-minute acceptance fixture.
bias and gradual polynomial drift remain weaker: xgboost catches about 65.58% and
69.72% of their faulty readings. the beginning of a slow injected fault can be
physically indistinguishable from ordinary variation.

## events, delay and uncertainty

| model | events | detected | event_recall | median_detected_delay_seconds |
| --- | --- | --- | --- | --- |
| random_forest | 218 | 218 | 1.000000 | 131.245829 |
| xgboost | 218 | 218 | 1.000000 | 129.222342 |

| model | metric | lower_95 | upper_95 | weekly_blocks |
| --- | --- | --- | --- | --- |
| xgboost | precision | 0.903313 | 0.935155 | 8 |
| xgboost | recall | 0.756569 | 0.816920 | 8 |
| xgboost | f1 | 0.829508 | 0.869340 | 8 |
| random_forest | precision | 0.887055 | 0.914341 | 8 |
| random_forest | recall | 0.748904 | 0.795998 | 8 |
| random_forest | f1 | 0.815183 | 0.848270 | 8 |

both models eventually flagged each of the 218 eligible observed test events.
this does not mean every faulty reading was caught. median detected-event delay is
about 129 seconds for xgboost, including sampling latency; this is not instantaneous
fault detection. event onset comes from the generation plan; left-censored events
are excluded. weekly-block intervals share blocks across all four sensors, but only
eight weekly blocks and a common generator limit claims beyond this simulation.

## deployment status

saved separately under ml/experiments as synthetic_year_random_forest.joblib and
synthetic_year_xgboost.joblib, including fitted preprocessing, feature order and
threshold. both passed save/reload checks. deployment_approved is false. live
inference remains not_ready. the native Intel-style cadence is still different
from the two-second publisher; physical room identity and temperature distributions
also need validation. use a fresh transfer check and real physical-sensor readings
before enabling automatic anomaly alerts. source profile/license provenance remains
in the synthetic-year dataset metadata (Intel benchmark, CC BY-SA 4.0).
