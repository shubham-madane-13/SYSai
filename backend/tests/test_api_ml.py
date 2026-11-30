"""
tests/test_api_ml.py - The /ml API surface.

Uses the shared `api_client` / `real_db` fixtures from conftest.py, so these
run against the real production schema from init_db() rather than a
hand-written copy of it.
"""

import json

import pytest

from app.ml import feature_engineering, ml_settings, training_coordinator


METRICS = list(feature_engineering.SYSTEM_METRIC_KEYS)


# ── Status & overview ───────────────────────────────────────────────────────

def test_status_reports_calibrating_before_any_training(api_client):
    body = api_client.get("/ml/status").json()

    assert body["ml_enabled"] is True
    assert body["calibrating"] is True
    assert body["anomaly_model"]["trained"] is False
    assert body["training_in_progress"] is False


def test_overview_works_with_an_empty_database(api_client):
    """An untrained, freshly-installed system must render, not 500."""
    response = api_client.get("/ml/overview")

    assert response.status_code == 200
    body = response.json()
    assert body["health_score"]["score"] is not None  # computed on demand
    assert body["adaptive_thresholds"]["approved_count"] == 0
    assert body["pending_recommendations"] == 0


def test_models_list_is_empty_initially(api_client):
    assert api_client.get("/ml/models").json() == {"models": []}


# ── Thresholds ──────────────────────────────────────────────────────────────

def test_thresholds_lists_every_tracked_metric(api_client):
    body = api_client.get("/ml/thresholds").json()

    assert [t["metric_name"] for t in body["thresholds"]] == METRICS
    assert all(t["approved"] is None and t["proposed"] is None for t in body["thresholds"])


def test_threshold_recommend_reports_insufficient_data_without_history(api_client):
    body = api_client.post("/ml/thresholds/recommend", json={"metric": "cpu_percent"}).json()
    assert body["proposals"]["cpu_percent"]["status"] == "insufficient_data"


def test_threshold_recommend_and_apply_round_trip(api_client, real_db):
    # Timestamps must sit inside the endpoint's lookback window, which is
    # relative to now - not epoch 0.
    import time as _time

    now = _time.time()
    for i in range(60):
        real_db.execute(
            "INSERT INTO system_metric (timestamp, is_demo, cpu_percent) VALUES (?, 0, ?)",
            (now - (60 - i) * 3, 20.0 + (i % 7)),
        )
    real_db.commit()

    proposed = api_client.post(
        "/ml/thresholds/recommend", json={"metric": "cpu_percent", "lookback_hours": 24}
    ).json()
    assert proposed["proposals"]["cpu_percent"]["status"] == "proposed"

    applied = api_client.post("/ml/thresholds/cpu_percent/apply").json()
    assert applied["applied"]["status"] == "approved"

    listed = api_client.get("/ml/thresholds").json()
    cpu = next(t for t in listed["thresholds"] if t["metric_name"] == "cpu_percent")
    assert cpu["approved"] is not None


def test_apply_without_a_proposal_is_404(api_client):
    assert api_client.post("/ml/thresholds/cpu_percent/apply").status_code == 404


def test_reject_without_a_proposal_is_404(api_client):
    assert api_client.post("/ml/thresholds/cpu_percent/reject").status_code == 404


def test_unknown_metric_is_rejected(api_client):
    assert api_client.post("/ml/thresholds/not_a_metric/apply").status_code == 400
    assert api_client.post(
        "/ml/thresholds/recommend", json={"metric": "not_a_metric"}
    ).status_code == 400


# ── Anomalies & predictions ─────────────────────────────────────────────────

def test_anomalies_endpoint_parses_json_columns(api_client, real_db):
    real_db.execute(
        "INSERT INTO ml_anomaly (timestamp, is_demo, anomaly_score, severity, "
        "contributing_features_json, resource, model_version, fused_severity, "
        "corroborating_sources_json) "
        "VALUES (1.0, 0, 0.8, 'HIGH', '[{\"feature\": \"cpu_percent_mean\"}]', 'system', '1', "
        "'MEDIUM', '[\"ml_anomaly\", \"statistical_anomaly\"]')"
    )
    real_db.commit()

    body = api_client.get("/ml/anomalies").json()

    assert body["count"] == 1
    anomaly = body["anomalies"][0]
    assert anomaly["contributing_features"][0]["feature"] == "cpu_percent_mean"
    assert anomaly["corroborating_sources"] == ["ml_anomaly", "statistical_anomaly"]


