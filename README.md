# AI Log Anomaly Detection and Root-Cause Analysis System

A college mini-project for collecting simulated application logs, storing them in PostgreSQL, and exploring anomaly and incident-analysis results through a React dashboard. It also includes a separate HDFS block-anomaly pipeline and prediction endpoint.

## Problem Statement

Application logs are verbose and distributed across services. Manually finding error bursts and the events around them takes time. This project demonstrates how a small log-analysis pipeline can summarize stored or uploaded logs and present likely incident leads. Its scores and root-cause ranking are heuristics for investigation, not proof of causation or production-grade diagnosis.

## Objectives

- Collect structured application log events and store them in PostgreSQL.
- Summarize and inspect database logs through the dashboard.
- Flag application-log anomalies with the existing Isolation Forest features and timestamped error-burst rule.
- Compare the existing Isolation Forest against a separately trained application-log Random Forest.
- Correlate nearby ERROR/WARNING events and rank a probable root-cause candidate.
- Analyze uploaded `.log`/`.txt` files independently without inserting their contents into PostgreSQL.
- Keep the HDFS dataset/model flow separate from arbitrary application-log analysis.

## Key Features

- Live log table with search, severity/service filters, detail view, and CSV export.
- Rule-based Service Health Overview from stored logs.
- Log Analytics & Trends backed by database-only severity counts and time buckets.
- Incident investigation dialog with observed events, detected anomalies, inferred root-cause candidate, recovery events when present, and heuristic confidence.
- Isolated file analysis with line validation, rejected-line reporting, and a 2 MiB / 20,000-line limit.
- Separate HDFS prediction endpoint using the saved HDFS Random Forest model.

## Architecture and Data Flow
```mermaid
flowchart LR
  subgraph ApplicationLogs[Application log path]
    Generator[Log generator] -->|POST /logs| API[FastAPI]
    API --> ORM[SQLAlchemy]
    ORM --> DB[(PostgreSQL logs table)]
    DB --> Analyze[Isolation Forest + application-log Random Forest]
    Analyze --> Correlate[10-second ERROR rule and event correlation]
    Correlate --> RootCause[Separate heuristic root-cause candidate]
    Dashboard[React Vite dashboard] -->|GET logs analytics health analysis| API
    Analyze --> API
    API --> Dashboard
  end

  subgraph UploadedFiles[Isolated uploaded-file path]
    File[.log or .txt upload] -->|POST /logs/analyze-file| Parser[UTF-8 and line parser]
    Parser --> FileAnalyze[Both models and 10-second ERROR rule]
    FileAnalyze --> FileCorrelate[Event correlation and root-cause heuristics]
    FileAnalyze --> FileResult[Upload analysis response]
    FileResult --> Dashboard
  end

  subgraph HDFS[Separate HDFS path]
    HdfsData[HDFS preprocessed event matrix and labels] --> GroupValidation[validate_grouped.py]
    GroupValidation --> Model[(hdfs_random_forest_grouped.joblib)]
    HdfsData --> Prepare[prepare_dataset.py]
    Prepare --> PreparedData[Prepared train/test CSV files]
    PreparedData --> StandardTraining[train_model.py]
    StandardTraining --> StandardModel[(hdfs_random_forest.joblib)]
    HdfsClient[HDFS feature request] -->|POST /hdfs/predict| HdfsAPI[FastAPI HDFS router]
    HdfsAPI --> HdfsDetector[HDFS detector]
    Model --> HdfsDetector
    HdfsDetector --> HdfsResult[Normal or Anomaly response]
  end

  subgraph AppLogModel[Application-log model training]
    Synthetic[Reproducible labelled synthetic logs]
    Synthetic --> AppTraining[train_application_random_forest.py]
    AppTraining --> AppModel[(application_log_random_forest.joblib)]
    AppTraining --> AppReport[Held-out evaluation report]
    AppModel --> Analyze
  end
```

### Application Log Analysis

`log_generator/generator.py` writes each event to `data/logs/application.log` and POSTs the structured record to `/logs`. The FastAPI log route persists those records using SQLAlchemy. The dashboard polls `/logs`, `/logs/analyze`, `/services/health`, and `/logs/analytics`.

The existing Isolation Forest remains intact: it uses the ERROR flag, WARNING flag, message length, and service-name length and runs `fit_predict` when the current batch has at least five logs. Its raw prediction is now exposed as `isolation_forest_anomaly`. The existing timestamped 10-second ERROR-burst rule is retained as a separate `error_correlation_anomaly`; the backwards-compatible `anomaly` field still represents the prior Isolation-Forest-plus-rule result.

