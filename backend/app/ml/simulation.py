"""
ml/simulation.py – Clearly-labelled simulation mode for demonstrating the ML
capabilities when the real machine is calm.

Design, and why it differs from demo/simulator.py
-------------------------------------------------
The Phase 3 simulator injects synthetic telemetry into the live analysis
pipeline and writes it to the shared tables. That is precisely why its router
was never registered, and why a test asserts /demo/* returns 404: an exposed
endpoint that can manufacture diagnosis events would corrupt the user's real
diagnostic picture.

This module takes the opposite approach, so it can be exposed safely:

  * It writes NOTHING. No system_metric, no ml_anomaly, no diagnosis_event,
    no recommendations, no model artifact. Every result is computed and
    returned in the response and then discarded.
  * It never touches the saved production model. The anomaly demonstration
    fits a throwaway Isolation Forest in memory on the synthetic baseline.
  * It cannot close anything: nothing here reaches the closure path.

What is synthetic is the *data*; the analysis is real. Threshold learning,
forecasting, feature engineering, Isolation Forest scoring and intelligence
fusion all run through the same functions the live system uses, so what a
demo shows is genuinely what the algorithms do - not a mock-up of it.

Every payload is stamped simulated=True and carries a disclaimer, so a
simulated result can never be mistaken for a reading from this machine.
"""

import random
from typing import Callable, Optional

try:
    from sklearn.ensemble import IsolationForest
    _ML_AVAILABLE = True
except (ImportError, OSError):
    IsolationForest = None  # type: ignore
    _ML_AVAILABLE = False

from app.ml import intelligence_fusion, prediction_engine, process_intelligence, threshold_optimizer
from app.ml.data_preparation import segment_rows_into_windows
from app.ml.feature_engineering import (
    SYSTEM_METRIC_KEYS,
    build_feature_vector,
    build_process_aggregate_features,
    build_system_window_features,
    extract_time_features,
    to_numeric_vector,
)

SIMULATION_DISCLAIMER = (
    "Simulated data. These figures were generated to demonstrate the analysis and do not "
    "describe this computer. Nothing shown here was stored, and no model was trained on it."
)

# Baselines for a calm machine, used as the starting point for every scenario.
_BASE = {
    "cpu_percent": 20.0,
    "ram_percent": 45.0,
    "disk_read_bytes": 500_000.0,
    "disk_write_bytes": 300_000.0,
    "network_sent_bytes": 20_000.0,
    "network_recv_bytes": 40_000.0,
}
_NOISE = {
    "cpu_percent": 3.0,
    "ram_percent": 1.5,
    "disk_read_bytes": 80_000.0,
    "disk_write_bytes": 50_000.0,
    "network_sent_bytes": 4_000.0,
    "network_recv_bytes": 8_000.0,
}

DEFAULT_BASELINE_SAMPLES = 120
DEFAULT_EVENT_SAMPLES = 120
DEFAULT_INTERVAL_SECONDS = 3.0


def _sample(rng: random.Random, metric: str, scale: float = 1.0, offset: float = 0.0) -> float:
    value = _BASE[metric] * scale + offset + rng.gauss(0, _NOISE[metric])
    if metric.endswith("_percent"):
        return max(0.0, min(100.0, value))
    return max(0.0, value)


def _row(rng: random.Random, timestamp: float, overrides: Optional[dict] = None) -> dict:
    row = {"timestamp": timestamp, "is_demo": 1}
    for metric in SYSTEM_METRIC_KEYS:
        row[metric] = _sample(rng, metric)
    if overrides:
        row.update(overrides)
    return row


# ── Scenario generators ─────────────────────────────────────────────────────
# Each returns the event-phase overrides for sample index `i` of `total`.

def _normal(rng, i, total):
    return {}


def _cpu_ramp(rng, i, total):
    progress = i / max(total - 1, 1)
    return {"cpu_percent": _sample(rng, "cpu_percent", offset=65.0 * progress)}


