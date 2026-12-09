# Final Technical Evaluation

## 1. Project Overview

The project is a FastAPI/React application that combines stored application-log monitoring, isolated application-file analysis, and a separate HDFS block-analysis pipeline. Its application models use synthetic labeled benchmarks; the HDFS pipeline uses preprocessed HDFS block event-count data and a saved Random Forest.

This evaluation is read-only with respect to source code and existing models. It created only the new output directory `ml/final_evaluation/`, its graphs, and summary files.

## 2. System Architecture

- Application ingestion: Pydantic validation and SQLAlchemy persistence for structured logs.
- Application Isolation Forest: four per-record features, contamination `0.1`, and a 10-second ERROR-correlation rule.
- Application Random Forest: a saved pipeline containing numeric features, service one-hot encoding, and 100 balanced trees.
- HDFS production route: `ml/models/hdfs_random_forest_grouped.joblib`, 28 ordered event-count features (E1-E21 and E23-E29).
- HDFS supporting model: per-upload Isolation Forest, enabled only with at least five eligible blocks.
- HDFS parser: 29 templates, block-ID extraction, ambiguity rejection, and block-level event counts.
- Root-cause logic: explicit HDFS failure-template evidence and application service-priority/timestamp heuristics. It is not causal inference.

## 3. Active Model Files

| Purpose | Active file | Status |
| --- | --- | --- |
| Application Random Forest | `ml/models/application_log_random_forest.joblib` | Loaded by the running application |
| HDFS production Random Forest | `ml/models/hdfs_random_forest_grouped.joblib` | Loaded by `/hdfs/predict` and `/hdfs/analyze-file` |
| HDFS 29-feature model | `ml/models/hdfs_random_forest.joblib` | Present, but not used by the active HDFS route |

The active HDFS route was verified to use the grouped model and its `feature_names_in_` order.

## 4. Datasets

- Application benchmark: 2,160 synthetic records, 120 scenario groups, label 0 Normal / 1 Anomaly.
- HDFS prepared data: 460,048 training and 115,013 test rows.
- HDFS preprocessed matrix: 575,061 block rows, 29 event-count columns and labels.
- HDFS sample logs: `HDFS_2k.log` (2,000 lines) and `HDFS_representative_test.log` (16 lines).
- No complete 1.57 GB HDFS raw dataset was present, so no full 1.57 GB evaluation was run.

## 5. Experimental Methodology

Application metrics were independently reproduced from the first `StratifiedGroupKFold` fold using scenario groups. The saved application pipeline was loaded and used to predict the 432 held-out rows. Isolation Forest was fitted only on the training fold and evaluated on the test fold.

HDFS metrics were calculated directly from the saved models using the prepared test CSV and, separately, the full preprocessed matrix as a diagnostic only. ROC-AUC uses positive-class (`Anomaly = 1`) probability or anomaly score. PR-AUC is average precision.

For binary labels:

- Accuracy = `(TP + TN) / (TP + TN + FP + FN)`
- Precision = `TP / (TP + FP)`
- Recall = `TP / (TP + FN)`
- Specificity = `TN / (TN + FP)`
- F1 = `2TP / (2TP + FP + FN)`
- FPR = `FP / (FP + TN)`
- FNR = `FN / (FN + TP)`
- Balanced accuracy = `(sensitivity + specificity) / 2`

## 6. Independently Verified Metrics

The full machine-readable summary is [`metrics_summary.csv`](metrics_summary.csv).

### 6.1 Application Random Forest

| Metric | Value |
| --- | --- |
| Accuracy | 0.949074 |
| Balanced accuracy | 0.782828 |
| Precision | 0.750000 |
| Recall | 0.583333 |
| F1 | 0.656250 |
| Macro F1 | 0.814375 |
| Weighted F1 | 0.946146 |
| Specificity | 0.982323 |
| ROC-AUC | 0.890502 |
| PR-AUC | 0.630016 |
| FPR | 0.017677 |
| FNR | 0.416667 |

Confusion matrix, rows=actual `[Normal, Anomaly]`, columns=predicted `[Normal, Anomaly]`:

```text
[[389,   7],
 [ 15,  21]]
```

The saved report's Random Forest metrics match the independent calculation exactly. This is a strong overall accuracy result, but the anomaly recall is only 58.33% and 15 of 36 anomalies are missed. Because the synthetic test set is 91.7% Normal, accuracy and weighted F1 are dominated by the majority class and should not be used alone.

### 6.2 Application Isolation Forest

| Metric | Value |
| --- | --- |
| Accuracy | 0.851852 |
| Balanced accuracy | 0.590909 |
| Precision | 0.208333 |
| Recall | 0.277778 |
| F1 | 0.238095 |
| Macro F1 | 0.578022 |
| Weighted F1 | 0.861294 |
| ROC-AUC | 0.838103 |
| PR-AUC | 0.242608 |
| FPR | 0.095960 |
| FNR | 0.722222 |

Confusion matrix:

```text
[[358, 38],
 [26, 10]]
```