The application-log Random Forest is a separate, saved pipeline. It uses shared features, service-name one-hot encoding, and the saved preprocessing pipeline from `ml/models/application_log_random_forest.joblib`; it never loads either HDFS model. A final anomaly is flagged if either model predicts anomaly (default `APPLICATION_LOG_FINAL_ANOMALY_STRATEGY=either`) or the existing ERROR rule fires. Set the environment variable to `both` to require both ML models; the ERROR rule remains independently additive. Each record also reports model agreement/disagreement and the final decision. Agreement is not proof of correctness.

Event correlation groups timestamped ERROR/WARNING events into separate 10-second windows anchored at each group's first issue, and the database analysis defaults to the latest group instead of the oldest historical event. `GET /logs/analyze?incident_start=YYYY-MM-DD%20HH:MM:SS` selects a specific available historical group; an invalid or unknown start returns a client error. The dashboard lists these groups and requests the selected timestamp before enabling incident investigation. File analysis can additionally identify INFO recovery messages from involved services within 10 seconds after the selected group's last issue. Recovery matching is keyword-based. Root-cause selection remains a separate service-priority and timestamp heuristic and does not claim that Random Forest identifies causes.

The probable root-cause candidate is selected only from the selected correlated group, using service-priority (`database`, `auth`, `payment`, `order`, `api`) and then earliest ERROR as a fallback. The response and dashboard explain the ranking. For example, a database issue in the same time-correlated group ranks above payment/order/API under the configured priority; timestamps and co-occurring errors support a candidate but do not establish causation. The confidence number is a heuristic score, not a calibrated probability.

### Application-Log Random Forest

`ai_engine/application_log_features.py` is the single feature builder used at training and inference. It derives severity indicators, message length, hour, preceding 60-second ERROR/WARNING counts, time since the preceding timestamped event, message-pattern indicators, and normalized service category. Recent-event features are computed in timestamp order using preceding records only; output rows retain their input order. The `ColumnTransformer` one-hot encodes service names and ignores unseen services without changing the saved schema.

`data/application_logs/synthetic_labeled_logs.csv` is a deterministic, separately stored experimental dataset. It contains 2,160 generated records from 120 sessions, with labels `0=Normal` and `1=Anomaly`; event severity and message patterns intentionally overlap across classes. Labels denote generated incident windows and are not human-annotated production truth. Training and evaluation use the first fold from a stratified, session-grouped five-fold split so records from one session never cross the train/test boundary. The training script fits the Random Forest on the training fold only, evaluates it and the Isolation Forest on the same held-out records, and saves the model and metrics. It is not run on log upload.

Evaluation details, per-class reports, and confusion matrices are saved in `ml/reports/application_log_model_evaluation.json`. These are **synthetic benchmark results, not real-world performance**. The report explicitly converts Isolation Forest `1` to Normal and `-1` to Anomaly before scoring. The ERROR-burst-rule-adjusted Isolation Forest results are reported separately.

Regenerate the application-log dataset, model, and report only when deliberately retraining:

```powershell
.\venv\Scripts\python.exe -m ml.train_application_random_forest
```

### Uploaded Files

Uploads use the generator's line format:

```text
YYYY-MM-DD HH:MM:SS | service | level | message
```

The endpoint accepts UTF-8 `.log` and `.txt` files up to 2 MiB and 20,000 lines. Supported levels are INFO, WARNING, and ERROR. Malformed lines are reported instead of being treated as valid logs. The file is analyzed in its separate request path; it is not inserted into PostgreSQL and does not affect database analytics or the database log table.

### Service Health and Analytics

`GET /services/health` aggregates all stored logs by service. Critical means one or more ERROR logs; Warning means zero ERROR logs and one or more WARNING logs; Healthy means no ERROR or WARNING logs. The dashboard labels these thresholds as rule-based service health, not an ML prediction.

`GET /logs/analytics` returns database-only total and severity counts, unknown-severity count, invalid-timestamp count, adaptive volume buckets, and the IDs included in the result. The dashboard's volume chart builds range-specific buckets from the stored log timestamps using local wall-clock parsing for the existing naive timestamp format. It offers Last 24 hours, Last 7 days, Last 30 days, and All time; an empty range explains how to expand it. The dashboard shows an anomaly/normal summary only when the IDs match those returned by `/logs/analyze`, avoiding mixed-dataset counts.

### HDFS Pipeline

