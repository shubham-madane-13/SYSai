"""
ml/model_manager.py – Generic save/load/status lifecycle for named ML models,
backed by the ml_model_metadata table + joblib artifact files on disk.

Shared by every Phase 4 model (anomaly_model.py now; threshold_optimizer.py
and prediction_engine.py in later milestones), so they all get the same
load/retrain/failure-recovery behavior instead of each inventing their own.
"""

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

import joblib

from app.database import get_connection

logger = logging.getLogger("systemos.ml.model_manager")

ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"


def _artifact_path(name: str, version: str) -> Path:
    safe_name = name.replace("/", "_")
    return ARTIFACT_DIR / f"{safe_name}_{version}.joblib"


def get_model_metadata(name: str) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM ml_model_metadata WHERE model_name = ?", (name,)
    ).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["feature_list"] = json.loads(d.pop("feature_list_json") or "[]")
    d["extra"] = json.loads(d.pop("extra_json") or "{}")
    return d


def list_model_metadata() -> list[dict]:
    conn = get_connection()
    rows = conn.execute("SELECT model_name FROM ml_model_metadata ORDER BY model_name").fetchall()
    return [get_model_metadata(r["model_name"]) for r in rows]


def save_model(
    name: str,
    model: Any,
    version: str,
    algorithm: str,
    training_sample_count: int,
    feature_names: list[str],
    extra: Optional[dict] = None,
) -> dict:
    """
    Persist a trained model. The new artifact is written and committed to the
    DB *before* any previous artifact for this model name is deleted, so a
    failure partway through never leaves the system without a working model
    (Phase 4 Decision 8: "preserve the last working model if retraining fails").
    """
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    new_path = _artifact_path(name, version)
    joblib.dump(model, new_path)

    previous = get_model_metadata(name)

    conn = get_connection()
    conn.execute(
        """INSERT OR REPLACE INTO ml_model_metadata
           (model_name, version, algorithm, trained_at, training_sample_count,
            feature_list_json, status, artifact_path, extra_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            name,
            version,
            algorithm,
            time.time(),
            training_sample_count,
            json.dumps(feature_names),
            "active",
            str(new_path),
            json.dumps(extra or {}),
        ),
    )
    conn.commit()

    if previous and previous.get("artifact_path") and previous["artifact_path"] != str(new_path):
        try:
            Path(previous["artifact_path"]).unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Could not remove superseded model artifact for '%s': %s", name, e)

    return get_model_metadata(name)


def load_model(name: str) -> Optional[Any]:
    """Load a model's artifact, or None if it's missing/unhealthy/unreadable.
    Never raises – callers treat "ML unavailable" as a normal, expected state."""
    metadata = get_model_metadata(name)
    if metadata is None or metadata.get("status") != "active":
        return None

    path = metadata.get("artifact_path")
    if not path or not Path(path).exists():
        mark_model_status(name, "failed", "artifact file missing")
        return None

    try:
        return joblib.load(path)
    except Exception as e:
        mark_model_status(name, "failed", f"load error: {e}")
        return None


def mark_model_status(name: str, status: str, note: str = "") -> None:
    conn = get_connection()
    conn.execute("UPDATE ml_model_metadata SET status = ? WHERE model_name = ?", (status, name))
    conn.commit()
    if note:
        logger.warning("Model '%s' marked %s: %s", name, status, note)
