import argparse
import csv
import sqlite3
import tempfile
from collections import Counter
from pathlib import Path

import joblib
import pandas as pd

from ai_engine.hdfs_log_parser import (
    DEFAULT_TEMPLATES_PATH,
    HDFSEventTemplate,
    MODEL_FEATURE_NAMES,
    extract_block_features,
    load_hdfs_event_templates,
    parse_hdfs_log_lines,
)


PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_LABELS_PATH = (
    PROJECT_DIR / "data" / "hdfs" / "preprocessed" / "anomaly_label.csv"
)
MODEL_PATH = PROJECT_DIR / "ml" / "models" / "hdfs_random_forest_grouped.joblib"
LABEL_TO_CLASS = {"Normal": 0, "Anomaly": 1}
DEFAULT_BATCH_SIZE = 4096
LABEL_INSERT_BATCH_SIZE = 50_000
FEATURE_COMMIT_LINE_INTERVAL = 100_000


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate the saved grouped HDFS Random Forest against a raw HDFS "
            "log without retaining the complete log or parsed events in memory."
        )
    )
    parser.add_argument(
        "--log",
        required=True,
        type=Path,
        help="Path to the complete raw HDFS .log file",
    )
    parser.add_argument(
        "--labels",
        type=Path,
        default=DEFAULT_LABELS_PATH,
        help=f"Ground-truth CSV (default: {DEFAULT_LABELS_PATH})",
    )
    parser.add_argument(
        "--templates",
        type=Path,
        default=DEFAULT_TEMPLATES_PATH,
        help=f"HDFS templates CSV (default: {DEFAULT_TEMPLATES_PATH})",
    )
    parser.add_argument(
        "--batch-size",
        type=_positive_int,
        default=DEFAULT_BATCH_SIZE,
        help=(
            "Maximum log lines per parser chunk and prediction batch "
            f"(default: {DEFAULT_BATCH_SIZE})"
        ),
    )
    return parser.parse_args()


def _create_tables(connection: sqlite3.Connection) -> None:
    feature_columns = ", ".join(
        f"{name} INTEGER NOT NULL" for name in MODEL_FEATURE_NAMES
    )
    connection.execute(
        f"CREATE TABLE block_features (block_id TEXT PRIMARY KEY, {feature_columns})"
    )
    connection.execute(
        "CREATE TABLE labels (block_id TEXT PRIMARY KEY, label INTEGER NOT NULL)"
    )
    connection.execute("PRAGMA cache_size = -8192")
    connection.execute("PRAGMA temp_store = FILE")


def _load_labels(
    connection: sqlite3.Connection,
    labels_path: Path,
) -> int:
    if not labels_path.is_file():
        raise FileNotFoundError(f"Ground-truth labels not found: {labels_path}")

    pending = []
    rows_loaded = 0
    with labels_path.open(encoding="utf-8-sig", newline="") as label_file:
        reader = csv.DictReader(label_file)
        if not {"BlockId", "Label"}.issubset(reader.fieldnames or ()):
            raise ValueError(
                f"Label file {labels_path} must contain BlockId and Label columns."
            )

        for line_number, row in enumerate(reader, start=2):
            block_id = (row.get("BlockId") or "").strip()
            label = (row.get("Label") or "").strip()
            if not block_id:
                raise ValueError(
                    f"Missing BlockId in label file {labels_path}, line {line_number}."
                )
            if label not in LABEL_TO_CLASS:
                raise ValueError(
                    f"Unexpected label {label!r} in {labels_path}, "
                    f"line {line_number}; expected Normal or Anomaly."
                )
            pending.append((block_id, LABEL_TO_CLASS[label]))
            rows_loaded += 1
            if len(pending) >= LABEL_INSERT_BATCH_SIZE:
                connection.executemany(
                    "INSERT INTO labels (block_id, label) VALUES (?, ?)",
                    pending,
                )
                connection.commit()
                pending.clear()

    if pending:
        connection.executemany(
            "INSERT INTO labels (block_id, label) VALUES (?, ?)",
            pending,
        )
        connection.commit()
    return rows_loaded


def _store_chunk_features(
    connection: sqlite3.Connection,
    lines: list[str],
    templates: tuple[HDFSEventTemplate, ...],
    insert_sql: str,
) -> tuple[int, Counter]:
    parsed = parse_hdfs_log_lines(lines, compiled_templates=templates)
    parse_issues = Counter(
        event.issue for event in parsed.events if event.issue is not None
    )
    unmatched_count = len(parsed.unmatched_lines)

    pending = [
        (
            block.block_id,
            *(block.features[name] for name in MODEL_FEATURE_NAMES),
        )
        for block in extract_block_features(parsed)
    ]
    if pending:
        connection.executemany(insert_sql, pending)
    return unmatched_count, parse_issues


