import assert from "node:assert/strict";
import test from "node:test";

import { buildTrendBuckets, parseLogTimestamp } from "../src/analytics.js";

const now = new Date(2026, 10, 16, 12, 0, 0).getTime();

test("parses database timestamps as local wall-clock values", () => {
  const parsed = parseLogTimestamp("2026-11-16 11:30:00");

  assert.equal(parsed, new Date(2026, 10, 16, 11, 30, 0).getTime());
  assert.equal(parseLogTimestamp("2026-02-30 11:30:00"), null);
});

test("last 24 hours includes only matching timestamped logs", () => {
  const result = buildTrendBuckets([
    { timestamp: "2026-11-16 11:30:00" },
    { timestamp: "2026-11-15 11:59:59" },
    { timestamp: "2026-10-08 11:48:16" },
    { timestamp: "invalid" }
  ], "24h", now);

  assert.equal(result.matchingCount, 1);
  assert.equal(result.invalidTimestampCount, 1);
  assert.ok(result.buckets.some((bucket) => bucket.count === 1));
});

test("all time includes historical logs and groups them into visible buckets", () => {
  const result = buildTrendBuckets([
    { timestamp: "2026-09-06 14:20:00" },
    { timestamp: "2026-10-08 11:48:16" },
    { timestamp: "2026-11-16 11:30:00" }
  ], "all", now);

  assert.equal(result.matchingCount, 3);
  assert.equal(result.buckets.reduce((sum, bucket) => sum + bucket.count, 0), 3);
  assert.ok(result.buckets.length <= 48);
});

test("seven- and thirty-day filters include records at their respective boundaries", () => {
  const logs = [
    { timestamp: "2026-11-09 12:00:00" },
    { timestamp: "2026-10-17 12:00:00" },
    { timestamp: "2026-10-08 11:48:16" }
  ];

  assert.equal(buildTrendBuckets(logs, "7d", now).matchingCount, 1);
  assert.equal(buildTrendBuckets(logs, "30d", now).matchingCount, 2);
});

test("returns a useful empty result when no logs match the selected range", () => {
  const result = buildTrendBuckets(
    [{ timestamp: "2026-10-08 11:48:16" }],
    "24h",
    now
  );

  assert.deepEqual(result.buckets, []);
  assert.equal(result.matchingCount, 0);
});
