"""
ml/data_preparation.py – Retrieves telemetry from SQLite, segments it into
fixed-size windows, and turns each window into a feature row via
ml/feature_engineering.py.

This is the one place that queries process_snapshot/system_metric/
diagnosis_event for ML purposes, so training and inference always see the
same windowing/exclusion logic. Nothing here writes to the database or
trains a model – that's Milestone 2+.
"""

from typing import Optional

from app.database import get_connection
from app.diagnosis.attribution import _is_monitor_snapshot
from app.ml.feature_engineering import (
    WINDOW_SIZE_SAMPLES,
    build_feature_vector,
    build_process_aggregate_features,
    build_system_window_features,
    extract_time_features,
    to_numeric_vector,
)

# Below this many usable windows, a model trained on the data would mostly be
# memorizing noise rather than learning a real baseline – callers should
# treat the subsystem as still "calibrating" (Phase 4 Decision: no pretending
# a model is trained when there isn't enough data).
MIN_TRAINING_WINDOWS = 50

# How far back a training run looks by default. system_metric is not pruned
# (only process_snapshot is), so a day of history is normally available.
DEFAULT_TRAINING_LOOKBACK_SECONDS = 24 * 3600


def fetch_system_metric_range(start: float, end: float, include_demo: bool = False) -> list[dict]:
    conn = get_connection()
    if include_demo:
        rows = conn.execute(
            "SELECT * FROM system_metric WHERE timestamp BETWEEN ? AND ? ORDER BY timestamp",
            (start, end),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM system_metric WHERE timestamp BETWEEN ? AND ? AND is_demo = 0 ORDER BY timestamp",
            (start, end),
        ).fetchall()
    return [dict(r) for r in rows]


def fetch_process_snapshot_range(start: float, end: float, include_demo: bool = False) -> list[dict]:
    conn = get_connection()
    if include_demo:
        rows = conn.execute(
            "SELECT * FROM process_snapshot WHERE timestamp BETWEEN ? AND ? ORDER BY timestamp",
            (start, end),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM process_snapshot WHERE timestamp BETWEEN ? AND ? AND is_demo = 0 ORDER BY timestamp",
            (start, end),
        ).fetchall()
    dict_rows = [dict(r) for r in rows]
    return [r for r in dict_rows if not _is_monitor_snapshot(r)]


def fetch_known_anomaly_intervals(start: float, end: float, include_demo: bool = False) -> list[tuple[float, float]]:
    """
    Known-bad time ranges from diagnosis_event, so training can exclude them
    from the "normal behavior" baseline (an open-ended event's end is clamped
    to `end` since we can't know its real resolution time from this query).
    """
    conn = get_connection()
    if include_demo:
        rows = conn.execute(
            "SELECT start_time, end_time FROM diagnosis_event WHERE start_time <= ? AND (end_time IS NULL OR end_time >= ?)",
            (end, start),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT start_time, end_time FROM diagnosis_event "
            "WHERE is_demo = 0 AND start_time <= ? AND (end_time IS NULL OR end_time >= ?)",
            (end, start),
        ).fetchall()

    intervals = []
    for row in rows:
        interval_start = row["start_time"]
        interval_end = row["end_time"] if row["end_time"] is not None else end
        intervals.append((interval_start, interval_end))
    return intervals


def _intervals_overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> bool:
    return a_start <= b_end and b_start <= a_end


def segment_rows_into_windows(rows: list[dict], window_size: int = WINDOW_SIZE_SAMPLES) -> list[list[dict]]:
    """Non-overlapping, consecutive windows in timestamp order. A short trailing
    window is still returned; build_system_window_features() will reject it if
    it's below the minimum sample count."""
    ordered = sorted(rows, key=lambda r: r["timestamp"])
    return [ordered[i:i + window_size] for i in range(0, len(ordered), window_size)]


def prepare_training_dataset(
    start: float,
    end: float,
    window_size: int = WINDOW_SIZE_SAMPLES,
    exclude_known_anomalies: bool = True,
    include_demo: bool = False,
) -> dict:
    """
    End-to-end: fetch telemetry in [start, end], window it, build one feature
    row per window, and (by default) drop windows that overlap a known
    diagnosis_event so an unsupervised model trains on normal-behavior-
    dominated data rather than a mix that includes already-known incidents.
    """
    sys_rows = fetch_system_metric_range(start, end, include_demo)
    proc_rows = fetch_process_snapshot_range(start, end, include_demo)
    anomaly_intervals = fetch_known_anomaly_intervals(start, end, include_demo) if exclude_known_anomalies else []

    sys_windows = segment_rows_into_windows(sys_rows, window_size)
    proc_rows_sorted = sorted(proc_rows, key=lambda r: r["timestamp"])

    feature_rows: list[dict] = []
    timestamps: list[float] = []
    excluded_count = 0
    skipped_insufficient = 0

    for window in sys_windows:
        sys_feats = build_system_window_features(window)
        if sys_feats is None:
            skipped_insufficient += 1
            continue

        w_start, w_end = sys_feats["window_start"], sys_feats["window_end"]

        if exclude_known_anomalies and any(
            _intervals_overlap(w_start, w_end, a_start, a_end) for a_start, a_end in anomaly_intervals
        ):
            excluded_count += 1
            continue

        # process_snapshot shares one timestamp with system_metric per sample
        # (telemetry.py's collect_once), so membership-by-timestamp is exact.
        window_proc_rows = [r for r in proc_rows_sorted if w_start <= r["timestamp"] <= w_end]
        proc_feats = build_process_aggregate_features(window_proc_rows)
        time_feats = extract_time_features(w_end)

        feature_rows.append(build_feature_vector(sys_feats, proc_feats, time_feats))
        timestamps.append(w_end)

    return {
        "features": feature_rows,
        "timestamps": timestamps,
        "window_size": window_size,
        "total_windows_considered": len(sys_windows),
        "windows_used": len(feature_rows),
        "windows_excluded_as_anomalous": excluded_count,
        "windows_skipped_insufficient_data": skipped_insufficient,
    }


def has_sufficient_training_data(dataset: dict, min_windows: int = MIN_TRAINING_WINDOWS) -> bool:
    return dataset["windows_used"] >= min_windows


def feature_matrix(dataset: dict, feature_names: Optional[list[str]] = None) -> tuple[list[list[float]], list[str]]:
    """
    Project the dataset's feature dicts onto a fixed-column numeric matrix,
    ready for scikit-learn. Column order is explicit and reusable so a model
    scored later on fresh data lines up with the columns it was trained on.
    """
    if not dataset["features"]:
        return [], feature_names or []
    names = feature_names or sorted(dataset["features"][0].keys())
    matrix = [to_numeric_vector(row, names) for row in dataset["features"]]
    return matrix, names
