import csv
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ai_engine.hdfs_log_parser import DEFAULT_TEMPLATES_PATH


INCIDENT_GAP_SECONDS = 60
DIRECT_FAILURE_EVENT_IDS = frozenset({
    "E4",
    "E7",
    "E10",
    "E12",
    "E14",
    "E17",
    "E20",
    "E28",
    "E29",
})
INTERRUPTION_EVENT_IDS = frozenset({"E8", "E11"})
FAILURE_RELEVANCE = {
    "E4": 4,
    "E7": 4,
    "E10": 4,
    "E12": 4,
    "E14": 4,
    "E17": 3,
    "E20": 4,
    "E28": 5,
    "E29": 3,
}


def _load_template_labels(
    templates_path: str | Path = DEFAULT_TEMPLATES_PATH,
) -> dict[str, str]:
    try:
        with Path(templates_path).open(encoding="utf-8-sig", newline="") as file:
            return {
                row["EventId"]: row["EventTemplate"]
                for row in csv.DictReader(file)
                if row.get("EventId") and row.get("EventTemplate")
            }
    except OSError as error:
        raise OSError(
            f"Could not read HDFS event templates at {templates_path}: {error}"
        ) from error


def _parse_event_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _event_sort_key(event: dict) -> tuple[bool, datetime, int]:
    timestamp = _parse_event_time(event.get("timestamp"))
    return (
        timestamp is None,
        timestamp or datetime.max.replace(tzinfo=timezone.utc),
        int(event.get("line_number") or 0),
    )


def _group_block_events(
    events: list[dict],
    incident_gap_seconds: int,
) -> tuple[list[dict], ...]:
    ordered = sorted(events, key=_event_sort_key)
    if not ordered:
        return ()

    timestamps = [_parse_event_time(event.get("timestamp")) for event in ordered]
    if any(timestamp is None for timestamp in timestamps):
        return (ordered,)

    groups = []
    current = [ordered[0]]
    previous_time = timestamps[0]
    for event, event_time in zip(ordered[1:], timestamps[1:]):
        if (event_time - previous_time).total_seconds() > incident_gap_seconds:
            groups.append(current)
            current = []
        current.append(event)
        previous_time = event_time
    groups.append(current)
    return tuple(groups)


def _candidate_reason(
    event: dict,
    incident_events: list[dict],
    template_label: str,
    has_timestamps: bool,
    rank: int,
) -> str:
    event_id = event.get("event_id")
    if event_id == "E28":
        category = "a block-to-file consistency failure"
    elif event_id == "E20":
        category = "an unexpected block-metadata deletion failure"
    elif event_id in {"E4", "E7", "E10", "E12", "E14"}:
        category = "an explicit HDFS operation exception"
    elif event_id in {"E17", "E29"}:
        category = "an explicit transfer failure or replication timeout"
    else:
        category = "an HDFS interruption event"

    distinct_signals = {
        related.get("event_id")
        for related in incident_events
        if related.get("event_id") in DIRECT_FAILURE_EVENT_IDS
    }
    context = (
        f"Rank {rank} uses template relevance (consistency/operation failures "
        "rank above transfer timeouts), then repeated evidence and line order. "
        f"This event indicates {category} ({template_label}) and shares block "
        f"{event.get('block_id')} with "
        f"{len(incident_events)} observed event(s)"
    )
    if len(distinct_signals) > 1:
        context += (
            f", including {len(distinct_signals)} distinct explicit failure "
            "event types"
        )
    if has_timestamps:
        context += (
            "; timestamps place it within the correlated block sequence. "
            "Timing supports grouping, not causation."
        )
    else:
        context += (
            "; complete timestamps are unavailable, so temporal order cannot "
            "be established."
        )
    return f"{context}. This is an inference, not proven causation."


