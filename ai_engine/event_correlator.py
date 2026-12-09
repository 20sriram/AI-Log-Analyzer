from datetime import datetime

INCIDENT_WINDOW_SECONDS = 10

RECOVERY_TERMS = (
    "recovery",
    "recovered",
    "restored",
    "resolved",
    "back to normal",
    "healthy",
    "operational",
    "resumed",
    "resuming",
    "available again",
)


def parse_timestamp(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def is_recovery_event(log):
    if log.get("level") != "INFO":
        return False

    message = str(log.get("message", "")).casefold()
    return any(term in message for term in RECOVERY_TERMS)


def correlate_events(
    logs,
    window_seconds=INCIDENT_WINDOW_SECONDS,
    include_recovery=False,
    incident_start=None,
):
    incident_groups = group_incidents(logs, window_seconds=window_seconds)
    if not incident_groups:
        return []

    if incident_start is None:
        related_events = incident_groups[-1]
    else:
        related_events = next(
            (
                group for group in incident_groups
                if group[0].get("timestamp") == incident_start
            ),
            [],
        )
    if not related_events:
        return []

    if not include_recovery:
        return related_events

    involved_services = {
        str(log.get("service", "")).casefold()
        for log in related_events
    }
    last_issue_time = max(
        parse_timestamp(log.get("timestamp")) for log in related_events
    )

    for log in logs:
        if not is_recovery_event(log):
            continue
        if str(log.get("service", "")).casefold() not in involved_services:
            continue

        recovery_time = parse_timestamp(log.get("timestamp"))
        if recovery_time is None:
            continue

        difference = (recovery_time - last_issue_time).total_seconds()
        if 0 < difference <= window_seconds:
            related_events.append(log)

    related_events.sort(
        key=lambda log: parse_timestamp(log.get("timestamp")) or datetime.max
    )
    return related_events


def group_incidents(logs, window_seconds=INCIDENT_WINDOW_SECONDS):
    """Group ERROR/WARNING events into timestamp-anchored incident windows."""
    problem_logs = []
    for log in logs:
        if str(log.get("level") or "").strip().upper() not in ("ERROR", "WARNING"):
            continue
        event_time = parse_timestamp(log.get("timestamp"))
        if event_time is not None:
            problem_logs.append((event_time, log))

    problem_logs.sort(key=lambda event: event[0])
    groups = []
    group_start = None
    for event_time, log in problem_logs:
        if (
            group_start is None
            or (event_time - group_start).total_seconds() > window_seconds
        ):
            groups.append([])
            group_start = event_time
        groups[-1].append(log)
    return groups


def find_root_cause(logs):
    if not logs:
        return None

    logs = sorted(
        logs,
        key=lambda log: parse_timestamp(log.get("timestamp")) or datetime.max
    )

    # Root-cause priority remains a heuristic, not evidence of causation.
    root_cause_services = [
        "database",
        "auth",
        "payment",
        "order",
        "api",
    ]

    # Service priority is applied only within the selected correlated group.
    for service in root_cause_services:
        for log in logs:
            if (
                str(log.get("service") or "").strip().casefold() == service
                and str(log.get("level") or "").strip().upper()
                in ("ERROR", "WARNING")
            ):
                return log

    # If no priority service is present, choose the earliest issue in the group.
    for log in logs:
        if str(log.get("level") or "").strip().upper() == "ERROR":
            return log

    return logs[0]


def explain_root_cause(logs, candidate):
    if candidate is None:
        return "No probable root-cause candidate was selected."

    service = str(candidate.get("service") or "").strip().casefold()
    priority = ("database", "auth", "payment", "order", "api")
    if service in priority:
        higher_priority_services = priority[:priority.index(service)]
        observed_higher_priority = {
            str(log.get("service") or "").strip().casefold()
            for log in logs
            if str(log.get("level") or "").strip().upper()
            in ("ERROR", "WARNING")
        } & set(higher_priority_services)
        if not observed_higher_priority:
            candidate_time = parse_timestamp(candidate.get("timestamp"))
            group_times = [
                parse_timestamp(log.get("timestamp"))
                for log in logs
            ]
            valid_times = [event_time for event_time in group_times if event_time]
            earliest_in_group = (
                candidate_time is not None
                and valid_times
                and candidate_time == min(valid_times)
            )
            temporal_note = (
                " It is also the earliest timestamped issue in this group."
                if earliest_in_group
                else ""
            )
            return (
                f"The {candidate.get('service')} event ranked first because "
                "it is the highest-priority configured service among the "
                "ERROR/WARNING events in this correlated incident group. "
                f"The group is bounded by the existing "
                f"{INCIDENT_WINDOW_SECONDS}-second correlation window."
                f"{temporal_note} Timestamp order and event relationships provide "
                "context, not proof of causation."
            )

    candidate_time = parse_timestamp(candidate.get("timestamp"))
    if candidate_time is not None:
        return (
            f"The {candidate.get('service')} ERROR event ranked first because "
            "it is the earliest valid-timestamp ERROR in this correlated "
            "incident group after service-priority ranking. Temporal order "
            "provides context, not proof of causation."
        )
    return (
        f"The {candidate.get('service')} event was selected from the "
        "correlated incident group by the existing fallback heuristic; "
        "this does not prove causation."
    )