The HDFS data under `data/hdfs/preprocessed` is prepared by `ml/prepare_dataset.py` or handled by the grouped validation/training flow in `ml/validate_grouped.py`. The HDFS route loads `ml/models/hdfs_random_forest_grouped.joblib` and uses the model's feature names/order for `/hdfs/predict`. `POST /hdfs/analyze-file` accepts UTF-8 `.log`/`.txt` HDFS files up to 2 MiB and 20,000 lines, parses them with the templates in `HDFS.log_templates.csv`, groups recognized events by unambiguous block ID, and predicts with the saved HDFS Random Forest. Its supporting Isolation Forest is fit per upload on those same 28 block-count features and is unavailable for fewer than five eligible blocks; it is not the application-log Isolation Forest and its per-upload results are not directly comparable between uploads. The upload endpoint returns parser issues, per-block features and predictions, model agreement, and Random Forest Normal/Anomaly block totals. Application-format logs are rejected when they contain no HDFS-template matches. This HDFS model is not a general application-log model. No model retraining is required to run the API if the saved model files are present.

`ai_engine/hdfs_log_parser.py` provides raw-line parsing and block-level feature extraction using `HDFS.log_templates.csv`. It generates the saved model's 28 ordered inputs (E1-E21 and E23-E29); E22 is reported as excluded. Lines with unmatched templates, ambiguous matches, or absent/ambiguous block IDs are not used to invent block features. `ai_engine/hdfs_event_analysis.py` investigates blocks flagged anomalous by the primary HDFS Random Forest, groups events only within the same block, and splits fully timestamped event sequences when gaps exceed 60 seconds. Root-cause candidates are ranked only when explicit HDFS failure-template evidence is present. Severity is marked High only for such failure signatures; confidence is qualitative and remains low/moderate, not a calibrated probability. Observed events are distinguished from possible causes; timestamps and correlation do not prove causation. The repository includes small raw HDFS sample logs (`HDFS_2k.log` and `HDFS_representative_test.log`), but not the complete original HDFS dataset. End-to-end behavior was verified using the available sample logs. HDFS model evaluation results apply only to the held-out HDFS event-count data, not to application logs or other log formats.

## Technology Stack

- Python, FastAPI, SQLAlchemy, PostgreSQL, and `psycopg2-binary` for the backend and storage.
- scikit-learn Isolation Forest and Random Forest for application-log classification.
- React and Vite for the dashboard; SVG and CSS provide the charts without an additional charting dependency.
- pandas and joblib for model features and persisted pipelines.
- Python `unittest` and Node's built-in test runner for automated tests.

## Windows Setup

### Prerequisites

- Python 3 and Node.js with npm.
- PostgreSQL running locally.
- A PostgreSQL database named `log_analyzer`.

Create the database once, for example from `psql`:

```sql
CREATE DATABASE log_analyzer;
```

From PowerShell at the repository root, create the environment and install the declared backend requirements:

```powershell
py -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Install frontend packages using the lockfile:

```powershell
Push-Location frontend
npm ci
Pop-Location
```

### PostgreSQL Configuration

Create a root-level `.env` file from `.env.example` and set `DATABASE_URL` to your local database. Use your own local values; do not commit `.env` or put credentials in this README. URL-encode special characters in the password.

```dotenv
DATABASE_URL=postgresql://<username>:<password>@localhost:5432/log_analyzer
```

The backend loads `.env` from the repository root. The application creates the `logs` table from the existing SQLAlchemy model at startup; it does not define migrations or additional tables.

### Start the Backend and Dashboard

Start the FastAPI server from the repository root:

```powershell
.\venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

Start Vite in a second PowerShell terminal:

```powershell
Set-Location frontend
npm run dev
```

Open the URL printed by Vite, normally `http://localhost:5173`. The backend CORS configuration permits both `http://localhost:5173` and `http://127.0.0.1:5173`. Interactive API docs are at `http://127.0.0.1:8000/docs`.

### Generate Sample Application Logs

After the backend is running, execute this from the repository root:

```powershell
.\venv\Scripts\python.exe log_generator\generator.py
```

The generator emits a fixed finite sequence of INFO and ERROR events. Each run appends to `data/logs/application.log` and attempts to POST each event to PostgreSQL; it does not clear existing logs and does not retry failed requests.

### Upload and Analyze a Log File

Use **Analyze a log file** in the dashboard to select a UTF-8 `.log` or `.txt` file. For a command-line request from PowerShell, use `curl.exe`:

```powershell
curl.exe -F "file=@data/logs/application.log" http://127.0.0.1:8000/logs/analyze-file
```

The response reports per-record `isolation_forest_anomaly`, `random_forest_anomaly`, `error_correlation_anomaly`, `final_anomaly`, and `model_agreement`, plus model totals, synthetic evaluation metrics, related events, probable root-cause candidate, recovery events when identified, severity, heuristic confidence, and explanation. This request does not save uploaded content to PostgreSQL.

