# realistic-room transfer test

**result: existing frozen models do not reliably detect this subtler dataset.**
the models were trained on the earlier broader synthetic year, not this new profile.
this check performs no training or threshold changes and does not enable live inference.

## evaluation scope

354,842 readings in the reserved future period from 2025-11-07 06:05 utc through
the end of 2025. 3,959 are labeled fault-active readings; 350,883 are normal. only
the preceding five-minute history was loaded as feature context. all values remain
inside the assumed comfortable-room envelope. the same feature helper/column order,
fitted preprocessing, device ids and saved thresholds were used. labels/fault type/
event id are never predictors. these are synthetic intervention labels, not verified
physical-sensor faults.

## reading-level performance

| model | threshold | readings | positive_rows | precision | recall | f1 | roc_auc | pr_auc_ap | tp | fp | fn | tn | false_alarms_per_1000_normal |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| random_forest | 0.434551 | 354842 | 3959 | 0.151181 | 0.218237 | 0.178623 | 0.669873 | 0.175862 | 864 | 4851 | 3095 | 346032 | 13.825121 |
| xgboost | 0.829197 | 354842 | 3959 | 0.041556 | 0.291488 | 0.072741 | 0.676167 | 0.145672 | 1154 | 26616 | 2805 | 324267 | 75.854345 |

random forest detects 864 faulty readings, misses 3,095 and flags 4,851 normal
readings. xgboost detects 1,154, misses 2,805 and flags 26,616 normal readings.
only about 15% of rf warnings and 4% of xgboost warnings match the fault-active
labels. the low positive prevalence makes precision especially important; normal
room temperatures should not generate a flood of sensor-fault alerts.

## fault-specific recall

| fault | random_forest | xgboost |
| --- | --- | --- |
| bias | 0.071535 | 0.090909 |
| drift | 0.040378 | 0.133162 |
| noise | 0.153543 | 0.267717 |
| polynomial_drift | 0.049283 | 0.172043 |
| spike | 0.507937 | 0.492063 |
| stuck | 0.930535 | 0.936324 |

stuck readings remain detectable (about 93%). small bias, gradual drift and modest
noise mostly overlap the models' learned normal patterns and are often missed.
researcher-designed labels mark injection-active periods; subtle early changes can
be observationally indistinguishable from normal thermal variation.

## normal-profile mismatch

| model | device | precision | recall | f1 | false_alarms |
| --- | --- | --- | --- | --- | --- |
| random_forest | temp-sensor-001 | 0.485830 | 0.105727 | 0.173661 | 127 |
| random_forest | temp-sensor-002 | 0.515707 | 0.188697 | 0.276297 | 185 |
| random_forest | temp-sensor-003 | 0.436190 | 0.280637 | 0.341536 | 296 |
| random_forest | temp-sensor-004 | 0.069722 | 0.329876 | 0.115113 | 4243 |
| xgboost | temp-sensor-001 | 0.173862 | 0.131278 | 0.149598 | 708 |
| xgboost | temp-sensor-002 | 0.424242 | 0.201149 | 0.272904 | 285 |
| xgboost | temp-sensor-003 | 0.199156 | 0.289216 | 0.235882 | 949 |
| xgboost | temp-sensor-004 | 0.022154 | 0.579876 | 0.042677 | 24674 |

most false alarms occur on temp-sensor-004: 4,243 of rf's 4,851 and 24,674 of
xgboost's 26,616. the new normal basement profile is cooler than the earlier
Intel-derived profile associated with that same logical id. that is a transfer
mismatch, not evidence that a comfortable basement is faulty. example normal
xgboost false positives include 19.64 c and 19.38 c. nominal scores near one are
not calibrated probabilities of a real fault, especially outside the training setting.

## interpretation and next step

the simulation is harder and exposed limited generalization. its temperatures should
not be made extreme merely to reproduce a high benchmark score. if the model is to
serve these room profiles, fit/reselect on this variant's training and validation
periods, then use an additional fresh seed/physical-sensor period for a final check.
this test has now been inspected, so it must not be treated as a blind acceptance
set after score-driven changes. test-quality answers stay separate from mqtt/model
inputs. event results and small false-positive/negative review samples are saved
alongside this report. no dataset, threshold, model or database was changed by scoring.
