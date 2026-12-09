from typing import Any
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from ai_engine.hdfs_detector import predict_hdfs_block
from ai_engine.hdfs_event_analysis import analyze_hdfs_incidents
from ai_engine.hdfs_log_parser import (
    HDFSBlockFeatures,
    HDFSParseResult,
    extract_block_features,
    parse_hdfs_log_lines,
)
from ai_engine.hdfs_supporting_detector import (
    MINIMUM_BLOCKS_FOR_ISOLATION_FOREST,
    predict_hdfs_isolation_forest,
)

router = APIRouter(prefix="/hdfs", tags=["HDFS"])
MAX_HDFS_UPLOAD_SIZE_BYTES = 2 * 1024 * 1024
MAX_HDFS_UPLOAD_LINES = 20_000
MAX_PARSE_ERROR_LINE_LENGTH = 240


class HDFSPredictionRequest(BaseModel):
    features: dict[str, Any]

    class Config:
        extra = "forbid"


@router.post("/predict")
def predict_hdfs(request: HDFSPredictionRequest) -> dict:
    """Predict whether one HDFS event-count pattern is normal or anomalous."""
    try:
        return predict_hdfs_block(request.features)
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _serialize_event(event) -> dict:
    return {
        "line_number": event.line_number,
        "timestamp": event.timestamp.isoformat() if event.timestamp else None,
        "event_id": event.event_id,
        "candidate_event_ids": list(event.candidate_event_ids),
        "block_id": event.block_id,
        "issue": event.issue,
    }


def _build_parse_errors(parsed: HDFSParseResult) -> list[dict]:
    errors = [
        {
            "line_number": line_number,
            "code": "unmatched_event_template",
            "message": "No HDFS event template matched this line.",
            "line": line[:MAX_PARSE_ERROR_LINE_LENGTH],
            "truncated": len(line) > MAX_PARSE_ERROR_LINE_LENGTH,
        }
        for line_number, line in parsed.unmatched_lines
    ]
    for event in parsed.events:
        if event.timestamp is None:
            errors.append({
                "line_number": event.line_number,
                "code": "unparsed_timestamp",
                "message": (
                    "No supported timestamp was parsed; the event can still "
                    "contribute to its block feature counts."
                ),
                "line": event.raw_line[:MAX_PARSE_ERROR_LINE_LENGTH],
                "truncated": (
                    len(event.raw_line) > MAX_PARSE_ERROR_LINE_LENGTH
                ),
            })
        if event.issue is None:
            continue
        issue_messages = {
            "ambiguous_event_template": (
                "More than one HDFS event template matched this line."
            ),
            "ambiguous_block_id": (
                "More than one block ID was found; this event was not assigned "
                "to a block."
            ),
            "missing_block_id": (
                "No block ID was found; this event was not assigned to a block."
            ),
        }
        errors.append({
            "line_number": event.line_number,
            "code": event.issue,
            "message": issue_messages[event.issue],
            "line": event.raw_line[:MAX_PARSE_ERROR_LINE_LENGTH],
            "truncated": len(event.raw_line) > MAX_PARSE_ERROR_LINE_LENGTH,
            "candidate_event_ids": list(event.candidate_event_ids),
        })
    return sorted(errors, key=lambda error: error["line_number"])


def _serialize_block(
    block: HDFSBlockFeatures,
    isolation_forest_anomaly: bool | None,
) -> dict:
    random_forest_prediction = None
    if block.model_eligible:
        random_forest_prediction = predict_hdfs_block(block.features)["prediction"]

    if isolation_forest_anomaly is None:
        isolation_forest_prediction = None
    else:
        isolation_forest_prediction = (
            "Anomaly" if isolation_forest_anomaly else "Normal"
        )

    if random_forest_prediction is None or isolation_forest_prediction is None:
        agreement = "Unavailable"
    elif random_forest_prediction == isolation_forest_prediction:
        agreement = "Agree"
    else:
        agreement = "Disagree"

    return {
        "block_id": block.block_id,
        "event_count": len(block.events),
        "feature_counts": block.features,
        "excluded_event_ids": list(block.excluded_event_ids),
        "model_eligible": block.model_eligible,
        "random_forest_prediction": random_forest_prediction,
        "isolation_forest_prediction": isolation_forest_prediction,
        "model_agreement": agreement,
        "events": [_serialize_event(event) for event in block.events],
    }


