import json
import random
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

from ai_engine.application_log_features import (
    FEATURE_NAMES,
    NUMERIC_FEATURE_NAMES,
    SERVICE_FEATURE_NAME,
    build_application_log_features,
)


PROJECT_DIR = Path(__file__).resolve().parent.parent
DATASET_PATH = PROJECT_DIR / "data" / "application_logs" / "synthetic_labeled_logs.csv"
MODEL_PATH = PROJECT_DIR / "ml" / "models" / "application_log_random_forest.joblib"
REPORT_PATH = PROJECT_DIR / "ml" / "reports" / "application_log_model_evaluation.json"
RANDOM_STATE = 42
SESSION_COUNT = 120
SESSION_LOG_COUNT = 18

SERVICES = ("api", "auth", "database", "order", "payment", "user", "worker")
NORMAL_EVENTS = (
    ("INFO", "User signed in and session was refreshed", 0),
    ("INFO", "Database query completed successfully", 0),
    ("INFO", "Payment transaction completed successfully", 0),
    ("INFO", "API request accepted with status code 200", 0),
    ("INFO", "Order processing completed successfully", 0),
    ("INFO", "Service health check completed", 0),
    ("WARNING", "Database connection pool is near its configured limit", 0),
    ("WARNING", "Payment gateway response is slower than its usual baseline", 0),
    ("WARNING", "API request was retried and completed successfully", 0),
    ("WARNING", "Order is waiting for a worker slot", 0),
    ("ERROR", "Cache refresh failed; fallback data was served successfully", 0),
    ("ERROR", "Payment retry failed once; transaction completed on retry", 0),
    ("INFO", "Authentication token was renewed for the user", 0),
    ("INFO", "Order details were retrieved for the customer", 0),
    ("INFO", "Database connection restored and query completed", 0),
)
ANOMALOUS_EVENTS = (
    ("ERROR", "Database connection refused while acquiring a connection", 1),
    ("WARNING", "Database connection retries are exhausted for this request", 1),
    ("INFO", "Database recovery is required before queued work can resume", 1),
    ("ERROR", "Payment authorization failed and the charge was not recorded", 1),
    ("WARNING", "Payment gateway has exceeded its retry budget", 1),
    ("ERROR", "Order processing stopped after inventory commit failed", 1),
    ("WARNING", "Order queue is growing while workers remain unavailable", 1),
    ("ERROR", "API request returned HTTP 503 after its deadline expired", 1),
    ("WARNING", "API dependency is unavailable and requests are being rejected", 1),
    ("ERROR", "Authentication rejected repeated invalid credentials", 1),
    ("WARNING", "Authentication token validation is failing across requests", 1),
    ("INFO", "Service timeout threshold was exceeded and work was abandoned", 1),
    ("ERROR", "Payment request timed out before transaction confirmation", 1),
    ("WARNING", "Order retry backlog continues to increase", 1),
    ("ERROR", "Database query deadline exceeded during checkout", 1),
)
NORMAL_MESSAGES = tuple(message for _, message, _ in NORMAL_EVENTS)
ANOMALOUS_MESSAGES = tuple(message for _, message, _ in ANOMALOUS_EVENTS)


