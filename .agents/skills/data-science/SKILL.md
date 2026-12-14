---
name: data-science
description: >
  Reproducible data analysis, statistical testing, visualization, and
  forecasting with explicit assumptions and data-quality checks.
triggers:
  - data analysis
  - statistics
  - dataset
  - forecasting
  - visualization
---

# Data Science

## Workflow
1. Identify the data owner, provenance, permitted use, time range, schema, and sensitive fields.
2. Profile row counts, types, missingness, duplicates, outliers, and label leakage.
3. Define the target metric and analysis plan before inspecting outcomes where practical.
4. Choose statistical methods that match the sampling process and distribution.
5. Separate training, validation, and test data; prevent temporal and entity leakage.
6. Include baselines, confidence intervals or uncertainty, and sensitivity checks.
7. Make charts with labelled axes, units, sample sizes, and readable scales.
8. Save reproducible code, parameters, data fingerprints, and a concise findings report.

## Guardrails
- Do not infer causality from observational correlation.
- Do not silently impute or remove records.
- Do not expose personal or confidential data in reports.
- State when the sample is too small or biased for a reliable conclusion.
