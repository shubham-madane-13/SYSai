"""
ml/schemas.py – Request models for the /ml API.

Only *inputs* are modelled strictly. Responses are returned as plain dicts,
matching the convention the existing Phase 3 routers already use (api/metrics.py,
api/processes.py), so the frontend's hand-written TypeScript interfaces stay the
single source of truth for response shape rather than being duplicated here.

Inputs are validated tightly - the closure and feedback endpoints change real
state, so loose validation there would be a safety problem, not just untidy.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class ThresholdRecommendRequest(BaseModel):
    """Recompute threshold proposals. `metric` recomputes one metric; omitted
    recomputes all tracked metrics."""
    model_config = {"extra": "forbid"}

    metric: Optional[str] = None
    lookback_hours: float = Field(24.0, ge=0.25, le=720.0)


class RecommendationFeedbackRequest(BaseModel):
    """The four actions the spec names, nothing else. 'accepted' authorizes a
    later closure attempt; it does not itself close anything."""
    model_config = {"extra": "forbid"}

    decision: Literal["accepted", "kept_open", "snoozed", "never_suggest"]
    snooze_minutes: int = Field(60, ge=1, le=10080)


class CloseRequest(BaseModel):
    """Body for a closure attempt. There is intentionally no pid field: the
    target comes from the approved recommendation, never from the caller, so
    this can never become an arbitrary process-termination endpoint."""
    model_config = {"extra": "forbid"}

    timeout_seconds: float = Field(10.0, ge=1.0, le=60.0)


class RetrainRequest(BaseModel):
    model_config = {"extra": "forbid"}

    lookback_hours: float = Field(24.0, ge=0.25, le=720.0)


class MlSettingsUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    ml_enabled: Optional[bool] = None
    ml_adaptive_thresholds_enabled: Optional[bool] = None
    ml_forecast_horizon_minutes: Optional[int] = Field(None, ge=1, le=120)
    ml_retrain_frequency_hours: Optional[float] = Field(None, ge=0.5, le=720.0)
    ml_excluded_applications: Optional[list[str]] = None
    idle_suggestion_threshold_minutes: Optional[int] = Field(None, ge=1, le=1440)


class SimulationRunRequest(BaseModel):
    """Run a labelled synthetic scenario. Bounded sample counts keep a
    demonstration cheap — this is for showing behaviour, not benchmarking."""
    model_config = {"extra": "forbid"}

    scenario: str
    baseline_samples: int = Field(120, ge=30, le=600)
    event_samples: int = Field(120, ge=30, le=600)
    seed: int = Field(42, ge=0, le=1_000_000)


class ResetPreferencesRequest(BaseModel):
    """Scope a preference reset to one application, or omit to clear all."""
    model_config = {"extra": "forbid"}

    application_id: Optional[str] = None


class TabCloseRequest(BaseModel):
    """Approval must be explicit and in-band; a tab is never queued for
    closure by default."""
    model_config = {"extra": "forbid"}

    approved: bool
    browser: Optional[str] = None
    title: Optional[str] = None


class TabCloseResult(BaseModel):
    model_config = {"extra": "forbid"}

    succeeded: bool
    detail: Optional[str] = None
