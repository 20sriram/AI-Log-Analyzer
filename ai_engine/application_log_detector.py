import json
import logging
import os
from pathlib import Path

import joblib

from ai_engine.application_log_features import FEATURE_NAMES, build_application_log_features


logger = logging.getLogger(__name__)
PROJECT_DIR = Path(__file__).resolve().parent.parent
MODEL_PATH = PROJECT_DIR / "ml" / "models" / "application_log_random_forest.joblib"
EVALUATION_PATH = (
    PROJECT_DIR / "ml" / "reports" / "application_log_model_evaluation.json"
)
FINAL_ANOMALY_STRATEGY = os.getenv(
    "APPLICATION_LOG_FINAL_ANOMALY_STRATEGY", "either"
).strip().lower()

if FINAL_ANOMALY_STRATEGY not in {"either", "both"}:
    raise ValueError(
        "APPLICATION_LOG_FINAL_ANOMALY_STRATEGY must be 'either' or 'both'."
    )
if not MODEL_PATH.is_file():
    raise FileNotFoundError(
        "The application-log Random Forest was not found at "
        f"{MODEL_PATH}. Run ml/train_application_random_forest.py first."
    )

try:
    _MODEL_BUNDLE = joblib.load(MODEL_PATH)
except Exception as error:
    raise RuntimeError(
        f"Could not load the application-log Random Forest at {MODEL_PATH}: "
        f"{error}"
    ) from error

if (
    not isinstance(_MODEL_BUNDLE, dict)
    or _MODEL_BUNDLE.get("feature_names") != list(FEATURE_NAMES)
    or not hasattr(_MODEL_BUNDLE.get("pipeline"), "predict")
):
    raise ValueError(
        f"The application-log Random Forest at {MODEL_PATH} has an "
        "incompatible feature schema or preprocessing pipeline."
    )

_MODEL = _MODEL_BUNDLE["pipeline"]
if set(_MODEL.classes_) != {0, 1}:
    raise ValueError(
        f"The application-log Random Forest at {MODEL_PATH} must use "
        "classes 0 (Normal) and 1 (Anomaly)."
    )

try:
    with EVALUATION_PATH.open(encoding="utf-8") as evaluation_file:
        MODEL_EVALUATION = json.load(evaluation_file)
except (OSError, ValueError) as error:
    raise RuntimeError(
        "Could not load the application-log model evaluation report at "
        f"{EVALUATION_PATH}: {error}"
    ) from error
if (
    not isinstance(MODEL_EVALUATION, dict)
    or not isinstance(MODEL_EVALUATION.get("random_forest"), dict)
    or not isinstance(MODEL_EVALUATION.get("isolation_forest"), dict)
):
    raise ValueError(
        f"The application-log evaluation report at {EVALUATION_PATH} is "
        "missing model metrics."
    )


def predict_application_logs(logs):
    """Annotate logs with model-specific and final anomaly decisions."""
    records = list(logs)
    features = build_application_log_features(records)
    if records:
        try:
            predictions = _MODEL.predict(features)
        except Exception as error:
            logger.exception("Application-log Random Forest prediction failed")
            raise RuntimeError(
                f"Application-log Random Forest prediction failed: {error}"
            ) from error
    else:
        predictions = []

    for log, prediction in zip(records, predictions):
        log["random_forest_anomaly"] = bool(prediction == 1)

    return records


def build_model_summary(logs):
    isolation_count = sum(
        bool(log.get("isolation_forest_anomaly")) for log in logs
    )
    forest_count = sum(bool(log.get("random_forest_anomaly")) for log in logs)
    final_count = sum(bool(log.get("final_anomaly")) for log in logs)
    agreement_count = sum(
        log.get("model_agreement") != "disagreement" for log in logs
    )
    disagreement_count = len(logs) - agreement_count

    return {
        "isolation_forest_anomalies": isolation_count,
        "random_forest_anomalies": forest_count,
        "error_correlation_anomalies": sum(
            bool(log.get("error_correlation_anomaly")) for log in logs
        ),
        "final_anomalies": final_count,
        "agreement_count": agreement_count,
        "disagreement_count": disagreement_count,
        "decision_strategy": FINAL_ANOMALY_STRATEGY,
    }


def get_model_evaluation():
    return MODEL_EVALUATION
