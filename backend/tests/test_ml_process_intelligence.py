"""
tests/test_ml_process_intelligence.py - Unit tests for app.ml.process_intelligence
(explainable application review scoring, Phase 4 Capability 4).
"""

import sqlite3

import pytest

from app.diagnosis.process_analyzer import (
    CLASS_BACKGROUND_PROC,
    CLASS_INSUFFICIENT_INFO,
    CLASS_PROTECTED_SYSTEM,
    CLASS_REVIEW_CANDIDATE,
)
from app.ml import process_intelligence


def _profile(**overrides):
    base = {
        "pid": 100,
        "name": "someapp.exe",
        "display_name": "Some App",
        "application_id": "app-some",
        "activity_class": CLASS_REVIEW_CANDIDATE,
        "safety_tier": "safe_to_review",
        "memory_mb": 750.0,
        "cpu_percent": 0.1,
        "open_connections": 0,
        "is_foreground": False,
        "attributed_events": [],
    }
    base.update(overrides)
    return base


# ── Eligibility gating ──────────────────────────────────────────────────────

def test_protected_system_process_is_never_eligible_for_review():
    profile = _profile(activity_class=CLASS_PROTECTED_SYSTEM, safety_tier="protected_system")
    assert process_intelligence.build_review_features(profile, now=1000.0) is None


def test_protected_safety_tier_alone_blocks_review_even_with_other_class():
    profile = _profile(activity_class=CLASS_BACKGROUND_PROC, safety_tier="protected_system")
    assert process_intelligence.build_review_features(profile, now=1000.0) is None


def test_insufficient_information_process_is_never_eligible_for_review():
    profile = _profile(activity_class=CLASS_INSUFFICIENT_INFO, safety_tier="uncertain")
    assert process_intelligence.build_review_features(profile, now=1000.0) is None


def test_foreground_application_is_not_a_review_candidate():
    profile = _profile(is_foreground=True)
    assert process_intelligence.build_review_features(profile, now=1000.0) is None


def test_eligible_background_app_produces_features():
    profile = _profile()
    features = process_intelligence.build_review_features(profile, now=1000.0, last_foreground_at=400.0)
    assert features is not None
    assert features["application_id"] == "app-some"
    assert features["idle_seconds"] == 600.0
    assert features["memory_mb"] == 750.0


# ── Caution notes (uncertainty must stay visible) ───────────────────────────

def test_missing_foreground_record_is_flagged_not_assumed_idle():
    features = process_intelligence.build_review_features(_profile(), now=1000.0, last_foreground_at=None)
    assert features["idle_seconds"] is None
    assert any("not necessarily zero" in note for note in features["caution_notes"])


def test_open_network_connections_are_flagged_as_possible_background_work():
    features = process_intelligence.build_review_features(
        _profile(open_connections=3), now=1000.0, last_foreground_at=400.0
    )
    assert any("background" in note.lower() for note in features["caution_notes"])


# ── Scoring ─────────────────────────────────────────────────────────────────

def test_score_is_zero_for_a_fresh_low_footprint_app():
    features = process_intelligence.build_review_features(
        _profile(memory_mb=0.0, cpu_percent=0.0), now=1000.0, last_foreground_at=1000.0
    )
    scoring = process_intelligence.score_review_candidate(features)
    assert scoring["review_score"] == 0.0


def test_long_idle_high_memory_app_scores_higher_than_brief_idle_small_app():
    heavy = process_intelligence.build_review_features(
        _profile(memory_mb=1400.0), now=10_000.0, last_foreground_at=10_000.0 - 3600
    )
    light = process_intelligence.build_review_features(
        _profile(memory_mb=120.0), now=10_000.0, last_foreground_at=10_000.0 - 60
    )
    assert process_intelligence.score_review_candidate(heavy)["review_score"] > \
        process_intelligence.score_review_candidate(light)["review_score"]


def test_low_cpu_alone_cannot_produce_a_meaningful_score():
    """Mirrors the existing Phase 3 safety invariant: idle CPU on its own is
    never evidence that an application is unnecessary."""
    features = process_intelligence.build_review_features(
        _profile(memory_mb=0.0, cpu_percent=0.0), now=1000.0, last_foreground_at=999.0
    )
    scoring = process_intelligence.score_review_candidate(features)
    assert scoring["review_score"] < 1.0


def test_anomaly_attribution_contributes_its_full_weight():
    attributed = process_intelligence.build_review_features(
        _profile(memory_mb=0.0, cpu_percent=0.0, attributed_events=[{"id": 1, "severity": "HIGH"}]),
        now=1000.0,
        last_foreground_at=1000.0,
    )
    scoring = process_intelligence.score_review_candidate(attributed)
    assert scoring["components"]["anomaly_attribution_factor"] == 1.0
    assert scoring["review_score"] == pytest.approx(process_intelligence.WEIGHT_ANOMALY_ATTRIBUTION * 100, abs=0.1)


def test_score_is_capped_at_100_with_every_factor_saturated():
    features = process_intelligence.build_review_features(
        _profile(memory_mb=99_999.0, cpu_percent=99_999.0, attributed_events=[{"id": 1, "severity": "HIGH"}]),
        now=10_000_000.0,
        last_foreground_at=1.0,
    )
    scoring = process_intelligence.score_review_candidate(features)
    assert scoring["review_score"] == 100.0


def test_all_score_components_are_reported_for_explainability():
    features = process_intelligence.build_review_features(_profile(), now=1000.0, last_foreground_at=400.0)
    components = process_intelligence.score_review_candidate(features)["components"]
    assert set(components.keys()) == {
        "duration_factor",
        "memory_factor",
        "cpu_waste_factor",
        "anomaly_attribution_factor",
    }


def test_weights_sum_to_one():
    total = (
        process_intelligence.WEIGHT_DURATION
        + process_intelligence.WEIGHT_MEMORY
        + process_intelligence.WEIGHT_CPU_WASTE
        + process_intelligence.WEIGHT_ANOMALY_ATTRIBUTION
    )
    assert total == pytest.approx(1.0)


# ── DB lookup ───────────────────────────────────────────────────────────────

def test_get_last_foreground_at_reads_application_activity(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE application_activity (
            application_id     TEXT PRIMARY KEY,
            display_name       TEXT NOT NULL,
            last_foreground_at REAL NOT NULL
        );
        INSERT INTO application_activity VALUES ('app-some', 'Some App', 1234.5);
        """
    )
    monkeypatch.setattr(process_intelligence, "get_connection", lambda: conn)

    assert process_intelligence.get_last_foreground_at("app-some") == 1234.5
    assert process_intelligence.get_last_foreground_at("app-missing") is None
    conn.close()