## API Reference

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/` | Backend status. |
| `POST` | `/logs` | Validate and save one structured application log. |
| `GET` | `/logs` | Return database logs ordered newest first. |
| `GET` | `/logs/analyze` | Analyze stored database logs with both models; defaults to the latest correlated incident. Optional `incident_start` selects a listed historical incident. Includes legacy `anomaly`, separate model/rule predictions, final decision, model totals, and evaluation report. |
| `GET` | `/logs/analytics` | Return database-only log totals, severity counts, time buckets, invalid timestamp count, and analysis-matching log IDs. |
| `GET` | `/services/health` | Return per-service totals, ERROR/WARNING counts, most-recent valid timestamp, and rule-based status. |
| `POST` | `/logs/analyze-file` | Analyze an isolated uploaded `.log`/`.txt` file with both models; does not write to PostgreSQL. |
| `POST` | `/hdfs/predict` | Classify one HDFS event-count feature record using the saved HDFS model. |
| `POST` | `/hdfs/analyze-file` | Parse an uploaded HDFS log, classify block event counts, and return correlated incidents and probable root-cause candidates. |

Example `POST /logs` JSON body:

```json
{
  "timestamp": "2026-10-22 12:00:00",
  "service": "database",
  "level": "ERROR",
  "message": "Database connection failed"
}
```

The HDFS endpoint expects a `features` object with exactly the feature names and values required by the saved model. Feature names and order come from the model; values must be non-negative integers. The HDFS test script reads a row from the preprocessed HDFS event-occurrence matrix and checks valid and invalid payloads.

Upload `data/sample-test.log` for the supplied normal/mixed sample, or `data/sample-failure-sequence.log` for a database-to-payment-to-order-to-API failure burst. The Random Forest is statistical and can disagree or miss individual anomalies; the demonstration logs are not a guarantee of prediction outcomes.

## Tests and Validation

Run from the repository root in PowerShell:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
npm --prefix frontend test
npm --prefix frontend run lint
npm --prefix frontend run build
git diff --check
```

The Python suite uses temporary SQLite databases for API integration tests; it does not require test records in the development PostgreSQL database. It also checks feature ordering, time-aware feature extraction, saved-model predictions, and the existing anomaly, correlation, and root-cause behavior. The frontend incident-detail tests use Node's built-in test runner and do not add a test dependency.

### Synthetic Benchmark Results

The checked-in evaluation report compares both models on the same 432 held-out records (396 normal, 36 anomalous) from unseen sessions. These values are reproducible synthetic benchmark results only.

| Model | Accuracy | Balanced accuracy | Precision | Recall | F1 | ROC-AUC | Confusion matrix |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Random Forest | 0.9491 | 0.7828 | 0.7500 | 0.5833 | 0.6563 | 0.8905 | `[[389, 7], [15, 21]]` |
| Isolation Forest | 0.8519 | 0.5909 | 0.2083 | 0.2778 | 0.2381 | 0.8381 | `[[358, 38], [26, 10]]` |

These are synthetic benchmark results, not real-world performance. The ERROR-correlation-adjusted Isolation Forest metrics are separately available in the JSON report. Run the tests and build commands above after changes.

The live API scripts below were not part of this test run; they require a running backend.

For live API checks, start the backend first and then run:

```powershell
.\venv\Scripts\python.exe scripts\test_live_logs_api.py
.\venv\Scripts\python.exe scripts\test_hdfs_endpoint.py
```

These scripts make live HTTP requests. The HDFS script sends prediction requests; the live log API check reads the API and OpenAPI routes.

## Current Limitations

- Database analysis, service health, and analytics use all stored logs; the API does not provide pagination or a configurable analysis window.
- Application anomaly detection uses synthetic training labels and may not transfer to production logs. The held-out anomaly recall and precision should be reviewed in the saved evaluation report; do not treat benchmark metrics as real-world accuracy.
- The legacy Isolation Forest is fit over the current input and its output depends on batch composition. The Random Forest uses a fixed synthetic-training pipeline. Model disagreement is expected and should prompt review, not be treated as ground truth.
- Event correlation is timestamp-window based. Recovery identification is INFO-message keyword based. Neither correlation nor the service-priority root-cause candidate proves causation.
- Confidence is heuristic, not a calibrated probability. Incident details are reconstructed from the current analysis response; there are no persistent incident records.
- Only the documented timestamp format is parsed for correlation and volume buckets; invalid or missing timestamps are excluded from time-based operations and counted/reported where supported.
- The sample generator is fixed and does not retry failed API requests. Its output file and database records are append-only unless separately cleared by the user.
- The HDFS Random Forest is specific to the HDFS event-count dataset and must not be interpreted as an application-log classifier.

Treat anomaly counts, health statuses, incident timelines, root-cause candidates, and confidence scores as demonstration and investigation aids, not production diagnoses.
