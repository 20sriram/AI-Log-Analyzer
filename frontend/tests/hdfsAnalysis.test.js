import assert from "node:assert/strict";
import test from "node:test";

import {
  formatHdfsTemplate,
  HDFS_FEATURE_NAMES,
  isValidHdfsAnalysis
} from "../src/hdfsAnalysisUtils.js";

const emptyResponse = {
  filename: "hdfs.log",
  total_blocks: 0,
  normal_blocks: 0,
  anomaly_blocks: 0,
  blocks: [],
  parsing_errors: [],
  incidents: []
};

test("HDFS feature schema has 28 ordered features with E22 excluded", () => {
  assert.equal(HDFS_FEATURE_NAMES.length, 28);
  assert.deepEqual(HDFS_FEATURE_NAMES.slice(0, 21), Array.from(
    { length: 21 },
    (_, index) => `E${index + 1}`
  ));
  assert.deepEqual(HDFS_FEATURE_NAMES.slice(21), [
    "E23", "E24", "E25", "E26", "E27", "E28", "E29"
  ]);
  assert.equal(HDFS_FEATURE_NAMES.includes("E22"), false);
});

test("validates an API response containing block predictions and incidents", () => {
  const response = {
    ...emptyResponse,
    total_blocks: 1,
    anomaly_blocks: 1,
    blocks: [{
      block_id: "blk_1",
      feature_counts: Object.fromEntries(HDFS_FEATURE_NAMES.map((name) => [name, 0])),
      excluded_event_ids: [],
      events: [],
      model_eligible: true,
      random_forest_prediction: "Anomaly",
      isolation_forest_prediction: "Normal",
      model_agreement: "Disagree"
    }],
    incidents: [{
      incident_id: "blk_1:1",
      block_id: "blk_1",
      events: [],
      root_cause_candidates: [],
      explanation: "Evidence-based explanation."
    }]
  };

  assert.equal(isValidHdfsAnalysis(response), true);
});

test("rejects incomplete feature vectors and malformed incident fields", () => {
  const incompleteBlock = {
    block_id: "blk_1",
    feature_counts: Object.fromEntries(HDFS_FEATURE_NAMES.slice(1).map((name) => [name, 0])),
    excluded_event_ids: [],
    events: [],
    model_eligible: true,
    random_forest_prediction: "Normal",
    isolation_forest_prediction: null,
    model_agreement: "Unavailable"
  };

  assert.equal(
    isValidHdfsAnalysis({ ...emptyResponse, total_blocks: 1, blocks: [incompleteBlock] }),
    false
  );
  assert.equal(
    isValidHdfsAnalysis({
      ...emptyResponse,
      incidents: [{ incident_id: "x", block_id: "blk_1" }]
    }),
    false
  );
});

test("formats template wildcards without hiding the original evidence", () => {
  assert.equal(
    formatHdfsTemplate("[*]PendingReplicationMonitor timed out block[*]"),
    "…PendingReplicationMonitor timed out block…"
  );
  assert.equal(formatHdfsTemplate(null), "Template unavailable");
});
