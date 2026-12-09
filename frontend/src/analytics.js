const RANGE_MILLISECONDS = {
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
  "30d": 30 * 24 * 60 * 60 * 1000
};

export function parseLogTimestamp(timestamp) {
  if (typeof timestamp !== "string" || timestamp.trim() === "") {
    return null;
  }

  const localTimestamp = timestamp.match(
    /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$/
  );
  if (localTimestamp) {
    const [, year, month, day, hour, minute, second] = localTimestamp;
    const date = new Date(
      Number(year),
      Number(month) - 1,
      Number(day),
      Number(hour),
      Number(minute),
      Number(second)
    );
    if (
      date.getFullYear() !== Number(year)
      || date.getMonth() !== Number(month) - 1
      || date.getDate() !== Number(day)
      || date.getHours() !== Number(hour)
      || date.getMinutes() !== Number(minute)
      || date.getSeconds() !== Number(second)
    ) {
      return null;
    }
    return date.getTime();
  }

  const parsed = Date.parse(timestamp);
  return Number.isNaN(parsed) ? null : parsed;
}

export function buildTrendBuckets(logs, range, now = Date.now()) {
  const timestampedLogs = [];
  let invalidTimestampCount = 0;

  for (const log of logs ?? []) {
    const time = parseLogTimestamp(log.timestamp);
    if (time === null) {
      invalidTimestampCount += 1;
    } else {
      timestampedLogs.push(time);
    }
  }

  const rangeMilliseconds = RANGE_MILLISECONDS[range];
  const matchingTimes = timestampedLogs.filter((time) => (
    rangeMilliseconds === undefined
    || (time <= now && time >= now - rangeMilliseconds)
  ));
  if (matchingTimes.length === 0) {
    return {
      buckets: [],
      matchingCount: 0,
      invalidTimestampCount
    };
  }

  const firstTime = rangeMilliseconds === undefined
    ? Math.min(...matchingTimes)
    : Math.max(now - rangeMilliseconds, Math.min(...matchingTimes));
  const lastTime = rangeMilliseconds === undefined
    ? Math.max(...matchingTimes)
    : now;
  const intervalSeconds = Math.max(
    300,
    Math.ceil((lastTime - firstTime) / 47 / 300_000) * 300
  );
  const intervalMilliseconds = intervalSeconds * 1000;
  const bucketCounts = new Map();
  for (const time of matchingTimes) {
    const bucketStart = Math.floor(time / intervalMilliseconds) * intervalMilliseconds;
    bucketCounts.set(bucketStart, (bucketCounts.get(bucketStart) ?? 0) + 1);
  }

  const firstBucket = Math.min(...bucketCounts.keys());
  const lastBucket = Math.max(...bucketCounts.keys());
  const buckets = [];
  for (
    let bucketStart = firstBucket;
    bucketStart <= lastBucket;
    bucketStart += intervalMilliseconds
  ) {
    buckets.push({
      start: new Date(bucketStart).toISOString(),
      count: bucketCounts.get(bucketStart) ?? 0,
      label: new Date(bucketStart).toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit"
      })
    });
  }

  return {
    buckets,
    matchingCount: matchingTimes.length,
    invalidTimestampCount
  };
}