def test_anomalies_excludes_demo_rows_by_default(api_client, real_db):
    real_db.execute(
        "INSERT INTO ml_anomaly (timestamp, is_demo, anomaly_score, severity, "
        "contributing_features_json) VALUES (1.0, 1, 0.9, 'HIGH', '[]')"
    )
    real_db.commit()

    assert api_client.get("/ml/anomalies").json()["count"] == 0
    assert api_client.get("/ml/anomalies?live_only=false").json()["count"] == 1


def test_predictions_omits_metrics_without_forecasts(api_client):
    body = api_client.get("/ml/predictions").json()
    assert body["predictions"] == {}
    assert "not guarantees" in body["disclaimer"]


def test_predictions_returns_stored_forecasts(api_client, real_db):
    real_db.execute(
        "INSERT INTO ml_prediction (timestamp, metric_name, horizon_minutes, predicted_value, "
        "confidence_low, confidence_high) VALUES (1.0, 'ram_percent', 5, 88.0, 80.0, 96.0)"
    )
    real_db.commit()

    body = api_client.get("/ml/predictions").json()
    assert body["predictions"]["ram_percent"][0]["predicted_value"] == 88.0


# ── Recommendations, feedback and closure ──────────────────────────────────

def _insert_recommendation(conn, status="pending", application_id="app-some", pid=4242):
    cur = conn.execute(
        "INSERT INTO application_recommendation (application_id, pid, process_create_time, "
        "display_name, review_score, reasoning_json, safety_tier, status, created_at, resolved_at) "
        "VALUES (?, ?, 1000.0, 'Some App', 65.0, '{}', 'safe_to_review', ?, 1.0, 2.0)",
        (application_id, pid, status),
    )
    conn.commit()
    return cur.lastrowid


def test_application_recommendations_lists_pending(api_client, real_db):
    _insert_recommendation(real_db)
    body = api_client.get("/ml/application-recommendations").json()
    assert len(body["recommendations"]) == 1
    assert body["recommendations"][0]["application_id"] == "app-some"


def test_feedback_decision_updates_status_and_records_feedback(api_client, real_db):
    recommendation_id = _insert_recommendation(real_db)

    body = api_client.post(
        f"/ml/application-recommendations/{recommendation_id}/feedback",
        json={"decision": "kept_open"},
    ).json()

    assert body["recommendation"]["status"] == "kept_open"
    assert api_client.get("/ml/feedback").json()["statistics"]["declined"] == 1


def test_feedback_rejects_an_unknown_decision(api_client, real_db):
    recommendation_id = _insert_recommendation(real_db)
    response = api_client.post(
        f"/ml/application-recommendations/{recommendation_id}/feedback",
        json={"decision": "terminate_now"},
    )
    assert response.status_code == 422


def test_feedback_on_missing_recommendation_is_404(api_client):
    assert api_client.post(
        "/ml/application-recommendations/9999/feedback", json={"decision": "kept_open"}
    ).status_code == 404


def test_close_request_is_refused_without_approval(api_client, real_db):
    """The HTTP layer must not be a way around "no approval, no action"."""
    recommendation_id = _insert_recommendation(real_db, status="pending")

    body = api_client.post(
        f"/ml/application-recommendations/{recommendation_id}/request-close", json={}
    ).json()

    assert body["result"] == "refused_not_authorized"
    assert body["closed"] is False


def test_close_request_body_cannot_specify_a_pid(api_client, real_db):
    """Extra fields are forbidden, so a caller cannot smuggle in a target."""
    recommendation_id = _insert_recommendation(real_db, status="accepted")
    response = api_client.post(
        f"/ml/application-recommendations/{recommendation_id}/request-close",
        json={"pid": 1234},
    )
    assert response.status_code == 422


def test_no_ml_route_accepts_a_pid_path_parameter(api_client):
    """Structural check: there is no unrestricted termination endpoint."""
    from app.api import ml as ml_api

    for route in ml_api.router.routes:
        assert "{pid}" not in route.path, f"{route.path} must not be addressed by PID"


