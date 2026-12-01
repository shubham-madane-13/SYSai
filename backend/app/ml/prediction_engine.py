"""
ml/prediction_engine.py – Lightweight predictive performance analysis
(Phase 4 Capability 3): short-term linear-trend forecasting for 1/5/10-minute
horizons, with an honest, widening uncertainty band and a later-backfilled
actual value so forecast accuracy can be reported truthfully.

Deliberately NOT a deep-learning/LSTM model (spec: use those only once a
simpler method is actually shown insufficient). engine.py's
compute_trend_slope intentionally returns only the slope, which is enough for
Rule E's "is this growing fast enough" question - a real forecast also needs
the intercept and residual spread, so this module fits its own linear
regression with the same np.polyfit call engine.py uses internally, rather
than stretching that function's signature to serve two different purposes.
"""

import time
from typing import Optional

try:
    import numpy as np
    _ML_AVAILABLE = True
except (ImportError, OSError):
    np = None  # type: ignore
    _ML_AVAILABLE = False

from app.database import get_connection
from app.ml.data_preparation import fetch_system_metric_range
from app.ml.feature_engineering import SYSTEM_METRIC_KEYS

MIN_FORECAST_SAMPLES = 20
DEFAULT_HORIZONS_MINUTES = (1, 5, 10)
DEFAULT_LOOKBACK_SECONDS = 600  # 10 minutes at the default 3s sampling interval

# A trend only gets labeled increasing/decreasing once it moves more than this
# fraction of the current fitted value per minute (with a small absolute
# floor so near-zero metrics don't flip labels on noise alone).
_RELATIVE_TREND_THRESHOLD = 0.02
_ABSOLUTE_TREND_FLOOR = 0.01


def _linear_fit(values: list) -> Optional[tuple]:
    """slope, intercept, residual_std of a degree-1 fit over sample index.
    None if there's nothing meaningful to fit (mirrors engine.py's own
    LinAlgError handling)."""
    clean = [v for v in values if v is not None]
    if len(clean) < 2:
        return None
    x = np.arange(len(clean), dtype=float)
    y = np.array(clean, dtype=float)
    try:
        slope, intercept = np.polyfit(x, y, 1)
    except np.linalg.LinAlgError:
        return None
    residuals = y - (slope * x + intercept)
    residual_std = float(np.std(residuals, ddof=1)) if len(clean) > 2 else 0.0
    return float(slope), float(intercept), residual_std


def _clamp_to_domain(metric_name: str, value: float) -> float:
    """
    Keep a forecast inside the metric's physically possible range.

    A linear trend extrapolated far enough will happily predict -71% CPU or a
    negative byte rate. Every metric tracked here is non-negative, and
    percentages additionally cap at 100, so an out-of-domain extrapolation is
    reported at the boundary rather than as a number that cannot occur.
    """
    clamped = max(0.0, value)
    if metric_name.endswith("_percent"):
        clamped = min(100.0, clamped)
    return clamped


def forecast_metric(
    metric_name: str,
    values: list,
    sampling_interval: float = 3.0,
    horizons_minutes: tuple = DEFAULT_HORIZONS_MINUTES,
) -> dict:
    """
    Pure computation: turns a recent run of raw metric values into a
    per-horizon forecast. Returns status="insufficient_data" (never a
    fabricated prediction) below MIN_FORECAST_SAMPLES.
    """
    clean = [v for v in values if v is not None]
    if len(clean) < MIN_FORECAST_SAMPLES:
        return {
            "status": "insufficient_data",
            "metric_name": metric_name,
            "sample_count": len(clean),
            "required": MIN_FORECAST_SAMPLES,
        }

    fit = _linear_fit(clean)
    if fit is None:
        return {
            "status": "insufficient_data",
            "metric_name": metric_name,
            "sample_count": len(clean),
            "required": MIN_FORECAST_SAMPLES,
        }
    slope, intercept, residual_std = fit

    last_x = len(clean) - 1
    fitted_current = slope * last_x + intercept
    trend_per_minute = slope / sampling_interval * 60.0

    threshold = max(abs(fitted_current) * _RELATIVE_TREND_THRESHOLD, _ABSOLUTE_TREND_FLOOR)
    if trend_per_minute > threshold:
        trend_label = "increasing"
    elif trend_per_minute < -threshold:
        trend_label = "decreasing"
    else:
        trend_label = "stable"

    predictions = []
    for horizon_minutes in horizons_minutes:
        steps_ahead = (horizon_minutes * 60.0) / sampling_interval
        future_x = last_x + steps_ahead
        predicted_value = slope * future_x + intercept
        # Uncertainty widens with distance from the observed data - a simple,
        # honest heuristic, not a statistically rigorous prediction interval.
        margin = residual_std * (1.0 + (steps_ahead ** 0.5) / 10.0)
        predictions.append({
            "horizon_minutes": horizon_minutes,
            "predicted_value": round(_clamp_to_domain(metric_name, float(predicted_value)), 3),
            "confidence_low": round(_clamp_to_domain(metric_name, float(predicted_value - margin)), 3),
            "confidence_high": round(_clamp_to_domain(metric_name, float(predicted_value + margin)), 3),
        })

    return {
        "status": "forecasted",
        "metric_name": metric_name,
        "current_value": round(clean[-1], 3),
        "fitted_current_value": round(float(fitted_current), 3),
        "trend": trend_label,
        "trend_per_minute": round(trend_per_minute, 4),
        "sample_count": len(clean),
        "predictions": predictions,
        "disclaimer": "Forecast based on a short-term linear trend; not a guarantee of future behavior.",
    }