def _build_synthetic_dataset():
    rng = random.Random(RANDOM_STATE)
    records = []
    base_time = datetime(2026, 1, 1, 6, 0, 0)

    for session_number in range(SESSION_COUNT):
        session_id = f"synthetic-session-{session_number:04d}"
        session_start = base_time + timedelta(
            minutes=session_number * 20,
            hours=rng.randrange(0, 16),
        )
        events = []
        is_incident_session = session_number % 2 == 0
        incident_start = rng.randrange(7, SESSION_LOG_COUNT - 3)
        elapsed_seconds = 0

        for event_number in range(SESSION_LOG_COUNT):
            is_incident = (
                is_incident_session
                and incident_start <= event_number < incident_start + 3
            )
            label = int(is_incident)
            error_probability = 0.45 if is_incident else 0.10
            warning_probability = 0.40 if is_incident else 0.20
            level_roll = rng.random()
            level = (
                "ERROR"
                if level_roll < error_probability
                else "WARNING"
                if level_roll < error_probability + warning_probability
                else "INFO"
            )
            if is_incident:
                message_pool = (
                    ANOMALOUS_MESSAGES
                    if rng.random() < 0.65
                    else NORMAL_MESSAGES
                )
            else:
                message_pool = (
                    ANOMALOUS_MESSAGES
                    if rng.random() < 0.25
                    else NORMAL_MESSAGES
                )
            message = rng.choice(message_pool)
            service = rng.choice(SERVICES)
            service = rng.choice(SERVICES)
            timestamp = session_start + timedelta(seconds=elapsed_seconds)
            events.append({
                "scenario_id": session_id,
                "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "service": service,
                "level": level,
                "message": message,
                "label": label,
            })
            elapsed_seconds += (
                rng.choice((2, 3, 5))
                if is_incident
                else rng.choice((2, 6, 11, 18, 30))
            )

        records.extend(events)

    dataset = pd.DataFrame(records)
    return dataset


def _metrics(y_true, y_pred, probabilities):
    result = {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "precision": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
        "confusion_matrix": confusion_matrix(
            y_true, y_pred, labels=[0, 1]
        ).tolist(),
        "classification_report": classification_report(
            y_true,
            y_pred,
            labels=[0, 1],
            target_names=["Normal", "Anomaly"],
            output_dict=True,
            zero_division=0,
        ),
    }
    if len(set(y_true)) == 2:
        result["roc_auc"] = float(roc_auc_score(y_true, probabilities))
    else:
        result["roc_auc"] = None
    return result


def _isolation_features(dataset):
    return [
        [
            int(str(row.level).upper() == "ERROR"),
            int(str(row.level).upper() == "WARNING"),
            len(str(row.message or "")),
            len(str(row.service or "")),
        ]
        for row in dataset.itertuples(index=False)
    ]


def _apply_error_correlation_rule(dataset, predictions):
    combined = [int(prediction == 1) for prediction in predictions]
    error_events = {}
    for index, row in enumerate(dataset.itertuples(index=False)):
        if str(row.level).upper() == "ERROR":
            timestamp = datetime.strptime(row.timestamp, "%Y-%m-%d %H:%M:%S")
            error_events.setdefault(row.scenario_id, []).append((timestamp, index))

    for events in error_events.values():
        events.sort()
        for position, (event_time, index) in enumerate(events):
            previous_close = (
                position > 0
                and (event_time - events[position - 1][0]).total_seconds() <= 10
            )
            next_close = (
                position + 1 < len(events)
                and (events[position + 1][0] - event_time).total_seconds() <= 10
            )
            if previous_close or next_close:
                combined[index] = 1

    return combined


