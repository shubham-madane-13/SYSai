"""
ml/health_score.py – Explainable 0-100 system health score (Phase 4) plus the
optimization statistics that sit beside it on the dashboard.

The constraint that shapes the whole design is the spec's: "Do not penalize
normal high usage merely because it is high." A score built on absolute
cutoffs would mark a developer workstation that habitually runs at 70% RAM as
unhealthy forever, which is exactly the Phase 3 behaviour Phase 4 exists to
fix. So resource pressure is measured against this machine's *learned and
approved* adaptive thresholds (ml/threshold_optimizer.py): usage inside the
learned normal range costs nothing, no matter how high it looks in absolute
terms. Where no threshold has been approved yet, that metric contributes no
pressure deduction at all and says so, rather than guessing.

The score is a sum of named deductions from 100, never an opaque number -
every component, its weight and its driver are returned alongside it.
"""

import json
import logging
import time
from typing import Optional

from app.database import get_connection
from app.ml import feedback_learning, threshold_optimizer
from app.ml.feature_engineering import SYSTEM_METRIC_KEYS

logger = logging.getLogger("systemos.ml.health_score")

# Bands straight from the spec.
HEALTH_BANDS = (
    (85, "Healthy"),
    (70, "Good"),
    (50, "Moderate"),
    (30, "Poor"),
    (0, "Critical"),
)

# Maximum points each component may deduct. Sums to 100.
DEDUCTION_WEIGHTS = {
    "resource_pressure": 30,
    "sustained_utilization": 25,
    "anomaly_evidence": 25,
    "predictive_warnings": 12,
    "historical_trends": 8,
}

SEVERITY_FRACTION = {"HIGH": 1.0, "MEDIUM": 0.6, "LOW": 0.2}

# A trend only counts against health once it is rising by more than this
# fraction of the metric's learned normal range per minute.
TREND_SIGNIFICANCE_RATIO = 0.02


def band_for_score(score: float) -> str:
    for minimum, label in HEALTH_BANDS:
        if score >= minimum:
            return label
    return "Critical"


def _pressure_for_metric(current: Optional[float], threshold: Optional[dict]) -> Optional[float]:
    """
    0.0 when usage is inside the learned normal range - however high that
    range is - rising to 1.0 at the learned critical threshold. None when no
    approved threshold exists, so the caller can exclude the metric rather
    than invent a penalty for it.
    """
    if current is None or not threshold:
        return None
    normal_high = threshold.get("normal_high")
    critical = threshold.get("critical_threshold")
    if normal_high is None:
        return None
    if current <= normal_high:
        return 0.0
    if critical is None or critical <= normal_high:
        return 1.0
    return min((current - normal_high) / (critical - normal_high), 1.0)