# ── Database-facing helpers ─────────────────────────────────────────────────

def fetch_recent_metric_values(
    metric_name: str,
    end: float,
    lookback_seconds: float = DEFAULT_LOOKBACK_SECONDS,
    include_demo: bool = False,
) -> list:
    rows = fetch_system_metric_range(end - lookback_seconds, end, include_demo)
    return [r.get(metric_name) for r in rows]


def store_predictions(metric_name: str, timestamp: float, result: dict) -> list[int]:
    conn = get_connection()
    ids = []
    for p in result["predictions"]:
        cur = conn.execute(
            """INSERT INTO ml_prediction
               (timestamp, metric_name, horizon_minutes, predicted_value, confidence_low, confidence_high)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (timestamp, metric_name, p["horizon_minutes"], p["predicted_value"], p["confidence_low"], p["confidence_high"]),
        )
        ids.append(cur.lastrowid)
    conn.commit()
    return ids


def forecast_and_store(
    metric_name: str,
    end: float,
    lookback_seconds: float = DEFAULT_LOOKBACK_SECONDS,
    sampling_interval: float = 3.0,
    include_demo: bool = False,
    horizons_minutes: tuple = DEFAULT_HORIZONS_MINUTES,
) -> dict:
    values = fetch_recent_metric_values(metric_name, end, lookback_seconds, include_demo)
    result = forecast_metric(metric_name, values, sampling_interval, horizons_minutes)
    if result["status"] == "forecasted":
        store_predictions(metric_name, end, result)
    return result


def forecast_all_metrics(
    end: float,
    lookback_seconds: float = DEFAULT_LOOKBACK_SECONDS,
    sampling_interval: float = 3.0,
    include_demo: bool = False,
) -> dict:
    return {
        metric: forecast_and_store(metric, end, lookback_seconds, sampling_interval, include_demo)
        for metric in SYSTEM_METRIC_KEYS
    }


def backfill_actuals(now: Optional[float] = None, tolerance_seconds: float = 30.0) -> int:
    """
    For past predictions whose target time has now passed and whose
    actual_value is still unset, look up the real system_metric reading
    nearest that target time and fill it in. This is what lets a later
    health-score/model-accuracy view cite genuine forecast error instead of
    unverified predictions (Stage A §O).
    """
    conn = get_connection()
    now = now if now is not None else time.time()

    pending = conn.execute(
        "SELECT * FROM ml_prediction WHERE actual_value IS NULL "
        "AND (timestamp + horizon_minutes * 60) <= ?",
        (now,),
    ).fetchall()

    filled = 0
    for row in pending:
        # metric_name only ever comes from our own writes today (store_predictions
        # is always called with a name from SYSTEM_METRIC_KEYS), but this value is
        # interpolated into SQL as a column name below, which parameterization
        # can't cover - so it's whitelisted explicitly rather than trusted.
        if row["metric_name"] not in SYSTEM_METRIC_KEYS:
            continue
        target_time = row["timestamp"] + row["horizon_minutes"] * 60
        actual_row = conn.execute(
            f"SELECT {row['metric_name']} AS value FROM system_metric "
            "WHERE timestamp BETWEEN ? AND ? ORDER BY ABS(timestamp - ?) LIMIT 1",
            (target_time - tolerance_seconds, target_time + tolerance_seconds, target_time),
        ).fetchone()
        if actual_row is None or actual_row["value"] is None:
            continue
        conn.execute(
            "UPDATE ml_prediction SET actual_value = ? WHERE id = ?",
            (actual_row["value"], row["id"]),
        )
        filled += 1

    if filled:
        conn.commit()
    return filled
