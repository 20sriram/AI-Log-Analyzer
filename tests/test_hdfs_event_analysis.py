import unittest

from ai_engine.hdfs_event_analysis import analyze_hdfs_incidents


def _event(event_id, line_number, timestamp):
    return {
        "line_number": line_number,
        "timestamp": timestamp,
        "event_id": event_id,
        "candidate_event_ids": [event_id],
        "block_id": "blk_1",
        "issue": None,
    }


class HDFSEventAnalysisTests(unittest.TestCase):
    def test_only_primary_random_forest_anomalous_blocks_are_investigated(self):
        blocks = [
            {
                "block_id": "blk_1",
                "random_forest_prediction": "Normal",
                "events": [_event("E4", 1, "2008-11-09T20:35:18")],
            },
            {
                "block_id": "blk_2",
                "random_forest_prediction": "Anomaly",
                "events": [_event("E4", 2, "2008-11-09T20:35:19")],
            },
        ]

        incidents = analyze_hdfs_incidents(blocks)

        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]["block_id"], "blk_2")

    def test_same_block_events_within_time_window_are_correlated_and_ranked(self):
        events = [
            _event("E4", 1, "2008-11-09T20:35:18"),
            _event("E29", 2, "2008-11-09T20:35:22"),
            _event("E3", 3, "2008-11-09T20:35:24"),
        ]
        incidents = analyze_hdfs_incidents([{
            "block_id": "blk_1",
            "random_forest_prediction": "Anomaly",
            "events": events,
        }])

        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        self.assertEqual(incident["event_count"], 3)
        self.assertEqual(incident["primary_root_cause_event_id"], "E4")
        self.assertEqual(
            [candidate["rank"] for candidate in incident["root_cause_candidates"]],
            [1, 2],
        )
        self.assertEqual(incident["severity"], "high")
        self.assertEqual(incident["confidence"], "moderate")
        self.assertTrue(incident["temporal_correlation_available"])
        self.assertIn("does not establish causation", incident["explanation"])
        self.assertIn(
            "explicit HDFS operation exception",
            incident["root_cause_candidates"][0]["reason"],
        )

    def test_timestamp_gap_splits_block_into_separate_incidents(self):
        events = [
            _event("E4", 1, "2008-11-09T20:35:18"),
            _event("E29", 2, "2008-11-09T20:40:00"),
        ]
        incidents = analyze_hdfs_incidents([{
            "block_id": "blk_1",
            "random_forest_prediction": "Anomaly",
            "events": events,
        }])

        self.assertEqual(len(incidents), 2)
        self.assertEqual([incident["event_count"] for incident in incidents], [1, 1])

    def test_specific_block_consistency_failure_ranks_above_transfer_timeout(self):
        events = [
            _event("E29", 1, "2008-11-09T20:35:18"),
            _event("E28", 2, "2008-11-09T20:35:22"),
            _event("E17", 3, "2008-11-09T20:35:24"),
        ]
        incidents = analyze_hdfs_incidents([{
            "block_id": "blk_1",
            "random_forest_prediction": "Anomaly",
            "events": events,
        }])

        candidates = incidents[0]["root_cause_candidates"]
        self.assertEqual(candidates[0]["event_id"], "E28")
        self.assertIn("consistency failure", candidates[0]["reason"])
        self.assertIn("Rank 1 uses template relevance", candidates[0]["reason"])

    def test_missing_timestamp_disables_temporal_confidence(self):
        incidents = analyze_hdfs_incidents([{
            "block_id": "blk_1",
            "random_forest_prediction": "Anomaly",
            "events": [
                _event("E4", 1, None),
                _event("E29", 2, "2008-11-09T20:35:22"),
            ],
        }])

        self.assertEqual(len(incidents), 1)
        self.assertFalse(incidents[0]["temporal_correlation_available"])
        self.assertEqual(incidents[0]["start_timestamp"], None)
        self.assertEqual(incidents[0]["confidence"], "low")
        self.assertIn("temporal order cannot be established", incidents[0]["root_cause_candidates"][0]["reason"])

    def test_non_failure_event_has_no_root_cause_candidate_or_severity(self):
        incidents = analyze_hdfs_incidents([{
            "block_id": "blk_1",
            "random_forest_prediction": "Anomaly",
            "events": [_event("E3", 1, "2008-11-09T20:35:18")],
        }])

        self.assertEqual(incidents[0]["root_cause_candidates"], [])
        self.assertIsNone(incidents[0]["primary_root_cause_event_id"])
        self.assertEqual(incidents[0]["severity"], "undetermined")
        self.assertEqual(incidents[0]["confidence"], "insufficient evidence")


if __name__ == "__main__":
    unittest.main()
