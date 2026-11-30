"""
tests/test_ml_feedback_learning.py - Unit tests for app.ml.feedback_learning
(Phase 4 Capability 6), covering the spec's feedback checklist: accept,
reject, keep open, application-specific preferences, and reset preferences.
"""

import json
import sqlite3

import pytest

from app.diagnosis.process_analyzer import CLASS_REVIEW_CANDIDATE
from app.ml import feedback_learning, process_intelligence, recommendation_engine


def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE application_activity (
            application_id     TEXT PRIMARY KEY,
            display_name       TEXT NOT NULL,
            last_foreground_at REAL NOT NULL
        );
        CREATE TABLE application_recommendation (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id      TEXT NOT NULL,
            pid                 INTEGER,
            process_create_time REAL,
            display_name        TEXT,
            review_score        REAL NOT NULL,
            reasoning_json      TEXT NOT NULL,
            safety_tier         TEXT,
            status              TEXT NOT NULL DEFAULT 'pending',
            created_at          REAL NOT NULL,
            resolved_at         REAL,
            snooze_until        REAL
        );
        CREATE TABLE application_action_request (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            recommendation_id    INTEGER,
            application_id       TEXT,
            pid                  INTEGER,
            process_name         TEXT,
            display_name         TEXT,
            requested_at         REAL NOT NULL,
            approved_at          REAL,
            approval_source      TEXT,
            revalidation_json    TEXT,
            method               TEXT,
            result               TEXT NOT NULL,
            detail               TEXT,
            resource_before_json TEXT,
            resource_after_json  TEXT,
            completed_at         REAL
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
    for module in (feedback_learning, recommendation_engine, process_intelligence):
        monkeypatch.setattr(module, "get_connection", lambda: conn)
    yield conn
    conn.close()


NOW = 100_000.0


def _profile(**overrides):
    base = {
        "pid": 100,
        "create_time": 5555.0,
        "name": "someapp.exe",
        "display_name": "Some App",
        "application_id": "app-some",
        "activity_class": CLASS_REVIEW_CANDIDATE,
        "safety_tier": "safe_to_review",
        "memory_mb": 1400.0,
        "cpu_percent": 0.1,
        "open_connections": 0,
        "is_foreground": False,
        "attributed_events": [],
    }
    base.update(overrides)
    return base


def _mark_idle(conn, application_id="app-some", last_foreground_at=NOW - 3600):
    conn.execute(
        "INSERT OR REPLACE INTO application_activity VALUES (?, 'Some App', ?)",
        (application_id, last_foreground_at),
    )
    conn.commit()


# ── Recording ───────────────────────────────────────────────────────────────

def test_record_feedback_appends_a_row(db):
    feedback_learning.record_feedback(
        target_type=feedback_learning.TARGET_RECOMMENDATION,
        user_decision="kept_open",
        target_id=1,
        application_id="app-some",
        now=NOW,
    )
    row = db.execute("SELECT * FROM ml_feedback").fetchone()
    assert row["user_decision"] == "kept_open"
    assert row["application_id"] == "app-some"
    assert row["timestamp"] == NOW


@pytest.mark.parametrize("decision", ["accepted", "kept_open", "snoozed", "never_suggest"])
def test_every_recommendation_decision_is_recorded_automatically(db, decision):
    """No decision can bypass the feedback trail - it is recorded by the
    decision point itself, not by its caller."""
    _mark_idle(db)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)

    recommendation_engine.apply_recommendation_feedback(surfaced[0]["id"], decision, now=NOW)

    row = db.execute("SELECT * FROM ml_feedback").fetchone()
    assert row["user_decision"] == decision
    assert row["target_type"] == feedback_learning.TARGET_RECOMMENDATION
    assert row["application_id"] == "app-some"


def test_feedback_is_not_recorded_for_a_missing_recommendation(db):
    assert recommendation_engine.apply_recommendation_feedback(9999, "kept_open", now=NOW) is None
    assert db.execute("SELECT COUNT(*) AS c FROM ml_feedback").fetchone()["c"] == 0


# ── Application-specific preferences ────────────────────────────────────────

def test_single_decision_does_not_yet_change_behaviour(db):
    feedback_learning.record_feedback(
        feedback_learning.TARGET_RECOMMENDATION, "kept_open", application_id="app-some", now=NOW
    )
    preference = feedback_learning.get_application_preference("app-some")

    assert preference["total_decisions"] == 1
    assert preference["suggestion_dampening"] == 1.0
    assert "not enough" in preference["explanation"].lower()