Isolation Forest is not supervised classification; these metrics are valid only for comparison against this synthetic benchmark. Its anomaly recall and precision are poor. Adding the 10-second ERROR rule raises recall to 55.56%, F1 to 0.412371, and balanced accuracy to 0.726010, but still produces 41 false positives:

```text
[[355, 41],
 [16, 20]]
```

Contamination `0.1` is a threshold assumption, not evidence of the true anomaly rate. The production application re-fits it per batch and can change its behavior with batch composition.

### 6.3 HDFS Random Forest

The old 29-feature model on the prepared random test set achieved:

- Accuracy: `0.999930`
- Balanced accuracy: `0.999676`
- Precision: `0.998221`
- Recall: `0.999406`
- F1: `0.998813`
- Macro F1: `0.999389`
- Weighted F1: `0.999930`
- ROC-AUC: `0.999995`
- PR-AUC: `0.999679`
- Confusion matrix: `[[111639, 6], [2, 3366]]`

The production 28-feature grouped model on the same prepared test set achieved:

- Accuracy: `0.999617`
- Balanced accuracy: `0.999659`
- Precision: `0.987390`
- Recall: `0.999703`
- F1: `0.993508`
- Macro F1: `0.996656`
- Weighted F1: `0.999619`
- ROC-AUC: `0.999932`
- PR-AUC: `0.999191`
- Specificity: `0.999615`
- FPR: `0.000385`
- FNR: `0.000297`
- Confusion matrix: `[[111602, 43], [1, 3367]]`

The production model's 28-feature schema and label mapping are correct. E22 is excluded and the parser/detector use the same names and order.

However, 94,941 BlockIds in the prepared random test set also occur in the reconstructed grouped-model training partition, and 275 prepared test feature patterns overlap grouped training patterns. This is a major evidence limitation: the prepared test is not a valid independent held-out set for the production grouped model. The 28-feature model's high results must therefore not be presented as independent generalization evidence.

The full-matrix diagnostic for the production model was also near-perfect:

- Accuracy: `0.999590`
- Macro F1: `0.996414`
- Confusion matrix: `[[557990, 233], [3, 16835]]`

This diagnostic includes possible training examples and is not independent generalization evidence.

## 7. Graph Interpretations

- Confusion-matrix and ROC/PR graphs show that application anomaly detection is much weaker than HDFS block classification.
- The application PR curves show that precision deteriorates as recall is forced upward.
- The HDFS curves are unusually close to the ideal boundaries, which is consistent with highly separable event-count patterns or dataset overlap, not necessarily real-world robustness.
- Class-distribution graphs show strong Normal dominance in application test data (396 Normal versus 36 Anomaly).
- Feature-importance graphs identify application temporal/message features and HDFS E20/E26 as strongest tree-split contributors. Importance is association, not causation.
- The false-positive/false-negative chart shows that application Random Forest and Isolation Forest miss materially more anomalies than the HDFS model.
- The dashboard summarizes accuracy but should be read together with balanced accuracy and anomaly F1.

All graphs are in [`ml/final_evaluation/graphs/`](graphs/).

## 8. HDFS Feature and Split Verification

- Saved production model names: 28 features E1-E21 and E23-E29.
- Saved production model classes: Normal `0`, Anomaly `1`.
- Parser feature order matches the saved model order.
- E22 is excluded.
- The production route builds the model input in the exact saved feature-name order.
- The grouped training script removes constant features and uses pattern-based groups in `StratifiedGroupKFold`.
- The separate random prepared split is not grouped by BlockId and cannot prove leakage-free generalization for the production model.
- The old HDFS model includes the 29-column prepared features and is not the route model.

## 9. Parser and System Performance

### HDFS parsing

| Sample | Lines | Parsed | Unmatched | Blocks | Eligible blocks | Throughput |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `HDFS_2k.log` | 2,000 | 1,995 | 5 | 1,989 | 1,876 | 277.45 lines/s |
| `HDFS_representative_test.log` | 16 | 16 | 0 | 2 | 2 | 354.65 lines/s |

The 2k parser evaluation is a cold, read-only parsing benchmark and should not be interpreted as API round-trip throughput.

### Application parser

- 100/100 lines from `data/logs/application.log` passed the upload parser format.
- Success rate: 100%.

### Latency

- Application Random Forest single-row mean: 22.28 ms, p95: 32.94 ms.
- HDFS production Random Forest single-row mean: 30.07 ms, p95: 37.97 ms.
- Traced peak memory for 1,000 HDFS predictions: 26.32 MB.

These are local synthetic microbenchmarks, not production API benchmarks.

## 10. Testing Results

| Suite | Total | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: |
| Python backend tests | 75 | 75 | 0 | 0 |
| Frontend Node tests | 16 | 16 | 0 | 0 |

- Frontend production build: passed.
- Frontend lint: passed.
- Saved HDFS model schema/prediction smoke test: passed.
- Existing test suite includes HDFS parser/API/root-cause, application feature extraction/correlation, database integration, malformed uploads, limits, and sanitized failures.

The expected database-failure test logged a generic error line containing an intentionally mocked database URL; tests still passed and the implementation uses sanitized API responses.

