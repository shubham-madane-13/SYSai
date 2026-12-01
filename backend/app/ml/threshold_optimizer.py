"""
ml/threshold_optimizer.py – Per-machine adaptive threshold learning
(Phase 4 Capability 1).

Deliberately NOT called from services/pipeline.py or on any per-tick cadence
(spec: "Do not update thresholds on every collection cycle"). It is a
periodic/on-demand computation: recommend_and_store() proposes a new
threshold, apply_adaptive_threshold() is the one explicit approval step that
makes a proposal live, mirroring how /settings already requires an explicit
write and never changes thresholds behind the user's back.

Uses a hybrid strategy per spec Decision 3: percentiles anchor the actual
normal/warning/critical boundaries (explainable, matches the illustrative
"Normal range / Warning / Critical" shape), while rolling mean/std/median/MAD/
EMA are reported alongside as supporting, human-readable context rather than
being re-derived from engine.py's fixed p50/p90/p95/p99 output (so this
module adds its own percentile helper instead of touching the heavily-tested
statistics/engine.py at all).
"""

import json
import time
from typing import Optional

try:
    import numpy as np
    _ML_AVAILABLE = True
except (ImportError, OSError):
    np = None  # type: ignore
    _ML_AVAILABLE = False

from app.database import get_connection
from app.ml import feedback_learning
from app.ml.data_preparation import fetch_known_anomaly_intervals, fetch_system_metric_range
from app.ml.feature_engineering import SYSTEM_METRIC_KEYS

MIN_THRESHOLD_SAMPLES = 30
# Samples needed for full (1.0) confidence; below this, confidence scales
# linearly. At the default 3s sampling interval, 500 samples is ~25 minutes.
CONFIDENCE_FULL_SAMPLES = 500
# A newly-learned normal_high more than this fraction away from the currently
# *approved* one is flagged for human review rather than silently applied -
# spec: "Prevent continuous resource pressure from becoming the new normal."
SHIFT_WARNING_RATIO = 0.3


def _ema(values: list[float], alpha: float = 0.1) -> float:
    ema = values[0]
    for v in values[1:]:
        ema = alpha * v + (1 - alpha) * ema
    return float(ema)


def compute_learned_baseline(values: list) -> Optional[dict]:
    """Rolling median/MAD/mean/std/EMA/percentiles for one metric's raw
    values. Returns None below MIN_THRESHOLD_SAMPLES - a short history isn't
    a baseline, it's noise."""
    clean = [v for v in values if v is not None]
    if len(clean) < MIN_THRESHOLD_SAMPLES:
        return None

    arr = np.array(clean, dtype=float)
    median = float(np.median(arr))
    mad = float(np.median(np.abs(arr - median)))

    return {
        "sample_count": len(clean),
        "median": median,
        "mad": mad,
        "robust_std": mad * 1.4826,  # consistent scale estimator vs. std under normality
        "mean": float(np.mean(arr)),
        "std": float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0,
        "ema": _ema(clean),
        "p10": float(np.percentile(arr, 10)),
        "p90": float(np.percentile(arr, 90)),
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
    }


def recommend_threshold(metric_name: str, values: list, previous: Optional[dict] = None) -> dict:
    """
    Pure computation: turns raw metric values (+ optionally the currently
    approved threshold, for shift detection) into a threshold proposal. Does
    not touch the database - see recommend_and_store() for that.
    """
    baseline = compute_learned_baseline(values)
    if baseline is None:
        return {
            "status": "insufficient_data",
            "metric_name": metric_name,
            "sample_count": len(values),
            "required": MIN_THRESHOLD_SAMPLES,
        }

    normal_low = max(0.0, baseline["p10"])
    normal_high = baseline["p90"]
    warning_threshold = baseline["p95"]
    critical_threshold = baseline["p99"]
    confidence = round(min(1.0, baseline["sample_count"] / CONFIDENCE_FULL_SAMPLES), 3)

    shift_warning = None
    previous_high = previous.get("normal_high") if previous else None
    if previous_high:
        shift_ratio = abs(normal_high - previous_high) / previous_high
        if shift_ratio >= SHIFT_WARNING_RATIO:
            shift_warning = (
                f"Learned normal range shifted {shift_ratio * 100:.0f}% from the currently "
                f"approved threshold ({previous_high:.1f} -> {normal_high:.1f}); review before "
                "approving, since sustained resource pressure can otherwise be learned as the "
                "new normal."
            )

    return {
        "status": "proposed",
        "metric_name": metric_name,
        "normal_low": round(normal_low, 3),
        "normal_high": round(normal_high, 3),
        "warning_threshold": round(warning_threshold, 3),
        "critical_threshold": round(critical_threshold, 3),
        "confidence": confidence,
        "sample_count": baseline["sample_count"],
        "supporting_stats": {
            "median": round(baseline["median"], 3),
            "mean": round(baseline["mean"], 3),
            "std": round(baseline["std"], 3),
            "mad": round(baseline["mad"], 3),
            "ema": round(baseline["ema"], 3),
        },
        "shift_warning": shift_warning,
    }


