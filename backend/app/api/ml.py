"""
api/ml.py – The /ml API surface for Phase 4.

Follows the existing Phase 3 router conventions: an APIRouter with a prefix,
tight Pydantic validation on inputs, plain dicts out, and HTTPException for
not-found.

Two safety notes about this surface specifically:

  * There is no endpoint that takes a PID. The only closure route is scoped to
    an approved recommendation, which is what keeps the spec's "never expose an
    unrestricted process termination endpoint" true at the HTTP layer and not
    just in the service beneath it. The spec sketches this route as
    /ml/applications/{id}/request-close; it is deliberately mounted under
    /ml/application-recommendations/{id} instead, because the id that matters
    for authorization is the recommendation's, and naming it anything else
    would invite a caller to pass a process id.

  * Every read endpoint degrades rather than failing when the ML subsystem
    isn't ready: an untrained model reports "calibrating", not a 500.
"""

import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.database import get_connection, set_setting
from app.ml import (
    anomaly_model,
    feedback_learning,
    health_score,
    ml_settings,
    model_manager,
    prediction_engine,
    simulation,
    threshold_optimizer,
    training_coordinator,
)
from app.ml.data_preparation import MIN_TRAINING_WINDOWS
from app.ml.feature_engineering import SYSTEM_METRIC_KEYS
from app.ml.schemas import (
    CloseRequest,
    MlSettingsUpdate,
    RecommendationFeedbackRequest,
    ResetPreferencesRequest,
    SimulationRunRequest,
    ThresholdRecommendRequest,
    RetrainRequest,
)
from app.ml import recommendation_engine
from app.services import application_closure

router = APIRouter(prefix="/ml", tags=["ml"])


def _validate_metric(metric: str) -> str:
    if metric not in SYSTEM_METRIC_KEYS:
        raise HTTPException(status_code=400, detail=f"Unknown metric '{metric}'")
    return metric


# ── Status & overview ───────────────────────────────────────────────────────

@router.get("/status")
def get_ml_status():
    """Cheap, frequently-polled summary of whether ML is on and ready."""
    metadata = model_manager.get_model_metadata(anomaly_model.MODEL_NAME)
    training = training_coordinator.get_training_status()
    return {
        "ml_enabled": ml_settings.is_ml_enabled(),
        "anomaly_model": {
            "trained": metadata is not None and metadata.get("status") == "active",
            "status": (metadata or {}).get("status", "not_trained"),
            "version": (metadata or {}).get("version"),
            "algorithm": (metadata or {}).get("algorithm"),
            "training_sample_count": (metadata or {}).get("training_sample_count"),
            "trained_at": (metadata or {}).get("trained_at"),
        },
        "training_in_progress": training.get("running", False),
        "minimum_training_windows": MIN_TRAINING_WINDOWS,
        "calibrating": metadata is None,
    }


@router.get("/overview")
def get_ml_overview():
    """One call backing the AI Overview view, so it doesn't need six."""
    conn = get_connection()
    status = get_ml_status()

    active_anomalies = conn.execute(
        "SELECT COUNT(*) AS c FROM ml_anomaly WHERE is_demo = 0 AND timestamp >= ?",
        (time.time() - 3600,),
    ).fetchone()["c"]

    approved = {
        metric: threshold_optimizer.get_current_approved(metric) for metric in SYSTEM_METRIC_KEYS
    }
    pending = {
        metric: threshold_optimizer.get_latest_proposal(metric) for metric in SYSTEM_METRIC_KEYS
    }
    predictions_available = conn.execute(
        "SELECT COUNT(*) AS c FROM ml_prediction"
    ).fetchone()["c"]

    # Computed on demand when nothing has been recorded yet, so a freshly
    # installed system shows a real score instead of a blank panel. Cheap
    # (a handful of reads) - unlike training, which is never auto-triggered.
    latest_health = health_score.get_previous_snapshot()
    if latest_health is None:
        computed = health_score.compute_and_store_health_score()
        latest_health = {
            "score": computed["score"],
            "band": computed["band"],
            "reason_for_change": computed["reason_for_change"],
            "timestamp": None,
        }

    return {
        "ml_status": status,
        "health_score": {
            "score": latest_health.get("score"),
            "band": latest_health.get("band"),
            "reason_for_change": latest_health.get("reason_for_change"),
            "computed_at": latest_health.get("timestamp"),
        },
        "active_anomalies_last_hour": active_anomalies,
        "adaptive_thresholds": {
            "approved_count": sum(1 for v in approved.values() if v),
            "pending_count": sum(1 for v in pending.values() if v),
            "tracked_metrics": list(SYSTEM_METRIC_KEYS),
        },
        "predictions_available": predictions_available,
        "pending_recommendations": len(recommendation_engine.list_pending_recommendations(limit=100)),
    }