def test_actions_audit_trail_is_exposed(api_client, real_db):
    recommendation_id = _insert_recommendation(real_db, status="pending")
    api_client.post(f"/ml/application-recommendations/{recommendation_id}/request-close", json={})

    actions = api_client.get("/ml/actions").json()["actions"]
    assert len(actions) == 1
    assert actions[0]["result"] == "refused_not_authorized"

    detail = api_client.get(f"/ml/actions/{actions[0]['id']}").json()
    assert detail["id"] == actions[0]["id"]


def test_missing_action_is_404(api_client):
    assert api_client.get("/ml/actions/9999").status_code == 404


# ── Health score & statistics ───────────────────────────────────────────────

def test_health_score_is_computed_on_first_request(api_client):
    body = api_client.get("/ml/health-score").json()

    assert 0 <= body["score"] <= 100
    assert body["band"] in ("Healthy", "Good", "Moderate", "Poor", "Critical")
    assert set(body["deductions"].keys()) == set(body["weights"].keys())


def test_health_score_recompute_flag_stores_a_new_snapshot(api_client, real_db):
    api_client.get("/ml/health-score")
    api_client.get("/ml/health-score?recompute=true")

    count = real_db.execute("SELECT COUNT(*) AS c FROM health_score_snapshot").fetchone()["c"]
    assert count == 2


def test_optimization_statistics_report_none_when_unmeasured(api_client):
    body = api_client.get("/ml/optimization-statistics").json()
    assert body["actual_ram_improvement_mb"] is None
    assert body["actual_cpu_improvement_percent"] is None


# ── Feedback preferences & reset ────────────────────────────────────────────

def test_preference_and_reset_round_trip(api_client, real_db):
    recommendation_id = _insert_recommendation(real_db)
    for _ in range(2):
        api_client.post(
            f"/ml/application-recommendations/{recommendation_id}/feedback",
            json={"decision": "kept_open"},
        )

    preference = api_client.get("/ml/feedback/preferences/app-some").json()
    assert preference["suggestion_dampening"] < 1.0

    reset = api_client.post("/ml/feedback/reset", json={}).json()
    assert reset["feedback_rows_cleared"] == 2

    after = api_client.get("/ml/feedback/preferences/app-some").json()
    assert after["suggestion_dampening"] == 1.0


# ── Training ────────────────────────────────────────────────────────────────

def test_retrain_reports_insufficient_data_without_history(api_client):
    training_coordinator.reset_for_tests()
    body = api_client.post("/ml/retrain", json={"lookback_hours": 1}).json()
    assert body["started"] is True

    # Let the background job settle, then confirm it reported honestly.
    import time as _time

    for _ in range(50):
        status = api_client.get("/ml/retrain/status").json()
        if not status["running"]:
            break
        _time.sleep(0.1)

    status = api_client.get("/ml/retrain/status").json()
    assert status["running"] is False
    assert status["last_result"]["status"] == "insufficient_data"


def test_concurrent_training_is_rejected_not_queued():
    """Clicking retrain twice must not start two jobs."""
    training_coordinator.reset_for_tests()
    blocker = {"release": False}

    def _slow_trainer():
        import time as _time

        while not blocker["release"]:
            _time.sleep(0.01)
        return {"status": "trained"}

    first = training_coordinator.start_training(trainer=_slow_trainer)
    assert first["started"] is True

    second = training_coordinator.start_training(trainer=_slow_trainer)
    assert second["started"] is False
    assert second["already_running"] is True

    blocker["release"] = True
    import time as _time

    for _ in range(100):
        if not training_coordinator.get_training_status()["running"]:
            break
        _time.sleep(0.05)
    assert training_coordinator.get_training_status()["running"] is False


# ── Settings ────────────────────────────────────────────────────────────────

def test_ml_settings_defaults(api_client):
    body = api_client.get("/ml/settings").json()

    assert body["ml_enabled"] is True
    assert body["ml_adaptive_thresholds_enabled"] is True
    assert body["ml_forecast_horizon_minutes"] == 10
    assert body["ml_excluded_applications"] == []
    # The ML view edits the existing idle threshold rather than a second one.
    assert body["idle_suggestion_threshold_minutes"] == 5