def test_repeated_declines_damp_the_preference(db):
    for _ in range(4):
        feedback_learning.record_feedback(
            feedback_learning.TARGET_RECOMMENDATION, "kept_open", application_id="app-some", now=NOW
        )
    preference = feedback_learning.get_application_preference("app-some")

    assert preference["declines"] == 4
    assert preference["decline_ratio"] == 1.0
    assert preference["suggestion_dampening"] == pytest.approx(1.0 - feedback_learning.MAX_DAMPENING)
    assert "declined" in preference["explanation"].lower()


def test_dampening_never_reaches_zero(db):
    for _ in range(50):
        feedback_learning.record_feedback(
            feedback_learning.TARGET_RECOMMENDATION, "never_suggest", application_id="app-some", now=NOW
        )
    preference = feedback_learning.get_application_preference("app-some")
    assert preference["suggestion_dampening"] > 0.0


def test_accepted_decisions_do_not_damp(db):
    for _ in range(4):
        feedback_learning.record_feedback(
            feedback_learning.TARGET_RECOMMENDATION, "accepted", application_id="app-some", now=NOW
        )
    preference = feedback_learning.get_application_preference("app-some")

    assert preference["accepts"] == 4
    assert preference["suggestion_dampening"] == 1.0


def test_preferences_are_per_application(db):
    for _ in range(4):
        feedback_learning.record_feedback(
            feedback_learning.TARGET_RECOMMENDATION, "kept_open", application_id="app-a", now=NOW
        )
    assert feedback_learning.get_application_preference("app-a")["suggestion_dampening"] < 1.0
    assert feedback_learning.get_application_preference("app-b")["suggestion_dampening"] == 1.0


def test_threshold_feedback_does_not_affect_application_preferences(db):
    for _ in range(4):
        feedback_learning.record_feedback(
            feedback_learning.TARGET_THRESHOLD, "rejected", metric_name="cpu_percent", now=NOW
        )
    assert feedback_learning.get_application_preference("app-some")["suggestion_dampening"] == 1.0


# ── Preference effect on scoring ────────────────────────────────────────────

def test_scoring_without_preference_is_unchanged(db):
    features = process_intelligence.build_review_features(_profile(), NOW, NOW - 3600)
    scoring = process_intelligence.score_review_candidate(features)

    assert scoring["preference_dampening"] == 1.0
    assert scoring["review_score"] == scoring["base_review_score"]


def test_preference_reduces_the_score_but_keeps_the_base_visible(db):
    features = process_intelligence.build_review_features(_profile(), NOW, NOW - 3600)
    scoring = process_intelligence.score_review_candidate(
        features, preference={"suggestion_dampening": 0.5, "explanation": "declined before"}
    )

    assert scoring["review_score"] == pytest.approx(scoring["base_review_score"] * 0.5, abs=0.1)
    assert scoring["base_review_score"] > scoring["review_score"]
    assert scoring["preference_explanation"] == "declined before"


def test_preference_can_never_increase_a_score(db):
    features = process_intelligence.build_review_features(_profile(), NOW, NOW - 3600)
    scoring = process_intelligence.score_review_candidate(
        features, preference={"suggestion_dampening": 5.0}
    )
    assert scoring["preference_dampening"] == 1.0
    assert scoring["review_score"] == scoring["base_review_score"]


def test_repeatedly_declined_application_stops_being_suggested(db):
    """The point of the whole mechanism: stop nagging about an app the user
    keeps declining, even after its cooldown has expired."""
    _mark_idle(db)
    # A borderline-scoring application.
    profile = _profile(memory_mb=420.0, cpu_percent=0.0)

    first = recommendation_engine.generate_application_recommendations([profile], now=NOW)
    assert len(first) == 1

    # Decline it repeatedly, then wait out the cooldown each time.
    moment = NOW
    for _ in range(4):
        recommendation_engine.apply_recommendation_feedback(first[0]["id"], "kept_open", now=moment)
        moment += recommendation_engine.KEPT_OPEN_COOLDOWN_SECONDS + 60
        again = recommendation_engine.generate_application_recommendations([profile], now=moment)
        if not again:
            break
        first = again

    preference = feedback_learning.get_application_preference("app-some")
    assert preference["suggestion_dampening"] < 1.0
    final = recommendation_engine.generate_application_recommendations([profile], now=moment)
    assert final == [], "a repeatedly declined borderline application should stop surfacing"


# ── Reset ───────────────────────────────────────────────────────────────────

def test_reset_clears_all_preferences_and_suppressions(db):
    _mark_idle(db)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)
    recommendation_engine.apply_recommendation_feedback(surfaced[0]["id"], "never_suggest", now=NOW)

    result = feedback_learning.reset_learned_preferences()

    assert result["feedback_rows_cleared"] == 1
    assert result["suppressions_cleared"] == 1
    assert db.execute("SELECT COUNT(*) AS c FROM ml_feedback").fetchone()["c"] == 0
    # Behaviour genuinely returns to default: the app can surface again.
    again = recommendation_engine.generate_application_recommendations([_profile()], now=NOW + 10)
    assert len(again) == 1


