import unittest

import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai_engine.hdfs_detector import FEATURE_NAMES
from backend.app.routes.hdfs import router


app = FastAPI()
app.include_router(router)
client = TestClient(app)


def _hdfs_lines(block_count=5):
    return "\n".join(
        "081109 203518 143 INFO dfs.DataNode$DataXceiver: "
        f"Receiving block blk_{index} src: /10.0.0.1:50010 "
        "dest: /10.0.0.2:50010"
        for index in range(block_count)
    )


class HDFSFileAnalysisAPITests(unittest.TestCase):
    def test_analyze_file_returns_both_predictions_and_block_summaries(self):
        response = client.post(
            "/hdfs/analyze-file",
            files={"file": ("cluster.log", _hdfs_lines(), "text/plain")},
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["filename"], "cluster.log")
        self.assertEqual(result["total_blocks"], 5)
        self.assertEqual(result["model_eligible_blocks"], 5)
        self.assertEqual(result["normal_blocks"] + result["anomaly_blocks"], 5)
        self.assertEqual(result["isolation_forest_status"], "available")
        self.assertEqual(result["random_forest_model"], "HDFS Random Forest")
        self.assertIsInstance(result["incidents"], list)
        self.assertEqual(len(result["blocks"]), 5)
        for block in result["blocks"]:
            self.assertEqual(len(block["feature_counts"]), 28)
            self.assertEqual(tuple(block["feature_counts"]), FEATURE_NAMES)
            self.assertIn(
                block["random_forest_prediction"],
                {"Normal", "Anomaly"},
            )
            self.assertIn(
                block["isolation_forest_prediction"],
                {"Normal", "Anomaly"},
            )
            self.assertIn(block["model_agreement"], {"Agree", "Disagree"})
        anomaly_blocks = {
            block["block_id"]
            for block in result["blocks"]
            if block["random_forest_prediction"] == "Anomaly"
        }
        self.assertTrue(
            all(incident["block_id"] in anomaly_blocks for incident in result["incidents"])
        )
        self.assertTrue(
            all(
                "does not establish causation" in incident["explanation"]
                for incident in result["incidents"]
            )
        )

    def test_parse_errors_report_unmatched_lines_without_block_counts(self):
        contents = (
            _hdfs_lines(1)
            + "\n"
            + "2026-11-16 20:00:00 | database | ERROR | not an HDFS event"
        )
        response = client.post(
            "/hdfs/analyze-file",
            files={"file": ("cluster.txt", contents, "text/plain")},
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["total_blocks"], 1)
        self.assertEqual(result["unmatched_lines"], 1)
        self.assertEqual(
            result["parsing_errors"][0]["code"],
            "unmatched_event_template",
        )
        self.assertEqual(
            result["blocks"][0]["random_forest_prediction"] in {"Normal", "Anomaly"},
            True,
        )
        self.assertIsNone(result["blocks"][0]["isolation_forest_prediction"])
        self.assertEqual(result["blocks"][0]["model_agreement"], "Unavailable")

    def test_unparsed_timestamp_is_reported_but_valid_event_is_counted(self):
        response = client.post(
            "/hdfs/analyze-file",
            files={
                "file": (
                    "timestamp-less.log",
                    "Receiving block blk_77 src: source dest: target",
                    "text/plain",
                )
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["total_blocks"], 1)
        self.assertEqual(result["blocks"][0]["feature_counts"]["E5"], 1)
        self.assertEqual(
            result["parsing_errors"][0]["code"],
            "unparsed_timestamp",
        )

    def test_e22_only_block_is_reported_but_not_classified(self):
        response = client.post(
            "/hdfs/analyze-file",
            files={
                "file": (
                    "allocation.log",
                    "081109 203518 143 INFO BLOCK* NameSystem.allocateBlock: "
                    "blk_100",
                    "text/plain",
                )
            },
        )

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["total_blocks"], 1)
        self.assertEqual(result["model_eligible_blocks"], 0)
        self.assertEqual(result["normal_blocks"], 0)
        self.assertEqual(result["anomaly_blocks"], 0)
        self.assertFalse(result["blocks"][0]["model_eligible"])
        self.assertIsNone(result["blocks"][0]["random_forest_prediction"])

    def test_empty_invalid_encoding_and_wrong_extension_are_rejected(self):
        empty_response = client.post(
            "/hdfs/analyze-file",
            files={"file": ("empty.log", b"", "text/plain")},
        )
        encoding_response = client.post(
            "/hdfs/analyze-file",
            files={"file": ("invalid.log", b"\xff", "text/plain")},
        )
        extension_response = client.post(
            "/hdfs/analyze-file",
            files={"file": ("input.csv", _hdfs_lines(), "text/plain")},
        )

        self.assertEqual(empty_response.status_code, 400)
        self.assertEqual(encoding_response.status_code, 400)
        self.assertEqual(extension_response.status_code, 415)

    def test_upload_size_and_line_limits_are_enforced(self):
        size_response = client.post(
            "/hdfs/analyze-file",
            files={
                "file": (
                    "large.log",
                    b"x" * (2 * 1024 * 1024 + 1),
                    "text/plain",
                )
            },
        )
        line_response = client.post(
            "/hdfs/analyze-file",
            files={
                "file": (
                    "many-lines.log",
                    ("\n" * 20_000) + "Receiving block blk_1",
                    "text/plain",
                )
            },
        )

        self.assertEqual(size_response.status_code, 413)
        self.assertEqual(line_response.status_code, 413)

    def test_application_log_upload_is_not_treated_as_hdfs(self):
        response = client.post(
            "/hdfs/analyze-file",
            files={
                "file": (
                    "application.log",
                    "2026-11-16 20:00:00 | database | ERROR | failed",
                    "text/plain",
                )
            },
        )

        self.assertEqual(response.status_code, 422)

    def test_existing_predict_endpoint_remains_available(self):
        row = pd.read_csv(
            "data/hdfs/preprocessed/Event_occurrence_matrix.csv",
            nrows=1,
        ).iloc[0]
        features = {name: int(row[name]) for name in FEATURE_NAMES}
        response = client.post("/hdfs/predict", json={"features": features})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["model"], "HDFS Random Forest")
        self.assertIn(response.json()["prediction"], {"Normal", "Anomaly"})


if __name__ == "__main__":
    unittest.main()