def test_ml_settings_update_round_trip(api_client):
    body = api_client.post(
        "/ml/settings",
        json={
            "ml_enabled": False,
            "ml_forecast_horizon_minutes": 5,
            "ml_excluded_applications": ["app-b", "app-a", "app-a"],
            "idle_suggestion_threshold_minutes": 30,
        },
    ).json()

    current = body["current"]
    assert current["ml_enabled"] is False
    assert current["ml_forecast_horizon_minutes"] == 5
    assert current["ml_excluded_applications"] == ["app-a", "app-b"]  # deduped and sorted
    assert current["idle_suggestion_threshold_minutes"] == 30


def test_ml_settings_validation_rejects_out_of_range(api_client):
    assert api_client.post("/ml/settings", json={"ml_forecast_horizon_minutes": 9999}).status_code == 422
    assert api_client.post("/ml/settings", json={"unknown_key": 1}).status_code == 422


def test_disabling_ml_stops_the_pipeline_step(api_client, real_db):
    """Disabling ML must leave the Phase 3 pipeline untouched, not just hide
    the UI."""
    from collections import deque

    from app.services import ml_pipeline

    api_client.post("/ml/settings", json={"ml_enabled": False})
    assert ml_settings.is_ml_enabled() is False

    history = {m: deque([10.0] * 10) for m in METRICS}
    assert ml_pipeline.run_ml_anomaly_detection({"timestamp": 1.0}, [], history) is None


def test_excluded_application_is_never_recommended(api_client, real_db):
    from app.diagnosis.process_analyzer import CLASS_REVIEW_CANDIDATE
    from app.ml import recommendation_engine

    api_client.post("/ml/settings", json={"ml_excluded_applications": ["app-excluded"]})
    real_db.execute(
        "INSERT INTO application_activity VALUES ('app-excluded', 'Excluded App', 1.0)"
    )
    real_db.commit()

    profile = {
        "pid": 100, "create_time": 1.0, "name": "excluded.exe",
        "display_name": "Excluded App", "application_id": "app-excluded",
        "activity_class": CLASS_REVIEW_CANDIDATE, "safety_tier": "safe_to_review",
        "memory_mb": 1400.0, "cpu_percent": 0.1, "open_connections": 0,
        "is_foreground": False, "attributed_events": [],
    }

    surfaced = recommendation_engine.generate_application_recommendations([profile], now=100_000.0)
    assert surfaced == []


# ── Browser tab closure (kept separate from OS process closure) ────────────

def test_tab_closure_requires_explicit_approval(api_client):
    response = api_client.post("/browser-activity/7/request-close", json={"approved": False})
    assert response.status_code == 400


def test_approved_tab_closure_queues_for_the_extension(api_client):
    queued = api_client.post(
        "/browser-activity/7/request-close",
        json={"approved": True, "browser": "Google Chrome", "title": "Some Tab"},
    ).json()
    assert queued["queued"] is True

    pending = api_client.get("/browser-activity/close-requests/pending").json()["requests"]
    assert len(pending) == 1 and pending[0]["tab_id"] == 7

    reported = api_client.post(
        f"/browser-activity/close-requests/{queued['request_id']}/result",
        json={"succeeded": True, "detail": "closed by extension"},
    ).json()
    assert reported["status"] == "completed"
    assert api_client.get("/browser-activity/close-requests/pending").json()["requests"] == []


def test_tab_close_result_for_missing_request_is_404(api_client):
    assert api_client.post(
        "/browser-activity/close-requests/9999/result", json={"succeeded": True}
    ).status_code == 404


# ── Existing Phase 3 surface must be unaffected ────────────────────────────

def test_phase3_endpoints_still_respond(api_client):
    assert api_client.get("/health").status_code == 200
    assert api_client.get("/settings").status_code == 200
    assert api_client.get("/metrics/current").status_code == 200


def test_demo_router_is_still_not_exposed(api_client):
    """Registering the ML router must not have changed this deliberate gap."""
    assert api_client.get("/demo/scenarios").status_code == 404