## 11. Strengths

- Strong separation of application and HDFS pipelines.
- Active HDFS route validates feature names and label classes.
- Parser rejects ambiguous templates and block IDs rather than inventing features.
- HDFS E22 exclusion is consistent across parser, model, and tests.
- Application feature construction uses preceding timestamped events only.
- Root-cause responses clearly disclaim causation.
- Upload limits and invalid/empty-file handling are covered.
- Application benchmark avoids scenario leakage across its train/test split.
- The project has broad unit and integration coverage.

## 12. Weaknesses and Limitations

- Application synthetic labels do not represent real production truth.
- Application anomaly recall is poor and imbalance makes accuracy misleading.
- Isolation Forest is re-fitted per batch and contamination is fixed at 10%.
- The application final strategy can make the rule or Random Forest dominate depending on configuration.
- HDFS validation does not have an independent raw-log ground-truth evaluation.
- Prepared HDFS test data overlaps the production grouped model's reconstructed training partition.
- The HDFS block dataset is highly separable and likely pattern-repetitive, producing suspiciously high metrics.
- The complete HDFS raw dataset is absent.
- Root-cause ranking is heuristic and confidence is not calibrated probability.
- No real database or external API response benchmark was included.
- Memory measurement is Python tracing only, not process RSS.
- No provenance or model checksum report exists for saved HDFS/artifact versions.

## 13. Reliability and Robustness

- Application parsing is deterministic and tested.
- HDFS parsing sample success is high; 5 unmatched lines were correctly reported in the 2k sample.
- Block grouping requires unambiguous block IDs and model-matching event IDs.
- Missing timestamps prevent temporal root-cause grouping confidence but do not prevent feature counting.
- The supporting HDFS Isolation Forest is unavailable below five eligible blocks.
- Invalid UTF-8, wrong extensions, empty files, size limits, and line limits are enforced.
- Saved models fail safely when schemas/classes are incompatible.

## 14. Potential Improvements

1. Obtain human-labeled or real production application logs and evaluate seasonally or temporally.
2. Create a genuinely held-out HDFS block dataset with BlockId disjointness and identical-feature-pattern disjointness.
3. Report confidence intervals and cross-validation across all folds.
4. Tune anomaly thresholds using PR-AUC and a cost matrix rather than fixed contamination.
5. Calibrate application and HDFS probabilities or remove probabilistic framing for tree outputs.
6. Validate root-cause ranking against documented incident root causes.
7. Add a checksum/version manifest for each active model.
8. Add process RSS, API latency percentiles, throughput, and database benchmark tests.
9. Separate E22 handling from 28-feature extraction in documentation and model registry.

## 15. Final Technical Assessment

### ML correctness

The implementations are technically coherent for a college project. Feature schemas, label mappings, test splits, and saved-report reproduction are generally correct. The application report matches independently calculated Random Forest metrics exactly.

### Leakage

- No application scenario leakage was found in the independently reproduced first grouped fold.
- The HDFS grouped split removes identical feature patterns between its own train/test partitions.
- However, the production grouped model's training partition overlaps the separately prepared random test set, so that test set cannot be claimed as independent for this model.
- No evidence was found of accidental source-code leakage, but duplicate feature patterns and repeated BlockIds limit scientific validity.

### Suitability

The project is suitable as a college prototype and for demonstrating an ML pipeline, upload handling, and heuristic incident investigation. It is not suitable for claims of production-grade anomaly detection or real-world root-cause accuracy.

### Better model

The HDFS Random Forest is substantially better than the application models on its preprocessed benchmark, and is materially stronger than Isolation Forest for application logs. Its extraordinary scores remain limited by the HDFS data's repetition and overlap.

### Biggest weaknesses

1. Synthetic application labels and weak anomaly recall.
2. Inability to prove independent HDFS generalization for the active grouped model.
3. Fixed Isolation Forest contamination and per-batch fitting.
4. Heuristic root-cause confidence can be mistaken for calibrated probability.

## 16. Questions an External Evaluator May Ask

- Where did real application labels come from?
- How do you prove no HDFS BlockId or feature-pattern overlap?
- Why is HDFS accuracy 99.96% while the application anomaly recall is only 58.33%?
- What is the cost of a false positive versus a false negative?
- Is Isolation Forest contamination appropriate for unseen log batches?
- Why does the application report use synthetic data?
- How does the saved model correspond to the exact production pipeline?
- Can you demonstrate a real incident whose root cause was correctly identified?
- What happens under concept drift or unseen services/templates?
- How are model versions, training data, and preprocessing reproducibility managed?

## 17. Strict Final Verdict

**Overall technical score: 7.0/10**

Reasons:

- **2.0/2.0** for architecture and implementation separation.
- **1.5/2.0** for test coverage and edge handling.
- **1.5/2.0** for application ML validation, reduced because synthetic labels and low anomaly recall.
- **1.0/2.0** for HDFS validation, reduced by overlap and lack of independent raw-dataset verification.
- **1.0/2.0** for documentation and scientific honesty, with clear synthetic labels but overly optimistic presentation risk.
