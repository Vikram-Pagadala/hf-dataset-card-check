---
license: mit
configs:
- config_name: default
  data_files:
  - split: train
    path: train.csv
  - split: test
    path: test.jsonl
---

# Synthetic appliance readings

This toy dataset is intended to exercise a local schema and missing-value audit.
The rows are invented and do not describe real equipment or people.
