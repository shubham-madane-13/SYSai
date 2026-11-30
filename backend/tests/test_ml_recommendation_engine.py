"""
tests/test_ml_recommendation_engine.py - Unit tests for
app.ml.recommendation_engine (persisted, stateful application review
recommendations + the spec's 4 named user actions).
"""

import sqlite3

import pytest

from app.diagnosis.process_analyzer import CLASS_PROTECTED_SYSTEM, CLASS_REVIEW_CANDIDATE
from app.ml import feedback_learning, process_intelligence, recommendation_engine


def _make_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE application_activity (
            application_id     TEXT PRIMARY KEY,
            display_name       TEXT NOT NULL,
            last_foreground_at REAL NOT NULL
        );
        CREATE TABLE application_recommendation (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id      TEXT NOT NULL,
            pid                 INTEGER,
            process_create_time REAL,
            display_name        TEXT,
            review_score        REAL NOT NULL,
            reasoning_json      TEXT NOT NULL,
            safety_tier         TEXT,
            status              TEXT NOT NULL DEFAULT 'pending',
            created_at          REAL NOT NULL,
            resolved_at         REAL,
            snooze_until        REAL
        );
        CREATE TABLE ml_feedback (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp      REAL NOT NULL,
            target_type    TEXT NOT NULL,
            target_id      INTEGER,
            application_id TEXT,
            metric_name    TEXT,
            user_decision  TEXT NOT NULL,
            note           TEXT
        );
        """
    )
    return conn


@pytest.fixture
def db(monkeypatch):
    conn = _make_connection()
    monkeypatch.setattr(recommendation_engine, "get_connection", lambda: conn)
    monkeypatch.setattr(process_intelligence, "get_connection", lambda: conn)
    monkeypatch.setattr(feedback_learning, "get_connection", lambda: conn)
    yield conn
    conn.close()


def _profile(**overrides):
    base = {
        "pid": 100,
        "create_time": 5555.0,
        "name": "someapp.exe",
        "display_name": "Some App",
        "application_id": "app-some",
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


def _mark_idle(conn, application_id, last_foreground_at, display_name="Some App"):
    conn.execute(
        "INSERT OR REPLACE INTO application_activity VALUES (?, ?, ?)",
        (application_id, display_name, last_foreground_at),
    )
    conn.commit()


NOW = 100_000.0


def test_surfaces_a_pending_recommendation_for_a_long_idle_heavy_app(db):
    _mark_idle(db, "app-some", NOW - 3600)

    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)

    assert len(surfaced) == 1
    assert surfaced[0]["application_id"] == "app-some"
    assert surfaced[0]["review_score"] > recommendation_engine.MIN_SCORE_TO_SUGGEST
    row = db.execute("SELECT * FROM application_recommendation").fetchone()
    assert row["status"] == "pending"
    # The process instance is recorded so a later closure request can detect
    # PID reuse (consumed by services/closure_policy.py).
    assert row["process_create_time"] == 5555.0


def test_reasoning_always_includes_the_not_a_verdict_caveat(db):
    _mark_idle(db, "app-some", NOW - 3600)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)
    notes = " ".join(surfaced[0]["reasoning"]["caution_notes"]).lower()
    assert "not certainty" in notes
    assert "unsaved data" in notes


def test_protected_process_never_produces_a_recommendation(db):
    _mark_idle(db, "app-sys", NOW - 10_000)
    profiles = [_profile(application_id="app-sys", activity_class=CLASS_PROTECTED_SYSTEM, safety_tier="protected_system")]

    surfaced = recommendation_engine.generate_application_recommendations(profiles, now=NOW)

    assert surfaced == []
    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 0


def test_low_scoring_app_is_not_surfaced(db):
    _mark_idle(db, "app-some", NOW - 30)  # barely idle
    profiles = [_profile(memory_mb=10.0, cpu_percent=0.0)]

    surfaced = recommendation_engine.generate_application_recommendations(profiles, now=NOW)

    assert surfaced == []
    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 0


def test_pending_recommendation_is_refreshed_in_place_not_duplicated(db):
    _mark_idle(db, "app-some", NOW - 3600)

    first = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)
    second = recommendation_engine.generate_application_recommendations(
        [_profile(memory_mb=1500.0)], now=NOW + 10
    )

    assert first[0]["id"] == second[0]["id"]
    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 1
    assert second[0]["review_score"] >= first[0]["review_score"]


# ── The spec's 4 named actions ──────────────────────────────────────────────

def test_never_suggest_again_permanently_suppresses_re_suggestion(db):
    _mark_idle(db, "app-some", NOW - 3600)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)
    recommendation_engine.apply_recommendation_feedback(surfaced[0]["id"], "never_suggest", now=NOW)

    # Even a year later, it stays suppressed.
    again = recommendation_engine.generate_application_recommendations(
        [_profile()], now=NOW + 365 * 24 * 3600
    )
    assert again == []


def test_remind_me_later_suppresses_until_the_snooze_expires(db):
    _mark_idle(db, "app-some", NOW - 3600)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)
    recommendation_engine.apply_recommendation_feedback(
        surfaced[0]["id"], "snoozed", snooze_minutes=60, now=NOW
    )

    during = recommendation_engine.generate_application_recommendations([_profile()], now=NOW + 600)
    assert during == []

    after = recommendation_engine.generate_application_recommendations([_profile()], now=NOW + 7200)
    assert len(after) == 1


def test_keep_open_suppresses_for_its_cooldown_then_allows_again(db):
    _mark_idle(db, "app-some", NOW - 3600)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)
    recommendation_engine.apply_recommendation_feedback(surfaced[0]["id"], "kept_open", now=NOW)

    during = recommendation_engine.generate_application_recommendations([_profile()], now=NOW + 60)
    assert during == []

    after = recommendation_engine.generate_application_recommendations(
        [_profile()], now=NOW + recommendation_engine.KEPT_OPEN_COOLDOWN_SECONDS + 60
    )
    assert len(after) == 1


def test_allow_closure_records_authorization_without_closing_anything(db):
    _mark_idle(db, "app-some", NOW - 3600)
    surfaced = recommendation_engine.generate_application_recommendations([_profile()], now=NOW)

    updated = recommendation_engine.apply_recommendation_feedback(surfaced[0]["id"], "accepted", now=NOW)

    assert updated["status"] == "accepted"
    assert updated["resolved_at"] is not None


def test_recommendation_engine_contains_no_termination_calls():
    """Same guarantee the Phase 3 suite enforces on process_analyzer: this
    module records authorization only, it never acts on it."""
    import inspect

    source = inspect.getsource(recommendation_engine)
    for forbidden in (".kill(", ".terminate(", "os.kill", "taskkill", "WM_CLOSE"):
        assert forbidden not in source


def test_unknown_decision_is_rejected(db):
    with pytest.raises(ValueError):
        recommendation_engine.apply_recommendation_feedback(1, "terminate_now")


def test_apply_feedback_on_missing_recommendation_returns_none(db):
    assert recommendation_engine.apply_recommendation_feedback(9999, "kept_open") is None


def test_many_processes_of_one_application_produce_a_single_suggestion(db):
    """A browser is one application to the user, however many helper
    processes it runs. Scoring per process would report it twenty times."""
    _mark_idle(db, "app-browser", NOW - 3600)
    profiles = [
        _profile(application_id="app-browser", pid=200 + i, memory_mb=400.0 + i * 50)
        for i in range(20)
    ]

    surfaced = recommendation_engine.generate_application_recommendations(profiles, now=NOW)

    assert len(surfaced) == 1
    assert db.execute("SELECT COUNT(*) AS c FROM application_recommendation").fetchone()["c"] == 1
    # The heaviest process represents the application.
    assert surfaced[0]["pid"] == 219


def test_surfaced_suggestions_are_ordered_by_score(db):
    _mark_idle(db, "app-a", NOW - 3600)
    _mark_idle(db, "app-b", NOW - 3600)
    surfaced = recommendation_engine.generate_application_recommendations(
        [
            _profile(application_id="app-a", memory_mb=500.0),
            _profile(application_id="app-b", memory_mb=1500.0),
        ],
        now=NOW,
    )
    assert [s["application_id"] for s in surfaced] == ["app-b", "app-a"]


def test_list_pending_recommendations_orders_by_score(db):
    _mark_idle(db, "app-a", NOW - 3600)
    _mark_idle(db, "app-b", NOW - 3600)
    recommendation_engine.generate_application_recommendations(
        [
            _profile(application_id="app-a", memory_mb=200.0),
            _profile(application_id="app-b", memory_mb=1500.0),
        ],
        now=NOW,
    )

    pending = recommendation_engine.list_pending_recommendations()

    assert [p["application_id"] for p in pending] == ["app-b", "app-a"]
