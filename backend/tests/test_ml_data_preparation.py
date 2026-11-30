"""
tests/test_ml_data_preparation.py - Unit tests for app.ml.data_preparation,
following the same in-memory-sqlite + monkeypatch(get_connection) pattern
used by tests/test_application_lifecycle.py.
"""

import sqlite3

from app.ml import data_preparation


def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE system_metric (
            timestamp REAL NOT NULL,
            is_demo INTEGER NOT NULL DEFAULT 0,
            cpu_percent REAL,
            ram_percent REAL,
            disk_read_bytes REAL,
            disk_write_bytes REAL,
            network_sent_bytes REAL,
            network_recv_bytes REAL
        );
        CREATE TABLE process_snapshot (
            timestamp REAL NOT NULL,
            is_demo INTEGER NOT NULL DEFAULT 0,
            pid INTEGER,
            name TEXT,
            display_name TEXT,
            application_id TEXT,
            cpu_percent REAL,
            memory_bytes REAL,
            create_time REAL,
            identity_json TEXT
        );
        CREATE TABLE diagnosis_event (
            start_time REAL NOT NULL,
            end_time REAL,
            is_demo INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    return conn


def _insert_system_rows(conn, start_ts, count, is_demo=0, cpu=10.0, ram=40.0, step=1.0):
    for i in range(count):
        conn.execute(
            "INSERT INTO system_metric "
            "(timestamp, is_demo, cpu_percent, ram_percent, disk_read_bytes, disk_write_bytes, "
            " network_sent_bytes, network_recv_bytes) VALUES (?, ?, ?, ?, 0, 0, 0, 0)",
            (start_ts + i * step, is_demo, cpu, ram),
        )
    conn.commit()


def test_fetch_system_metric_range_filters_demo_by_default(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)

    _insert_system_rows(conn, 0.0, 2, is_demo=0)
    _insert_system_rows(conn, 100.0, 1, is_demo=1)

    live_only = data_preparation.fetch_system_metric_range(0.0, 200.0, include_demo=False)
    with_demo = data_preparation.fetch_system_metric_range(0.0, 200.0, include_demo=True)

    assert len(live_only) == 2
    assert len(with_demo) == 3
    conn.close()


def test_fetch_process_snapshot_range_excludes_monitor_process(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)

    conn.execute(
        "INSERT INTO process_snapshot (timestamp, is_demo, pid, name, application_id, cpu_percent, memory_bytes, create_time) "
        "VALUES (1, 0, 10, 'uvicorn', 'systemos-monitor', 1.0, 1000, 0)"
    )
    conn.execute(
        "INSERT INTO process_snapshot (timestamp, is_demo, pid, name, application_id, cpu_percent, memory_bytes, create_time) "
        "VALUES (1, 0, 20, 'app.exe', 'app-b', 2.0, 2000, 0)"
    )
    conn.commit()

    rows = data_preparation.fetch_process_snapshot_range(0.0, 10.0)
    assert len(rows) == 1
    assert rows[0]["pid"] == 20
    conn.close()


def test_fetch_known_anomaly_intervals_clamps_open_ended_event(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)

    conn.execute("INSERT INTO diagnosis_event (start_time, end_time, is_demo) VALUES (5, NULL, 0)")
    conn.commit()

    intervals = data_preparation.fetch_known_anomaly_intervals(0.0, 100.0)
    assert intervals == [(5.0, 100.0)]
    conn.close()


def test_segment_rows_into_windows_splits_by_size():
    rows = [{"timestamp": float(i)} for i in range(25)]
    windows = data_preparation.segment_rows_into_windows(rows, window_size=10)
    assert [len(w) for w in windows] == [10, 10, 5]


def test_prepare_training_dataset_excludes_window_overlapping_known_anomaly(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)

    # Two full windows of 10 samples, 1 second apart: [0..9] and [10..19].
    _insert_system_rows(conn, 0.0, 20, is_demo=0, cpu=10.0, ram=40.0, step=1.0)
    # A diagnosis_event that overlaps only the first window.
    conn.execute("INSERT INTO diagnosis_event (start_time, end_time, is_demo) VALUES (0, 3, 0)")
    conn.commit()

    dataset = data_preparation.prepare_training_dataset(0.0, 19.0, window_size=10, exclude_known_anomalies=True)

    assert dataset["windows_used"] == 1
    assert dataset["windows_excluded_as_anomalous"] == 1
    assert dataset["total_windows_considered"] == 2
    assert dataset["timestamps"] == [19.0]
    conn.close()


def test_prepare_training_dataset_keeps_everything_when_not_excluding(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)

    _insert_system_rows(conn, 0.0, 20, is_demo=0)
    conn.execute("INSERT INTO diagnosis_event (start_time, end_time, is_demo) VALUES (0, 3, 0)")
    conn.commit()

    dataset = data_preparation.prepare_training_dataset(0.0, 19.0, window_size=10, exclude_known_anomalies=False)

    assert dataset["windows_used"] == 2
    assert dataset["windows_excluded_as_anomalous"] == 0
    conn.close()


def test_has_sufficient_training_data():
    assert data_preparation.has_sufficient_training_data({"windows_used": 49}, min_windows=50) is False
    assert data_preparation.has_sufficient_training_data({"windows_used": 50}, min_windows=50) is True


def test_feature_matrix_consistent_columns_and_none_handling():
    dataset = {
        "features": [
            {"a": 1.0, "b": 2.0},
            {"a": 3.0, "b": None},
        ]
    }
    matrix, names = data_preparation.feature_matrix(dataset, feature_names=["a", "b"])
    assert names == ["a", "b"]
    assert matrix == [[1.0, 2.0], [3.0, 0.0]]


def test_feature_matrix_empty_dataset_returns_empty():
    matrix, names = data_preparation.feature_matrix({"features": []}, feature_names=["a"])
    assert matrix == []
    assert names == ["a"]
