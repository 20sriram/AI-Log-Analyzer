from ai_engine.event_correlator import parse_timestamp
from sklearn.ensemble import IsolationForest

CASCADE_WINDOW_SECONDS = 10


def detect_anomalies(logs):
    if len(logs) >= 5:
        features = []

        for log in logs:
            features.append([
                1 if log.get("level") == "ERROR" else 0,
                1 if log.get("level") == "WARNING" else 0,
                len(str(log.get("message") or "")),
                len(str(log.get("service") or ""))
            ])

        model = IsolationForest(
            contamination=0.1,
            random_state=42
        )

        predictions = model.fit_predict(features)

        for log, prediction in zip(logs, predictions):
            log["isolation_forest_anomaly"] = prediction == -1
            log["anomaly"] = prediction == -1
            log["error_correlation_anomaly"] = False
    else:
        for log in logs:
            log["isolation_forest_anomaly"] = False
            log["anomaly"] = False
            log["error_correlation_anomaly"] = False

    error_events = [
        (parse_timestamp(log.get("timestamp")), index)
        for index, log in enumerate(logs)
        if log.get("level") == "ERROR"
    ]
    error_events = [
        (timestamp, index)
        for timestamp, index in error_events
        if timestamp is not None
    ]
    error_events.sort(key=lambda event: event[0])

    for position, (event_time, log_index) in enumerate(error_events):
        has_nearby_previous = (
            position > 0
            and (event_time - error_events[position - 1][0]).total_seconds()
            <= CASCADE_WINDOW_SECONDS
        )
        has_nearby_next = (
            position + 1 < len(error_events)
            and (error_events[position + 1][0] - event_time).total_seconds()
            <= CASCADE_WINDOW_SECONDS
        )
        if has_nearby_previous or has_nearby_next:
            logs[log_index]["error_correlation_anomaly"] = True
            logs[log_index]["anomaly"] = True

    return logs