def _load_model():
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Saved HDFS model not found: {MODEL_PATH}")
    model = joblib.load(MODEL_PATH)
    expected_names = tuple(str(name) for name in MODEL_FEATURE_NAMES)
    saved_names = getattr(model, "feature_names_in_", None)
    if saved_names is None:
        raise ValueError("Saved HDFS model does not expose feature_names_in_.")
    model_names = tuple(str(name) for name in saved_names)
    if model_names != expected_names:
        raise ValueError(
            "Saved model feature names/order do not match the parser's 28 "
            f"features. Model: {model_names}; parser: {expected_names}."
        )
    if set(getattr(model, "classes_", ())) != {0, 1}:
        raise ValueError("Saved HDFS model must have classes 0 (Normal) and 1 (Anomaly).")
    return model


def _count_zero_feature_blocks(connection: sqlite3.Connection) -> int:
    zero_features = " + ".join(MODEL_FEATURE_NAMES)
    return connection.execute(
        f"SELECT COUNT(*) FROM block_features WHERE {zero_features} = 0"
    ).fetchone()[0]


def _validate_predictions(
    connection: sqlite3.Connection,
    model,
    batch_size: int,
) -> dict:
    feature_columns = ", ".join(
        f"blocks.{name}" for name in MODEL_FEATURE_NAMES
    )
    zero_features = " + ".join(f"blocks.{name}" for name in MODEL_FEATURE_NAMES)
    cursor = connection.execute(
        f"""
        SELECT blocks.block_id, {feature_columns}, labels.label
        FROM block_features AS blocks
        LEFT JOIN labels ON labels.block_id = blocks.block_id
        WHERE {zero_features} > 0
        ORDER BY blocks.block_id
        """
    )

    totals = {
        "eligible_blocks": 0,
        "labeled_blocks": 0,
        "missing_label_blocks": 0,
        "true_normal": 0,
        "false_anomaly": 0,
        "missed_anomaly": 0,
        "true_anomaly": 0,
    }

    while True:
        rows = cursor.fetchmany(batch_size)
        if not rows:
            break
        feature_rows = [
            row[1 : 1 + len(MODEL_FEATURE_NAMES)]
            for row in rows
        ]
        predictions = model.predict(
            pd.DataFrame(feature_rows, columns=MODEL_FEATURE_NAMES)
        )
        for row, prediction in zip(rows, predictions):
            predicted_class = int(prediction)
            if predicted_class not in (0, 1):
                raise ValueError(
                    f"Saved model returned unexpected class {prediction!r} "
                    f"for block {row[0]}."
                )
            totals["eligible_blocks"] += 1
            actual_class = row[-1]
            if actual_class is None:
                totals["missing_label_blocks"] += 1
                continue
            totals["labeled_blocks"] += 1
            if actual_class == 0 and predicted_class == 0:
                totals["true_normal"] += 1
            elif actual_class == 0 and predicted_class == 1:
                totals["false_anomaly"] += 1
            elif actual_class == 1 and predicted_class == 0:
                totals["missed_anomaly"] += 1
            else:
                totals["true_anomaly"] += 1
    return totals