def _rank_root_causes(
    incident_events: list[dict],
    template_labels: dict[str, str],
    has_timestamps: bool,
) -> tuple[list[dict], str | None, str]:
    failure_counts = Counter(
        event.get("event_id")
        for event in incident_events
        if event.get("event_id") in DIRECT_FAILURE_EVENT_IDS
    )
    candidate_ids = set(failure_counts)
    if not candidate_ids:
        candidate_ids.update(
            event.get("event_id")
            for event in incident_events
            if event.get("event_id") in INTERRUPTION_EVENT_IDS
        )

    candidates = []
    for event in incident_events:
        event_id = event.get("event_id")
        if event_id not in candidate_ids:
            continue
        is_direct_failure = event_id in DIRECT_FAILURE_EVENT_IDS
        event_template = template_labels.get(event_id, event_id)
        candidates.append({
            "event": event,
            "event_id": event_id,
            "template": event_template,
            "evidence_count": failure_counts.get(event_id, 1),
            "_rank": (
                FAILURE_RELEVANCE.get(event_id, 1) if is_direct_failure else 1,
                failure_counts.get(event_id, 1),
                -int(event.get("line_number") or 0),
            ),
            "_event": event,
            "_has_timestamps": has_timestamps,
        })

    candidates.sort(key=lambda candidate: candidate["_rank"], reverse=True)
    candidates = [
        {
            "rank": index + 1,
            "event_id": candidate["event_id"],
            "template": candidate["template"],
            "line_number": candidate["event"].get("line_number"),
            "timestamp": candidate["event"].get("timestamp"),
            "block_id": candidate["event"].get("block_id"),
            "evidence_count": candidate["evidence_count"],
            "reason": _candidate_reason(
                candidate["_event"],
                incident_events,
                candidate["template"],
                candidate["_has_timestamps"],
                index + 1,
            ),
        }
        for index, candidate in enumerate(candidates)
    ]

    if not candidates:
        return [], None, "insufficient evidence"

    direct_failure_types = {
        candidate["event_id"]
        for candidate in candidates
        if candidate["event_id"] in DIRECT_FAILURE_EVENT_IDS
    }
    if len(direct_failure_types) > 1 and has_timestamps:
        confidence = "moderate"
    elif direct_failure_types and has_timestamps:
        confidence = "low"
    else:
        confidence = "low"
    return candidates, candidates[0]["event_id"], confidence


def analyze_hdfs_incidents(
    blocks: list[dict],
    templates_path: str | Path = DEFAULT_TEMPLATES_PATH,
    incident_gap_seconds: int = INCIDENT_GAP_SECONDS,
) -> list[dict]:
    """Correlate only Random-Forest-anomalous blocks and rank evidenced causes."""
    template_labels = _load_template_labels(templates_path)
    incidents = []

    for block in blocks:
        if block.get("random_forest_prediction") != "Anomaly":
            continue
        block_id = block.get("block_id")
        event_groups = _group_block_events(
            list(block.get("events") or []),
            incident_gap_seconds,
        )
        for group_index, events in enumerate(event_groups, start=1):
            timestamps = [_parse_event_time(event.get("timestamp")) for event in events]
            has_timestamps = bool(timestamps) and all(
                timestamp is not None for timestamp in timestamps
            )
            root_causes, primary_event_id, confidence = _rank_root_causes(
                events,
                template_labels,
                has_timestamps,
            )
            severity = (
                "high"
                if any(
                    event.get("event_id") in DIRECT_FAILURE_EVENT_IDS
                    for event in events
                )
                else "undetermined"
            )
            incidents.append({
                "incident_id": f"{block_id}:{group_index}",
                "block_id": block_id,
                "event_count": len(events),
                "start_timestamp": (
                    min(timestamps).isoformat() if has_timestamps else None
                ),
                "end_timestamp": (
                    max(timestamps).isoformat() if has_timestamps else None
                ),
                "temporal_correlation_available": has_timestamps,
                "severity": severity,
                "confidence": confidence,
                "root_cause_candidates": root_causes,
                "primary_root_cause_event_id": primary_event_id,
                "events": events,
                "explanation": (
                    "Events are grouped by their shared block ID"
                    + (
                        f" and timestamps within {incident_gap_seconds} seconds."
                        if has_timestamps
                        else (
                            "; timestamp-based grouping is unavailable because "
                            "at least one timestamp could not be parsed."
                        )
                    )
                    + " Candidate ranking uses explicit HDFS failure-template "
                    "evidence. The ranking does not establish causation."
                ),
            })

    return incidents
