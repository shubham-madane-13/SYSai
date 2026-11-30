"""
tests/test_ml_health_score.py - Unit tests for app.ml.health_score.

The headline requirement under test: normal high usage must not be penalised
merely for being high.
"""

import json
import sqlite3

import pytest

from app.ml import feedback_learning, health_score, threshold_optimizer


def _threshold(normal_low=10.0, normal_high=70.0, warning=80.0, critical=90.0):
    return {
        "normal_low": normal_low,
        "normal_high": normal_high,
        "warning_threshold": warning,
        "critical_threshold": critical,
    }


def _inputs(**overrides):
    base = {
        "current_metrics": {metric: 0.0 for metric in health_score.SYSTEM_METRIC_KEYS},
        "thresholds": {metric: None for metric in health_score.SYSTEM_METRIC_KEYS},
        "sustained_metrics": [],
        "active_events": [],
        "predicted_breaches": [],
        "metric_trends": {},
    }
    base.update(overrides)
    return base


# ── Bands ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "score,band",
    [(100, "Healthy"), (85, "Healthy"), (84, "Good"), (70, "Good"), (69, "Moderate"),
     (50, "Moderate"), (49, "Poor"), (30, "Poor"), (29, "Critical"), (0, "Critical")],
)
def test_bands_match_the_specified_ranges(score, band):
    assert health_score.band_for_score(score) == band


def test_weights_sum_to_one_hundred():
    assert sum(health_score.DEDUCTION_WEIGHTS.values()) == 100


# ── The central constraint ──────────────────────────────────────────────────

def test_high_but_normal_usage_is_not_penalised():
    """65% RAM on a machine whose learned normal range tops out at 70% is
    healthy, not a problem - this is the whole point of Phase 4."""
    result = health_score.compute_health_score(_inputs(
        current_metrics={**{m: 0.0 for m in health_score.SYSTEM_METRIC_KEYS}, "ram_percent": 65.0},
        thresholds={**{m: None for m in health_score.SYSTEM_METRIC_KEYS},
                    "ram_percent": _threshold(normal_high=70.0)},
    ))

    assert result["deductions"]["resource_pressure"]["points"] == 0.0
    assert result["score"] == 100.0
    assert result["band"] == "Healthy"


def test_the_same_usage_is_penalised_on_a_machine_with_a_lower_learned_normal():
    """Identical 65% RAM, but this machine normally sits at 30% - now it is
    genuine pressure. Same number, different verdict, which is the adaptive
    behaviour Phase 3 could not express."""
    result = health_score.compute_health_score(_inputs(
        current_metrics={**{m: 0.0 for m in health_score.SYSTEM_METRIC_KEYS}, "ram_percent": 65.0},
        thresholds={**{m: None for m in health_score.SYSTEM_METRIC_KEYS},
                    "ram_percent": _threshold(normal_low=10.0, normal_high=35.0,
                                              warning=45.0, critical=55.0)},
    ))

    assert result["deductions"]["resource_pressure"]["points"] > 0
    assert result["deductions"]["resource_pressure"]["driver"] == "ram_percent"
    assert result["score"] < 100.0


def test_pressure_saturates_at_the_learned_critical_threshold():
    result = health_score.compute_health_score(_inputs(
        current_metrics={**{m: 0.0 for m in health_score.SYSTEM_METRIC_KEYS}, "cpu_percent": 99.0},
        thresholds={**{m: None for m in health_score.SYSTEM_METRIC_KEYS},
                    "cpu_percent": _threshold(normal_high=70.0, critical=90.0)},
    ))
    assert result["deductions"]["resource_pressure"]["fraction"] == 1.0
    assert result["deductions"]["resource_pressure"]["points"] == float(
        health_score.DEDUCTION_WEIGHTS["resource_pressure"]
    )


def test_no_approved_threshold_means_no_pressure_deduction_and_says_so():
    result = health_score.compute_health_score(_inputs(
        current_metrics={**{m: 0.0 for m in health_score.SYSTEM_METRIC_KEYS}, "ram_percent": 95.0},
    ))
    pressure = result["deductions"]["resource_pressure"]
    assert pressure["points"] == 0.0
    assert "no adaptive thresholds" in pressure["detail"].lower()


