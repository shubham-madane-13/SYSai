"""
tests/test_ml_review_scan.py - The whole-machine application review scan.

This covers the wiring that was missing: recommendation_engine could score
and persist suggestions, but nothing ever called it, so the Application
Optimization view was empty on every machine regardless of what was running.
"""

import pytest

from app.diagnosis import process_analyzer
from app.diagnosis.process_analyzer import CLASS_PROTECTED_SYSTEM, CLASS_REVIEW_CANDIDATE
from app.ml import ml_settings, recommendation_engine
from app.services import ml_pipeline


NOW = 500_000.0


def _profile(pid=100, application_id="app-some", **overrides):
    base = {
        "pid": pid,
        "create_time": 5555.0,
        "name": "someapp.exe",
        "display_name": "Some App",
        "application_id": application_id,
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


@pytest.fixture
def scan_env(monkeypatch, real_db):
    """Isolated DB plus a stubbed analyzer, so the scan is exercised without
    profiling the real machine's processes."""
    ml_pipeline._last_recommendation_run = 0.0
    calls = {"count": 0, "max_profiles": None}

    def _fake_analyze(limit=50, max_profiles=120, **kwargs):
        calls["count"] += 1
        calls["max_profiles"] = max_profiles
        return {"processes": [_profile()], "summary": {}, "recommendations": [],
                "categories_breakdown": {}}

    monkeypatch.setattr(ml_pipeline.process_analyzer, "analyze_processes", _fake_analyze)
    real_db.execute(
        "INSERT OR REPLACE INTO application_activity VALUES ('app-some', 'Some App', ?)",
        (NOW - 3600,),
    )
    real_db.commit()
    yield calls, real_db
    ml_pipeline._last_recommendation_run = 0.0


def test_scan_generates_and_persists_recommendations(scan_env):
    _, db = scan_env

    surfaced = ml_pipeline.refresh_application_recommendations(now=NOW)

    assert surfaced and surfaced[0]["application_id"] == "app-some"
    row = db.execute("SELECT * FROM application_recommendation").fetchone()
    assert row["status"] == "pending"
    assert row["review_score"] > 0


def test_scan_is_throttled_between_runs(scan_env):
    calls, _ = scan_env

    assert ml_pipeline.refresh_application_recommendations(now=NOW) is not None
    # A second tick moments later must not re-scan.
    assert ml_pipeline.refresh_application_recommendations(now=NOW + 3) is None
    assert calls["count"] == 1

    # Once the interval has passed, it runs again.
    later = NOW + ml_pipeline.RECOMMENDATION_INTERVAL_SECONDS + 1
    assert ml_pipeline.refresh_application_recommendations(now=later) is not None
    assert calls["count"] == 2


def test_force_bypasses_the_throttle(scan_env):
    calls, _ = scan_env
    ml_pipeline.refresh_application_recommendations(now=NOW)
    ml_pipeline.refresh_application_recommendations(now=NOW + 1, force=True)
    assert calls["count"] == 2


def test_scan_covers_more_than_the_dashboard_default(scan_env):
    calls, _ = scan_env
    ml_pipeline.refresh_application_recommendations(now=NOW)
    assert calls["max_profiles"] == ml_pipeline.REVIEW_SCAN_MAX_PROFILES
    assert ml_pipeline.REVIEW_SCAN_MAX_PROFILES > process_analyzer.DEFAULT_MAX_PROFILES


def test_demo_telemetry_never_produces_recommendations(scan_env):
    calls, db = scan_env

    assert ml_pipeline.refresh_application_recommendations(now=NOW, is_demo=True) is None
    assert calls["count"] == 0
    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 0


def test_scan_does_nothing_when_ml_is_disabled(scan_env, monkeypatch):
    calls, db = scan_env
    monkeypatch.setattr(ml_settings, "is_ml_enabled", lambda: False)

    assert ml_pipeline.refresh_application_recommendations(now=NOW) is None
    assert calls["count"] == 0


def test_protected_processes_are_still_never_recommended(scan_env, monkeypatch):
    calls, db = scan_env
    monkeypatch.setattr(
        ml_pipeline.process_analyzer, "analyze_processes",
        lambda **kwargs: {"processes": [
            _profile(application_id="app-sys", activity_class=CLASS_PROTECTED_SYSTEM,
                     safety_tier="protected_system"),
        ]},
    )

    surfaced = ml_pipeline.refresh_application_recommendations(now=NOW)
    assert surfaced == []
    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 0


def test_recommendations_appear_through_the_api(scan_env, api_client):
    ml_pipeline.refresh_application_recommendations(now=NOW)

    body = api_client.get("/ml/application-recommendations").json()
    assert len(body["recommendations"]) == 1
    assert body["recommendations"][0]["application_id"] == "app-some"


def test_repeated_scans_refresh_rather_than_duplicate(scan_env):
    _, db = scan_env
    ml_pipeline.refresh_application_recommendations(now=NOW)
    ml_pipeline.refresh_application_recommendations(now=NOW + 1, force=True)

    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 1


# ── The analyzer's scan-width plumbing ─────────────────────────────────────

def test_analyze_processes_default_width_is_unchanged_for_the_dashboard():
    """The UI's behaviour must not change: still the same default breadth."""
    import inspect

    signature = inspect.signature(process_analyzer.analyze_processes)
    assert signature.parameters["max_profiles"].default == process_analyzer.DEFAULT_MAX_PROFILES
    assert process_analyzer.DEFAULT_MAX_PROFILES == 120


def test_a_narrow_cached_pass_cannot_satisfy_a_wider_request(monkeypatch):
    """Without this, a dashboard poll would populate the cache with 120
    profiles and the review scan would silently inherit the narrow set."""
    process_analyzer._ANALYZER_CACHE = {
        "timestamp": 10_000.0,
        "profiles": [_profile()],
        "summary": {},
        "recommendations": [],
        "categories_breakdown": {},
        "max_profiles": 120,
    }
    monkeypatch.setattr(process_analyzer.time, "time", lambda: 10_001.0)

    rebuilt = {"called": False}

    def _fake_conn():
        rebuilt["called"] = True
        raise RuntimeError("stop here - we only need to know a rebuild was attempted")

    monkeypatch.setattr(process_analyzer, "get_connection", _fake_conn)

    # Same width as the cache: served from cache, no rebuild.
    process_analyzer.analyze_processes(max_profiles=120)
    assert rebuilt["called"] is False

    # Wider than the cache: must rebuild rather than reuse the narrow set.
    with pytest.raises(RuntimeError):
        process_analyzer.analyze_processes(max_profiles=600)
    assert rebuilt["called"] is True