def train_and_evaluate():
    DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    dataset = _build_synthetic_dataset()
    dataset.to_csv(DATASET_PATH, index=False)
    features = []
    for _, session in dataset.groupby("scenario_id", sort=False):
        session_logs = session[
            ["timestamp", "service", "level", "message"]
        ].to_dict(orient="records")
        features.extend(build_application_log_features(session_logs).to_dict(orient="records"))
    feature_frame = pd.DataFrame(features, columns=FEATURE_NAMES)
    labels = dataset["label"].astype(int)
    groups = dataset["scenario_id"]

    splitter = StratifiedGroupKFold(
        n_splits=5, shuffle=True, random_state=RANDOM_STATE
    )
    train_indices, test_indices = next(
        splitter.split(feature_frame, labels, groups)
    )
    train_features = feature_frame.iloc[train_indices]
    test_features = feature_frame.iloc[test_indices]
    y_train = labels.iloc[train_indices]
    y_test = labels.iloc[test_indices]
    train_groups = set(groups.iloc[train_indices])
    test_groups = set(groups.iloc[test_indices])
    if train_groups & test_groups:
        raise RuntimeError("Scenario leakage detected between train and test.")

    preprocessor = ColumnTransformer(
        transformers=[
            ("numeric", "passthrough", list(NUMERIC_FEATURE_NAMES)),
            (
                "service",
                OneHotEncoder(handle_unknown="ignore"),
                [SERVICE_FEATURE_NAME],
            ),
        ],
        remainder="drop",
    )
    pipeline = Pipeline([
        ("preprocessor", preprocessor),
        (
            "classifier",
            RandomForestClassifier(
                n_estimators=100,
                random_state=RANDOM_STATE,
                class_weight="balanced",
                n_jobs=-1,
            ),
        ),
    ])
    pipeline.fit(train_features, y_train)
    rf_predictions = pipeline.predict(test_features)
    rf_probabilities = pipeline.predict_proba(test_features)[:, 1]

    isolation_model = IsolationForest(
        contamination=0.1,
        random_state=42,
    )
    isolation_model.fit(_isolation_features(dataset.iloc[train_indices]))
    isolation_signed_predictions = isolation_model.predict(
        _isolation_features(dataset.iloc[test_indices])
    )
    isolation_predictions = [
        int(prediction == -1) for prediction in isolation_signed_predictions
    ]
    test_dataset = dataset.iloc[test_indices].reset_index(drop=True)
    isolation_with_rule_predictions = _apply_error_correlation_rule(
        test_dataset, isolation_predictions
    )
    isolation_anomaly_scores = -isolation_model.decision_function(
        _isolation_features(dataset.iloc[test_indices])
    )

    report = {
        "benchmark_type": "synthetic benchmark results, not real-world performance",
        "dataset_source": (
            "Deterministically generated synthetic application logs. Labels "
            "are assigned from the event-generation scenarios for experimentation."
        ),
        "dataset_path": str(DATASET_PATH.relative_to(PROJECT_DIR)),
        "label_mapping": {"0": "Normal", "1": "Anomaly"},
        "random_state": RANDOM_STATE,
        "split": {
            "strategy": "StratifiedGroupKFold (first of 5 folds)",
            "group_column": "scenario_id",
            "training_records": int(len(train_indices)),
            "test_records": int(len(test_indices)),
            "training_groups": len(train_groups),
            "test_groups": len(test_groups),
            "training_class_counts": {
                str(key): int(value)
                for key, value in y_train.value_counts().sort_index().items()
            },
            "test_class_counts": {
                str(key): int(value)
                for key, value in y_test.value_counts().sort_index().items()
            },
            "groups_disjoint": not bool(train_groups & test_groups),
        },
        "feature_names": list(FEATURE_NAMES),
        "random_forest": _metrics(
            y_test, rf_predictions, rf_probabilities
        ),
        "isolation_forest": _metrics(
            y_test,
            isolation_predictions,
            isolation_anomaly_scores,
        ),
        "isolation_forest_with_error_correlation_rule": _metrics(
            y_test,
            isolation_with_rule_predictions,
            isolation_anomaly_scores,
        ),
        "isolation_forest_prediction_mapping": {
            "normal": 1,
            "anomaly": -1,
            "reported_anomaly_label": 1,
        },
    }
    joblib.dump(
        {
            "pipeline": pipeline,
            "feature_names": list(FEATURE_NAMES),
            "dataset_source": report["dataset_source"],
            "label_mapping": report["label_mapping"],
            "random_state": RANDOM_STATE,
        },
        MODEL_PATH,
    )
    REPORT_PATH.write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "dataset": str(DATASET_PATH),
        "model": str(MODEL_PATH),
        "report": str(REPORT_PATH),
        "records": len(dataset),
        "classes": dataset["label"].value_counts().sort_index().to_dict(),
        "random_forest": report["random_forest"],
        "isolation_forest": report["isolation_forest"],
    }, indent=2))


if __name__ == "__main__":
    train_and_evaluate()
