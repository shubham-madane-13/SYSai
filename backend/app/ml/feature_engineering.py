"""
ml/feature_engineering.py – Pure functions that turn raw telemetry rows into
fixed-shape numeric feature vectors for the Phase 4 ML layer.

Mirrors the existing statistics/diagnosis modules' style: no DB access, no
side effects, only transformations on data the caller already fetched.
Reuses app.statistics.engine for the actual math and app.diagnosis.attribution's
process-aggregation helpers, rather than reimplementing either.
"""

import datetime
from typing import Optional

from app.statistics.engine import (
    MIN_SAMPLES,
    compute_mean,
    compute_std,
    compute_percentiles,
    compute_trend_slope,
)
from app.diagnosis.attribution import _aggregate_by_pid, _is_monitor_snapshot, _CPU_COUNT

# The 6 metrics services/pipeline.py already tracks in its own rolling history –
# kept identical so the ML layer and the existing statistical layer agree on
# "what a system sample is."
SYSTEM_METRIC_KEYS = (
    "cpu_percent",
    "ram_percent",
    "disk_read_bytes",
    "disk_write_bytes",
    "network_sent_bytes",
    "network_recv_bytes",
)

# A window needs at least as many samples as the existing statistics engine
# requires for a baseline (MIN_SAMPLES=10), so compute_mean/std/percentiles/
# trend_slope behave normally instead of silently returning None inside a
# window that's nominally "full."
WINDOW_SIZE_SAMPLES = MIN_SAMPLES


def _metric_stats(values: list) -> dict:
    """mean/std/trend/p95/min/max/latest for one metric's values — shared by
    both the historical (DB-row) and live (rolling-deque) feature builders so
    the two stay numerically identical in how they summarize a metric."""
    clean = [v for v in values if v is not None]
    return {
        "mean": compute_mean(values),
        "std": compute_std(values) or 0.0,
        "trend": compute_trend_slope(values),
        "p95": compute_percentiles(values)["p95"],
        "min": min(clean) if clean else None,
        "max": max(clean) if clean else None,
        "latest": clean[-1] if clean else None,
    }


def _ram_growth_rate(ram_values: list, duration_seconds: float) -> float:
    clean = [v for v in ram_values if v is not None]
    if len(clean) >= 2 and duration_seconds > 0:
        duration_minutes = duration_seconds / 60.0
        return (clean[-1] - clean[0]) / duration_minutes
    return 0.0


def build_system_window_features(window_rows: list[dict]) -> Optional[dict]:
    """
    Summarize one window of consecutive system_metric rows (as fetched from
    SQLite, each with its own real timestamp) into a single feature dict.
    Returns None if the window has fewer than MIN_SAMPLES rows (mirrors
    statistics.engine.has_enough_data's bar for "meaningful"). Used for
    training, via ml/data_preparation.py.
    """
    if len(window_rows) < MIN_SAMPLES:
        return None

    ordered = sorted(window_rows, key=lambda r: r["timestamp"])
    feats: dict = {
        "window_start": ordered[0]["timestamp"],
        "window_end": ordered[-1]["timestamp"],
        "sample_count": len(ordered),
        "is_demo": int(bool(ordered[-1].get("is_demo"))),
    }

    for metric in SYSTEM_METRIC_KEYS:
        stats = _metric_stats([r.get(metric) for r in ordered])
        for stat_name, stat_value in stats.items():
            feats[f"{metric}_{stat_name}"] = stat_value

    duration_seconds = feats["window_end"] - feats["window_start"]
    feats["ram_growth_rate_pct_per_min"] = _ram_growth_rate(
        [r.get("ram_percent") for r in ordered], duration_seconds
    )
    return feats


def build_live_system_features(
    timestamp: float,
    is_demo: bool,
    history_values: dict[str, list],
    sampling_interval: float = 3.0,
) -> Optional[dict]:
    """
    Same per-metric feature set as build_system_window_features, but computed
    directly from services/pipeline.py's rolling-history deques, which store
    recent values only (no per-sample timestamp). Window duration is therefore
    *approximated* as (sample_count - 1) * sampling_interval rather than taken
    from real timestamps — acceptable for live anomaly scoring, where what
    matters is that live and training feature vectors share the same column
    names/semantics, not perfect timing precision. Used every pipeline tick,
    via services/ml_pipeline.py.
    """
    sample_count = min((len(history_values.get(m, [])) for m in SYSTEM_METRIC_KEYS), default=0)
    if sample_count < MIN_SAMPLES:
        return None

    duration_seconds = (sample_count - 1) * sampling_interval
    feats: dict = {
        "window_start": timestamp - duration_seconds,
        "window_end": timestamp,
        "sample_count": sample_count,
        "is_demo": int(bool(is_demo)),
    }

    for metric in SYSTEM_METRIC_KEYS:
        values = history_values.get(metric, [])[-sample_count:]
        stats = _metric_stats(values)
        for stat_name, stat_value in stats.items():
            feats[f"{metric}_{stat_name}"] = stat_value

    feats["ram_growth_rate_pct_per_min"] = _ram_growth_rate(
        history_values.get("ram_percent", [])[-sample_count:], duration_seconds
    )
    return feats


def build_process_aggregate_features(process_rows: list[dict]) -> dict:
    """
    Summarize the process_snapshot rows that fall inside one window into
    system-wide process features: active process count, total memory,
    and CPU concentration (reusing attribution.py's own windowed-average
    aggregation and its evidence-style "top contributor share" idea instead
    of re-deriving either).
    """
    filtered = [r for r in process_rows if not _is_monitor_snapshot(r)]
    cpu_agg = _aggregate_by_pid(filtered, "cpu_percent")
    mem_agg = _aggregate_by_pid(filtered, "memory_bytes")

    cpu_avgs = [agg["avg"] / _CPU_COUNT for agg in cpu_agg.values()]
    mem_avgs = [agg["avg"] for agg in mem_agg.values()]

    total_cpu = sum(cpu_avgs)
    max_cpu = max(cpu_avgs) if cpu_avgs else 0.0

    return {
        "active_process_count": len(cpu_agg) or len(mem_agg),
        "total_memory_bytes": sum(mem_avgs),
        "mean_process_cpu_percent": round(sum(cpu_avgs) / len(cpu_avgs), 3) if cpu_avgs else 0.0,
        "max_process_cpu_percent": round(max_cpu, 3),
        "top_cpu_contribution_share": round(max_cpu / total_cpu, 3) if total_cpu > 0 else 0.0,
    }


def extract_time_features(timestamp: float) -> dict:
    """Hour-of-day / day-of-week context — cheap signal for workload-pattern learning."""
    dt = datetime.datetime.fromtimestamp(timestamp)
    return {
        "hour_of_day": dt.hour,
        "day_of_week": dt.weekday(),
        "is_weekend": int(dt.weekday() >= 5),
    }


def build_feature_vector(system_features: dict, process_features: dict, time_features: dict) -> dict:
    """Merge the three feature groups into one flat, ML-ready row."""
    return {**system_features, **process_features, **time_features}


def to_numeric_vector(feature_row: dict, feature_names: list[str]) -> list[float]:
    """Project a feature dict onto a fixed column order, filling gaps with 0.0."""
    return [float(feature_row.get(name) or 0.0) for name in feature_names]
