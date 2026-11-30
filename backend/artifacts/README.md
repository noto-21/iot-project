# experimental live model

model.joblib is the frozen synthetic-year xgboost pipeline, including fitted imputation,
scaling, device encoding, and the validation-selected threshold. model_metadata.json
records its version and checksum. live inference reuses the training feature helper.

this model was evaluated on simulated faults; performance in a real home is not established.
monthly automated retraining remains deferred. never load an untrusted joblib file.
