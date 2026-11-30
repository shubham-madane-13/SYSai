"""
tests/test_ml_anomaly_model.py - Unit tests for app.ml.anomaly_model
(Isolation Forest training + scoring + explainability).
"""

import sqlite3

import pytest

from app.ml import anomaly_model, data_preparation, model_manager
from app.ml.feature_engineering import WINDOW_SIZE_SAMPLES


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
        CREATE TABLE ml_model_metadata (
            model_name            TEXT PRIMARY KEY,
            version               TEXT NOT NULL,
            algorithm             TEXT NOT NULL,
            trained_at            REAL NOT NULL,
            training_sample_count INTEGER,
            feature_list_json     TEXT NOT NULL,
            status                TEXT NOT NULL,
            artifact_path         TEXT NOT NULL,
            extra_json            TEXT
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)
    monkeypatch.setattr(model_manager, "get_connection", lambda: conn)
    yield conn
    conn.close()


@pytest.fixture
def artifact_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(model_manager, "ARTIFACT_DIR", tmp_path)
    return tmp_path


def _insert_normal_rows(conn, num_windows):
    """Mildly-varying "normal" telemetry: enough windows to clear the
    training-data floor, with just enough noise that std/trend aren't
    degenerately zero everywhere."""
    num_rows = num_windows * WINDOW_SIZE_SAMPLES
    for i in range(num_rows):
        conn.execute(
            "INSERT INTO system_metric "
            "(timestamp, is_demo, cpu_percent, ram_percent, disk_read_bytes, disk_write_bytes, "
            " network_sent_bytes, network_recv_bytes) VALUES (?, 0, ?, ?, ?, ?, ?, ?)",
            (
                float(i),
                20.0 + (i % 5) * 0.5,
                40.0 + (i % 3) * 0.3,
                1000.0 + (i % 4) * 10,
                500.0 + (i % 4) * 5,
                200.0 + (i % 4) * 2,
                300.0 + (i % 4) * 3,
            ),
        )
    conn.commit()
    return float(num_rows - 1)


def test_train_reports_insufficient_data_when_too_few_windows(db, artifact_dir):
    _insert_normal_rows(db, num_windows=5)  # well below the 50-window floor
    result = anomaly_model.train(0.0, 1000.0)
    assert result["status"] == "insufficient_data"
    assert result["windows_used"] == 5


def test_train_succeeds_with_enough_windows(db, artifact_dir):
    end_ts = _insert_normal_rows(db, num_windows=55)
    result = anomaly_model.train(0.0, end_ts)

    assert result["status"] == "trained"
    assert result["windows_used"] == 55
    metadata = model_manager.get_model_metadata(anomaly_model.MODEL_NAME)
    assert metadata is not None
    assert metadata["algorithm"] == "IsolationForest"
    assert len(metadata["feature_list"]) > 0
    assert "feature_means" in metadata["extra"]


def test_score_returns_none_before_any_training(db, artifact_dir):
    assert anomaly_model.score({"cpu_percent_mean": 50.0}) is None


def test_score_flags_an_extreme_outlier_and_explains_it(db, artifact_dir):
    end_ts = _insert_normal_rows(db, num_windows=55)
    anomaly_model.train(0.0, end_ts)

    metadata = model_manager.get_model_metadata(anomaly_model.MODEL_NAME)
    # Start from the training means for every column (i.e. an otherwise
    # "typical" sample), then push only cpu_percent far outside the ~20-23
    # range the model was trained on - isolating that as the one deliberate
    # outlier signal.
    means = metadata["extra"]["feature_means"]
    outlier_row = dict(means)
    outlier_row["cpu_percent_mean"] = 500.0
    outlier_row["cpu_percent_max"] = 600.0
    outlier_row["cpu_percent_latest"] = 550.0

    result = anomaly_model.score(outlier_row)

    assert result is not None
    assert 0.0 <= result["anomaly_score"] <= 1.0
    assert result["model_version"] == metadata["version"]
    assert len(result["contributing_features"]) <= 5
    # Highest |z_score| should surface the feature we deliberately blew out.
    top_feature_names = {f["feature"] for f in result["contributing_features"]}
    assert "cpu_percent_mean" in top_feature_names or "cpu_percent_max" in top_feature_names
    # Each contributing feature is sorted by descending |z_score|.
    z_scores = [abs(f["z_score"]) for f in result["contributing_features"]]
    assert z_scores == sorted(z_scores, reverse=True)
