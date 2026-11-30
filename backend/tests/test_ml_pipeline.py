"""
tests/test_ml_pipeline.py - Unit tests for app.services.ml_pipeline, the
per-tick orchestrator that bridges services/pipeline.py's rolling history
into ml/anomaly_model.py and persists only anomalous scores.
"""

import json
import sqlite3
from collections import deque

import pytest

from app.ml.feature_engineering import WINDOW_SIZE_SAMPLES
from app.services import ml_pipeline


def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE ml_anomaly (
            id                         INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp                  REAL NOT NULL,
            is_demo                    INTEGER DEFAULT 0,
            anomaly_score              REAL NOT NULL,
            severity                   TEXT NOT NULL,
            contributing_features_json TEXT NOT NULL,
            resource                   TEXT,
            pid                        INTEGER,
            model_version              TEXT,
            fused_with_event_id        INTEGER,
            fused_severity             TEXT,
            corroborating_sources_json TEXT
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(ml_pipeline, "get_connection", lambda: conn)
    monkeypatch.setattr(ml_pipeline, "get_setting", lambda key, default=None: "3")
    yield conn
    conn.close()


def _full_history(value=20.0):
    return {
        "cpu_percent": deque([value] * WINDOW_SIZE_SAMPLES),
        "ram_percent": deque([40.0] * WINDOW_SIZE_SAMPLES),
        "disk_read_bytes": deque([100.0] * WINDOW_SIZE_SAMPLES),
        "disk_write_bytes": deque([50.0] * WINDOW_SIZE_SAMPLES),
        "network_sent_bytes": deque([10.0] * WINDOW_SIZE_SAMPLES),
        "network_recv_bytes": deque([20.0] * WINDOW_SIZE_SAMPLES),
    }


def test_returns_none_when_rolling_history_too_short(db):
    short_history = {metric: deque([1.0] * 3) for metric in _full_history()}
    result = ml_pipeline.run_ml_anomaly_detection(
        {"timestamp": 100.0}, [], short_history, is_demo=False
    )
    assert result is None


def test_returns_none_when_model_not_available(db, monkeypatch):
    monkeypatch.setattr(ml_pipeline.anomaly_model, "score", lambda vector: None)
    result = ml_pipeline.run_ml_anomaly_detection(
        {"timestamp": 100.0}, [], _full_history(), is_demo=False
    )
    assert result is None
    assert db.execute("SELECT COUNT(*) AS c FROM ml_anomaly").fetchone()["c"] == 0


def test_stores_row_when_anomalous(db, monkeypatch):
    fake_result = {
        "anomaly_score": 0.9,
        "is_anomaly": True,
        "raw_score": -0.4,
        "contributing_features": [{"feature": "cpu_percent_mean", "value": 99.0, "z_score": 5.0}],
        "model_version": "123",
    }
    monkeypatch.setattr(ml_pipeline.anomaly_model, "score", lambda vector: fake_result)

    result = ml_pipeline.run_ml_anomaly_detection(
        {"timestamp": 100.0}, [], _full_history(), is_demo=True,
        statistical_context={"anomalous_metrics": ["cpu_percent"], "fired_event_ids": [7]},
    )

    assert result["anomaly_score"] == fake_result["anomaly_score"]
    row = db.execute("SELECT * FROM ml_anomaly").fetchone()
    assert row is not None
    assert row["is_demo"] == 1
    assert row["severity"] == "HIGH"
    assert row["anomaly_score"] == 0.9
    assert json.loads(row["contributing_features_json"])[0]["feature"] == "cpu_percent_mean"
    # Fusion context is persisted alongside the raw ML score.
    assert row["fused_severity"] == "MEDIUM"  # ML + statistical = two sources
    assert row["fused_with_event_id"] == 7
    assert "ml_anomaly" in json.loads(row["corroborating_sources_json"])


def test_uncorroborated_ml_signal_is_not_escalated(db, monkeypatch):
    """An extreme model score with nothing backing it stays LOW."""
    monkeypatch.setattr(ml_pipeline.anomaly_model, "score", lambda vector: {
        "anomaly_score": 0.99, "is_anomaly": True, "raw_score": -0.5,
        "contributing_features": [], "model_version": "1",
    })

    result = ml_pipeline.run_ml_anomaly_detection(
        {"timestamp": 100.0}, [], _full_history(), is_demo=False
    )

    assert result["fusion"]["fused_severity"] == "LOW"
    assert result["fusion"]["ml_only_signal"] is True
    row = db.execute("SELECT * FROM ml_anomaly").fetchone()
    assert row["fused_severity"] == "LOW"
    assert row["fused_with_event_id"] is None


def test_does_not_store_row_when_not_anomalous(db, monkeypatch):
    fake_result = {
        "anomaly_score": 0.1,
        "is_anomaly": False,
        "raw_score": 0.3,
        "contributing_features": [],
        "model_version": "123",
    }
    monkeypatch.setattr(ml_pipeline.anomaly_model, "score", lambda vector: fake_result)

    result = ml_pipeline.run_ml_anomaly_detection(
        {"timestamp": 100.0}, [], _full_history(), is_demo=False
    )

    assert result["anomaly_score"] == fake_result["anomaly_score"]
    assert db.execute("SELECT COUNT(*) AS c FROM ml_anomaly").fetchone()["c"] == 0


@pytest.mark.parametrize(
    "score,expected",
    [(0.9, "HIGH"), (0.75, "HIGH"), (0.6, "MEDIUM"), (0.5, "MEDIUM"), (0.2, "LOW")],
)
def test_severity_from_score_boundaries(score, expected):
    assert ml_pipeline._severity_from_score(score) == expected
