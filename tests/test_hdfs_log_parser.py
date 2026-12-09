import re
import unittest
from pathlib import Path

import pandas as pd

from ai_engine.hdfs_detector import FEATURE_NAMES, predict_hdfs_block
from ai_engine.hdfs_log_parser import (
    HDFSLogEvent,
    MODEL_FEATURE_NAMES,
    extract_block_features,
    load_hdfs_event_templates,
    parse_hdfs_log_lines,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
HDFS_DATA_DIR = PROJECT_ROOT / "data" / "hdfs" / "preprocessed"


class HDFSLogParserTests(unittest.TestCase):
    def test_loads_all_templates_and_matches_hdfs_timestamp_and_block(self):
        templates = load_hdfs_event_templates()
        line = (
            "081109 203518 143 INFO dfs.DataNode$DataXceiver: "
            "Receiving block blk_-1608999687919862906 "
            "src: /10.250.10.6:50010 dest: /10.250.10.6:50010"
        )

        result = parse_hdfs_log_lines([line])

        self.assertEqual(len(templates), 29)
        self.assertEqual(result.unmatched_lines, ())
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.events[0].event_id, "E5")
        self.assertEqual(
            result.events[0].block_id,
            "blk_-1608999687919862906",
        )
        self.assertEqual(
            result.events[0].timestamp.isoformat(),
            "2008-11-09T20:35:18",
        )

    def test_parses_iso_timestamps_and_leaves_application_logs_unmatched(self):
        lines = [
            "2026-11-16T20:15:08.125+05:30 INFO Receiving block "
            "blk_42 src: source dest: target",
            "2026-11-16 20:15:08 | database | ERROR | connection failed",
        ]

        result = parse_hdfs_log_lines(lines)

        self.assertEqual(len(result.events), 1)
        self.assertEqual(
            result.events[0].timestamp.isoformat(),
            "2026-11-16T20:15:08.125000+05:30",
        )
        self.assertEqual(result.events[0].block_id, "blk_42")
        self.assertEqual(result.unmatched_lines[0][0], 2)

    def test_ambiguous_template_is_not_assigned_or_counted(self):
        line = (
            "Receiving block blk_7 src: worker dest: worker; "
            "Received block blk_7 of size 42 from worker"
        )

        result = parse_hdfs_log_lines([line])

        self.assertIsNone(result.events[0].event_id)
        self.assertEqual(
            set(result.events[0].candidate_event_ids),
            {"E5", "E9"},
        )
        self.assertEqual(result.events[0].issue, "ambiguous_event_template")
        self.assertEqual(extract_block_features(result), ())

    def test_ambiguous_or_missing_block_ids_are_not_grouped(self):
        lines = [
            "Receiving block blk_1 src: blk_2 dest: worker",
            "Verification succeeded for replica",
        ]

        result = parse_hdfs_log_lines(lines)

        self.assertEqual(result.events[0].issue, "ambiguous_block_id")
        self.assertIsNone(result.events[0].block_id)
        self.assertEqual(result.events[1].issue, "missing_block_id")
        self.assertEqual(extract_block_features(result), ())

    def test_feature_counts_keep_model_order_and_exclude_e22(self):
        lines = [
            "Receiving block blk_8 src: source dest: target",
            "Received block blk_8 src: source dest: target of size 20",
            "BLOCK* NameSystem.allocateBlock: blk_8",
        ]

        result = parse_hdfs_log_lines(lines)
        blocks = extract_block_features(result)

        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].block_id, "blk_8")
        self.assertEqual(tuple(blocks[0].features), MODEL_FEATURE_NAMES)
        self.assertEqual(blocks[0].features["E5"], 1)
        self.assertEqual(blocks[0].features["E6"], 1)
        self.assertNotIn("E22", blocks[0].features)
        self.assertEqual(blocks[0].excluded_event_ids, ("E22",))
        self.assertTrue(blocks[0].model_eligible)

    def test_e22_only_block_is_not_marked_model_eligible(self):
        result = parse_hdfs_log_lines(
            ["BLOCK* NameSystem.allocateBlock: blk_9"]
        )
        blocks = extract_block_features(result)

        self.assertEqual(len(blocks), 1)
        self.assertEqual(sum(blocks[0].features.values()), 0)
        self.assertFalse(blocks[0].model_eligible)
        self.assertEqual(blocks[0].excluded_event_ids, ("E22",))

    def test_feature_schema_matches_saved_detector_and_predicts(self):
        self.assertEqual(MODEL_FEATURE_NAMES, FEATURE_NAMES)
        first_record = pd.read_csv(
            HDFS_DATA_DIR / "Event_occurrence_matrix.csv",
            nrows=1,
        ).iloc[0]
        counts = {
            name: int(first_record[name])
            for name in MODEL_FEATURE_NAMES
        }

        result = predict_hdfs_block(counts)

        self.assertEqual(result["model"], "HDFS Random Forest")
        self.assertEqual(result["features_used"], 28)
        self.assertIn(result["prediction"], {"Normal", "Anomaly"})

    def test_preprocessed_event_traces_reconstruct_matrix_counts(self):
        traces = pd.read_csv(
            HDFS_DATA_DIR / "Event_traces.csv",
            usecols=["BlockId", "Features"],
            nrows=10,
        )
        matrix = pd.read_csv(
            HDFS_DATA_DIR / "Event_occurrence_matrix.csv",
            nrows=10,
        ).set_index("BlockId")
        parsed_events = []
        expected_by_block = {}
        line_number = 0

        for _, trace in traces.iterrows():
            block_id = trace["BlockId"]
            event_ids = re.findall(r"E\d+", trace["Features"])
            for event_id in event_ids:
                line_number += 1
                parsed_events.append(
                    HDFSLogEvent(
                        line_number=line_number,
                        raw_line=event_id,
                        timestamp=None,
                        event_id=event_id,
                        candidate_event_ids=(event_id,),
                        block_id=block_id,
                        issue=None,
                    )
                )
            expected_by_block[block_id] = matrix.loc[block_id]

        extracted = {
            block.block_id: block.features
            for block in extract_block_features(parsed_events)
        }

        self.assertEqual(set(extracted), set(expected_by_block))
        for block_id, features in extracted.items():
            for feature_name in MODEL_FEATURE_NAMES:
                self.assertEqual(
                    features[feature_name],
                    int(expected_by_block[block_id][feature_name]),
                    f"{block_id} / {feature_name}",
                )


if __name__ == "__main__":
    unittest.main()