@router.get("/models")
def list_models():
    return {"models": model_manager.list_model_metadata()}


# ── Adaptive thresholds ─────────────────────────────────────────────────────

@router.get("/thresholds")
def get_thresholds():
    """Current vs proposed, side by side, for every tracked metric - which is
    what the approval view needs to show."""
    out = []
    for metric in SYSTEM_METRIC_KEYS:
        out.append({
            "metric_name": metric,
            "approved": threshold_optimizer.get_current_approved(metric),
            "proposed": threshold_optimizer.get_latest_proposal(metric),
        })
    return {"thresholds": out, "adaptive_thresholds_enabled": ml_settings.are_adaptive_thresholds_enabled()}


@router.post("/thresholds/recommend")
def recommend_thresholds(body: ThresholdRecommendRequest):
    end = time.time()
    start = end - body.lookback_hours * 3600

    if body.metric:
        metric = _validate_metric(body.metric)
        return {"proposals": {metric: threshold_optimizer.recommend_and_store(metric, start, end)}}

    return {"proposals": threshold_optimizer.recommend_all_metrics(start, end)}


@router.post("/thresholds/{metric}/apply")
def apply_threshold(metric: str):
    _validate_metric(metric)
    applied = threshold_optimizer.apply_adaptive_threshold(metric)
    if applied is None:
        raise HTTPException(status_code=404, detail=f"No pending threshold proposal for '{metric}'")
    return {"applied": applied}


@router.post("/thresholds/{metric}/reject")
def reject_threshold(metric: str):
    _validate_metric(metric)
    if not threshold_optimizer.reject_adaptive_threshold(metric):
        raise HTTPException(status_code=404, detail=f"No pending threshold proposal for '{metric}'")
    return {"rejected": True, "metric_name": metric}


# ── Anomalies & predictions ─────────────────────────────────────────────────