def _print_report(
    lines_read: int,
    unmatched_lines: int,
    parse_issues: Counter,
    total_blocks: int,
    excluded_blocks: int,
    labels_loaded: int,
    unmatched_label_rows: int,
    totals: dict,
) -> None:
    tn = totals["true_normal"]
    fp = totals["false_anomaly"]
    fn = totals["missed_anomaly"]
    tp = totals["true_anomaly"]
    evaluated = totals["labeled_blocks"]
    precision_denominator = tp + fp
    recall_denominator = tp + fn
    f1_denominator = 2 * tp + fp + fn

    accuracy = (tn + tp) / evaluated if evaluated else None
    precision = (
        tp / precision_denominator
        if evaluated and precision_denominator
        else 0.0 if evaluated else None
    )
    recall = (
        tp / recall_denominator
        if evaluated and recall_denominator
        else 0.0 if evaluated else None
    )
    f1_score = (
        2 * tp / f1_denominator
        if evaluated and f1_denominator
        else 0.0 if evaluated else None
    )
    coverage = (
        evaluated / totals["eligible_blocks"]
        if totals["eligible_blocks"]
        else None
    )
    ground_truth_coverage = (
        evaluated / labels_loaded
        if labels_loaded
        else None
    )

    print(f"Log lines read: {lines_read:,}")
    print(f"Unmatched lines (no event template): {unmatched_lines:,}")
    print(f"Events excluded from block assignment: {sum(parse_issues.values()):,}")
    for issue, count in sorted(parse_issues.items()):
        print(f"  {issue}: {count:,}")
    print(f"Blocks with parsed events: {total_blocks:,}")
    print(f"Excluded blocks (zero usable model features): {excluded_blocks:,}")
    print(f"Eligible blocks: {totals['eligible_blocks']:,}")
    print(f"Ground-truth label rows loaded: {labels_loaded:,}")
    print(f"Eligible blocks with labels: {evaluated:,}")
    print(f"Eligible blocks missing labels: {totals['missing_label_blocks']:,}")
    print(
        "Unmatched ground-truth labels (no eligible parsed block): "
        f"{unmatched_label_rows:,}"
    )
    print(
        "Labeled-eligible-block coverage: "
        + (f"{coverage:.4%}" if coverage is not None else "not available")
    )
    print(
        "Ground-truth coverage (matched eligible parsed blocks / total "
        "ground-truth labels): "
        + (
            f"{ground_truth_coverage:.4%}"
            if ground_truth_coverage is not None
            else "not available"
        )
    )
    print(
        "WARNING: Full-dataset metrics are diagnostic, not independent "
        "generalization results; the dataset may contain training examples."
    )
    print(f"Accuracy: {accuracy:.4f}" if accuracy is not None else "Accuracy: not available")
    print(
        f"Precision: {precision:.4f}"
        if precision is not None
        else "Precision: not available"
    )
    print(
        f"Recall: {recall:.4f}"
        if recall is not None
        else "Recall: not available"
    )
    print(
        f"F1-score: {f1_score:.4f}"
        if f1_score is not None
        else "F1-score: not available"
    )
    print(
        "Confusion matrix (rows actual, columns predicted; Normal, Anomaly): "
        f"[[{tn}, {fp}], [{fn}, {tp}]]"
    )


def main() -> None:
    args = _parse_args()
    if not args.log.is_file():
        raise FileNotFoundError(f"HDFS log not found: {args.log}")
    if not args.templates.is_file():
        raise FileNotFoundError(f"HDFS templates not found: {args.templates}")
    templates = load_hdfs_event_templates(args.templates)
    model = _load_model()

    with tempfile.TemporaryDirectory(prefix="hdfs-validation-") as temp_dir:
        database_path = Path(temp_dir) / "validation.sqlite3"
        connection = sqlite3.connect(database_path)
        try:
            _create_tables(connection)
            update_columns = ", ".join(
                f"{name} = block_features.{name} + excluded.{name}"
                for name in MODEL_FEATURE_NAMES
            )
            placeholders = ", ".join(
                "?" for _ in range(len(MODEL_FEATURE_NAMES) + 1)
            )
            insert_sql = (
                "INSERT INTO block_features "
                f"(block_id, {', '.join(MODEL_FEATURE_NAMES)}) "
                f"VALUES ({placeholders}) "
                f"ON CONFLICT(block_id) DO UPDATE SET {update_columns}"
            )
            labels_loaded = _load_labels(connection, args.labels)

            lines_read = 0
            lines_since_commit = 0
            unmatched_lines = 0
            parse_issues = Counter()
            chunk = []
            with args.log.open(encoding="utf-8-sig") as log_file:
                for line in log_file:
                    lines_read += 1
                    chunk.append(line)
                    if len(chunk) >= args.batch_size:
                        chunk_line_count = len(chunk)
                        unmatched, issues = _store_chunk_features(
                            connection,
                            chunk,
                            templates,
                            insert_sql,
                        )
                        unmatched_lines += unmatched
                        parse_issues.update(issues)
                        chunk.clear()
                        lines_since_commit += chunk_line_count
                        if lines_since_commit >= FEATURE_COMMIT_LINE_INTERVAL:
                            connection.commit()
                            lines_since_commit = 0
                if chunk:
                    unmatched, issues = _store_chunk_features(
                        connection,
                        chunk,
                        templates,
                        insert_sql,
                    )
                    unmatched_lines += unmatched
                    parse_issues.update(issues)
            connection.commit()

            total_blocks = connection.execute(
                "SELECT COUNT(*) FROM block_features"
            ).fetchone()[0]
            excluded_blocks = _count_zero_feature_blocks(connection)
            totals = _validate_predictions(connection, model, args.batch_size)
            zero_features = " + ".join(MODEL_FEATURE_NAMES)
            unmatched_label_rows = connection.execute(
                f"""
                SELECT COUNT(*)
                FROM labels
                LEFT JOIN block_features AS blocks
                    ON blocks.block_id = labels.block_id
                WHERE blocks.block_id IS NULL OR ({zero_features}) = 0
                """
            ).fetchone()[0]
            _print_report(
                lines_read,
                unmatched_lines,
                parse_issues,
                total_blocks,
                excluded_blocks,
                labels_loaded,
                unmatched_label_rows,
                totals,
            )
        finally:
            connection.close()


if __name__ == "__main__":
    main()