def compute_health_score(inputs: dict) -> dict:
    """
    Pure computation over gathered inputs:
        current_metrics:     {metric: value}
        thresholds:          {metric: approved threshold row or None}
        sustained_metrics:   list[str]
        active_events:       list[{severity}]
        predicted_breaches:  list[{metric_name, horizon_minutes, predicted_value, threshold}]
        metric_trends:       {metric: per-minute change}
    """
    current_metrics = inputs.get("current_metrics") or {}
    thresholds = inputs.get("thresholds") or {}
    sustained_metrics = list(inputs.get("sustained_metrics") or [])
    active_events = list(inputs.get("active_events") or [])
    predicted_breaches = list(inputs.get("predicted_breaches") or [])
    metric_trends = inputs.get("metric_trends") or {}

    deductions: dict[str, dict] = {}
    contributing_resources: list[dict] = []

    # ── Resource pressure, relative to learned normal ──
    pressures = {}
    for metric in SYSTEM_METRIC_KEYS:
        pressure = _pressure_for_metric(current_metrics.get(metric), thresholds.get(metric))
        if pressure is not None:
            pressures[metric] = pressure

    if pressures:
        worst_metric = max(pressures, key=lambda m: pressures[m])
        worst = pressures[worst_metric]
        deductions["resource_pressure"] = {
            "fraction": round(worst, 3),
            "points": round(worst * DEDUCTION_WEIGHTS["resource_pressure"], 1),
            "driver": worst_metric if worst > 0 else None,
            "detail": (
                f"{worst_metric} is above its learned normal range."
                if worst > 0
                else "All metrics with a learned baseline are inside their normal range."
            ),
        }
        if worst > 0:
            contributing_resources.append({
                "metric": worst_metric,
                "reason": "above learned normal range",
                "current_value": current_metrics.get(worst_metric),
                "normal_high": (thresholds.get(worst_metric) or {}).get("normal_high"),
            })
    else:
        deductions["resource_pressure"] = {
            "fraction": 0.0,
            "points": 0.0,
            "driver": None,
            "detail": (
                "No adaptive thresholds have been approved yet, so resource pressure is not "
                "scored. Approve learned thresholds to enable it."
            ),
        }

    # ── Sustained utilization (persistence, not instantaneous spikes) ──
    sustained_fraction = (
        len(sustained_metrics) / len(SYSTEM_METRIC_KEYS) if SYSTEM_METRIC_KEYS else 0.0
    )
    deductions["sustained_utilization"] = {
        "fraction": round(sustained_fraction, 3),
        "points": round(sustained_fraction * DEDUCTION_WEIGHTS["sustained_utilization"], 1),
        "driver": sustained_metrics[0] if sustained_metrics else None,
        "detail": (
            f"{len(sustained_metrics)} metric(s) have been anomalous long enough to count as "
            "sustained."
            if sustained_metrics
            else "No sustained anomalous conditions."
        ),
    }
    for metric in sustained_metrics:
        contributing_resources.append({
            "metric": metric,
            "reason": "sustained anomalous condition",
            "current_value": current_metrics.get(metric),
        })

    # ── Anomaly evidence (worst active diagnosis) ──
    severities = [SEVERITY_FRACTION.get((e.get("severity") or "").upper(), 0.0) for e in active_events]
    anomaly_fraction = max(severities) if severities else 0.0
    deductions["anomaly_evidence"] = {
        "fraction": round(anomaly_fraction, 3),
        "points": round(anomaly_fraction * DEDUCTION_WEIGHTS["anomaly_evidence"], 1),
        "driver": f"{len(active_events)} active event(s)" if active_events else None,
        "detail": (
            f"{len(active_events)} active diagnosis event(s); worst severity contributes "
            f"{int(anomaly_fraction * 100)}% of this component."
            if active_events
            else "No active diagnosis events."
        ),
    }

    # ── Predictive warnings ──
    breach_fraction = (
        min(len(predicted_breaches) / len(SYSTEM_METRIC_KEYS), 1.0) if SYSTEM_METRIC_KEYS else 0.0
    )
    deductions["predictive_warnings"] = {
        "fraction": round(breach_fraction, 3),
        "points": round(breach_fraction * DEDUCTION_WEIGHTS["predictive_warnings"], 1),
        "driver": predicted_breaches[0]["metric_name"] if predicted_breaches else None,
        "detail": (
            f"{len(predicted_breaches)} forecast(s) cross a learned warning threshold within "
            "their horizon."
            if predicted_breaches
            else "No forecasts currently cross a learned warning threshold."
        ),
    }
    for breach in predicted_breaches:
        contributing_resources.append({
            "metric": breach["metric_name"],
            "reason": f"forecast to exceed warning threshold within {breach['horizon_minutes']} min",
            "predicted_value": breach.get("predicted_value"),
        })

    # ── Historical trends ──
    rising = []
    for metric, per_minute in metric_trends.items():
        if per_minute is None or per_minute <= 0:
            continue
        threshold = thresholds.get(metric) or {}
        normal_high = threshold.get("normal_high")
        normal_low = threshold.get("normal_low")
        if normal_high is None or normal_low is None:
            continue
        span = max(normal_high - normal_low, 1e-9)
        if per_minute / span >= TREND_SIGNIFICANCE_RATIO:
            rising.append(metric)

    trend_fraction = min(len(rising) / len(SYSTEM_METRIC_KEYS), 1.0) if SYSTEM_METRIC_KEYS else 0.0
    deductions["historical_trends"] = {
        "fraction": round(trend_fraction, 3),
        "points": round(trend_fraction * DEDUCTION_WEIGHTS["historical_trends"], 1),
        "driver": rising[0] if rising else None,
        "detail": (
            f"{len(rising)} metric(s) are rising meaningfully relative to their learned range."
            if rising
            else "No significant upward trends relative to learned ranges."
        ),
    }

    total_deduction = sum(d["points"] for d in deductions.values())
    score = round(max(0.0, min(100.0, 100.0 - total_deduction)), 1)

    return {
        "score": score,
        "band": band_for_score(score),
        "total_deduction": round(total_deduction, 1),
        "deductions": deductions,
        "contributing_resources": contributing_resources,
        "weights": dict(DEDUCTION_WEIGHTS),
        "note": (
            "Usage inside this machine's learned normal range is not penalised, however high it "
            "is in absolute terms."
        ),
    }


