"""
ml/ml_settings.py – Typed access to the Phase 4 ML settings.

These live in the same app_settings KV table as the Phase 3 settings (one
place for settings, read live on every access so changes take effect without
a restart - the same property diagnosis/anomaly.py already relies on).

There is deliberately no separate ML "idle duration" setting: the spec lists
one under ML Settings, but idle_suggestion_threshold_minutes already owns that
concept, and two competing idle thresholds would be a bug waiting to happen.
It is exposed through this module so the ML Settings view can edit the real
one.
"""

import json
import logging
from typing import Optional

from app.database import get_setting, set_setting

logger = logging.getLogger("systemos.ml.settings")

ML_SETTINGS_KEYS = (
    "ml_enabled",
    "ml_adaptive_thresholds_enabled",
    "ml_forecast_horizon_minutes",
    "ml_retrain_frequency_hours",
    "ml_excluded_applications",
    # Reused, not duplicated - see module docstring.
    "idle_suggestion_threshold_minutes",
)


def _as_bool(raw: Optional[str], default: bool = True) -> bool:
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def is_ml_enabled() -> bool:
    return _as_bool(get_setting("ml_enabled", "1"))


def are_adaptive_thresholds_enabled() -> bool:
    return _as_bool(get_setting("ml_adaptive_thresholds_enabled", "1"))


def get_forecast_horizon_minutes() -> int:
    try:
        return int(float(get_setting("ml_forecast_horizon_minutes", "10")))
    except (TypeError, ValueError):
        return 10


def get_retrain_frequency_hours() -> float:
    try:
        return float(get_setting("ml_retrain_frequency_hours", "24"))
    except (TypeError, ValueError):
        return 24.0


def get_excluded_applications() -> list[str]:
    """Application ids the user never wants ML suggestions for. Malformed
    stored values degrade to an empty list rather than raising, so a bad
    setting can't break the analysis pipeline."""
    raw = get_setting("ml_excluded_applications", "[]")
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        logger.warning("ml_excluded_applications is not valid JSON; treating as empty")
        return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def is_application_excluded(application_id: Optional[str]) -> bool:
    if not application_id:
        return False
    return application_id in get_excluded_applications()


def set_excluded_applications(application_ids: list[str]) -> list[str]:
    cleaned = sorted({str(a) for a in application_ids if a})
    set_setting("ml_excluded_applications", json.dumps(cleaned))
    return cleaned


def get_all_ml_settings() -> dict:
    return {
        "ml_enabled": is_ml_enabled(),
        "ml_adaptive_thresholds_enabled": are_adaptive_thresholds_enabled(),
        "ml_forecast_horizon_minutes": get_forecast_horizon_minutes(),
        "ml_retrain_frequency_hours": get_retrain_frequency_hours(),
        "ml_excluded_applications": get_excluded_applications(),
        "idle_suggestion_threshold_minutes": int(
            float(get_setting("idle_suggestion_threshold_minutes", "5"))
        ),
    }