def _ram_ramp(rng, i, total):
    progress = i / max(total - 1, 1)
    return {"ram_percent": _sample(rng, "ram_percent", offset=40.0 * progress)}


def _memory_pressure(rng, i, total):
    progress = i / max(total - 1, 1)
    return {
        "ram_percent": _sample(rng, "ram_percent", offset=47.0 * progress),
        # Paging shows up as disk write activity alongside the memory climb.
        "disk_write_bytes": _sample(rng, "disk_write_bytes", scale=1.0 + 12.0 * progress),
    }


def _disk_spike(rng, i, total):
    return {
        "disk_read_bytes": _sample(rng, "disk_read_bytes", scale=14.0),
        "disk_write_bytes": _sample(rng, "disk_write_bytes", scale=9.0),
    }


def _network_spike(rng, i, total):
    return {
        "network_recv_bytes": _sample(rng, "network_recv_bytes", scale=18.0),
        "network_sent_bytes": _sample(rng, "network_sent_bytes", scale=11.0),
    }


def _competing_applications(rng, i, total):
    progress = i / max(total - 1, 1)
    return {
        "cpu_percent": _sample(rng, "cpu_percent", offset=38.0 * progress),
        "ram_percent": _sample(rng, "ram_percent", offset=25.0 * progress),
        "disk_read_bytes": _sample(rng, "disk_read_bytes", scale=1.0 + 4.0 * progress),
    }


def _idle_background_app(rng, i, total):
    # The machine itself stays calm; the story is in the process snapshot.
    return {}


def _simulated_processes(scenario: str, rng: random.Random) -> list[dict]:
    """Synthetic process rows. Names carry a [Simulated] marker, matching the
    Phase 3 simulator's convention, and PIDs sit in a 9xxx range chosen to be
    implausible as real ones."""
    if scenario == "idle_background_app":
        return [
            {
                "pid": 9101, "name": "MediaSuite [Simulated]", "display_name": "Media Suite [Simulated]",
                "application_id": "sim:media-suite", "create_time": 0.0, "identity_json": None,
                "cpu_percent": 0.2, "memory_bytes": 1_650_000_000, "memory_mb": 1573.6,
                "activity_class": "Review candidate", "safety_tier": "safe_to_review",
                "open_connections": 0, "is_foreground": False, "attributed_events": [],
            },
        ]
    if scenario == "competing_applications":
        return [
            {
                "pid": 9201, "name": "BuildServer [Simulated]", "display_name": "Build Server [Simulated]",
                "application_id": "sim:build-server", "create_time": 0.0, "identity_json": None,
                "cpu_percent": 34.0, "memory_bytes": 980_000_000, "memory_mb": 934.6,
                "activity_class": "High resource consumer", "safety_tier": "review_with_caution",
                "open_connections": 4, "is_foreground": False, "attributed_events": [],
            },
            {
                "pid": 9202, "name": "Browser [Simulated]", "display_name": "Browser [Simulated]",
                "application_id": "sim:browser", "create_time": 0.0, "identity_json": None,
                "cpu_percent": 12.0, "memory_bytes": 1_400_000_000, "memory_mb": 1335.1,
                "activity_class": "Review candidate", "safety_tier": "safe_to_review",
                "open_connections": 11, "is_foreground": False, "attributed_events": [],
            },
            {
                "pid": 9203, "name": "SyncAgent [Simulated]", "display_name": "Sync Agent [Simulated]",
                "application_id": "sim:sync-agent", "create_time": 0.0, "identity_json": None,
                "cpu_percent": 6.0, "memory_bytes": 320_000_000, "memory_mb": 305.2,
                "activity_class": "Background process", "safety_tier": "review_with_caution",
                "open_connections": 3, "is_foreground": False, "attributed_events": [],
            },
        ]
    return []