# ── Input gathering ─────────────────────────────────────────────────────────

def gather_health_inputs(is_demo: bool = False) -> dict:
    """Read everything compute_health_score() needs from SQLite and the live
    persistence state."""
    conn = get_connection()

    row = conn.execute(
        "SELECT * FROM system_metric WHERE is_demo = ? ORDER BY timestamp DESC LIMIT 1",
        (1 if is_demo else 0,),
    ).fetchone()
    current_metrics = {}
    if row is not None:
        record = dict(row)
        current_metrics = {metric: record.get(metric) for metric in SYSTEM_METRIC_KEYS}

    thresholds = {
        metric: threshold_optimizer.get_current_approved(metric)
        for metric in SYSTEM_METRIC_KEYS
    }

    try:
        from app.diagnosis.persistence import get_all_states

        prefix = "demo:" if is_demo else ""
        sustained_metrics = [
            key[len(prefix):]
            for key, state in get_all_states().items()
            if key.startswith(prefix) and state.is_sustained
        ]
    except Exception:
        sustained_metrics = []

    active_events = [
        dict(r) for r in conn.execute(
            "SELECT severity FROM diagnosis_event WHERE status = 'active' AND is_demo = ?",
            (1 if is_demo else 0,),
        ).fetchall()
    ]

    predicted_breaches = []
    for metric in SYSTEM_METRIC_KEYS:
        threshold = thresholds.get(metric)
        warning = (threshold or {}).get("warning_threshold")
        if warning is None:
            continue
        prediction = conn.execute(
            "SELECT * FROM ml_prediction WHERE metric_name = ? ORDER BY timestamp DESC, horizon_minutes ASC LIMIT 1",
            (metric,),
        ).fetchone()
        if prediction is None:
            continue
        predicted = prediction["predicted_value"]
        if predicted is not None and predicted > warning:
            predicted_breaches.append({
                "metric_name": metric,
                "horizon_minutes": prediction["horizon_minutes"],
                "predicted_value": predicted,
                "threshold": warning,
            })

    metric_trends = {}
    for metric in SYSTEM_METRIC_KEYS:
        prediction = conn.execute(
            "SELECT * FROM ml_prediction WHERE metric_name = ? ORDER BY timestamp DESC LIMIT 1",
            (metric,),
        ).fetchone()
        if prediction is None:
            continue
        horizon = prediction["horizon_minutes"] or 1
        current = current_metrics.get(metric)
        if current is None or prediction["predicted_value"] is None:
            continue
        metric_trends[metric] = (prediction["predicted_value"] - current) / horizon

    return {
        "current_metrics": current_metrics,
        "thresholds": thresholds,
        "sustained_metrics": sustained_metrics,
        "active_events": active_events,
        "predicted_breaches": predicted_breaches,
        "metric_trends": metric_trends,
    }


# ── Snapshots: current vs previous, and why it moved ────────────────────────

def _describe_change(current: dict, previous: Optional[dict]) -> Optional[str]:
    if previous is None:
        return "First recorded health score; no previous score to compare against."

    delta = round(current["score"] - previous["score"], 1)
    if abs(delta) < 0.1:
        return "Unchanged from the previous score."

    try:
        previous_deductions = json.loads(previous["deductions_json"] or "{}")
    except (TypeError, ValueError):
        previous_deductions = {}

    biggest_component, biggest_shift = None, 0.0
    for name, detail in current["deductions"].items():
        before = (previous_deductions.get(name) or {}).get("points", 0.0)
        shift = detail["points"] - before
        if abs(shift) > abs(biggest_shift):
            biggest_component, biggest_shift = name, shift

    direction = "improved" if delta > 0 else "declined"
    if biggest_component is None:
        return f"Score {direction} by {abs(delta)} points."

    driver = current["deductions"][biggest_component].get("driver")
    driver_text = f" ({driver})" if driver else ""
    movement = "increased" if biggest_shift > 0 else "decreased"
    return (
        f"Score {direction} by {abs(delta)} points, mainly because "
        f"{biggest_component.replace('_', ' ')} {movement} by "
        f"{abs(round(biggest_shift, 1))} points{driver_text}."
    )