@router.post("/analyze-file")
async def analyze_hdfs_file(file: UploadFile = File(...)) -> dict:
    """Parse an uploaded HDFS log and classify its block event-count vectors."""
    filename = file.filename or ""
    extension = Path(filename.replace("\\", "/")).suffix.lower()
    if extension not in {".log", ".txt"}:
        await file.close()
        raise HTTPException(
            status_code=415,
            detail="Only .log and .txt HDFS files are supported",
        )

    try:
        if (
            file.size is not None
            and file.size > MAX_HDFS_UPLOAD_SIZE_BYTES
        ):
            raise HTTPException(status_code=413, detail="File exceeds 2 MiB limit")
        contents = await file.read(MAX_HDFS_UPLOAD_SIZE_BYTES + 1)
    finally:
        await file.close()

    if len(contents) > MAX_HDFS_UPLOAD_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 2 MiB limit")
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    try:
        text = contents.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HTTPException(
            status_code=400,
            detail="HDFS file must contain UTF-8 text",
        ) from error

    lines = text.splitlines()
    if len(lines) > MAX_HDFS_UPLOAD_LINES:
        raise HTTPException(
            status_code=413,
            detail="File exceeds 20,000 line limit",
        )
    if not any(line.strip() for line in lines):
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    try:
        parsed = parse_hdfs_log_lines(lines)
    except (OSError, ValueError) as error:
        raise HTTPException(
            status_code=500,
            detail="HDFS event templates could not be loaded",
        ) from error

    if not parsed.events:
        raise HTTPException(
            status_code=422,
            detail="No lines matched the configured HDFS event templates",
        )

    eligible_blocks = tuple(
        block
        for block in extract_block_features(parsed)
        if block.model_eligible
    )
    all_blocks = extract_block_features(parsed)
    isolation_predictions = predict_hdfs_isolation_forest(eligible_blocks)
    isolation_by_block = {
        block.block_id: prediction
        for block, prediction in zip(eligible_blocks, isolation_predictions)
    }

    serialized_blocks = [
        _serialize_block(
            block,
            isolation_by_block.get(block.block_id),
        )
        for block in all_blocks
    ]
    incidents = analyze_hdfs_incidents(serialized_blocks)
    eligible_results = [
        block for block in serialized_blocks if block["model_eligible"]
    ]
    normal_blocks = sum(
        block["random_forest_prediction"] == "Normal"
        for block in eligible_results
    )
    anomaly_blocks = sum(
        block["random_forest_prediction"] == "Anomaly"
        for block in eligible_results
    )
    isolation_normal_blocks = sum(
        block["isolation_forest_prediction"] == "Normal"
        for block in eligible_results
    )
    isolation_anomaly_blocks = sum(
        block["isolation_forest_prediction"] == "Anomaly"
        for block in eligible_results
    )

    return {
        "filename": Path(filename.replace("\\", "/")).name,
        "total_lines": len(lines),
        "parsed_events": len(parsed.events),
        "unmatched_lines": len(parsed.unmatched_lines),
        "total_blocks": len(serialized_blocks),
        "model_eligible_blocks": len(eligible_results),
        "normal_blocks": normal_blocks,
        "anomaly_blocks": anomaly_blocks,
        "isolation_forest_normal_blocks": isolation_normal_blocks,
        "isolation_forest_anomaly_blocks": isolation_anomaly_blocks,
        "isolation_forest_status": (
            "available"
            if len(eligible_blocks) >= MINIMUM_BLOCKS_FOR_ISOLATION_FOREST
            else (
                f"unavailable: requires at least "
                f"{MINIMUM_BLOCKS_FOR_ISOLATION_FOREST} eligible blocks"
            )
        ),
        "random_forest_model": "HDFS Random Forest",
        "supporting_model": "Per-upload HDFS Isolation Forest",
        "incidents": incidents,
        "parsing_errors": _build_parse_errors(parsed),
        "blocks": serialized_blocks,
    }