# ── Other components ────────────────────────────────────────────────────────

def test_sustained_metrics_deduct_and_are_listed_as_contributors():
    result = health_score.compute_health_score(_inputs(sustained_metrics=["cpu_percent", "ram_percent"]))

    assert result["deductions"]["sustained_utilization"]["points"] > 0
    metrics = [c["metric"] for c in result["contributing_resources"]]
    assert "cpu_percent" in metrics and "ram_percent" in metrics


def test_active_event_severity_drives_anomaly_evidence():
    high = health_score.compute_health_score(_inputs(active_events=[{"severity": "HIGH"}]))
    low = health_score.compute_health_score(_inputs(active_events=[{"severity": "LOW"}]))

    assert high["deductions"]["anomaly_evidence"]["points"] > low["deductions"]["anomaly_evidence"]["points"]
    assert high["deductions"]["anomaly_evidence"]["points"] == float(
        health_score.DEDUCTION_WEIGHTS["anomaly_evidence"]
    )


def test_predicted_breach_deducts_and_is_explained():
    result = health_score.compute_health_score(_inputs(
        predicted_breaches=[{"metric_name": "ram_percent", "horizon_minutes": 5,
                             "predicted_value": 88.0, "threshold": 80.0}],
    ))

    assert result["deductions"]["predictive_warnings"]["points"] > 0
    contributor = next(c for c in result["contributing_resources"] if c["metric"] == "ram_percent")
    assert "forecast to exceed" in contributor["reason"]


def test_trend_only_counts_when_significant_relative_to_learned_range():
    thresholds = {**{m: None for m in health_score.SYSTEM_METRIC_KEYS},
                  "ram_percent": _threshold(normal_low=30.0, normal_high=70.0)}

    tiny = health_score.compute_health_score(_inputs(
        thresholds=thresholds, metric_trends={"ram_percent": 0.01}
    ))
    large = health_score.compute_health_score(_inputs(
        thresholds=thresholds, metric_trends={"ram_percent": 5.0}
    ))

    assert tiny["deductions"]["historical_trends"]["points"] == 0.0
    assert large["deductions"]["historical_trends"]["points"] > 0


def test_falling_trend_is_never_penalised():
    result = health_score.compute_health_score(_inputs(
        thresholds={**{m: None for m in health_score.SYSTEM_METRIC_KEYS},
                    "ram_percent": _threshold()},
        metric_trends={"ram_percent": -5.0},
    ))
    assert result["deductions"]["historical_trends"]["points"] == 0.0


def test_score_is_floored_at_zero_when_everything_is_wrong():
    result = health_score.compute_health_score(_inputs(
        current_metrics={m: 99.0 for m in health_score.SYSTEM_METRIC_KEYS},
        thresholds={m: _threshold(normal_high=10.0, warning=15.0, critical=20.0)
                    for m in health_score.SYSTEM_METRIC_KEYS},
        sustained_metrics=list(health_score.SYSTEM_METRIC_KEYS),
        active_events=[{"severity": "HIGH"}],
        predicted_breaches=[{"metric_name": m, "horizon_minutes": 5, "predicted_value": 99.0,
                             "threshold": 15.0} for m in health_score.SYSTEM_METRIC_KEYS],
        metric_trends={m: 50.0 for m in health_score.SYSTEM_METRIC_KEYS},
    ))

    assert result["score"] == 0.0
    assert result["band"] == "Critical"


def test_every_component_is_always_explained():
    result = health_score.compute_health_score(_inputs())
    assert set(result["deductions"].keys()) == set(health_score.DEDUCTION_WEIGHTS.keys())
    for name, detail in result["deductions"].items():
        assert detail["detail"], f"{name} must carry a human-readable explanation"
        assert "points" in detail and "fraction" in detail


# ── Snapshots and change explanation ───────────────────────────────────────

