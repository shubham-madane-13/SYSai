"""
services/ml_pipeline.py – Continuous ML scoring, called once per collector
tick from services/pipeline.py. Mirrors pipeline.py's own structure (pure
orchestration, persistence via app.database) but is wrapped by the caller in
a try/except: a failure here must never affect Rules A-E or the collector
(Phase 4 Decision 8).

Training is NOT triggered from here - it's comparatively expensive and must
run at most once at a time, on demand (see anomaly_model.train(), wired to
POST /ml/retrain in a later milestone). This module only scores against
whatever model is currently loaded, which is cheap.
"""

import json
import logging
import time
from collections import deque
from typing import Optional

from app.database import get_connection, get_setting
from app.diagnosis import process_analyzer
from app.ml import anomaly_model, intelligence_fusion, ml_settings, recommendation_engine
from app.ml.feature_engineering import (
    build_feature_vector,
    build_live_system_features,
    build_process_aggregate_features,
    extract_time_features,
)

logger = logging.getLogger("systemos.ml_pipeline")

# How often the whole-machine review scan runs. Scoring every application on
# every 3-second tick would be wasteful on the very machine SYSTEMOS is meant
# to be looking after, but running only when someone opens the dashboard would
# mean nothing is ever noticed in the background. Once a minute is the
# compromise.
RECOMMENDATION_INTERVAL_SECONDS = 60.0

# The review scan profiles more processes than the dashboard's default pass:
# it runs on a slow cadence, and "check the whole PC" means more than the
# busiest 120 processes.
REVIEW_SCAN_MAX_PROFILES = 600

_last_recommendation_run = 0.0


def _severity_from_score(score: float) -> str:
    if score >= 0.75:
        return "HIGH"
    if score >= 0.5:
        return "MEDIUM"
    return "LOW"


def _store_ml_anomaly(timestamp: float, is_demo: bool, result: dict, fusion: dict) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO ml_anomaly
           (timestamp, is_demo, anomaly_score, severity, contributing_features_json,
            resource, pid, model_version, fused_with_event_id, fused_severity,
            corroborating_sources_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            timestamp,
            1 if is_demo else 0,
            result["anomaly_score"],
            _severity_from_score(result["anomaly_score"]),
            json.dumps(result["contributing_features"]),
            "system",
            None,
            result["model_version"],
            fusion.get("fused_with_event_id"),
            fusion.get("fused_severity"),
            json.dumps(fusion.get("corroborating_sources", [])),
        ),
    )
    conn.commit()
    return cur.lastrowid


def refresh_application_recommendations(
    now: Optional[float] = None,
    is_demo: bool = False,
    force: bool = False,
) -> Optional[list[dict]]:
    """
    Score every application on the machine and persist/refresh review
    recommendations.

    Called from the collector tick but throttled to
    RECOMMENDATION_INTERVAL_SECONDS, so the scan happens continuously in the
    background without running on every sample. Returns the recommendations
    surfaced this pass, or None when the pass was skipped.

    Demo telemetry never produces recommendations: a suggestion to close a
    real application must only ever come from real observations.
    """
    global _last_recommendation_run

    if is_demo:
        return None
    if not ml_settings.is_ml_enabled():
        return None

    now = now if now is not None else time.time()
    if not force and (now - _last_recommendation_run) < RECOMMENDATION_INTERVAL_SECONDS:
        return None
    _last_recommendation_run = now

    analysis = process_analyzer.analyze_processes(
        limit=REVIEW_SCAN_MAX_PROFILES, max_profiles=REVIEW_SCAN_MAX_PROFILES
    )
    surfaced = recommendation_engine.generate_application_recommendations(
        analysis.get("processes", []), now=now
    )
    if surfaced:
        logger.info("[ML] Review scan surfaced %d application suggestion(s)", len(surfaced))
    return surfaced


def run_ml_anomaly_detection(
    sys_metric: dict,
    proc_snaps: list[dict],
    history: dict[str, deque],
    is_demo: bool = False,
    statistical_context: Optional[dict] = None,
) -> Optional[dict]:
    """
    Build this sample's feature vector from the same rolling history
    services/pipeline.py already maintains, score it against the current
    Isolation Forest model, and persist only the anomalous ones (mirroring
    the fix for process_snapshot's old unbounded-growth problem: don't write
    a row for every single sample).

    Returns the score dict, or None if the model isn't trained yet or there
    isn't enough rolling history to build a feature vector yet (both are
    normal "still calibrating" states, not errors).
    """
    # A disabled ML subsystem must leave the Phase 3 pipeline entirely alone.
    if not ml_settings.is_ml_enabled():
        return None

    sampling_interval = float(get_setting("sampling_interval", "3"))
    history_values = {metric: list(dq) for metric, dq in history.items()}

    sys_feats = build_live_system_features(
        sys_metric["timestamp"], is_demo, history_values, sampling_interval
    )
    if sys_feats is None:
        return None

    proc_feats = build_process_aggregate_features(proc_snaps)
    time_feats = extract_time_features(sys_metric["timestamp"])
    vector = build_feature_vector(sys_feats, proc_feats, time_feats)

    result = anomaly_model.score(vector)
    if result is None:
        return None

    # Fuse with this cycle's statistical evidence before deciding how loudly
    # to report anything. An uncorroborated model prediction never escalates.
    fusion = intelligence_fusion.fuse(result, statistical_context)
    result = {**result, "fusion": fusion}

    if result["is_anomaly"]:
        _store_ml_anomaly(sys_metric["timestamp"], is_demo, result, fusion)

    return result
