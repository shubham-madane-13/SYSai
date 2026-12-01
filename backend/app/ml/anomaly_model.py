"""
ml/anomaly_model.py – Isolation Forest unsupervised anomaly detection.

Trains on historical feature windows (ml/data_preparation.py), scores new
feature vectors continuously (via services/ml_pipeline.py), and explains a
score through per-feature z-scores against the training distribution –
Isolation Forest has no native per-sample feature importance, so this is an
interpretable supporting statistic, not a causal explanation from the tree
ensemble itself (Phase 4 Decision 5).
"""

import math
import time
from typing import Optional

try:
    import numpy as np
    from sklearn.ensemble import IsolationForest
    _ML_AVAILABLE = True
except (ImportError, OSError):
    np = None  # type: ignore
    IsolationForest = None  # type: ignore
    _ML_AVAILABLE = False

from app.ml import model_manager
from app.ml.data_preparation import (
    MIN_TRAINING_WINDOWS,
    feature_matrix,
    has_sufficient_training_data,
    prepare_training_dataset,
)
from app.ml.feature_engineering import to_numeric_vector

MODEL_NAME = "isolation_forest_system"
ALGORITHM = "IsolationForest"


def train(
    start: float,
    end: float,
    n_estimators: int = 100,
    contamination: str = "auto",
    random_state: int = 42,
) -> dict:
    """
    Train (or retrain) the system-level anomaly model on [start, end]. Returns
    a status dict rather than raising, so a caller (e.g. a /ml/retrain
    endpoint) can report "still calibrating" instead of crashing when there
    isn't enough history yet.
    """
    dataset = prepare_training_dataset(start, end, exclude_known_anomalies=True)
    if not has_sufficient_training_data(dataset):
        return {
            "status": "insufficient_data",
            "windows_used": dataset["windows_used"],
            "required": MIN_TRAINING_WINDOWS,
        }

    matrix, feature_names = feature_matrix(dataset)
    columns = np.array(matrix)
    col_means = columns.mean(axis=0)
    col_stds = columns.std(axis=0)
    col_stds[col_stds == 0] = 1e-9

    model = IsolationForest(n_estimators=n_estimators, contamination=contamination, random_state=random_state)
    model.fit(matrix)

    version = str(int(time.time()))
    metadata = model_manager.save_model(
        name=MODEL_NAME,
        model=model,
        version=version,
        algorithm=ALGORITHM,
        training_sample_count=dataset["windows_used"],
        feature_names=feature_names,
        extra={
            "feature_means": {name: float(col_means[i]) for i, name in enumerate(feature_names)},
            "feature_stds": {name: float(col_stds[i]) for i, name in enumerate(feature_names)},
        },
    )
    return {
        "status": "trained",
        "version": version,
        "windows_used": dataset["windows_used"],
        "windows_excluded_as_anomalous": dataset["windows_excluded_as_anomalous"],
        "feature_count": len(feature_names),
        "model_name": metadata["model_name"],
    }


def score(feature_row: dict) -> Optional[dict]:
    """
    Score one feature vector. Returns None if the model isn't trained/
    available yet (caller treats that as "ML not ready," not an error).
    """
    model = model_manager.load_model(MODEL_NAME)
    if model is None:
        return None
    metadata = model_manager.get_model_metadata(MODEL_NAME)
    if metadata is None:
        return None

    feature_names = metadata["feature_list"]
    vector = to_numeric_vector(feature_row, feature_names)

    raw_score = float(model.score_samples([vector])[0])  # higher = more normal
    is_anomaly = bool(model.predict([vector])[0] == -1)
    # Logistic squashing into a 0..1 display value that stays strictly
    # monotonic in raw_score (never hard-clips, so relative ordering between
    # samples is always preserved) - NOT a calibrated probability (Phase 4
    # Decision 5 / spec: never present as calibrated unless it genuinely has
    # been). The steepness constant is tuned to score_samples' typical
    # small range, not fitted/calibrated against labeled data.
    anomaly_score = float(1.0 / (1.0 + math.exp(raw_score * 10.0)))

    return {
        "anomaly_score": round(anomaly_score, 4),
        "is_anomaly": is_anomaly,
        "raw_score": raw_score,
        "contributing_features": _top_contributing_features(feature_row, metadata),
        "model_version": metadata["version"],
    }


def _top_contributing_features(feature_row: dict, metadata: dict, top_n: int = 5) -> list[dict]:
    means = metadata.get("extra", {}).get("feature_means", {})
    stds = metadata.get("extra", {}).get("feature_stds", {})

    scored = []
    for name in metadata["feature_list"]:
        value = feature_row.get(name)
        if value is None or name not in means:
            continue
        z = (float(value) - means[name]) / (stds.get(name) or 1e-9)
        scored.append({"feature": name, "value": round(float(value), 3), "z_score": round(z, 3)})

    scored.sort(key=lambda d: abs(d["z_score"]), reverse=True)
    return scored[:top_n]
