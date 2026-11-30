"""
tests/test_ml_prediction_engine.py - Unit tests for app.ml.prediction_engine
(short-term linear-trend forecasting, Phase 4 Capability 3).
"""

import sqlite3

import pytest

from app.ml import data_preparation, prediction_engine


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
        CREATE TABLE ml_prediction (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp          REAL NOT NULL,
            metric_name        TEXT NOT NULL,
            horizon_minutes    INTEGER NOT NULL,
            predicted_value    REAL NOT NULL,
            confidence_low     REAL,
            confidence_high    REAL,
            actual_value       REAL
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(data_preparation, "get_connection", lambda: conn)
    monkeypatch.setattr(prediction_engine, "get_connection", lambda: conn)
    yield conn
    conn.close()


# ── Pure computation ────────────────────────────────────────────────────────

def test_forecast_metric_insufficient_data():
    result = prediction_engine.forecast_metric("cpu_percent", [1.0, 2.0, 3.0])
    assert result["status"] == "insufficient_data"
    assert result["sample_count"] == 3
    assert result["required"] == prediction_engine.MIN_FORECAST_SAMPLES


def test_forecast_metric_flat_series_is_stable_with_no_growth():
    values = [50.0] * prediction_engine.MIN_FORECAST_SAMPLES
    result = prediction_engine.forecast_metric("cpu_percent", values, sampling_interval=3.0)

    assert result["status"] == "forecasted"
    assert result["trend"] == "stable"
    for p in result["predictions"]:
        assert p["predicted_value"] == pytest.approx(50.0, abs=0.1)


def test_forecast_metric_rising_series_is_increasing_and_extrapolates_forward():
    # A byte rate rather than a percentage: percentages are capped at 100, so
    # an unbounded metric is what exercises long-horizon extrapolation.
    values = [50.0 + i for i in range(30)]
    result = prediction_engine.forecast_metric(
        "disk_write_bytes", values, sampling_interval=3.0, horizons_minutes=(1, 5, 10)
    )

    assert result["status"] == "forecasted"
    assert result["trend"] == "increasing"
    assert result["current_value"] == 79.0
    # 1 point per 3s = 20 points/minute; after 5 minutes, roughly +100.
    five_min = next(p for p in result["predictions"] if p["horizon_minutes"] == 5)
    assert five_min["predicted_value"] > result["current_value"] + 50
    # This series is a perfectly straight line (no noise), so residual_std -
    # and therefore the uncertainty band - is legitimately zero here.
    assert five_min["confidence_low"] <= five_min["predicted_value"] <= five_min["confidence_high"]


def test_forecast_metric_uncertainty_band_widens_with_horizon():
    # Add a little noise so residual_std is nonzero. An unbounded byte-rate
    # metric is used so domain clamping doesn't flatten the band at long
    # horizons.
    values = [50.0 + i + (0.5 if i % 2 == 0 else -0.5) for i in range(30)]
    result = prediction_engine.forecast_metric(
        "disk_write_bytes", values, sampling_interval=3.0, horizons_minutes=(1, 5, 10)
    )

    widths = {
        p["horizon_minutes"]: p["confidence_high"] - p["confidence_low"]
        for p in result["predictions"]
    }
    assert widths[1] < widths[5] < widths[10]


def test_falling_metric_is_never_forecast_below_zero():
    """A linear trend extrapolated far enough would predict a negative CPU
    percentage, which cannot happen - it must be reported at the boundary."""
    values = [90.0 - i * 3 for i in range(30)]  # falls steeply to ~3%
    result = prediction_engine.forecast_metric(
        "cpu_percent", values, sampling_interval=3.0, horizons_minutes=(1, 5, 10)
    )

    for p in result["predictions"]:
        assert p["predicted_value"] >= 0.0
        assert p["confidence_low"] >= 0.0


def test_percent_metric_is_never_forecast_above_one_hundred():
    values = [50.0 + i * 5 for i in range(30)]  # climbs past 100
    result = prediction_engine.forecast_metric(
        "ram_percent", values, sampling_interval=3.0, horizons_minutes=(1, 5, 10)
    )

    for p in result["predictions"]:
        assert p["predicted_value"] <= 100.0
        assert p["confidence_high"] <= 100.0


def test_byte_rate_metric_is_never_forecast_negative():
    values = [5_000_000.0 - i * 150_000 for i in range(30)]
    result = prediction_engine.forecast_metric(
        "disk_write_bytes", values, sampling_interval=3.0, horizons_minutes=(1, 5, 10)
    )

    for p in result["predictions"]:
        assert p["predicted_value"] >= 0.0
        assert p["confidence_low"] >= 0.0


def test_byte_rate_metric_is_not_capped_at_one_hundred():
    """The 100 ceiling applies to percentages only - a byte rate of millions
    per second is perfectly normal and must not be clamped."""
    values = [1_000_000.0 + i * 50_000 for i in range(30)]
    result = prediction_engine.forecast_metric(
        "disk_write_bytes", values, sampling_interval=3.0, horizons_minutes=(1,)
    )

    assert result["predictions"][0]["predicted_value"] > 1_000_000.0


def test_forecast_metric_never_claims_a_guarantee():
    values = [50.0 + i for i in range(30)]
    result = prediction_engine.forecast_metric("ram_percent", values)
    assert "not a guarantee" in result["disclaimer"].lower()


# ── Database-facing lifecycle ───────────────────────────────────────────────

def _insert_rows(conn, start_ts, values, is_demo=0):
    for i, v in enumerate(values):
        conn.execute(
            "INSERT INTO system_metric (timestamp, is_demo, ram_percent) VALUES (?, ?, ?)",
            (start_ts + i, is_demo, v),
        )
    conn.commit()


def test_forecast_and_store_persists_one_row_per_horizon(db):
    _insert_rows(db, 0.0, [50.0 + i for i in range(30)])

    result = prediction_engine.forecast_and_store(
        "ram_percent", end=29.0, lookback_seconds=100, sampling_interval=1.0, horizons_minutes=(1, 5, 10)
    )

    assert result["status"] == "forecasted"
    rows = db.execute("SELECT * FROM ml_prediction WHERE metric_name = 'ram_percent'").fetchall()
    assert len(rows) == 3
    assert {r["horizon_minutes"] for r in rows} == {1, 5, 10}
    assert all(r["actual_value"] is None for r in rows)


def test_forecast_and_store_does_not_persist_when_insufficient_data(db):
    _insert_rows(db, 0.0, [50.0, 51.0])

    result = prediction_engine.forecast_and_store("ram_percent", end=1.0, lookback_seconds=10)

    assert result["status"] == "insufficient_data"
    assert db.execute("SELECT COUNT(*) AS c FROM ml_prediction").fetchone()["c"] == 0


def test_forecast_all_metrics_covers_every_tracked_metric(db):
    for i in range(30):
        db.execute(
            "INSERT INTO system_metric "
            "(timestamp, is_demo, cpu_percent, ram_percent, disk_read_bytes, disk_write_bytes, "
            " network_sent_bytes, network_recv_bytes) VALUES (?, 0, ?, ?, ?, ?, ?, ?)",
            (float(i), float(i), float(i), float(i), float(i), float(i), float(i)),
        )
    db.commit()

    results = prediction_engine.forecast_all_metrics(end=29.0, lookback_seconds=100, sampling_interval=1.0)

    assert set(results.keys()) == set(prediction_engine.SYSTEM_METRIC_KEYS)
    assert all(r["status"] == "forecasted" for r in results.values())


def test_backfill_actuals_fills_in_matching_real_reading(db):
    # A prediction made at t=0 for a 1-minute horizon targets t=60.
    db.execute(
        "INSERT INTO ml_prediction (timestamp, metric_name, horizon_minutes, predicted_value, confidence_low, confidence_high) "
        "VALUES (0, 'ram_percent', 1, 80.0, 70.0, 90.0)"
    )
    db.execute("INSERT INTO system_metric (timestamp, is_demo, ram_percent) VALUES (60, 0, 82.5)")
    db.commit()

    filled = prediction_engine.backfill_actuals(now=61.0)

    assert filled == 1
    row = db.execute("SELECT actual_value FROM ml_prediction").fetchone()
    assert row["actual_value"] == 82.5


def test_backfill_actuals_skips_predictions_whose_horizon_has_not_passed_yet(db):
    db.execute(
        "INSERT INTO ml_prediction (timestamp, metric_name, horizon_minutes, predicted_value, confidence_low, confidence_high) "
        "VALUES (0, 'ram_percent', 10, 80.0, 70.0, 90.0)"
    )
    db.commit()

    filled = prediction_engine.backfill_actuals(now=61.0)  # horizon target is t=600, far in the future

    assert filled == 0
    row = db.execute("SELECT actual_value FROM ml_prediction").fetchone()
    assert row["actual_value"] is None


def test_backfill_actuals_rejects_unexpected_metric_name(db):
    db.execute(
        "INSERT INTO ml_prediction (timestamp, metric_name, horizon_minutes, predicted_value, confidence_low, confidence_high) "
        "VALUES (0, 'drop table system_metric', 1, 80.0, 70.0, 90.0)"
    )
    db.commit()

    filled = prediction_engine.backfill_actuals(now=61.0)

    assert filled == 0
    # And the table is still there and queryable - confirms no injection occurred.
    assert db.execute("SELECT COUNT(*) AS c FROM system_metric").fetchone()["c"] == 0
