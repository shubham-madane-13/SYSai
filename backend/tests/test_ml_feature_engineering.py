"""
tests/test_ml_feature_engineering.py - Unit tests for app.ml.feature_engineering.
Pure functions, no database involved.
"""

import datetime

from app.ml.feature_engineering import (
    WINDOW_SIZE_SAMPLES,
    build_feature_vector,
    build_process_aggregate_features,
    build_system_window_features,
    extract_time_features,
    to_numeric_vector,
)


def _system_row(ts, cpu, ram, is_demo=0):
    return {
        "timestamp": ts,
        "is_demo": is_demo,
        "cpu_percent": cpu,
        "ram_percent": ram,
        "disk_read_bytes": 1000.0,
        "disk_write_bytes": 500.0,
        "network_sent_bytes": 200.0,
        "network_recv_bytes": 300.0,
    }


def test_build_system_window_features_insufficient_samples():
    rows = [_system_row(i, 10.0, 40.0) for i in range(WINDOW_SIZE_SAMPLES - 1)]
    assert build_system_window_features(rows) is None


def test_build_system_window_features_basic():
    rows = [_system_row(float(i), 10.0 + i, 40.0 + i) for i in range(WINDOW_SIZE_SAMPLES)]
    feats = build_system_window_features(rows)
    assert feats is not None
    assert feats["window_start"] == 0.0
    assert feats["window_end"] == float(WINDOW_SIZE_SAMPLES - 1)
    assert feats["sample_count"] == WINDOW_SIZE_SAMPLES
    assert feats["is_demo"] == 0
    # cpu_percent rises 10..19 -> mean 14.5, rising trend
    assert feats["cpu_percent_mean"] == 14.5
    assert feats["cpu_percent_trend"] > 0
    assert feats["cpu_percent_min"] == 10.0
    assert feats["cpu_percent_max"] == 19.0
    # ram rises by (WINDOW_SIZE_SAMPLES - 1) points over (WINDOW_SIZE_SAMPLES - 1) seconds
    duration_minutes = (WINDOW_SIZE_SAMPLES - 1) / 60.0
    expected_growth = (WINDOW_SIZE_SAMPLES - 1) / duration_minutes
    assert feats["ram_growth_rate_pct_per_min"] == expected_growth


def test_build_system_window_features_unordered_input_is_sorted():
    rows = [_system_row(float(i), 10.0, 40.0) for i in reversed(range(WINDOW_SIZE_SAMPLES))]
    feats = build_system_window_features(rows)
    assert feats["window_start"] == 0.0
    assert feats["window_end"] == float(WINDOW_SIZE_SAMPLES - 1)


def test_build_system_window_features_flags_demo_window():
    rows = [_system_row(float(i), 10.0, 40.0, is_demo=1) for i in range(WINDOW_SIZE_SAMPLES)]
    feats = build_system_window_features(rows)
    assert feats["is_demo"] == 1


def _process_row(pid, ts, cpu, mem_bytes, application_id="app-1", display_name="App One", create_time=0.0):
    return {
        "pid": pid,
        "timestamp": ts,
        "name": "app.exe",
        "display_name": display_name,
        "application_id": application_id,
        "cpu_percent": cpu,
        "memory_bytes": mem_bytes,
        "create_time": create_time,
        "identity_json": None,
    }


def test_build_process_aggregate_features_empty():
    feats = build_process_aggregate_features([])
    assert feats == {
        "active_process_count": 0,
        "total_memory_bytes": 0,
        "mean_process_cpu_percent": 0.0,
        "max_process_cpu_percent": 0.0,
        "top_cpu_contribution_share": 0.0,
    }


def test_build_process_aggregate_features_two_processes():
    rows = [
        _process_row(10, 0.0, 20.0, 100_000_000, application_id="app-a"),
        _process_row(10, 1.0, 20.0, 100_000_000, application_id="app-a"),
        _process_row(20, 0.0, 5.0, 50_000_000, application_id="app-b"),
        _process_row(20, 1.0, 5.0, 50_000_000, application_id="app-b"),
    ]
    feats = build_process_aggregate_features(rows)
    assert feats["active_process_count"] == 2
    assert feats["total_memory_bytes"] == 150_000_000
    assert feats["max_process_cpu_percent"] > feats["mean_process_cpu_percent"] or \
        feats["max_process_cpu_percent"] == feats["mean_process_cpu_percent"]
    assert 0.0 < feats["top_cpu_contribution_share"] <= 1.0


def test_build_process_aggregate_features_excludes_monitor_process():
    rows = [
        _process_row(10, 0.0, 20.0, 100_000_000, application_id="systemos-monitor"),
        _process_row(20, 0.0, 5.0, 50_000_000, application_id="app-b"),
    ]
    feats = build_process_aggregate_features(rows)
    # Only the non-monitor process should be counted.
    assert feats["active_process_count"] == 1
    assert feats["total_memory_bytes"] == 50_000_000


def test_extract_time_features_known_saturday_morning():
    dt = datetime.datetime(2024, 1, 6, 10, 30, 0)  # a Saturday
    feats = extract_time_features(dt.timestamp())
    assert feats["hour_of_day"] == 10
    assert feats["day_of_week"] == 5
    assert feats["is_weekend"] == 1


def test_extract_time_features_known_weekday():
    dt = datetime.datetime(2024, 1, 3, 9, 0, 0)  # a Wednesday
    feats = extract_time_features(dt.timestamp())
    assert feats["day_of_week"] == 2
    assert feats["is_weekend"] == 0


def test_build_feature_vector_merges_all_groups():
    vector = build_feature_vector({"a": 1}, {"b": 2}, {"c": 3})
    assert vector == {"a": 1, "b": 2, "c": 3}


def test_to_numeric_vector_fills_missing_and_none_with_zero():
    row = {"a": 1.5, "b": None}
    result = to_numeric_vector(row, ["a", "b", "c"])
    assert result == [1.5, 0.0, 0.0]
