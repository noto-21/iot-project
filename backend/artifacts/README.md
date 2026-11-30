# live isolation forest artifact

model.joblib is the evaluated room-cycle isolation forest pipeline, including its
fitted RobustScaler. model_metadata.json records the version, feature order, checksum,
score cutoff and source report. inference uses negative score_samples, not predict_proba.
the score is not a probability.

live baselines use the exact shared training algorithm, keep the latest 900 accepted
normal observations, freeze during a >=2 c excursion, and resume after recovery.
the subscriber checkpoints this state locally only after a successful database commit.
raw model flags and baseline-qualified alert decisions are stored separately.

training/evaluation used synthetic heat faults. the live cold-start warmup is five
observations, shorter than the offline 30-minute burn-in; this remains experimental.
previous xgboost weights were preserved in the ignored ml/experiments folder.
