import pandas as pd
from sklearn.ensemble import IsolationForest

from ai_engine.hdfs_log_parser import HDFSBlockFeatures, MODEL_FEATURE_NAMES


MINIMUM_BLOCKS_FOR_ISOLATION_FOREST = 5


def predict_hdfs_isolation_forest(
    blocks: tuple[HDFSBlockFeatures, ...],
) -> tuple[bool | None, ...]:
    """Return per-block anomaly flags for this upload, or None if too small."""
    if len(blocks) < MINIMUM_BLOCKS_FOR_ISOLATION_FOREST:
        return tuple(None for _ in blocks)

    features = pd.DataFrame(
        [
            [block.features[name] for name in MODEL_FEATURE_NAMES]
            for block in blocks
        ],
        columns=MODEL_FEATURE_NAMES,
    )
    model = IsolationForest(
        contamination=0.1,
        random_state=42,
    )
    predictions = model.fit_predict(features)
    return tuple(bool(prediction == -1) for prediction in predictions)
