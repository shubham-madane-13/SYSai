"""
tests/test_ml_threshold_optimizer.py - Unit tests for app.ml.threshold_optimizer
(adaptive per-metric baseline learning, Phase 4 Capability 1).
"""

import sqlite3

import pytest

from app.ml import data_preparation, feedback_learning, threshold_optimizer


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
        CREATE TABLE diagnosis_event (
            start_time REAL NOT NULL,
            end_time REAL,
            is_demo INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE adaptive_threshold (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            metric_name           TEXT NOT NULL,
            computed_at           REAL NOT NULL,
            normal_low            REAL,
            normal_high           REAL,
            warning_threshold     REAL,
            critical_threshold    REAL,
            confidence            REAL,
            sample_count          INTEGER,
            supporting_stats_json TEXT,
            shift_warning         TEXT,
            status                TEXT NOT NULL DEFAULT 'proposed',
            applied_at            REAL
        );
        CREATE TABLE ml_feedback (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp      REAL NOT NULL,
            target_type    TEXT NOT NULL,
            target_id      INTEGER,
            application_id TEXT,
            metric_name    TEXT,
            user_decision  TEXT NOT NULL,
            note           TEXT
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)
    monkeypatch.setattr(threshold_optimizer, "get_connection", lambda: conn)
    monkeypatch.setattr(feedback_learning, "get_connection", lambda: conn)
    yield conn
    conn.close()


# ── Pure computation ────────────────────────────────────────────────────────

def test_compute_learned_baseline_insufficient_samples():
    assert threshold_optimizer.compute_learned_baseline([1.0] * (threshold_optimizer.MIN_THRESHOLD_SAMPLES - 1)) is None


def test_compute_learned_baseline_basic_stats():
    values = [float(i) for i in range(100)]  # 0..99
    baseline = threshold_optimizer.compute_learned_baseline(values)
    assert baseline["sample_count"] == 100
    assert baseline["median"] == pytest.approx(49.5, abs=0.5)
    assert baseline["p90"] == pytest.approx(89.1, abs=1.0)
    assert baseline["p99"] == pytest.approx(98.01, abs=1.0)
    assert baseline["mean"] == pytest.approx(49.5, abs=0.5)


def test_recommend_threshold_insufficient_data():
    result = threshold_optimizer.recommend_threshold("cpu_percent", [1.0, 2.0])
    assert result["status"] == "insufficient_data"
    assert result["sample_count"] == 2


def test_recommend_threshold_basic_bounds():
    values = [float(i) for i in range(100)]
    result = threshold_optimizer.recommend_threshold("cpu_percent", values)
    assert result["status"] == "proposed"
    assert result["normal_low"] <= result["normal_high"] <= result["warning_threshold"] <= result["critical_threshold"]
    assert result["confidence"] == pytest.approx(100 / threshold_optimizer.CONFIDENCE_FULL_SAMPLES, abs=0.01)
    assert "median" in result["supporting_stats"]
    assert result["shift_warning"] is None


def test_recommend_threshold_flags_large_shift_from_previous():
    # Previously approved high was 10; new data clusters around 90 - a huge jump.
    values = [90.0 + (i % 3) for i in range(100)]
    result = threshold_optimizer.recommend_threshold(
        "cpu_percent", values, previous={"normal_high": 10.0}
    )
    assert result["shift_warning"] is not None
    assert "normal" in result["shift_warning"].lower()


def test_recommend_threshold_no_shift_warning_for_small_change():
    values = [50.0 + (i % 3) for i in range(100)]
    result = threshold_optimizer.recommend_threshold(
        "cpu_percent", values, previous={"normal_high": result_high(values)}
    )
    assert result["shift_warning"] is None


def result_high(values):
    baseline = threshold_optimizer.compute_learned_baseline(values)
    return baseline["p90"]


# ── DB-facing lifecycle ─────────────────────────────────────────────────────

def _insert_rows(conn, start_ts, values, is_demo=0):
    for i, v in enumerate(values):
        conn.execute(
            "INSERT INTO system_metric (timestamp, is_demo, cpu_percent) VALUES (?, ?, ?)",
            (start_ts + i, is_demo, v),
        )
    conn.commit()


def test_fetch_metric_history_excludes_known_anomaly_window(db):
    _insert_rows(db, 0.0, [10.0 + i for i in range(50)])
    db.execute("INSERT INTO diagnosis_event (start_time, end_time, is_demo) VALUES (0, 10, 0)")
    db.commit()

    values = threshold_optimizer.fetch_metric_history("cpu_percent", 0.0, 49.0, exclude_known_anomalies=True)
    kept_values = [v for v in values if v is not None]
    # Timestamp 0 (value 10.0) falls inside the known-anomaly window [0, 10] and should be dropped;
    # timestamp 20 (value 30.0) is well outside it and should be kept.
    assert 10.0 not in kept_values
    assert 30.0 in kept_values


def test_recommend_and_store_persists_a_proposed_row(db):
    _insert_rows(db, 0.0, [float(i) for i in range(50)])

    proposal = threshold_optimizer.recommend_and_store("cpu_percent", 0.0, 49.0)

    assert proposal["status"] == "proposed"
    assert "id" in proposal
    row = db.execute("SELECT * FROM adaptive_threshold WHERE id = ?", (proposal["id"],)).fetchone()
    assert row["metric_name"] == "cpu_percent"
    assert row["status"] == "proposed"


def test_recommend_and_store_does_not_persist_when_insufficient_data(db):
    _insert_rows(db, 0.0, [1.0, 2.0, 3.0])
    proposal = threshold_optimizer.recommend_and_store("cpu_percent", 0.0, 2.0)

    assert proposal["status"] == "insufficient_data"
    assert db.execute("SELECT COUNT(*) AS c FROM adaptive_threshold").fetchone()["c"] == 0


def test_apply_adaptive_threshold_approves_and_supersedes_previous(db):
    _insert_rows(db, 0.0, [float(i) for i in range(50)])
    first = threshold_optimizer.recommend_and_store("cpu_percent", 0.0, 49.0)
    threshold_optimizer.apply_adaptive_threshold("cpu_percent")

    approved_first = threshold_optimizer.get_current_approved("cpu_percent")
    assert approved_first["id"] == first["id"]
    assert approved_first["status"] == "approved"
    assert approved_first["applied_at"] is not None

    _insert_rows(db, 100.0, [float(i) + 50 for i in range(50)])
    second = threshold_optimizer.recommend_and_store("cpu_percent", 100.0, 149.0)
    threshold_optimizer.apply_adaptive_threshold("cpu_percent")

    approved_second = threshold_optimizer.get_current_approved("cpu_percent")
    assert approved_second["id"] == second["id"]

    superseded = db.execute(
        "SELECT status FROM adaptive_threshold WHERE id = ?", (first["id"],)
    ).fetchone()
    assert superseded["status"] == "superseded"


def test_apply_adaptive_threshold_with_no_pending_proposal_returns_none(db):
    assert threshold_optimizer.apply_adaptive_threshold("cpu_percent") is None


def test_reject_adaptive_threshold(db):
    _insert_rows(db, 0.0, [float(i) for i in range(50)])
    proposal = threshold_optimizer.recommend_and_store("cpu_percent", 0.0, 49.0)

    assert threshold_optimizer.reject_adaptive_threshold("cpu_percent") is True
    row = db.execute("SELECT status FROM adaptive_threshold WHERE id = ?", (proposal["id"],)).fetchone()
    assert row["status"] == "rejected"
    # Nothing left pending to reject a second time.
    assert threshold_optimizer.reject_adaptive_threshold("cpu_percent") is False


def test_recommend_all_metrics_covers_every_tracked_metric(db):
    for i in range(50):
        db.execute(
            "INSERT INTO system_metric "
            "(timestamp, is_demo, cpu_percent, ram_percent, disk_read_bytes, disk_write_bytes, "
            " network_sent_bytes, network_recv_bytes) VALUES (?, 0, ?, ?, ?, ?, ?, ?)",
            (float(i), float(i), float(i), float(i), float(i), float(i), float(i)),
        )
    db.commit()

    results = threshold_optimizer.recommend_all_metrics(0.0, 49.0)

    assert set(results.keys()) == set(threshold_optimizer.SYSTEM_METRIC_KEYS)
    assert all(r["status"] == "proposed" for r in results.values())
