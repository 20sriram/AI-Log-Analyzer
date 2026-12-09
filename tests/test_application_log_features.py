import unittest
from pathlib import Path

from ai_engine.application_log_features import (
    FEATURE_NAMES,
    build_application_log_features,
)
from ai_engine.application_log_detector import predict_application_logs
from backend.app.routes.logs import _analyze_log_data, _parse_uploaded_line


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ApplicationLogFeatureTests(unittest.TestCase):
    def test_features_use_fixed_names_and_restore_input_order(self):
        logs = [
            {
                "timestamp": "2026-11-02 14:01:10",
                "service": "API",
                "level": "INFO",
                "message": "Request completed successfully",
            },
            {
                "timestamp": "2026-11-02 14:00:00",
                "service": "Database",
                "level": "ERROR",
                "message": "Database connection failed",
            },
            {
                "timestamp": "2026-11-02 14:00:30",
                "service": "payment",
                "level": "WARNING",
                "message": "Payment gateway retry scheduled",
            },
        ]

        features = build_application_log_features(logs)

        self.assertEqual(tuple(features.columns), FEATURE_NAMES)
        self.assertEqual(features.iloc[0]["service"], "api")
        self.assertEqual(features.iloc[0]["hour"], 14)
        self.assertEqual(features.iloc[0]["recent_errors"], 0)
        self.assertEqual(features.iloc[1]["recent_errors"], 0)
        self.assertEqual(features.iloc[2]["recent_errors"], 1)
        self.assertEqual(features.iloc[2]["recent_warnings"], 0)
        self.assertEqual(features.iloc[0]["seconds_since_previous"], 40.0)
        self.assertEqual(features.iloc[1]["database_pattern"], 1)
        self.assertEqual(features.iloc[0]["success_pattern"], 1)

    def test_empty_and_incomplete_logs_are_safe(self):
        self.assertEqual(
            list(build_application_log_features([]).columns),
            list(FEATURE_NAMES),
        )
        features = build_application_log_features(
            [{"timestamp": "invalid", "level": None, "service": None, "message": None}]
        )

        self.assertEqual(features.iloc[0]["service"], "unknown")
        self.assertEqual(features.iloc[0]["message_length"], 0)
        self.assertEqual(features.iloc[0]["recent_errors"], 0)
        self.assertEqual(features.iloc[0]["seconds_since_previous"], 0)

    def test_invalid_timestamps_do_not_receive_later_event_context(self):
        features = build_application_log_features([
            {
                "timestamp": "invalid",
                "service": "worker",
                "level": "INFO",
                "message": "No timestamp",
            },
            {
                "timestamp": "2026-11-02 14:00:00",
                "service": "database",
                "level": "ERROR",
                "message": "Database query failed",
            },
        ])

        self.assertEqual(features.iloc[0]["recent_errors"], 0)
        self.assertEqual(features.iloc[0]["seconds_since_previous"], 0)

    def test_saved_pipeline_predicts_mixed_logs_with_unknown_services(self):
        logs = [
            {
                "timestamp": "2026-11-02 14:00:00",
                "service": "user",
                "level": "INFO",
                "message": "User profile loaded successfully",
            },
            {
                "timestamp": "2026-11-02 14:00:03",
                "service": "database",
                "level": "ERROR",
                "message": "Database connection refused while acquiring a connection",
            },
            {
                "timestamp": "2026-11-02 14:00:06",
                "service": "payment",
                "level": "ERROR",
                "message": "Payment request timed out before transaction confirmation",
            },
            {
                "timestamp": "2026-11-02 14:00:09",
                "service": "unseen-service",
                "level": "ERROR",
                "message": "Order processing stopped after inventory commit failed",
            },
            {
                "timestamp": "2026-11-02 14:00:12",
                "service": "api",
                "level": "ERROR",
                "message": "API request returned HTTP 503 after its deadline expired",
            },
        ]

        result = predict_application_logs(logs)

        self.assertEqual(len(result), 5)
        self.assertFalse(result[0]["random_forest_anomaly"])
        self.assertTrue(
            all(isinstance(log["random_forest_anomaly"], bool) for log in result)
        )
        self.assertTrue(
            any(log["random_forest_anomaly"] for log in result[1:])
        )
        self.assertEqual(len(predict_application_logs(logs[:1])), 1)
        self.assertEqual(predict_application_logs([]), [])

    def test_supplied_failure_sequence_runs_both_models_and_correlates_root_cause(self):
        logs = []
        with (PROJECT_ROOT / "data" / "sample-failure-sequence.log").open(
            encoding="utf-8"
        ) as log_file:
            for line_number, line in enumerate(log_file, start=1):
                log, error = _parse_uploaded_line(line, line_number)
                self.assertIsNone(error)
                logs.append(log)

        result = _analyze_log_data(logs, include_recovery=True)
        error_events = [
            log for log in result["related_events"]
            if log["level"] == "ERROR"
        ]

        self.assertEqual(
            [log["service"] for log in error_events],
            ["database", "payment", "order", "api"],
        )
        self.assertEqual(
            result["probable_root_cause"]["service"], "database"
        )
        self.assertIn("highest-priority", result["root_cause_reason"])
        self.assertIn("not proof of causation", result["root_cause_reason"])
        self.assertGreater(
            result["model_summary"]["random_forest_anomalies"], 0
        )
        self.assertEqual(
            result["model_summary"]["error_correlation_anomalies"], 4
        )
        for log in result["analyzed_logs"]:
            self.assertIsInstance(log["isolation_forest_anomaly"], bool)
            self.assertIsInstance(log["random_forest_anomaly"], bool)
            self.assertIsInstance(log["error_correlation_anomaly"], bool)
            self.assertEqual(
                log["final_anomaly"],
                (
                    log["isolation_forest_anomaly"]
                    or log["random_forest_anomaly"]
                    or log["error_correlation_anomaly"]
                ),
            )

    def test_exact_database_incident_is_not_forced_into_random_forest_class(self):
        logs = [
            {
                "id": index,
                "timestamp": timestamp,
                "service": service,
                "level": "ERROR",
                "message": message,
            }
            for index, (timestamp, service, message) in enumerate((
                ("2026-10-08 11:48:16", "database", "Database connection failed"),
                ("2026-10-08 11:48:17", "payment", "Payment service timeout"),
                ("2026-10-08 11:48:18", "order", "Order creation failed"),
                ("2026-10-08 11:48:19", "api", "HTTP 500 - Request failed"),
            ), start=1)
        ]

        result = _analyze_log_data(logs)

        self.assertEqual(
            result["model_summary"]["random_forest_anomalies"], 0
        )
        self.assertEqual(
            result["model_summary"]["error_correlation_anomalies"], 4
        )
        self.assertEqual(result["model_summary"]["final_anomalies"], 4)
        self.assertTrue(
            all(not log["random_forest_anomaly"] for log in result["analyzed_logs"])
        )
        self.assertTrue(
            all(log["final_anomaly"] for log in result["analyzed_logs"])
        )


if __name__ == "__main__":
    unittest.main()