# ── Database-facing helpers ─────────────────────────────────────────────────

def fetch_metric_history(
    metric_name: str,
    start: float,
    end: float,
    include_demo: bool = False,
    exclude_known_anomalies: bool = True,
) -> list:
    """One metric's raw values in [start, end], reusing data_preparation's
    existing fetch/exclusion logic rather than re-querying from scratch."""
    rows = fetch_system_metric_range(start, end, include_demo)
    if exclude_known_anomalies:
        intervals = fetch_known_anomaly_intervals(start, end, include_demo)
        if intervals:
            rows = [
                r for r in rows
                if not any(a_start <= r["timestamp"] <= a_end for a_start, a_end in intervals)
            ]
    return [r.get(metric_name) for r in rows]


def get_current_approved(metric_name: str) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM adaptive_threshold WHERE metric_name = ? AND status = 'approved' "
        "ORDER BY computed_at DESC LIMIT 1",
        (metric_name,),
    ).fetchone()
    return _row_to_dict(row)


def get_latest_proposal(metric_name: str) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM adaptive_threshold WHERE metric_name = ? AND status = 'proposed' "
        "ORDER BY computed_at DESC LIMIT 1",
        (metric_name,),
    ).fetchone()
    return _row_to_dict(row)


def _row_to_dict(row) -> Optional[dict]:
    if row is None:
        return None
    d = dict(row)
    d["supporting_stats"] = json.loads(d.pop("supporting_stats_json") or "{}")
    return d


def store_proposal(proposal: dict) -> int:
    conn = get_connection()
    cur = conn.execute(
        """INSERT INTO adaptive_threshold
           (metric_name, computed_at, normal_low, normal_high, warning_threshold,
            critical_threshold, confidence, sample_count, supporting_stats_json,
            shift_warning, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed')""",
        (
            proposal["metric_name"],
            time.time(),
            proposal["normal_low"],
            proposal["normal_high"],
            proposal["warning_threshold"],
            proposal["critical_threshold"],
            proposal["confidence"],
            proposal["sample_count"],
            json.dumps(proposal["supporting_stats"]),
            proposal["shift_warning"],
        ),
    )
    conn.commit()
    return cur.lastrowid


def recommend_and_store(
    metric_name: str,
    start: float,
    end: float,
    include_demo: bool = False,
) -> dict:
    """End-to-end: fetch history (excluding known anomalies), compare against
    the currently approved threshold, and persist the result as a new
    'proposed' row if there's enough data. Returns the proposal dict with its
    new row id attached (when stored)."""
    values = fetch_metric_history(metric_name, start, end, include_demo, exclude_known_anomalies=True)
    previous = get_current_approved(metric_name)
    proposal = recommend_threshold(metric_name, values, previous=previous)
    if proposal["status"] == "proposed":
        proposal["id"] = store_proposal(proposal)
    return proposal


def apply_adaptive_threshold(metric_name: str, now: Optional[float] = None) -> Optional[dict]:
    """Approve the latest pending proposal for a metric. Any previously
    approved threshold for that metric is marked 'superseded' (never deleted,
    so the change history stays intact)."""
    proposal = get_latest_proposal(metric_name)
    if proposal is None:
        return None

    now = now if now is not None else time.time()
    conn = get_connection()
    conn.execute(
        "UPDATE adaptive_threshold SET status = 'superseded' WHERE metric_name = ? AND status = 'approved'",
        (metric_name,),
    )
    conn.execute(
        "UPDATE adaptive_threshold SET status = 'approved', applied_at = ? WHERE id = ?",
        (now, proposal["id"]),
    )
    conn.commit()

    feedback_learning.record_feedback(
        target_type=feedback_learning.TARGET_THRESHOLD,
        user_decision="approved",
        target_id=proposal["id"],
        metric_name=metric_name,
        now=now,
    )
    return get_current_approved(metric_name)


def reject_adaptive_threshold(metric_name: str, now: Optional[float] = None) -> bool:
    """Reject the latest pending proposal for a metric. Returns False if
    there was nothing pending to reject."""
    proposal = get_latest_proposal(metric_name)
    if proposal is None:
        return False

    now = now if now is not None else time.time()
    conn = get_connection()
    conn.execute("UPDATE adaptive_threshold SET status = 'rejected' WHERE id = ?", (proposal["id"],))
    conn.commit()

    feedback_learning.record_feedback(
        target_type=feedback_learning.TARGET_THRESHOLD,
        user_decision="rejected",
        target_id=proposal["id"],
        metric_name=metric_name,
        now=now,
    )
    return True


def recommend_all_metrics(start: float, end: float, include_demo: bool = False) -> dict[str, dict]:
    """Convenience wrapper over recommend_and_store for every tracked system
    metric - what a manual "recompute thresholds" action/endpoint would call."""
    return {
        metric: recommend_and_store(metric, start, end, include_demo)
        for metric in SYSTEM_METRIC_KEYS
    }
