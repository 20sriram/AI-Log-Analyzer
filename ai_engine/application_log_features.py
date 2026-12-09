import re
from collections import deque

import pandas as pd

from ai_engine.event_correlator import parse_timestamp


NUMERIC_FEATURE_NAMES = (
    "is_error",
    "is_warning",
    "message_length",
    "hour",
    "recent_errors",
    "recent_warnings",
    "seconds_since_previous",
    "database_pattern",
    "payment_pattern",
    "api_pattern",
    "authentication_pattern",
    "timeout_pattern",
    "order_pattern",
    "success_pattern",
    "retry_pattern",
)
SERVICE_FEATURE_NAME = "service"
FEATURE_NAMES = (*NUMERIC_FEATURE_NAMES, SERVICE_FEATURE_NAME)
RECENT_EVENT_WINDOW_SECONDS = 60

MESSAGE_PATTERNS = {
    "database_pattern": re.compile(
        r"\b(database|sql|query|connection pool|postgres(?:ql)?)\b", re.I
    ),
    "payment_pattern": re.compile(
        r"\b(payment|charge|billing|transaction|gateway)\b", re.I
    ),
    "api_pattern": re.compile(
        r"\b(api|http|request|endpoint|status code)\b", re.I
    ),
    "authentication_pattern": re.compile(
        r"\b(auth(?:entication|orization)?|login|token|credential|permission)\b",
        re.I,
    ),
    "timeout_pattern": re.compile(r"\b(timeout|timed out|deadline)\b", re.I),
    "order_pattern": re.compile(
        r"\b(order|checkout|fulfillment|processing)\b", re.I
    ),
    "success_pattern": re.compile(
        r"\b(success(?:ful(?:ly)?)?|completed|accepted|healthy|recovered)\b",
        re.I,
    ),
    "retry_pattern": re.compile(r"\b(retry|retries|backoff|fallback)\b", re.I),
}


def build_application_log_features(logs):
    """Build the ordered Random Forest input features from log records.

    Time-window features use only preceding records in timestamp order. Output
    rows are restored to the caller's input order.
    """
    records = list(logs)
    if not records:
        return pd.DataFrame(columns=FEATURE_NAMES)

    ordered = []
    for index, log in enumerate(records):
        timestamp = parse_timestamp(log.get("timestamp"))
        ordered.append((timestamp, index, log))
    ordered.sort(
        key=lambda item: (
            item[0] is None,
            item[0] if item[0] is not None else item[1],
            item[1],
        )
    )

    rows = [None] * len(records)
    recent_errors = deque()
    recent_warnings = deque()
    previous_timestamp = None

    for timestamp, index, log in ordered:
        if timestamp is not None:
            while (
                recent_errors
                and (timestamp - recent_errors[0]).total_seconds()
                > RECENT_EVENT_WINDOW_SECONDS
            ):
                recent_errors.popleft()
            while (
                recent_warnings
                and (timestamp - recent_warnings[0]).total_seconds()
                > RECENT_EVENT_WINDOW_SECONDS
            ):
                recent_warnings.popleft()

        level = str(log.get("level") or "").strip().upper()
        message = str(log.get("message") or "")
        service = str(log.get("service") or "").strip().casefold() or "unknown"
        row = {
            "is_error": int(level == "ERROR"),
            "is_warning": int(level == "WARNING"),
            "message_length": len(message),
            "service": service,
            "hour": timestamp.hour if timestamp is not None else 0,
            "recent_errors": len(recent_errors) if timestamp is not None else 0,
            "recent_warnings": len(recent_warnings) if timestamp is not None else 0,
            "seconds_since_previous": (
                max(0.0, (timestamp - previous_timestamp).total_seconds())
                if timestamp is not None and previous_timestamp is not None
                else 0.0
            ),
        }
        row.update({
            name: int(bool(pattern.search(message)))
            for name, pattern in MESSAGE_PATTERNS.items()
        })
        rows[index] = row

        if timestamp is not None:
            if level == "ERROR":
                recent_errors.append(timestamp)
            elif level == "WARNING":
                recent_warnings.append(timestamp)
            previous_timestamp = timestamp

    return pd.DataFrame(rows, columns=FEATURE_NAMES)