SCENARIOS: dict[str, dict] = {
    "normal": {
        "label": "Normal resource usage",
        "description": "A calm machine. Demonstrates that stable behaviour produces no anomalies and a healthy baseline.",
        "generator": _normal,
        "primary_metric": "cpu_percent",
    },
    "cpu_ramp": {
        "label": "Gradually increasing CPU usage",
        "description": "CPU climbs steadily. Demonstrates trend detection and CPU forecasting.",
        "generator": _cpu_ramp,
        "primary_metric": "cpu_percent",
    },
    "ram_ramp": {
        "label": "Gradually increasing RAM usage",
        "description": "Memory climbs steadily. Demonstrates forecasting a resource towards its learned warning threshold.",
        "generator": _ram_ramp,
        "primary_metric": "ram_percent",
    },
    "memory_pressure": {
        "label": "Simulated memory pressure",
        "description": "Memory climbs sharply with paging-like disk writes. Demonstrates multi-resource corroboration.",
        "generator": _memory_pressure,
        "primary_metric": "ram_percent",
    },
    "disk_spike": {
        "label": "Unusual disk activity",
        "description": "Disk throughput jumps far above the learned range. Demonstrates anomaly detection on a non-percentage metric.",
        "generator": _disk_spike,
        "primary_metric": "disk_read_bytes",
    },
    "network_spike": {
        "label": "Unusual network activity",
        "description": "Network throughput jumps sharply. Demonstrates anomaly detection on network metrics.",
        "generator": _network_spike,
        "primary_metric": "network_recv_bytes",
    },
    "competing_applications": {
        "label": "Multiple competing applications",
        "description": "Several applications contend for CPU, memory and disk at once. Demonstrates review scoring across competing processes.",
        "generator": _competing_applications,
        "primary_metric": "cpu_percent",
    },
    "idle_background_app": {
        "label": "Idle background application consuming memory",
        "description": "The machine is calm but one background application holds significant memory. Demonstrates review scoring without resource pressure.",
        "generator": _idle_background_app,
        "primary_metric": "ram_percent",
    },
}


def list_scenarios() -> list[dict]:
    return [
        {"key": key, "label": meta["label"], "description": meta["description"]}
        for key, meta in SCENARIOS.items()
    ]