def get_previous_snapshot(is_demo: bool = False) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM health_score_snapshot WHERE is_demo = ? ORDER BY timestamp DESC LIMIT 1",
        (1 if is_demo else 0,),
    ).fetchone()
    return dict(row) if row else None


def compute_and_store_health_score(is_demo: bool = False, now: Optional[float] = None) -> dict:
    """Compute the score, explain how it moved, and persist a snapshot."""
    now = now if now is not None else time.time()
    result = compute_health_score(gather_health_inputs(is_demo))

    previous = get_previous_snapshot(is_demo)
    reason = _describe_change(result, previous)

    conn = get_connection()
    conn.execute(
        """INSERT INTO health_score_snapshot
           (timestamp, is_demo, score, band, deductions_json, contributing_resources_json,
            reason_for_change)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            now,
            1 if is_demo else 0,
            result["score"],
            result["band"],
            json.dumps(result["deductions"]),
            json.dumps(result["contributing_resources"]),
            reason,
        ),
    )
    conn.commit()

    result["previous_score"] = previous["score"] if previous else None
    result["previous_band"] = previous["band"] if previous else None
    result["reason_for_change"] = reason
    return result


# ── Optimization statistics ─────────────────────────────────────────────────

def get_optimization_statistics() -> dict:
    """
    The dashboard's optimization figures. Reuses feedback_learning's outcome
    and feedback summaries rather than re-deriving them, and reports None for
    anything not actually measured.
    """
    conn = get_connection()
    outcomes = feedback_learning.summarize_optimization_outcomes()
    feedback_stats = feedback_learning.get_feedback_statistics()

    applications_reviewed = conn.execute(
        "SELECT COUNT(DISTINCT application_id) AS c FROM application_recommendation"
    ).fetchone()["c"]
    suggestions_generated = conn.execute(
        "SELECT COUNT(*) AS c FROM application_recommendation"
    ).fetchone()["c"]
    resolved_anomalies = conn.execute(
        "SELECT COUNT(*) AS c FROM diagnosis_event WHERE status = 'resolved'"
    ).fetchone()["c"]
    unresolved_problems = conn.execute(
        "SELECT COUNT(*) AS c FROM diagnosis_event WHERE status = 'active'"
    ).fetchone()["c"]

    cpu_improvement = _measured_cpu_improvement(conn)

    return {
        "applications_reviewed": applications_reviewed,
        "suggestions_generated": suggestions_generated,
        "suggestions_accepted": feedback_stats["accepted"],
        "suggestions_declined": feedback_stats["declined"],
        "applications_successfully_closed": outcomes["closures_succeeded"],
        "actual_ram_improvement_mb": outcomes["measured_memory_released_mb"],
        "actual_cpu_improvement_percent": cpu_improvement,
        "resolved_anomalies": resolved_anomalies,
        "unresolved_performance_problems": unresolved_problems,
        "closure_outcomes": outcomes["by_result"],
        "note": (
            "RAM and CPU figures come only from before/after measurements around successful "
            "closures. System-wide resource use also changes for unrelated reasons, so these are "
            "measurements, not attributed savings."
        ),
    }


def _measured_cpu_improvement(conn) -> Optional[float]:
    """Mean measured CPU drop across successful closures that have both a
    before and an after reading. None when nothing qualifies."""
    rows = conn.execute(
        "SELECT resource_before_json, resource_after_json FROM application_action_request "
        "WHERE result = 'closed'"
    ).fetchall()

    deltas = []
    for row in rows:
        try:
            before = json.loads(row["resource_before_json"] or "{}")
            after = json.loads(row["resource_after_json"] or "{}")
        except (TypeError, ValueError):
            continue
        before_cpu, after_cpu = before.get("cpu_percent"), after.get("cpu_percent")
        if before_cpu is None or after_cpu is None:
            continue
        deltas.append(before_cpu - after_cpu)

    if not deltas:
        return None
    return round(sum(deltas) / len(deltas), 2)