def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE system_metric (
            timestamp REAL NOT NULL, is_demo INTEGER DEFAULT 0,
            cpu_percent REAL, ram_percent REAL, disk_read_bytes REAL,
            disk_write_bytes REAL, network_sent_bytes REAL, network_recv_bytes REAL
        );
        CREATE TABLE diagnosis_event (
            id INTEGER PRIMARY KEY AUTOINCREMENT, severity TEXT, status TEXT,
            is_demo INTEGER DEFAULT 0
        );
        CREATE TABLE ml_prediction (
            id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
            metric_name TEXT NOT NULL, horizon_minutes INTEGER NOT NULL,
            predicted_value REAL NOT NULL, confidence_low REAL, confidence_high REAL,
            actual_value REAL
        );
        CREATE TABLE adaptive_threshold (
            id INTEGER PRIMARY KEY AUTOINCREMENT, metric_name TEXT NOT NULL,
            computed_at REAL NOT NULL, normal_low REAL, normal_high REAL,
            warning_threshold REAL, critical_threshold REAL, confidence REAL,
            sample_count INTEGER, supporting_stats_json TEXT, shift_warning TEXT,
            status TEXT NOT NULL DEFAULT 'proposed', applied_at REAL
        );
        CREATE TABLE health_score_snapshot (
            id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
            is_demo INTEGER DEFAULT 0, score REAL NOT NULL, band TEXT NOT NULL,
            deductions_json TEXT NOT NULL, contributing_resources_json TEXT,
            reason_for_change TEXT
        );
        CREATE TABLE application_recommendation (
            id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT NOT NULL,
            pid INTEGER, process_create_time REAL, display_name TEXT,
            review_score REAL NOT NULL, reasoning_json TEXT NOT NULL, safety_tier TEXT,
            status TEXT NOT NULL DEFAULT 'pending', created_at REAL NOT NULL,
            resolved_at REAL, snooze_until REAL
        );
        CREATE TABLE application_action_request (
            id INTEGER PRIMARY KEY AUTOINCREMENT, recommendation_id INTEGER,
            application_id TEXT, pid INTEGER, process_name TEXT, display_name TEXT,
            requested_at REAL NOT NULL, approved_at REAL, approval_source TEXT,
            revalidation_json TEXT, method TEXT, result TEXT NOT NULL, detail TEXT,
            resource_before_json TEXT, resource_after_json TEXT, completed_at REAL
        );
        CREATE TABLE ml_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
            target_type TEXT NOT NULL, target_id INTEGER, application_id TEXT,
            metric_name TEXT, user_decision TEXT NOT NULL, note TEXT
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    for module in (health_score, threshold_optimizer, feedback_learning):
        monkeypatch.setattr(module, "get_connection", lambda: conn)

    # diagnosis/persistence holds its anomaly state in a module-level dict that
    # lives for the whole test process, so other test modules can leave metrics
    # marked sustained. Isolate it here, otherwise these scores are
    # order-dependent on the rest of the suite.
    import app.diagnosis.persistence as persistence_module

    monkeypatch.setattr(persistence_module, "get_all_states", lambda: {})

    yield conn
    conn.close()


def test_first_snapshot_reports_no_previous_score(db):
    result = health_score.compute_and_store_health_score(now=100.0)

    assert result["previous_score"] is None
    assert "no previous score" in result["reason_for_change"].lower()
    assert db.execute("SELECT COUNT(*) AS c FROM health_score_snapshot").fetchone()["c"] == 1


def test_second_snapshot_compares_against_the_first(db):
    health_score.compute_and_store_health_score(now=100.0)
    # Introduce a sustained-looking problem via an active HIGH event.
    db.execute("INSERT INTO diagnosis_event (severity, status, is_demo) VALUES ('HIGH', 'active', 0)")
    db.commit()

    second = health_score.compute_and_store_health_score(now=200.0)

    assert second["previous_score"] == 100.0
    assert second["score"] < 100.0
    assert "declined" in second["reason_for_change"].lower()
    assert "anomaly evidence" in second["reason_for_change"].lower()


def test_unchanged_score_is_reported_as_unchanged(db):
    health_score.compute_and_store_health_score(now=100.0)
    second = health_score.compute_and_store_health_score(now=200.0)
    assert "unchanged" in second["reason_for_change"].lower()