def generate_scenario(
    scenario: str,
    baseline_samples: int = DEFAULT_BASELINE_SAMPLES,
    event_samples: int = DEFAULT_EVENT_SAMPLES,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    seed: int = 42,
) -> dict:
    """Synthetic telemetry: a calm baseline phase followed by the scenario's
    event phase. Seeded, so a demonstration is reproducible."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario!r}")

    rng = random.Random(seed)
    generator: Callable = SCENARIOS[scenario]["generator"]

    baseline_rows = [_row(rng, i * interval_seconds) for i in range(baseline_samples)]
    event_rows = [
        _row(rng, (baseline_samples + i) * interval_seconds, generator(rng, i, event_samples))
        for i in range(event_samples)
    ]

    return {
        "baseline_rows": baseline_rows,
        "event_rows": event_rows,
        "process_snapshots": _simulated_processes(scenario, rng),
        "interval_seconds": interval_seconds,
    }


def _window_features(rows: list[dict]) -> list[dict]:
    features = []
    for window in segment_rows_into_windows(rows):
        built = build_system_window_features(window)
        if built is not None:
            features.append(
                build_feature_vector(built, build_process_aggregate_features([]),
                                     extract_time_features(built["window_end"]))
            )
    return features


def _demonstrate_anomaly_detection(baseline_rows: list[dict], event_rows: list[dict]) -> dict:
    """
    Fit a throwaway Isolation Forest on the synthetic baseline and score the
    event phase with it.

    Deliberately in-memory: model_manager is never called, so the saved
    production model is neither read nor replaced, and the simulation cannot
    train the real model by accident.
    """
    baseline_features = _window_features(baseline_rows)
    event_features = _window_features(event_rows)

    if len(baseline_features) < 3 or not event_features:
        return {
            "available": False,
            "detail": "Not enough synthetic windows to fit a demonstration model.",
        }

    names = sorted(baseline_features[0].keys())
    train = [to_numeric_vector(row, names) for row in baseline_features]
    test = [to_numeric_vector(row, names) for row in event_features]

    model = IsolationForest(n_estimators=100, contamination="auto", random_state=42)
    model.fit(train)

    flags = [bool(p == -1) for p in model.predict(test)]
    baseline_flags = [bool(p == -1) for p in model.predict(train)]

    return {
        "available": True,
        "model": "IsolationForest (in-memory, discarded after this response)",
        "baseline_windows": len(train),
        "event_windows": len(test),
        "event_windows_flagged": sum(flags),
        "baseline_windows_flagged": sum(baseline_flags),
        "detail": (
            f"A model fitted on {len(train)} calm windows flagged "
            f"{sum(flags)} of {len(test)} event windows as unusual."
        ),
    }


def run_scenario(
    scenario: str,
    baseline_samples: int = DEFAULT_BASELINE_SAMPLES,
    event_samples: int = DEFAULT_EVENT_SAMPLES,
    seed: int = 42,
) -> dict:
    """
    Run a scenario through the real analysis functions and return what they
    produced. Nothing is persisted and no production state is touched.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario!r}")

    meta = SCENARIOS[scenario]
    data = generate_scenario(scenario, baseline_samples, event_samples, seed=seed)
    baseline_rows, event_rows = data["baseline_rows"], data["event_rows"]
    primary = meta["primary_metric"]

    # Threshold learning, from the calm phase only - the same exclusion
    # principle the live learner applies to known-anomalous periods.
    baseline_values = [row[primary] for row in baseline_rows]
    threshold = threshold_optimizer.recommend_threshold(primary, baseline_values)

    # Forecasting, from the event phase, where the trend lives.
    event_values = [row[primary] for row in event_rows]
    forecast = prediction_engine.forecast_metric(
        primary, event_values, sampling_interval=data["interval_seconds"]
    )

    anomaly = _demonstrate_anomaly_detection(baseline_rows, event_rows)

    # Fusion: what the ML signal looks like once corroboration is considered.
    crossed = []
    if threshold.get("status") == "proposed" and threshold.get("warning_threshold") is not None:
        latest = event_values[-1]
        if latest > threshold["warning_threshold"]:
            crossed.append(primary)
    fusion = intelligence_fusion.fuse(
        {"is_anomaly": anomaly.get("event_windows_flagged", 0) > 0,
         "anomaly_score": None} if anomaly.get("available") else None,
        {"anomalous_metrics": crossed},
    )

    # Application review scoring, for the process-centric scenarios.
    application_review = []
    for profile in data["process_snapshots"]:
        features = process_intelligence.build_review_features(
            profile, now=10_000.0, last_foreground_at=10_000.0 - 45 * 60
        )
        if features is None:
            continue
        scoring = process_intelligence.score_review_candidate(features)
        application_review.append({
            "display_name": features["display_name"],
            "application_id": features["application_id"],
            "memory_mb": features["memory_mb"],
            "cpu_percent": features["cpu_percent"],
            "review_score": scoring["review_score"],
            "components": scoring["components"],
            "caution_notes": features["caution_notes"],
        })

    return {
        "simulated": True,
        "disclaimer": SIMULATION_DISCLAIMER,
        "scenario": {"key": scenario, "label": meta["label"], "description": meta["description"]},
        "samples": {
            "baseline": len(baseline_rows),
            "event": len(event_rows),
            "interval_seconds": data["interval_seconds"],
        },
        "primary_metric": primary,
        "series": {
            "baseline": [round(v, 2) for v in baseline_values],
            "event": [round(v, 2) for v in event_values],
        },
        "adaptive_threshold": threshold,
        "forecast": forecast,
        "anomaly_detection": anomaly,
        "fusion": fusion,
        "application_review": application_review,
        "persisted": False,
    }