def test_reset_can_target_a_single_application(db):
    feedback_learning.record_feedback(
        feedback_learning.TARGET_RECOMMENDATION, "kept_open", application_id="app-a", now=NOW
    )
    feedback_learning.record_feedback(
        feedback_learning.TARGET_RECOMMENDATION, "kept_open", application_id="app-b", now=NOW
    )

    feedback_learning.reset_learned_preferences("app-a")

    remaining = feedback_learning.list_feedback()
    assert [r["application_id"] for r in remaining] == ["app-b"]


def test_reset_does_not_touch_measured_outcomes(db):
    db.execute(
        "INSERT INTO application_action_request (application_id, requested_at, result, resource_before_json) "
        "VALUES ('app-some', 1.0, 'closed', '{\"target_memory_mb\": 500}')"
    )
    db.commit()

    feedback_learning.reset_learned_preferences()

    assert db.execute("SELECT COUNT(*) AS c FROM application_action_request").fetchone()["c"] == 1


# ── Statistics ──────────────────────────────────────────────────────────────

def test_feedback_statistics_counts_by_decision_and_target(db):
    feedback_learning.record_feedback(
        feedback_learning.TARGET_RECOMMENDATION, "accepted", application_id="app-a", now=NOW
    )
    feedback_learning.record_feedback(
        feedback_learning.TARGET_RECOMMENDATION, "kept_open", application_id="app-b", now=NOW
    )
    feedback_learning.record_feedback(
        feedback_learning.TARGET_THRESHOLD, "approved", metric_name="cpu_percent", now=NOW
    )

    stats = feedback_learning.get_feedback_statistics()

    assert stats["total_decisions"] == 3
    assert stats["recommendation_decisions"] == 2
    assert stats["threshold_decisions"] == 1
    assert stats["accepted"] == 2  # 'accepted' + 'approved'
    assert stats["declined"] == 1
    assert stats["applications_with_feedback"] == 2


def test_optimization_outcomes_only_count_measured_successful_closures(db):
    db.executescript(
        """
        INSERT INTO application_action_request (application_id, requested_at, result, resource_before_json)
        VALUES ('app-a', 1.0, 'closed', '{"target_memory_mb": 500}');
        INSERT INTO application_action_request (application_id, requested_at, result, resource_before_json)
        VALUES ('app-b', 2.0, 'closed', '{}');
        INSERT INTO application_action_request (application_id, requested_at, result, resource_before_json)
        VALUES ('app-c', 3.0, 'still_running_after_timeout', '{"target_memory_mb": 900}');
        INSERT INTO application_action_request (application_id, requested_at, result, resource_before_json)
        VALUES ('app-d', 4.0, 'refused_policy', NULL);
        """
    )
    db.commit()

    outcomes = feedback_learning.summarize_optimization_outcomes()

    assert outcomes["closure_requests"] == 4
    assert outcomes["closures_succeeded"] == 2
    assert outcomes["closures_still_running"] == 1
    assert outcomes["closures_refused"] == 1
    # Only app-a both exited AND had a measured footprint; the app that never
    # exited contributes nothing even though its footprint was known.
    assert outcomes["measured_closures"] == 1
    assert outcomes["measured_memory_released_mb"] == 500.0


def test_optimization_outcomes_report_none_when_nothing_was_measured(db):
    outcomes = feedback_learning.summarize_optimization_outcomes()
    assert outcomes["closure_requests"] == 0
    assert outcomes["measured_memory_released_mb"] is None


# ── Structural guarantees ───────────────────────────────────────────────────

def test_feedback_never_triggers_model_retraining():
    """"Do not retrain models blindly on every feedback record" is enforced
    structurally: this module has no dependency on the model layer at all."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(feedback_learning))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert not any("anomaly_model" in name or "model_manager" in name for name in imported)

    # And no call to anything train-shaped. Checked via the AST rather than a
    # text scan, because the module's own prose explains that it does not
    # trigger retraining.
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called.add(func.id)
            elif isinstance(func, ast.Attribute):
                called.add(func.attr)
    assert not any("train" in name for name in called)


def test_feedback_module_does_not_write_prediction_or_model_tables():
    """User preferences stay separate from model predictions and outcomes:
    this module may only write its own table."""
    import inspect

    source = inspect.getsource(feedback_learning)
    for write in ("INSERT INTO ml_anomaly", "INSERT INTO ml_prediction",
                  "INSERT INTO ml_model_metadata", "INSERT INTO application_action_request",
                  "UPDATE ml_anomaly", "UPDATE ml_prediction", "UPDATE ml_model_metadata"):
        assert write not in source
