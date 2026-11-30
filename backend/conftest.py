"""
conftest.py – pytest configuration and shared fixtures.
"""
import os
import sys

import pytest

# Add the backend/ directory to the path so `from app.xxx import yyy` works
sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture(autouse=True)
def reset_global_state():
    """
    Several modules keep process-wide state that outlives a single test:
    diagnosis/persistence's anomaly counters, services/pipeline's rolling
    history deques and open-event map, process_analyzer's caches, and the ML
    training coordinator's lock. Without this, test results depend on the
    order tests happen to run in - which really did produce a misleading
    failure during Phase 4 (a health score came out at 95.8 instead of 100
    because an earlier test had left a metric marked sustained).

    Autouse so every test starts from a clean slate whether it asks or not.
    """
    yield

    try:
        from app.diagnosis import persistence

        persistence._states.clear()
    except Exception:
        pass

    try:
        from app.services import pipeline

        for dq in pipeline._history.values():
            dq.clear()
        for dq in pipeline._demo_history.values():
            dq.clear()
        pipeline._active_events.clear()
        pipeline._proc_mem_history.clear()
    except Exception:
        pass

    try:
        from app.diagnosis import process_analyzer

        process_analyzer.invalidate_process_cache()
    except Exception:
        pass

    try:
        from app.ml import training_coordinator

        training_coordinator.reset_for_tests()
    except Exception:
        pass


@pytest.fixture
def real_db(monkeypatch, tmp_path):
    """
    A per-test SQLite database carrying the **real** production schema, built
    by calling init_db() against a temporary file.

    Preferable to hand-writing CREATE TABLE blocks in each test module: those
    drift from the real schema, and every additive column in app/database.py
    silently breaks unrelated test files until each copy is updated by hand
    (which happened repeatedly while building Phase 4).

    Because app.database hands out a thread-local connection, patching DB_PATH
    and dropping the cached connection is enough for every module that does
    `from app.database import get_connection` to transparently pick this up -
    no per-module monkeypatching required.
    """
    from app import database

    database.close_connection()
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test_systemos.db")
    database.init_db()

    conn = database.get_connection()
    yield conn

    database.close_connection()


@pytest.fixture
def api_client(real_db):
    """
    FastAPI TestClient wired to an isolated real-schema database.

    Deliberately NOT used as a context manager: that would run the app's
    lifespan, which starts the real telemetry collector thread and would have
    it polling psutil and writing into the test database for the duration of
    the run.
    """
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)
