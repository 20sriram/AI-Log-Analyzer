import csv
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable


PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES_PATH = (
    PROJECT_DIR / "data" / "hdfs" / "preprocessed" / "HDFS.log_templates.csv"
)
MODEL_FEATURE_NAMES = tuple(
    f"E{index}" for index in (*range(1, 22), *range(23, 30))
)

_BLOCK_ID_PATTERN = re.compile(r"(?<![A-Za-z0-9_])blk_-?\d+(?![A-Za-z0-9_])")
_HDFS_TIMESTAMP_PATTERN = re.compile(r"^\s*(\d{6}\s+\d{6})(?:\s+\d+\b)?")
_ISO_TIMESTAMP_PATTERN = re.compile(
    r"^\s*(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d{1,6})?(?:Z|[+-]\d{2}:?\d{2})?)"
)
_EVENT_ID_PATTERN = re.compile(r"E\d+\Z")
_EXPECTED_TEMPLATE_IDS = {f"E{index}" for index in range(1, 30)}


@dataclass(frozen=True)
class HDFSEventTemplate:
    event_id: str
    pattern: re.Pattern


@dataclass(frozen=True)
class HDFSLogEvent:
    line_number: int
    raw_line: str
    timestamp: datetime | None
    event_id: str | None
    candidate_event_ids: tuple[str, ...]
    block_id: str | None
    issue: str | None


@dataclass(frozen=True)
class HDFSParseResult:
    events: tuple[HDFSLogEvent, ...]
    unmatched_lines: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class HDFSBlockFeatures:
    block_id: str
    features: dict[str, int]
    events: tuple[HDFSLogEvent, ...]
    excluded_event_ids: tuple[str, ...]
    model_eligible: bool


def _compile_template(template: str) -> re.Pattern:
    parts = template.split("[*]")
    expression = ".*?".join(re.escape(part) for part in parts)
    return re.compile(expression, re.IGNORECASE)


def load_hdfs_event_templates(
    templates_path: str | Path = DEFAULT_TEMPLATES_PATH,
) -> tuple[HDFSEventTemplate, ...]:
    path = Path(templates_path)
    templates = []
    seen_event_ids = set()
    try:
        with path.open(encoding="utf-8-sig", newline="") as template_file:
            reader = csv.DictReader(template_file)
            if not {"EventId", "EventTemplate"}.issubset(reader.fieldnames or ()):
                raise ValueError(
                    f"HDFS template file {path} must contain EventId and "
                    "EventTemplate columns."
                )
            for line_number, row in enumerate(reader, start=2):
                event_id = (row.get("EventId") or "").strip()
                template = (row.get("EventTemplate") or "").strip()
                if not _EVENT_ID_PATTERN.fullmatch(event_id) or not template:
                    raise ValueError(
                        f"Invalid HDFS event template at {path}:{line_number}."
                    )
                if event_id in seen_event_ids:
                    raise ValueError(
                        f"Duplicate HDFS event ID {event_id!r} in {path}."
                    )
                seen_event_ids.add(event_id)
                templates.append(
                    HDFSEventTemplate(event_id, _compile_template(template))
                )
    except OSError as error:
        raise OSError(f"Could not read HDFS event templates at {path}: {error}") from error

    if not templates:
        raise ValueError(f"No HDFS event templates were found in {path}.")
    missing_ids = sorted(_EXPECTED_TEMPLATE_IDS - seen_event_ids)
    unexpected_ids = sorted(seen_event_ids - _EXPECTED_TEMPLATE_IDS)
    if missing_ids or unexpected_ids:
        raise ValueError(
            f"HDFS template IDs in {path} must be E1-E29; "
            f"missing={missing_ids}, unexpected={unexpected_ids}."
        )
    return tuple(templates)


def _parse_timestamp(line: str) -> datetime | None:
    iso_match = _ISO_TIMESTAMP_PATTERN.match(line)
    if iso_match:
        value = iso_match.group(1).replace(",", ".")
        if value.endswith("Z"):
            value = f"{value[:-1]}+00:00"
        if re.search(r"[+-]\d{4}\Z", value):
            value = f"{value[:-2]}:{value[-2:]}"
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    hdfs_match = _HDFS_TIMESTAMP_PATTERN.match(line)
    if not hdfs_match:
        return None
    try:
        return datetime.strptime(hdfs_match.group(1), "%y%m%d %H%M%S")
    except ValueError:
        return None


def _extract_block_ids(line: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(_BLOCK_ID_PATTERN.findall(line)))


def parse_hdfs_log_lines(
    lines: Iterable[str],
    templates_path: str | Path = DEFAULT_TEMPLATES_PATH,
    *,
    compiled_templates: tuple[HDFSEventTemplate, ...] | None = None,
) -> HDFSParseResult:
    templates = (
        compiled_templates
        if compiled_templates is not None
        else load_hdfs_event_templates(templates_path)
    )
    parsed_events = []
    unmatched_lines = []

    for line_number, source_line in enumerate(lines, start=1):
        raw_line = source_line.rstrip("\r\n")
        if not raw_line.strip():
            continue

        candidates = tuple(
            template.event_id
            for template in templates
            if template.pattern.search(raw_line)
        )
        if not candidates:
            unmatched_lines.append((line_number, raw_line))
            continue

        block_ids = _extract_block_ids(raw_line)
        event_id = candidates[0] if len(candidates) == 1 else None
        issue = None
        block_id = None
        if len(candidates) > 1:
            issue = "ambiguous_event_template"
        elif len(block_ids) > 1:
            issue = "ambiguous_block_id"
        elif not block_ids:
            issue = "missing_block_id"
        else:
            block_id = block_ids[0]

        parsed_events.append(
            HDFSLogEvent(
                line_number=line_number,
                raw_line=raw_line,
                timestamp=_parse_timestamp(raw_line),
                event_id=event_id,
                candidate_event_ids=candidates,
                block_id=block_id,
                issue=issue,
            )
        )

    return HDFSParseResult(tuple(parsed_events), tuple(unmatched_lines))


def parse_hdfs_log_file(
    log_path: str | Path,
    templates_path: str | Path = DEFAULT_TEMPLATES_PATH,
) -> HDFSParseResult:
    path = Path(log_path)
    try:
        log_file = path.open(encoding="utf-8-sig")
    except OSError as error:
        raise OSError(f"Could not read HDFS log file at {path}: {error}") from error
    with log_file:
        return parse_hdfs_log_lines(log_file, templates_path)


def extract_block_features(
    events: HDFSParseResult | Iterable[HDFSLogEvent],
) -> tuple[HDFSBlockFeatures, ...]:
    parsed_events = events.events if isinstance(events, HDFSParseResult) else events
    grouped_events: dict[str, list[HDFSLogEvent]] = {}
    for event in parsed_events:
        if event.event_id is None or event.block_id is None:
            continue
        grouped_events.setdefault(event.block_id, []).append(event)

    block_features = []
    for block_id, block_events in grouped_events.items():
        counts = Counter(
            event.event_id
            for event in block_events
            if event.event_id in MODEL_FEATURE_NAMES
        )
        features = {name: counts.get(name, 0) for name in MODEL_FEATURE_NAMES}
        excluded_event_ids = tuple(
            event.event_id
            for event in block_events
            if event.event_id not in MODEL_FEATURE_NAMES
        )
        block_features.append(
            HDFSBlockFeatures(
                block_id=block_id,
                features=features,
                events=tuple(block_events),
                excluded_event_ids=excluded_event_ids,
                model_eligible=bool(sum(features.values())),
            )
        )
    return tuple(block_features)