@router.get("/anomalies")
def get_ml_anomalies(
    limit: int = Query(50, ge=1, le=500),
    live_only: bool = True,
):
    conn = get_connection()
    if live_only:
        rows = conn.execute(
            "SELECT * FROM ml_anomaly WHERE is_demo = 0 ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM ml_anomaly ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()

    import json

    anomalies = []
    for row in rows:
        d = dict(row)
        for field in ("contributing_features_json", "corroborating_sources_json"):
            raw = d.pop(field, None)
            try:
                d[field.replace("_json", "")] = json.loads(raw) if raw else []
            except (TypeError, ValueError):
                d[field.replace("_json", "")] = []
        anomalies.append(d)
    return {"count": len(anomalies), "anomalies": anomalies}


@router.get("/predictions")
def get_predictions(limit_per_metric: int = Query(3, ge=1, le=10)):
    """Latest forecasts per metric. Metrics without enough history simply
    don't appear - predictions are never fabricated to fill the view."""
    conn = get_connection()
    out = {}
    for metric in SYSTEM_METRIC_KEYS:
        rows = conn.execute(
            "SELECT * FROM ml_prediction WHERE metric_name = ? "
            "ORDER BY timestamp DESC, horizon_minutes ASC LIMIT ?",
            (metric, limit_per_metric),
        ).fetchall()
        if rows:
            out[metric] = [dict(r) for r in rows]
    return {
        "predictions": out,
        "forecast_horizon_minutes": ml_settings.get_forecast_horizon_minutes(),
        "disclaimer": "Forecasts are based on short-term trends and are not guarantees.",
    }


@router.post("/predictions/refresh")
def refresh_predictions():
    """Recompute forecasts for every metric now."""
    end = time.time()
    return {"forecasts": prediction_engine.forecast_all_metrics(end)}


# ── Application recommendations ─────────────────────────────────────────────

@router.get("/application-recommendations")
def get_application_recommendations(limit: int = Query(20, ge=1, le=100)):
    return {"recommendations": recommendation_engine.list_pending_recommendations(limit=limit)}


@router.post("/application-recommendations/{recommendation_id}/feedback")
def submit_recommendation_feedback(recommendation_id: int, body: RecommendationFeedbackRequest):
    updated = recommendation_engine.apply_recommendation_feedback(
        recommendation_id, body.decision, snooze_minutes=body.snooze_minutes
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"No recommendation with id {recommendation_id}")
    return {"recommendation": updated}


@router.post("/application-recommendations/{recommendation_id}/request-close")
def request_close(recommendation_id: int, body: CloseRequest):
    """
    Attempt a graceful close of the application behind an *accepted*
    recommendation. The service re-validates the process independently; an
    unapproved or no-longer-valid target is refused with the reason, not an
    error.
    """
    outcome = application_closure.request_application_closure(
        recommendation_id, timeout_seconds=body.timeout_seconds
    )
    return outcome


@router.get("/actions")
def list_actions(
    limit: int = Query(50, ge=1, le=200),
    application_id: Optional[str] = None,
):
    """Closure audit trail, including refusals."""
    return {"actions": application_closure.list_action_requests(limit=limit, application_id=application_id)}


@router.get("/actions/{action_id}")
def get_action_status(action_id: int):
    action = application_closure.get_action_request(action_id)
    if action is None:
        raise HTTPException(status_code=404, detail=f"No action request with id {action_id}")
    return action


# ── Health score & statistics ───────────────────────────────────────────────

@router.get("/health-score")
def get_health_score(recompute: bool = False):
    if recompute:
        return health_score.compute_and_store_health_score()

    snapshot = health_score.get_previous_snapshot()
    if snapshot is None:
        return health_score.compute_and_store_health_score()

    import json

    return {
        "score": snapshot["score"],
        "band": snapshot["band"],
        "reason_for_change": snapshot["reason_for_change"],
        "computed_at": snapshot["timestamp"],
        "deductions": json.loads(snapshot["deductions_json"] or "{}"),
        "contributing_resources": json.loads(snapshot["contributing_resources_json"] or "[]"),
        "weights": dict(health_score.DEDUCTION_WEIGHTS),
    }


@router.get("/optimization-statistics")
def get_optimization_statistics():
    return health_score.get_optimization_statistics()


# ── Feedback ────────────────────────────────────────────────────────────────

@router.get("/feedback")
def get_feedback(
    limit: int = Query(100, ge=1, le=500),
    application_id: Optional[str] = None,
):
    return {
        "statistics": feedback_learning.get_feedback_statistics(),
        "feedback": feedback_learning.list_feedback(limit=limit, application_id=application_id),
    }


@router.get("/feedback/preferences/{application_id}")
def get_application_preference(application_id: str):
    return feedback_learning.get_application_preference(application_id)


@router.post("/feedback/reset")
def reset_preferences(body: ResetPreferencesRequest):
    return feedback_learning.reset_learned_preferences(body.application_id)


# ── Training ────────────────────────────────────────────────────────────────

@router.post("/retrain")
def retrain(body: RetrainRequest):
    """Start a background training run. A second request while one is running
    is rejected rather than queued."""
    result = training_coordinator.start_training(lookback_seconds=body.lookback_hours * 3600)
    if not result["started"]:
        return result
    return result


@router.get("/retrain/status")
def retrain_status():
    return training_coordinator.get_training_status()


# ── Settings ────────────────────────────────────────────────────────────────

# ── Simulation (clearly labelled, writes nothing) ──────────────────────────

@router.get("/simulation/scenarios")
def list_simulation_scenarios():
    return {"scenarios": simulation.list_scenarios(), "simulated": True}


@router.post("/simulation/run")
def run_simulation(body: SimulationRunRequest):
    """
    Run a synthetic scenario through the real analysis functions.

    Unlike the Phase 3 demo simulator, this persists nothing and never touches
    the saved model: results are computed for the response and discarded. That
    is what makes it safe to expose, where injecting synthetic telemetry into
    the live pipeline over HTTP is not.
    """
    try:
        return simulation.run_scenario(
            body.scenario,
            baseline_samples=body.baseline_samples,
            event_samples=body.event_samples,
            seed=body.seed,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Settings ────────────────────────────────────────────────────────────────

@router.get("/settings")
def get_ml_settings():
    return ml_settings.get_all_ml_settings()


@router.post("/settings")
def update_ml_settings(body: MlSettingsUpdate):
    updates = body.model_dump(exclude_none=True)

    if "ml_excluded_applications" in updates:
        updates["ml_excluded_applications"] = ml_settings.set_excluded_applications(
            updates["ml_excluded_applications"]
        )

    for key, value in updates.items():
        if key == "ml_excluded_applications":
            continue  # already persisted above, as JSON
        if isinstance(value, bool):
            set_setting(key, "1" if value else "0")
        else:
            set_setting(key, str(value))

    return {"updated": updates, "current": ml_settings.get_all_ml_settings()}