def test_gather_inputs_uses_only_approved_thresholds(db):
    db.execute(
        "INSERT INTO adaptive_threshold (metric_name, computed_at, normal_low, normal_high, "
        "warning_threshold, critical_threshold, status) "
        "VALUES ('ram_percent', 1.0, 30.0, 70.0, 80.0, 90.0, 'proposed')"
    )
    db.execute("INSERT INTO system_metric (timestamp, is_demo, ram_percent) VALUES (10.0, 0, 85.0)")
    db.commit()

    inputs = health_score.gather_health_inputs()

    # A merely *proposed* threshold must not start scoring health.
    assert inputs["thresholds"]["ram_percent"] is None
    result = health_score.compute_health_score(inputs)
    assert result["deductions"]["resource_pressure"]["points"] == 0.0


def test_approved_threshold_is_used_for_pressure(db):
    db.execute(
        "INSERT INTO adaptive_threshold (metric_name, computed_at, normal_low, normal_high, "
        "warning_threshold, critical_threshold, status) "
        "VALUES ('ram_percent', 1.0, 30.0, 70.0, 80.0, 90.0, 'approved')"
    )
    db.execute("INSERT INTO system_metric (timestamp, is_demo, ram_percent) VALUES (10.0, 0, 85.0)")
    db.commit()

    result = health_score.compute_health_score(health_score.gather_health_inputs())

    assert result["deductions"]["resource_pressure"]["points"] > 0
    assert result["deductions"]["resource_pressure"]["driver"] == "ram_percent"


# ── Optimization statistics ────────────────────────────────────────────────

def test_optimization_statistics_report_only_measured_improvements(db):
    db.executescript(
        """
        INSERT INTO application_recommendation (application_id, review_score, reasoning_json, created_at)
        VALUES ('app-a', 60.0, '{}', 1.0);
        INSERT INTO application_recommendation (application_id, review_score, reasoning_json, created_at)
        VALUES ('app-b', 50.0, '{}', 2.0);
        INSERT INTO ml_feedback (timestamp, target_type, user_decision, application_id)
        VALUES (1.0, 'recommendation', 'accepted', 'app-a');
        INSERT INTO diagnosis_event (severity, status, is_demo) VALUES ('HIGH', 'resolved', 0);
        INSERT INTO diagnosis_event (severity, status, is_demo) VALUES ('MEDIUM', 'active', 0);
        INSERT INTO application_action_request
            (application_id, requested_at, result, resource_before_json, resource_after_json)
        VALUES ('app-a', 1.0, 'closed',
                '{"target_memory_mb": 400, "cpu_percent": 30.0}',
                '{"cpu_percent": 20.0}');
        """
    )
    db.commit()

    stats = health_score.get_optimization_statistics()

    assert stats["applications_reviewed"] == 2
    assert stats["suggestions_generated"] == 2
    assert stats["suggestions_accepted"] == 1
    assert stats["applications_successfully_closed"] == 1
    assert stats["actual_ram_improvement_mb"] == 400.0
    assert stats["actual_cpu_improvement_percent"] == 10.0
    assert stats["resolved_anomalies"] == 1
    assert stats["unresolved_performance_problems"] == 1


def test_optimization_statistics_report_none_when_unmeasured(db):
    stats = health_score.get_optimization_statistics()
    assert stats["actual_ram_improvement_mb"] is None
    assert stats["actual_cpu_improvement_percent"] is None
    assert "measurements, not attributed savings" in stats["note"]


def test_cpu_improvement_ignores_closures_without_both_readings(db):
    db.executescript(
        """
        INSERT INTO application_action_request
            (application_id, requested_at, result, resource_before_json, resource_after_json)
        VALUES ('app-a', 1.0, 'closed', '{"cpu_percent": 30.0}', '{}');
        INSERT INTO application_action_request
            (application_id, requested_at, result, resource_before_json, resource_after_json)
        VALUES ('app-b', 2.0, 'still_running_after_timeout',
                '{"cpu_percent": 50.0}', '{"cpu_percent": 10.0}');
        """
    )
    db.commit()

    assert health_score.get_optimization_statistics()["actual_cpu_improvement_percent"] is None
